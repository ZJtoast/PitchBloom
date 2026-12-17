"""Read whole Japanese phrases and map their sounds back to timed text."""
from functools import cache, lru_cache
from itertools import accumulate
import re
from threading import Lock

import pykakasi


kakasi = pykakasi.kakasi()
_lock = Lock()
_TO_HIRA = {n: n - 0x60 for n in range(ord("ァ"), ord("ヶ") + 1)}
_KANA = re.compile(r"[ぁ-ゖー]+")


@cache
def _tokenizer():
    from janome.tokenizer import Tokenizer
    return Tokenizer()


def literal(text):
    return "".join(item["hira"] for item in kakasi.convert(text))


def romaji(hira):
    return "".join(item["hepburn"] for item in kakasi.convert(hira)).strip().lower()


def _spread(surface, reading):
    """Keep kana suffixes on their own characters, including across word cuts."""
    if len(surface) == 1:
        return [reading]
    if _KANA.fullmatch(surface) and len(surface) == len(reading):
        return list(reading)

    # A dictionary word can span multiple subtitle blocks. Written kana
    # anchor the intervening kanji, e.g. 燃え / 尽き / る → もえ / つき / る.
    runs = re.findall(r"[ぁ-ゖー]+|[^ぁ-ゖー]+", surface)
    if len(runs) > 1:
        pattern = "".join(f"({s})" if _KANA.fullmatch(s) else "(.+?)" for s in runs)
        match = re.fullmatch(pattern, reading)
        if match:
            return [part for s, r in zip(runs, match.groups()) for part in _spread(s, r)]

    # A compound with no internal kana has no explicit character boundaries.
    # Keep an exact dictionary split when possible, otherwise divide its morae
    # without adding standalone kanji readings or breaking small kana pairs.
    pieces = [literal(ch) for ch in surface]
    if "".join(pieces) == reading:
        return pieces
    morae = re.findall(r".[ゃゅょぁぃぅぇぉゎー]*", reading, re.S)
    cuts = [round(i * len(morae) / len(surface)) for i in range(len(surface) + 1)]
    return ["".join(morae[a:b]) for a, b in zip(cuts, cuts[1:])]


def _sounds(text):
    tokens = list(_tokenizer().tokenize(text))
    pos = 0
    for i, token in enumerate(tokens):
        surface = token.surface
        kana = token.reading
        # Only take the particle sound change. Using the entire phonetic
        # field would shorten sung vowels such as ねえ and ああ to ねー and あー.
        if token.part_of_speech.startswith(("助詞,", "感動詞,")):
            if kana.endswith("ハ") and token.phonetic.endswith("ワ"):
                # Several consecutive は cannot all be topic markers.
                repeated = surface == "は" and (
                    text[max(0, pos-1):pos] == "は" or (pos == 0 and text.startswith("はは")))
                if not repeated:
                    kana = kana[:-1] + "ワ"
            elif kana == "ヘ" and token.phonetic == "エ":
                kana = "エ"
        # The dictionary can split an inflected verb into two unrelated
        # nouns (失 / くし). Prefer an intact kanji + kana stem in that case.
        if (re.fullmatch(r"[\u4e00-\u9fff]", surface) and token.part_of_speech.startswith("名詞,")
                and i + 1 < len(tokens) and tokens[i + 1].part_of_speech.startswith("名詞,")
                and _KANA.fullmatch(tokens[i + 1].surface)):
            stem = kakasi.convert(surface + tokens[i + 1].surface)[0]
            suffix = stem["orig"][1:]
            if suffix and stem["hira"].endswith(suffix):
                kana = stem["hira"][:-len(suffix)]
        hira = literal(surface) if kana == "*" else kana.translate(_TO_HIRA)
        yield surface.translate(_TO_HIRA), hira
        pos += len(surface)


@lru_cache(maxsize=256)
def readings(parts):
    """Return one hiragana string per original block, with no timing changes."""
    parts = tuple(p.strip() for p in parts)
    text = "".join(parts)
    if not text:
        return tuple("" for _ in parts)
    # Most dictionary words belong to one block and need no subdivision.
    offsets = list(accumulate(map(len, parts), initial=0))
    cuts = set(offsets)
    chars = [""] * len(text)
    start = 0
    with _lock:
        for surface, hira in _sounds(text):
            end = start + len(surface)
            if any(i in cuts for i in range(start + 1, end)):
                chars[start:end] = _spread(surface, hira)
            else:
                chars[start] = hira
            start = end

    return tuple("".join(chars[a:b]) for a, b in zip(offsets, offsets[1:]))
