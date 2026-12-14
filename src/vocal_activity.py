"""Time bases shared by replay, transcription and live pitch correction."""
import numpy as np


def frame_db(audio, sr=16000):
    """RMS in 10 ms frames, including a partial last frame."""
    x = np.asarray(audio, dtype=np.float32)
    if sr % 100:
        # Avoid a cumulative timing offset for e.g. 22050 Hz recordings.
        edges = (np.arange((len(x) * 100 + sr - 1) // sr) * sr) // 100
        power = np.add.reduceat(x * x, edges) / np.diff(np.r_[edges, len(x)])
        return 10 * np.log10(power + 1e-12)
    hop = sr // 100
    x = np.pad(x, (0, -len(x) % hop)).reshape(-1, hop)
    return 10 * np.log10(np.mean(x * x, axis=1) + 1e-12)


def runs(mask):
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False]))
    return edges.reshape(-1, 2)


def _near(mask, radius):
    idx = np.arange(len(mask))
    count = np.r_[0, np.cumsum(mask)]
    return count[np.minimum(idx + radius + 1, len(mask))] > count[np.maximum(idx - radius, 0)]


def vocal_activity(db, confidence=None, articulation=None, mix_db=None):
    """Return audible stem frames. All dB tracks must use the same gain."""
    if not len(db):
        return np.zeros(0, dtype=bool)
    # Track local volume changes. A loud chorus must not set the verse's floor.
    blocks = np.pad(db, (0, -len(db) % 50), mode="edge").reshape(-1, 50)
    peak = np.percentile(blocks, 90, axis=1)
    local = np.interp(np.arange(len(db)), np.arange(len(peak)) * 50 + 25, peak)
    level = np.percentile(peak, 95)
    confident = np.zeros(len(db), dtype=bool) if confidence is None else confidence >= 0.5
    floor = np.maximum(local - 32, level - 52)
    audible = (db > -105) & ((db >= floor) | (confident & (db >= level - 65)))
    if mix_db is None:
        return audible

    # An isolated quiet lead can have the same level as leakage. Retain it
    # when the pitch is clear or the acoustic model heard syllables nearby.
    relative = db - mix_db
    speech = np.zeros(len(db), dtype=bool)
    if articulation is not None:
        speech = _near(articulation, 45)
    audible &= (relative > -34) | confident
    # Phonemes at a sharp change in dynamics can be quieter than the
    # neighbouring half-second's floor. Digital silence stays excluded.
    audible |= speech & (db > -105) & (db >= level - 65)
    if articulation is None or confidence is None:
        return audible

    # Compare sustained, unarticulated passages with this singer's typical
    # balance in the mix. Do not gate a held note frame by frame.
    ref = audible & speech & confident
    if not np.any(ref):
        # No calibration phrase, e.g. a recording of an instrumental intro.
        # Keep clear pitched humming even if no lexical sounds are detected.
        return audible & (speech | confident | (relative >= -20))
    # The final vowel can stay pitched long after the last consonant.
    # Protect the complete connected run, including both ends of a held note.
    for left, right in runs(_near(audible & confident, 5)):
        if speech[left:right].any():
            speech[left:right] = True
    weak = min(-8.0, float(np.median(relative[ref])) - 8.0)
    for start, end in runs(~speech):
        if end - start < 180:
            continue
        # Split on genuine silences so a quiet introduction cannot remove
        # a subsequent held vowel or wordless high note.
        for left, right in runs(_near(audible[start:end], 12)):
            section = slice(start + left, start + right)
            voiced = audible[section]
            if not np.any(voiced):
                continue
            balance = np.median(relative[section][voiced])
            stable = np.mean(confidence[section][voiced] >= 0.8)
            if balance < weak and stable < 0.55:
                audible[section] = False
    return audible


def singing_regions(active, duration):
    """Keep short pickups and consonants. Split only on extended empty gaps."""
    regions = []
    for start, end in runs(active):
        left = max(0.0, start / 100 - 0.6)
        right = min(duration, end / 100 + 0.6)
        if regions and left - regions[-1][1] < 0.8:
            regions[-1] = (regions[-1][0], right)
        else:
            regions.append((left, right))
    return regions
