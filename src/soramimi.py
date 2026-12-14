"""Stable Japanese middle-row groups. All ranges use an exclusive stop."""
from importlib.resources import files
import json
from statistics import median

import budoux
import numpy as np

from vocal_activity import runs


_PHRASES = budoux.load_default_japanese_parser()
# BudouX packages a finer word model alongside its default phrase model.
_WORDS = budoux.Parser(json.loads(files('budoux').joinpath('models', 'ja_word.json').read_text(encoding='utf8')))


def _pause(left, right, pitches, rms_db):
    """Estimate the break in singing, in 10 ms frames, including hidden rests."""
    end, start = round(left['end'] * 100), round(right['start'] * 100)
    gap = max(0, start - end)
    if gap >= 45:
        return gap
    # Alignment often leaves the end of a sustained vowel outside the word.
    # Count only the unsupported part of such a gap.
    if pitches is not None and gap and start <= len(pitches):
        gap -= np.count_nonzero(pitches[end:start] > 0)
    if rms_db is None:
        return gap

    # Look just inside both words too. Measure the dip relative to the quieter
    # side, so a quiet verse after a loud chorus still counts as continuous.
    lo = max(round(left['start'] * 100), end - 30, 0)
    hi = min(round(right['end'] * 100), start + 30, len(rms_db))
    if lo >= end or hi <= start or end > len(rms_db):
        return gap
    level = min(np.max(rms_db[lo:end]), np.max(rms_db[start:hi]))
    a, b = max(lo, end - 12), min(hi, start + 12)
    quiet = rms_db[a:b] < level - 15
    if pitches is not None and b <= len(pitches):
        quiet &= pitches[a:b] <= 0
    # Ignore short dips inside consonants and rests belonging to another join.
    for i, j in runs(quiet):
        if a + i <= start + 3 and a + j >= end - 3:
            gap = max(gap, j - i)
    return gap


def _repeat_boundaries(words):
    # A repeated hook can be sung twice with or without a breath in between.
    # Give both copies the same edges, even when only one ends in silence.
    texts = [w['text'] for w in words]
    edges = set()
    i = 0
    while i < len(texts):
        for length in range(2, min(8, (len(texts) - i) // 2) + 1):
            mid = i + length
            part = texts[i:mid]
            if (part == texts[mid:mid+length] and len(set(part)) > 1
                    and len(''.join(part)) >= 3
                    and words[mid]['start'] - words[mid-1]['end'] < 1.0):
                edges.update((i, mid, mid + length))
                i = mid  # Skip shifted copies inside a run of three or more.
                break
        else:
            i += 1
    return edges


def _leaves_held_note(words, i, pitches):
    """A shared steady note followed by a clear pitch change can end a pickup."""
    start = round(words[i]['start'] * 100)
    # Require a sustained pitch across the previous join. A single different
    # note on each syllable is normal singing, not a reason to separate them.
    previous = round(words[i-1]['start'] * 100)
    if start - previous > 26 or start < 32:
        return False
    before = pitches[start-32:start]
    after = pitches[start:min(start + 18, round(words[i]['end'] * 100))]
    before, after = before[before > 0], after[after > 0]
    if len(before) < 28 or len(after) < 8:
        return False
    lo, center, hi = np.percentile(before, (10, 50, 90))
    return (12 * np.log2(hi / lo) < 1 and
            abs(12 * np.log2(np.median(after[-7:]) / center)) >= 4)


def _phrase_ranges(words, readings, pauses, preferred, first, stop, fits):
    """Choose breaks across the entire sung phrase, avoiding orphan endings."""
    texts = [w['text'] for w in words[first:stop]]
    sentence = ''.join(texts)
    breaks = set(_PHRASES.parse_boundaries(sentence))
    word_edges = set(_WORDS.parse_boundaries(sentence))
    # A written kanji column may stand for several sounds. Estimate the local
    # speed from the displayed readings, without counting the following rest.
    pace = median((words[k]['end'] - words[k]['start']) / len(readings[k])
                  for k in range(first, stop))
    pace = min(0.40, max(0.12, pace))
    n = len(texts)
    cost = [0.] + [float('inf')] * n
    previous = [0] * (n + 1)
    offset = 0
    for i, text in enumerate(texts):
        k = first + i
        split = 0.
        if i:
            # Prefer a phrase edge. If the line is too wide, divide between
            # words before considering a cut through a word.
            split = 0.35 if offset in breaks else 2.4 if offset in word_edges else 6.5
            if (text in ('を', 'に', 'へ', 'が', 'は', 'も', 'の', 'て', 'で', 'と', 'よ')
                    and offset in word_edges and (offset + len(text) in word_edges or i == n - 1)):
                split += 1.8
            if '\u4e00' <= text[0] <= '\u9fff':
                # Prefer the start of a new noun over the middle of a compound.
                if texts[i-1] == 'の':
                    split += 1.0
                elif all('ぁ' <= c <= 'ゖ' for c in texts[i-1]):
                    split = min(split, 0.85)
            if k in preferred and (offset in breaks or offset in word_edges):
                split = -1.0
            if text[0] in 'んンっッーゃゅょャュョ' or texts[i-1].endswith(('っ', 'ッ')):
                split += 3.0
            # A brief breath or a held ending is a useful secondary cue.
            split -= max(0, pauses[k] - 7) * 0.17
            held = (words[k-1]['end'] - words[k-1]['start']) / len(readings[k-1])
            split -= min(1., max(0., held / pace - 1.6))
        size = 0
        end_offset = offset
        crossed = False
        for j in range(i, n):
            size += len(readings[first + j])
            if j > i and (size > 8 or (fits and not fits(k, first + j + 1))):
                break
            if j > i and end_offset in breaks:
                crossed = True
            end_offset += len(texts[j])
            duration = words[first + j]['end'] - words[k]['start']
            # Prefer a few sounds per glance. A whole word can run longer if
            # splitting it would leave a single kana or cut a continuous vowel.
            penalty = 3.0 if size == 1 else 0.55 if size == 2 else 0.
            penalty += 0.14 * max(0, size - 5) ** 2
            penalty += 0.85 * max(0., duration - max(1.75, pace * 6)) ** 2
            # On small screens keep pieces of a long phrase separate from
            # its neighbours. Two short complete phrases may still fit together.
            if crossed and k not in preferred and first + j + 1 not in preferred:
                if (i and offset not in breaks) or (j + 1 < n and end_offset not in breaks):
                    penalty += 2.5
            candidate = cost[i] + split + penalty
            if candidate < cost[j + 1]:
                cost[j + 1] = candidate
                previous[j + 1] = i
        offset += len(text)
    result = []
    while n:
        result.append((first + previous[n], first + n))
        n = previous[n]
    return reversed(result)


def group_ranges(words, readings, pitches=None, rms_db=None, fits=None):
    """Partition readable columns once per layout, independently of playback."""
    first = 0
    preferred = _repeat_boundaries(words)
    pauses = [0] * len(words)
    for i, reading in enumerate(readings):
        if not reading:
            if first < i:
                yield from _phrase_ranges(words, readings, pauses, preferred, first, i, fits)
            first = i + 1
        elif i > first:
            pauses[i] = _pause(words[i-1], words[i], pitches, rms_db)
            if pauses[i] >= 18:
                yield from _phrase_ranges(words, readings, pauses, preferred, first, i, fits)
                first = i
            elif pitches is not None and i - first >= 2 and _leaves_held_note(words, i, pitches):
                preferred.add(i)
    if first < len(words):
        yield from _phrase_ranges(words, readings, pauses, preferred, first, len(words), fits)
