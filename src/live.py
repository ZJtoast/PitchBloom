"""Windows render stream. Every position is a sample offset, never a UI timestamp."""
from collections import deque
import threading
import time
import tones
import singing
import pitch_refiner

import numpy as np

import vocal_activity


class Monitor:
    def __init__(self, refine, mic=False):
        self.mic = mic
        self.separator = None
        self.refine = refine
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.lock = threading.Lock()
        self.history = deque()
        self.recording = None
        self.count = self.latest = self.committed = 0
        self.fast = np.zeros(6000, np.float32)
        self.final = np.zeros_like(self.fast)
        self.level = np.full_like(self.fast,-120)
        self.strength = np.ones_like(self.fast)
        self.last_clock = time.monotonic()
        self.last_input = 0
        self.error = ''
        self.warning = ''
        self.stream = None
        self.host = None

    def start(self):
        import pyaudiowpatch as audio
        self.model = None
        if not self.mic:
            import torchaudio
            from rmvpe_model import get_shared_rmvpe
            self.model = get_shared_rmvpe()
        self.host = audio.PyAudio()
        if self.mic:
            # Default MME can buffer 180 ms. Use the WASAPI capture endpoint.
            index=self.host.get_host_api_info_by_type(audio.paWASAPI)['defaultInputDevice']
            device=self.host.get_device_info_by_index(index) if index>=0 else self.host.get_default_input_device_info()
        else:
            device=self.host.get_default_wasapi_loopback()
        self.rate = int(device['defaultSampleRate'])
        self.channels = min(2,int(device['maxInputChannels']))
        if not self.mic:
            self.resample = torchaudio.transforms.Resample(self.rate,16000)
        self.last_clock=time.monotonic()
        self.stream = self.host.open(rate=self.rate, channels=self.channels, input=True,
            input_device_index=device['index'], format=audio.paFloat32,
            frames_per_buffer=round(self.rate*.01), stream_callback=self.receive)
        threading.Thread(target=self.analyze,daemon=True).start()
        self.set_refine(self.refine)

    def set_refine(self, mode):
        self.refine = mode
        if mode == 'deep' and (self.separator is None or not self.separator.is_alive()):
            self.separator = threading.Thread(target=self.separate,daemon=True)
            self.separator.start()

    def receive(self, data, size, clock, flags):
        with self.lock:
            self.last_input = self.last_clock = time.monotonic()
            self.count += size
            self.history.append((self.count,data))
            while self.history[0][0] < self.count - self.rate*10:
                self.history.popleft()
            if self.recording is not None:
                self.recording.append(data)
        self.ready.set()
        return None,0

    def snapshot(self, frames):
        with self.lock:
            end = self.count*100//self.rate
            left = max(0,end-frames)
            first, last = round(left*self.rate/100), round(end*self.rate/100)
            blocks = []
            for pos,chunk in reversed(self.history):
                if pos<=first:
                    break
                blocks.append(chunk)
            blocks.reverse()
            trim = self.count-last
        if not blocks:
            return left,end,None
        data = np.frombuffer(b''.join(blocks),np.float32).reshape(-1,self.channels)
        return left,end,data[len(data)-trim-(last-first):len(data)-trim]

    def publish(self, start, contour, commit=False, level=None, confidence=None):
        with self.lock:
            if commit:
                stop = min(self.latest,start+len(contour))
                if stop > start:
                    idx = np.arange(start,stop)%len(self.final)
                    self.final[idx] = contour[:stop-start]
                    if level is not None:
                        self.level[idx] = level[:stop-start]
                        self.strength[idx] = confidence[:stop-start]
                    self.committed = stop
                return
            end = start + len(contour)
            # Skip padded frames at the right edge. Revise the last 180 ms
            # only when we have more context than the initial estimate.
            begin = max(start,self.latest)
            if begin > self.latest:
                gap = np.arange(max(self.latest,begin-6000),begin)%6000
                self.fast[gap] = self.final[gap] = 0
            idx = np.arange(begin,end)%6000
            self.fast[idx] = contour[begin-start:]
            revise = max(start,self.committed,begin-18) if self.refine!='off' else begin
            ids = np.arange(revise,end)%6000
            self.final[ids] = contour[revise-start:]
            if level is not None:
                self.level[ids] = level[revise-start:len(contour)]
                self.strength[ids] = confidence[revise-start:len(contour)]
            self.latest = end

    def mic_frames(self,left,end,a):
        first=max(left+2,self.latest)
        if first>=end-2:
            return
        x=a.mean(axis=1)
        hz=[]
        for i in range(first-left,end-left-2):
            l=round((i-2)*self.rate/100)
            r=round((i+2)*self.rate/100)
            hz.append(singing.detect(x[l:r],self.rate))
        self.publish(first,np.asarray(hz))

    def idle_frames(self):
        # WASAPI can stop delivering buffers when all players are paused.
        # Keep the graph moving for the singer without inserting mic audio.
        with self.lock:
            elapsed=time.monotonic()-self.last_clock
            if elapsed<.09:
                return
            frames=round(self.rate*min(elapsed,.2))
            self.last_clock+=frames/self.rate
            self.count+=frames
            self.history.append((self.count,bytes(4*self.channels*frames)))
            while self.history[0][0]<self.count-self.rate*10:
                self.history.popleft()

    def analyze(self):
        if not self.mic:
            import torch
        last = 0
        hop = 2 if self.mic else 3 if self.model.device.type=='cuda' else 7
        try:
            while not self.stop.is_set():
                if not self.ready.wait(.045) and not self.mic:
                    self.idle_frames()
                self.ready.clear()
                if self.count*100//self.rate-last<hop:
                    continue
                frames=self.count*100//self.rate-last
                left,end,a=self.snapshot(min(50,frames+12) if self.mic else max(63,min(300,frames+30)))
                if a is None or end-left<12:
                    continue
                last = end
                if self.mic:
                    self.mic_frames(left,end,a)
                    continue
                mono = self.resample(torch.from_numpy(a.mean(1))).numpy()
                level = vocal_activity.frame_db(mono)
                if np.max(level[-25:]) < -75:
                    result = conf = np.zeros(end-left)
                else:
                    normalized = mono * (.9 / max(float(np.max(np.abs(mono))),1e-5))
                    result,conf = self.model.infer_sequence(normalized,threshold=.10 if self.mic else .045)
                    result = result[:len(level)].copy()
                    result[(level < -75) & (conf[:len(level)]<.45)] = 0
                self.publish(left,result[:end-left-2],level=level,confidence=conf)
        except Exception as exc:
            self.error = str(exc)

    def separate(self):
        import session_cache
        # Keep context on both sides. Discard the unreliable edges of each
        # separation window and freeze its interior on the same sample grid.
        last = 0
        try:
            while not self.stop.wait(.20):
                if self.refine!='deep' or self.latest-last < 200:
                    continue
                left,end,a = self.snapshot(min(900,self.latest-last+180))
                if a is None:
                    continue
                last = end
                if np.max(np.abs(a))<1e-5:
                    continue
                _,voice = session_cache.separate_vocals_hdemucs(a,self.rate)
                if self.stop.is_set():
                    return
                voice *= .9 / max(1e-5,float(np.max(np.abs(voice))))
                pitch,conf = session_cache._pitch_frames(self.model,voice,.04)
                db = vocal_activity.frame_db(voice)
                pitch[~vocal_activity.vocal_activity(db,conf)] = 0
                begin = 50 if left else 0
                clean = session_cache._median_clean_voiced(pitch)
                if self.refine != "deep":
                    continue
                self.publish(left+begin,clean[begin:end-left-55],True,db[begin:],conf[begin:])
        except Exception as exc:
            self.warning = '人声分离不可用，继续使用上下文修正 · '+str(exc)[:100]

    def read(self, since, committed=0):
        if self.error:
            raise RuntimeError(self.error)
        with self.lock:
            end = self.latest
            start = max(0,end-6000,min(since-25,end-25))
            if self.refine=='deep' and self.committed>committed:
                start = max(0,min(start,end-950))
            idx = np.arange(start,end)%6000
            age=time.monotonic()-self.last_clock+(self.count/self.rate-end/100) if hasattr(self,'rate') else 0.
            if self.mic:
                return dict(start=start,hz=self.final[idx].tolist(),age=age,quiet=time.monotonic()-self.last_input>.18)
            first=max(0,end-1050)
            view=np.arange(first,end)%6000
            contour=(self.fast if self.refine=='off' else self.final)[view]
            volume=self.level[view]
            confidence=self.strength[view]
            result=dict(start=start,age=age,hz=self.final[idx].tolist(),draft=self.fast[idx].tolist(),
                        committed=self.committed,warning=self.warning,
                        quiet=time.monotonic()-self.last_input>.22)
        notes=tones.segments(np.arange(first,end)*.01,contour,volume,confidence,live=True)
        result['notes']=pitch_refiner.refine_live_notes(notes) if self.refine!='off' else notes
        result['from']=first/100
        return result

    def record(self, active):
        if self.mic:
            raise ValueError('跟唱通道不参与内录')
        with self.lock:
            if active:
                self.recording = []
                return
            blocks,self.recording = self.recording,None
        if not blocks:
            raise ValueError('没有录到声音')
        return blocks  # Join large recordings in the save worker, outside capture and UI calls.

    def close(self):
        self.stop.set()
        self.ready.set()
        if self.stream:
            self.stream.close()
        if self.host:
            self.host.terminate()
