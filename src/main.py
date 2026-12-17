"""Windows native audio engine. Commands and results travel over private pipes."""
import importlib.util
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import library
from model_store import model_file

os.environ.setdefault('KMP_DUPLICATE_LIB_OK','TRUE')
os.environ.setdefault('OMP_NUM_THREADS',str(max(1,min(4,(os.cpu_count() or 2)//2))))
closing = False
monitor = microphone = None
control = threading.RLock()
saves = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recording")
pending = {}


def save_take(name, blocks, channels, rate, engine, lang):
    # The catalog only publishes a session after its .npz is atomically replaced.
    import session_cache
    import numpy as np
    samples = np.frombuffer(b''.join(blocks), np.float32).reshape(-1, channels)
    blocks.clear()
    session_cache.save_recording(samples, rate, engine, language=lang, name=name)


def processing():
    done, errors = [], []
    with control:
        for name, job in list(pending.items()):
            if not job.done():
                continue
            del pending[name]
            error = job.exception()
            if error:
                errors.append(f'{name} 处理失败，{error}')
            else:
                done.append(name)
        return dict(pending=list(pending),done=done,errors=errors)


def session(name):
    import session_cache
    return session_cache.load_session(name,str(library.path(name,'.wav')),str(library.path(name,'.npz')))


def timeline(data, refined):
    prefix = 'refined_' if refined else ''
    words, notes = data[prefix+'lyrics'], data[prefix+'notes']
    groups = []
    if 'ja' in data['lyrics_lang'].split('+') and words:
        import soramimi
        import lyrics_asr
        readings, romans, enriched = [], [], []
        for word in words:
            is_ja = word.get('lang', data['lyrics_lang']) == 'ja'
            sora = (word.get('soramimi') or lyrics_asr.japanese_to_soramimi(word['text'])) if is_ja else ''
            roman = (word.get('roman') or lyrics_asr.japanese_to_romaji(word['text'])) if is_ja else ''
            readings.append(sora)
            romans.append(roman)
            enriched.append({**word, 'soramimi': sora, 'roman': roman} if is_ja else word)
        words = enriched
        groups = [[i, j, ''.join(readings[i:j]), ' '.join(r for r in romans[i:j] if r)]
                  for i, j in soramimi.group_ranges(words, readings, data['pitches'], data['rms_db'])]
    return dict(notes=notes, words=words, groups=groups)


def dispatch(action, payload):
    global monitor, microphone, closing
    name = payload.get('name','')
    lang = payload.get('language') or None
    if lang not in (None,'ja','zh','en','ja+en','zh+en','zh+ja','zh+ja+en'):
        raise ValueError('无效语言')
    if action=='ping':
        closing=False
        required=('numpy','torch','torchaudio','faster_whisper','pypinyin','opencc',
                  'pykakasi','budoux','pyaudiowpatch')
        missing=[name for name in required if importlib.util.find_spec(name) is None]
        return dict(nativeMic=True,background=True,audioPreview=True,windows=sys.platform=='win32',
                    engine=model_file('rmvpe.pt').is_file(),missing=missing)
    if action=='processing':
        return processing()
    if action=='discard':
        library.discard(name)
        return {}
    if action=='pauseMusic':
        if sys.platform=='win32':
            import asyncio,session_cache
            try:
                asyncio.run(asyncio.wait_for(session_cache._pause_playing_sessions(),timeout=.75))
            except Exception:
                pass
        return {}
    if action=='list':
        return library.catalog()
    if action=='mic':
        with control:
            if payload['active'] and microphone is None:
                from live import Monitor
                source=Monitor('on',mic=True)
                try:
                    source.start()
                except Exception:
                    source.close()
                    raise
                microphone=source
            elif not payload['active'] and microphone:
                microphone.close()
                microphone=None
        return {}
    if action=='micFrames':
        mic=microphone
        return mic.read(int(payload.get('since',0))) if mic else {}
    if action=='quality':
        if monitor:
            monitor.set_refine(payload['refine'])
        return {}
    if action=='frames':
        active = monitor
        if not active:
            raise ValueError('内录未启动')
        data=active.read(int(payload.get('since',0)),int(payload.get('committed',0)))
        mic=microphone
        if mic:
            try:
                data['mic']=mic.read(int(payload.get('micSince',0)))
            except RuntimeError as exc:
                data['micError']=str(exc)
        return data
    if action in ('open','transcribe','rename'):
        with library.lock:
            if action=='rename':
                library.rename(name,payload['new'])
                return {}
            data = session(name)
            if action=='transcribe':
                import session_cache
                session_cache.transcribe_cached_session(data,language=lang)
            return dict(hz=data['pitches'].round(3).tolist(),lang=data['lyrics_lang'],
                        gaps=data.get('vocal_gaps',()),final=timeline(data,True),raw=timeline(data,False))
    with control:
        if action=='start':
            if monitor and monitor.recording is not None:
                raise ValueError('已有内录正在进行')
            from live import Monitor
            if monitor:
                monitor.close()
            monitor = Monitor(payload.get('refine','on'))
            try:
                monitor.start()
            except Exception:
                monitor.close()
                monitor = None
                raise
            return {}
        if action in ('stop','exit'):
            closing=action=='exit'
            if action=='exit' and microphone:
                microphone.close()
                microphone=None
            if monitor:
                monitor.close()
                monitor = None
            return {}
        if action not in ('record','save'):
            raise ValueError('不支持的操作，请重新启动桌面程序')
        if monitor is None:
            raise ValueError('系统音乐监听尚未启动')
        if action=='record':
            monitor.record(True)
            return {}
        if monitor.recording is None:
            raise ValueError('没有正在进行的内录')
        blocks = monitor.record(False)
        name = time.strftime('录音 %Y-%m-%d %H-%M-%S ') + uuid4().hex[:8]
        pending[name] = saves.submit(save_take, name, blocks, monitor.channels,
                                     monitor.rate, monitor.model, lang)
    import session_cache
    session_cache.pause_system_media_async()
    return dict(name=name,background=True)


def centered_bounds(left, top, right, bottom, scale=1):
    width, height = right-left, bottom-top
    w = min(round(width*.94), round(height*2.35))
    h = min(round(height*.9), max(round(650*scale), round(w/2.08)))
    return left+(width-w)//2, top+(height-h)//2, w, h



def run_pipe():
    # Keep diagnostics separate from the JSON stream, including native libraries.
    channel = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    try:
        for line in sys.stdin:
            try:
                payload = json.loads(line)
                action = payload.pop("action")
                value = dispatch(action, payload)
                result = dict(value=value)
            except Exception as exc:
                result = dict(error=str(exc) or type(exc).__name__)
            print(json.dumps(result, allow_nan=False, default=lambda x:x.item()), file=channel, flush=True)
            if closing:
                break
    finally:
        dispatch("exit", {})
        saves.shutdown(wait=True)
        channel.close()


if __name__ == "__main__":
    run_pipe()
