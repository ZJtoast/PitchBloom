"""Local subtitle repairs on the saved 100 Hz vocal clock."""
import numpy as np

from vocal_activity import runs


def _vowel_pair(first, second):
    # In kana, a long vowel can span two independently timed columns.
    left, right = first.get("roman", ""), second.get("roman", "")
    return (first.get("lang", "ja") == second.get("lang", "ja") == "ja"
            and len(left) > 0 and right in ("a", "i", "u", "e", "o")
            and (left[-1] == right or left[-1] + right in ("ou", "ei")))


def _pair_boundary(first, second, bars, onset, stop, db):
    """A second word at the new onset is protected unless both sounds fit."""
    if first.get("lang") != second.get("lang"):
        return None
    repeated = first["text"].casefold() == second["text"].casefold()
    vowel = _vowel_pair(first, second)
    length = stop - onset
    # Separate sustained notes from much shorter scoops and release tails.
    minimum = max(9, min(25, round(length * .18)))
    strong = [(a, b) for a, b in bars if b - a >= minimum]
    if len(strong) != 2:
        return None
    (a, b), (c, d) = strong
    if a - onset > 22 or c - b > 18 or b - onset < 10 or d - c < 10:
        return None
    # A change of pitch alone can just be a melisma. For different words
    # require an audible release and re-attack, not just a vibrato dip.
    valley = db[b-2:c+3]
    peak = min(np.median(db[a:b]), np.median(db[c:d]))
    reattack = np.count_nonzero(valley < peak - 9) >= 4
    if not (repeated or vowel or reattack):
        return None
    old_end = round(second["end"] * 100)
    if old_end > c + 12 or d - old_end < 8:
        return None
    boundary = c if reattack or c - b <= 5 else b
    if boundary - onset > 90 or not .23 <= (boundary - onset) / (d - onset) <= .77:
        return None
    return boundary


def _crosses_rest(start, end, left, onset, bars, j, voiced, db):
    """Trim a fading, shared tail only if the word already contains its new attack."""
    a, b = bars[j]
    tail = b - start
    # Keep short consonants, independent pickups and words with substantial
    # singing on both sides of the gap. Count the scoop before a stable note.
    if not (0 < tail <= min(16, (end - start) / 4, start - a)):
        return False
    if onset - left < 24 or end - onset < max(12, tail * 1.25):
        return False
    if end > len(voiced) or voiced[onset:end].mean() < .8:
        return False
    # A new attack before the rest is evidence for the original timestamp.
    before = np.median(db[start-8:start])
    if np.max(db[start:b]) > before + 3 or np.median(db[max(start, b-5):b]) > before - 4:
        return False
    if np.median(db[onset:end]) < np.median(db[left:onset]) + 10:
        return False
    # Require an actual block inside this word, without borrowing even a
    # frame from the next lyric. A short slide can lead into a shared note.
    for k in range(j + 1, len(bars)):
        s, e = bars[k]
        if s >= end:
            break
        if min(e, end) - max(s, onset) >= 6:
            return True
    return False


def repair_rests(words, notes, pitches, confidence, rms_db, *, rest_tails=None):
    """Repair only a word stranded on the tail of an already sung note.

    Use raw notes once for both views. Never alter the transcription, shift
    the rest of the phrase, or estimate a timing from text density alone.
    """
    if len(words) < 2 or not notes or rms_db is None or confidence is None or pitches is None:
        return words
    db = np.asarray(rms_db)
    if len(db) != len(pitches) or len(db) != len(confidence):
        return words
    voiced = (np.asarray(pitches) > 0) & (np.asarray(confidence) >= .35)
    out = list(words)
    bars = [(round(n["start"] * 100), round(n["end"] * 100)) for n in notes]
    i, j = 1, 0
    for left, onset in runs(~voiced):
        left, onset = int(left), int(onset)
        if not 18 <= onset - left <= 75 or left < 12 or onset + 14 > len(db):
            continue
        while i < len(out) and out[i]["end"] * 100 < onset - 14:
            i += 1
        if i >= len(out):
            break
        word = out[i]
        start, end = round(word["start"] * 100), round(word["end"] * 100)
        crosses = left - 22 <= start < left and end >= onset + 12
        stranded = (left - 14 <= start <= left + 8 and onset - 14 <= end <= onset + 6
                    and end - start >= 18 and voiced[start:end].mean() <= .32)
        if not (crosses or stranded):
            continue
        # Missing pitch alone is common on consonants and quiet singing.
        # Require a drop relative to BOTH sides, independent of recording gain.
        if voiced[left-12:left].mean() < .65 or voiced[onset:onset+14].mean() < .65:
            continue
        level = min(np.median(db[left-12:left]), np.median(db[onset:onset+14]))
        if np.median(db[left:onset]) > level - 9:
            continue
        while j < len(bars) and bars[j][1] < left - 6:
            j += 1
        if j >= len(bars):
            break
        a, b = bars[j]
        # The old pitch must already belong to the previous syllable.
        previous = out[i-1]
        if abs(b - left) > 6 or start - max(a, round(previous["start"]*100)) < 12:
            continue
        bridge = voiced[round(previous["end"]*100):start]
        if np.count_nonzero(~bridge) > 8:
            continue
        if crosses:
            if _crosses_rest(start, end, left, onset, bars, j, voiced, db):
                out[i] = dict(word, start=onset/100)
                i += 1
            continue
        # If no safe replacement exists, let the renderer distinguish this
        # quiet interval from a short but audible syllable on a shared note.
        if rest_tails is not None:
            rest_tails.add(i)
        following = out[i+1] if i+1 < len(out) else None
        pair = following is not None and abs(round(following["start"]*100) - onset) <= 12
        if pair and abs(following["start"] - word["end"]) > .06:
            continue
        limit = i + (2 if pair else 1)
        stop = min(len(db), onset + (180 if pair else 75))
        if limit < len(out):
            stop = min(stop, round(out[limit]["start"] * 100))
        # Never borrow notes across a second rest or a protected neighbour.
        available = []
        cursor = onset
        for k in range(j+1, len(bars)):
            a, b = bars[k]
            # A note straddling the next word is already claimed. Clipping
            # it here would create a spurious extra syllable before that word.
            if a >= stop or a - cursor > 10 or b > stop + 2:
                break
            cursor = min(stop, b)
            available.append((max(a, onset), cursor))
        if not available or cursor - onset < 14 or voiced[onset:cursor].mean() < .75:
            continue
        if pair:
            boundary = _pair_boundary(word, following, available, onset, cursor, db)
            if boundary is None:
                continue
            out[i+1] = dict(following, start=boundary/100, end=cursor/100)
        else:
            # One free onset: keep any following syllable fixed.
            if available[0][1] - onset < 10 or available[0][1] - available[0][0] < 8:
                continue
            boundary = available[0][1]
        out[i] = dict(word, start=onset/100, end=boundary/100)
        if rest_tails is not None:
            rest_tails.discard(i)
        i = limit
    return out
