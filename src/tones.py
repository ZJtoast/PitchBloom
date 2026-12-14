"""Frame segmentation for saved 100 Hz vocal contours."""
import numpy as np
from vocal_activity import runs

PITCH_CLASSES = "C C# D D# E F F# G G# A A# B".split()


def label(step):
    register, pitch_class = divmod(int(step), 12)
    return f"{PITCH_CLASSES[pitch_class]}{register}"


def hertz(step, reference):
    return reference * 2 ** ((step - 57) / 12)


def segments(times, pitches, rms_db, confidences, standard_pitch=440., *, live=False):
    """Use pitch persistence and syllable valleys, retaining the 10 ms recording clock."""
    hz = np.asarray(pitches)
    if len(hz) < 3:
        return []
    raw = 57 + 12 * np.log2(np.maximum(hz, 1.) / standard_pitch)
    voiced = hz > 0
    valleys = np.zeros(len(hz),bool)
    if not live and rms_db is not None and len(hz)>=11:
        smooth = np.convolve(rms_db,[.2,.6,.2],mode="same")
        peak = np.lib.stride_tricks.sliding_window_view(np.pad(smooth,8,mode='edge'),8).max(1)
        idx = np.arange(5,len(hz)-5)
        valleys[idx] = ((smooth[idx] <= smooth[idx-1]) & (smooth[idx] <= smooth[idx+1])
                        & (peak[idx]-smooth[idx] >= 7.5) & (peak[idx+9]-smooth[idx] >= 6))
    for lo, hi in runs(~voiced):
        if (lo and hi<len(hz) and hi-lo<=(8 if live else 3) and abs(raw[lo-1]-raw[hi])<=.5
                and not valleys[lo-1:hi+1].any()):
            raw[lo:hi] = (raw[lo-1] + raw[hi]) / 2
            voiced[lo:hi] = True

    bars = []
    window, need = (7,3) if live else (9,3)
    for lo, hi in runs(voiced):
        if hi-lo < 3:
            continue
        kept = []
        for i in range(lo,hi):
            if kept:
                recent = sorted(raw[j] for j in kept[-window:])
                mid = len(recent)//2
                center = (recent[mid]+recent[(len(recent)-1)//2])/2
                if valleys[i] and len(kept)>=9:
                    flush(bars,kept,raw,times,confidences,standard_pitch,live)
                    kept=[]
                elif abs(raw[i]-center)>.72:
                    ahead = raw[i:min(i+need,hi)]
                    if len(ahead)<need or np.min(abs(ahead-center))<=.72 or np.ptp(ahead)>1.2:
                        continue
                    flush(bars,kept,raw,times,confidences,standard_pitch,live)
                    kept=[]
            kept.append(i)
        flush(bars,kept,raw,times,confidences,standard_pitch,live)
    return bars


def flush(bars, indices, raw, times, confidence, reference, live):
    if len(indices)<2:
        return
    strength = float(np.mean(confidence[indices])) if confidence is not None else 1.
    if strength < (.08 if live else .18):
        return
    trim = int(len(indices)*.15)
    step = round(float(np.median(raw[indices[trim:len(indices)-trim]])))
    while indices and abs(raw[indices[0]]-step)>1.2:
        indices.pop(0)
    while indices and abs(raw[indices[-1]]-step)>1.2:
        indices.pop()
    if not indices:
        return
    start,end = float(times[indices[0]]),float(times[indices[-1]])+.01
    minimum = (.065 if live else .055) if strength>=.35 else (.1 if live else .095)
    if end-start < minimum:
        return
    if bars and bars[-1]['note_val']==step and start-bars[-1]['end']<=(.09 if live else .045):
        bars[-1]['end']=end
        bars[-1]['conf']=max(bars[-1]['conf'],strength)
    else:
        bars.append(dict(start=start,end=end,hz=hertz(step,reference),name=label(step),
                         note_val=step,conf=strength))
