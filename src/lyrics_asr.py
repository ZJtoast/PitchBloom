import os
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

import re
import threading
import unicodedata
from functools import cache
import numpy as np
import torch
import torchaudio
import japanese_reading as ja
import vocal_activity as va
from pypinyin import lazy_pinyin, Style

from model_store import model_file


SUPPORTED_LANGUAGES = [
    (None, "自动"),
    ("zh", "中文"),
    ("ja", "日语"),
    ("en", "英语"),
    ("ja+en", "日语 + 英语"),
    ("zh+en", "中文 + 英语"),
    ("zh+ja", "中文 + 日语"),
    ("zh+ja+en", "中日英混合"),
]

LANG_CODE_TO_LABEL = dict(SUPPORTED_LANGUAGES)
_TARGET_LANG_CODES = ("zh", "ja", "en")

_WHISPER_MODEL = None
_WHISPER_LOCK = threading.Lock()
_MMS_BUNDLE = None
_MMS_MODEL = None
_MMS_TOKENIZER = None
_MMS_ALIGNER = None
_MMS_LOCK = threading.Lock()


_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\u31f0-\u31ff]")
_PUNCT_RE = re.compile(r"^[\s.,!?;:\"'()\[\]{}，。！？；：、“”‘’（）【】《》—…·\-~]+$")

# Japanese Hiragana mora -> intuitive Chinese soramimi character mapping
_KANA_TO_CN = {
    "きゃ": "卡", "きゅ": "Q", "きょ": "巧",
    "しゃ": "沙", "しゅ": "修", "しょ": "肖",
    "ちゃ": "恰", "ちゅ": "秋", "ちょ": "巧",
    "にゃ": "尼亚", "にゅ": "纽", "にょ": "尿",
    "ひゃ": "下", "ひゅ": "休", "ひょ": "晓",
    "みゃ": "妙", "みゅ": "缪", "みょ": "妙",
    "りゃ": "俩", "りゅ": "刘", "りょ": "略",
    "ぎゃ": "加", "ぎゅ": "旧", "ぎょ": "交",
    "じゃ": "加", "じゅ": "久", "じょ": "乔",
    "びゃ": "表", "びゅ": "标", "びょ": "表",
    "ぴゃ": "飘", "ぴゅ": "飘", "ぴょ": "票",
    "ふぁ": "法", "ふぃ": "菲", "ふぇ": "费", "ふぉ": "佛",
    "てぃ": "提", "でぃ": "迪", "うぃ": "威", "うぇ": "韦", "うぉ": "沃",
    "あ": "阿", "い": "伊", "う": "乌", "え": "诶", "お": "哦",
    "か": "卡", "き": "基", "く": "库", "け": "开", "こ": "扣",
    "さ": "萨", "し": "西", "す": "苏", "せ": "塞", "そ": "搜",
    "た": "塔", "ち": "七", "つ": "次", "て": "贴", "と": "托",
    "な": "那", "に": "尼", "ぬ": "奴", "ね": "内", "の": "诺",
    "は": "哈", "ひ": "希", "ふ": "呼", "へ": "黑", "ほ": "霍",
    "ま": "马", "み": "米", "む": "木", "め": "梅", "も": "莫",
    "や": "呀", "ゆ": "优", "よ": "哟",
    "ら": "拉", "り": "里", "る": "鲁", "れ": "雷", "ろ": "罗",
    "わ": "瓦", "を": "哦", "ん": "嗯",
    "が": "嘎", "ぎ": "吉", "ぐ": "古", "げ": "给", "ご": "勾",
    "ざ": "扎", "じ": "吉", "ず": "组", "ぜ": "泽", "ぞ": "佐",
    "だ": "达", "ぢ": "吉", "づ": "组", "で": "得", "ど": "多",
    "ば": "巴", "び": "比", "ぶ": "布", "べ": "贝", "ぼ": "波",
    "ぱ": "帕", "ぴ": "皮", "ぷ": "普", "ぺ": "佩", "ぽ": "坡",
    "ぁ": "阿", "ぃ": "伊", "ぅ": "乌", "ぇ": "诶", "ぉ": "哦",
    "ゃ": "呀", "ゅ": "优", "ょ": "哟", "っ": "", "ー": "",
}


def japanese_to_romaji(text):
    """Convert Japanese text (Kanji/Hiragana/Katakana) to Hepburn romaji."""
    if not text:
        return ""
    return ja.romaji(ja.readings((text,))[0])


def japanese_to_soramimi(text):
    return _hira_to_soramimi(ja.readings((text,))[0]) if text else ""


def _hira_to_soramimi(hira):
    out = []
    i = 0
    n = len(hira)
    while i < n:
        if i + 1 < n and hira[i:i + 2] in _KANA_TO_CN:
            mapped = _KANA_TO_CN[hira[i:i + 2]]
            if mapped:
                out.append(mapped)
            i += 2
        elif hira[i] in _KANA_TO_CN:
            mapped = _KANA_TO_CN[hira[i]]
            if mapped:
                out.append(mapped)
            i += 1
        else:
            i += 1
    return "".join(out)


def _reading_fields(hira):
    return dict(kana=hira, soramimi=_hira_to_soramimi(hira),
                roman=re.sub("[^a-z]", "", ja.romaji(hira)))


def with_japanese_readings(words, language, *, force=False):
    """Refresh old automatic readings without changing the saved take or timings."""
    result = list(words)
    i = 0
    while i < len(words):
        if words[i].get("lang", language) != "ja":
            i += 1
            continue
        j = i + 1
        while (j < len(words) and words[j].get("lang", language) == "ja"
               and words[j]["start"] - words[j-1]["end"] < 0.45):
            j += 1
        run = words[i:j]
        if force or any("kana" not in w for w in run):
            parts = tuple(w["text"].strip() for w in run)
            for k, hira in enumerate(ja.readings(parts), i):
                word = words[k]
                fields = _reading_fields(hira)
                # Only migrate generated hints. Preserve custom phonetic text.
                if not force and word.get("soramimi") and word["soramimi"] != fields["soramimi"]:
                    old = _hira_to_soramimi(ja.literal(word["text"]))
                    if word["soramimi"] != old:
                        fields["soramimi"] = word["soramimi"]
                result[k] = {**word, **fields}
        i = j
    return result


def release_speech_models():
    global _WHISPER_MODEL, _MMS_MODEL, _MMS_TOKENIZER, _MMS_ALIGNER, _MMS_BUNDLE
    with _WHISPER_LOCK:
        _WHISPER_MODEL = None
    with _MMS_LOCK:
        _MMS_MODEL = _MMS_TOKENIZER = _MMS_ALIGNER = _MMS_BUNDLE = None


def get_shared_whisper(model_name=None):
    global _WHISPER_MODEL
    with _WHISPER_LOCK:
        if _WHISPER_MODEL is None:
            from faster_whisper import WhisperModel
            local = model_file("faster-whisper-large-v3-turbo/model.bin")
            if not model_name and not local.is_file():
                raise FileNotFoundError("缺少 Whisper Large-v3-Turbo，请下载完整模型")
            target = model_name or str(local.parent)
            if torch.cuda.is_available():
                try:
                    _WHISPER_MODEL = WhisperModel(target, device="cuda", compute_type="float16", local_files_only=os.path.isdir(target))
                except Exception:
                    _WHISPER_MODEL = WhisperModel(target, device="cpu", compute_type="int8", local_files_only=os.path.isdir(target))
            else:
                _WHISPER_MODEL = WhisperModel(target, device="cpu", compute_type="int8", local_files_only=os.path.isdir(target))
        return _WHISPER_MODEL


def _split_cjk_chars(text, start, end, is_japanese=False):
    cleaned = text.strip()
    if not cleaned or _PUNCT_RE.match(cleaned):
        return []

    cleaned = re.sub(r"^[\s.,!?;:，。！？；：、“”‘’（）【】《》\-~]+|[\s.,!?;:，。！？；：、“”‘’（）【】《》\-~]+$", "", cleaned)
    if not cleaned:
        return []

    # Split script runs before Kakasi so an English word is never split into kana.
    latin = r"([A-Za-z]+(?:['’-][A-Za-z]+)*)"
    if re.search(latin, cleaned):
        parts = [s.strip() for s in re.split(latin, cleaned) if _text_key(s)]
        total = sum(len(_text_key(s)) for s in parts)
        cursor, result = start, []
        for part in parts:
            stop = cursor + (end-start)*len(_text_key(part))/total
            if re.fullmatch(latin, part):
                result.append(dict(text=part, start=cursor, end=stop, lang="en", soramimi=""))
            else:
                result.extend(_split_cjk_chars(part, cursor, stop, is_japanese))
            cursor = stop
        return result

    # Keep the existing subtitle boundaries. Read the phrase before assigning
    # durations so the same sounds drive alignment, romaji and soramimi.
    if is_japanese:
        parts = []
        for item in ja.kakasi.convert(cleaned):
            orig = "".join(ch for ch in item["orig"] if not _PUNCT_RE.fullmatch(ch) and ch not in "<>`")
            if not orig:
                continue
            if any("\u4e00" <= ch <= "\u9fff" for ch in orig):
                parts.append(orig)
            else:
                parts.extend(re.findall(r".[ゃゅょぁぃぅぇぉっャュョァィゥェォッー]*", orig))
        if parts:
            tokens = [dict(text=part, **_reading_fields(hira))
                      for part, hira in zip(parts, ja.readings(tuple(parts)))]
            weights = [len(t["roman"]) or len(t["text"]) for t in tokens]
            unit = max(0.04, float(end - start)) / sum(weights)
            cursor = float(start)
            for token, weight in zip(tokens, weights):
                token.update(start=cursor, end=cursor + weight * unit)
                cursor = token["end"]
            return tokens

    if len(cleaned) > 1 and _CJK_RE.search(cleaned):
        chars = [ch for ch in cleaned if not _PUNCT_RE.match(ch)]
        if not chars:
            return []
        dur = max(0.02, end - start)
        step = dur / len(chars)
        return [
            {
                "start": float(start + i * step),
                "end": float(start + (i + 1) * step),
                "text": ch,
                "soramimi": "",
            }
            for i, ch in enumerate(chars)
        ]

    return [{
        "start": float(start),
        "end": float(end),
        "text": cleaned,
        "soramimi": japanese_to_soramimi(cleaned) if is_japanese else "",
    }]


def _detect_vocal_language(model, audio_norm, allowed=_TARGET_LANG_CODES):
    """Detect language on active vocal audio, restricted to zh/ja/en."""
    frame = 1600
    n_frames = len(audio_norm) // frame
    if n_frames > 0:
        chunks = audio_norm[:n_frames * frame].reshape(n_frames, frame)
        rms = np.sqrt(np.mean(chunks * chunks, axis=1))
        active = chunks[rms > 0.025].reshape(-1)
        sample_audio = active[:16000 * 30] if len(active) >= 8000 else audio_norm[:16000 * 30]
    else:
        sample_audio = audio_norm

    try:
        lang, _, all_probs = model.detect_language(sample_audio)
        if all_probs:
            prob_map = {code: prob for code, prob in all_probs}
            return max(allowed, key=lambda c: float(prob_map.get(c, 0.0)))
        return lang if lang in allowed else allowed[0]
    except Exception:
        return None


def get_shared_mms_fa():
    """Shared multilingual acoustic alignment model."""
    global _MMS_BUNDLE, _MMS_MODEL, _MMS_TOKENIZER, _MMS_ALIGNER
    with _MMS_LOCK:
        if _MMS_MODEL is None:
            _MMS_BUNDLE = torchaudio.pipelines.MMS_FA
            device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            _MMS_MODEL = _MMS_BUNDLE.get_model().to(device).eval()
            _MMS_TOKENIZER = _MMS_BUNDLE.get_tokenizer()
            _MMS_ALIGNER = _MMS_BUNDLE.get_aligner()
        return _MMS_MODEL, _MMS_TOKENIZER, _MMS_ALIGNER


def _word_to_mms_roman(text, lang):
    """Convert any zh/ja/en word or character into clean [a-z'] romanized token for MMS_FA."""
    if not text:
        return ""
    if lang == "ja":
        raw = japanese_to_romaji(text)
    elif lang == "zh" or any("\u4e00" <= ch <= "\u9fff" for ch in text):
        raw = "".join(lazy_pinyin(text, style=Style.NORMAL))
    else:
        raw = text
        raw = unicodedata.normalize("NFKD", raw)
        raw = "".join(ch for ch in raw if not unicodedata.combining(ch))

    cleaned = re.sub(r"[^a-z']", "", raw.lower())
    return cleaned


@torch.inference_mode()
def acoustic_emissions(audio):
    """One MMS pass for both vocal activity and word alignment.

    MMS produces a frame every 320 samples, with a 400 sample receptive
    field. Keep frame indices on that grid even at chunk boundaries.
    """
    if len(audio) < 400:
        return None
    try:
        model, _, _ = get_shared_mms_fa()
        device = next(model.parameters()).device
        parts = []
        with _MMS_LOCK:
            for start in range(0, len(audio), 30 * 16000):
                left = max(0, start - 2 * 16000)
                window = audio[left:start + 32 * 16000]
                emission, _ = model(torch.from_numpy(window)[None].to(device))
                offset = (start - left) // 320
                parts.append(emission[0, offset:offset + 1500].cpu())
        return torch.cat(parts)
    except (OSError, RuntimeError, ImportError, AttributeError) as exc:
        print(f"MMS alignment unavailable, using Whisper timestamps: {exc}")
        return None


def articulation_frames(emission, length):
    if emission is None:
        return None
    # Label 0 is blank, the final wildcard matches any sound.
    peaks = emission[:, 1:-1].amax(dim=1).exp().numpy() > 0.08
    frames = np.zeros(length, dtype=bool)
    frames[1:2 * len(peaks):2] = peaks
    return frames


def _text_key(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text) if c.isalnum())


def _segment_words(seg, offset, lang):
    """Keep contextual readings, transferring times by written character."""
    tokens = getattr(seg, "words", None) or []
    if not tokens or lang != "ja":
        out = []
        for item in tokens or [seg]:
            start = offset + float(item.start)
            end = max(start + 0.04, offset + float(item.end))
            text = item.word if tokens else item.text
            out.extend(_split_cjk_chars(text, start, end, lang == "ja"))
        return out

    words = _split_cjk_chars(seg.text, offset + seg.start, offset + seg.end, True)
    # A compound can straddle several Whisper tokens. Only subdivide the
    # token itself, never spread a Japanese sentence across its pauses.
    chars = []
    for tok in tokens:
        key = _text_key(tok.word)
        if not key:
            continue
        step = max(0.04, tok.end - tok.start) / len(key)
        for j, char in enumerate(key):
            left = offset + tok.start + j * step
            chars.append((char, left, left + step))
    if "".join(c[0] for c in chars) != "".join(_text_key(w["text"]) for w in words):
        # Preserve timed tokens if Whisper normalized punctuation or spelling.
        timed = [part for tok in tokens for part in _split_cjk_chars(
            tok.word, offset + tok.start, offset + tok.end, True)]
        return with_japanese_readings(timed, lang, force=True)
    pos = 0
    for word in words:
        size = len(_text_key(word["text"]))
        if size:
            word.update(start=float(chars[pos][1]), end=float(chars[pos + size - 1][2]))
            pos += size
    return words


def _align_segment(emission, words, lang, left, right):
    """Limit forced alignment to one phrase, with Whisper as a fallback."""
    if emission is None or not words:
        return words
    _, tokenizer, aligner = get_shared_mms_fa()
    roman = [w.get("roman") or _word_to_mms_roman(w["text"], w.get("lang",lang)) for w in words]
    valid = [i for i, text in enumerate(roman) if text]
    if not valid:
        return words
    first, last = max(0, round(left * 50)), round(right * 50)
    try:
        spans = aligner(emission[first:last], tokenizer([roman[i] for i in valid]))
    except (RuntimeError, ValueError):
        return words

    result = [dict(w) for w in words]
    for i, group in zip(valid, spans):
        if not group:
            continue
        start = (first + group[0].start) / 50
        end = (first + group[-1].end) / 50
        # The first word after a rest may have a long Whisper range. A
        # phoneme anywhere inside that range is a plausible correction.
        w = words[i]
        shift = max(start - w["end"], w["start"] - end)
        if (shift > 0.65 or end - start > max(1.4, w["end"] - w["start"] + 0.5)
                or max(s.score for s in group) < 0.002):
            continue
        result[i].update(start=start, end=max(start + 0.04, end))

    # A rejected candidate can collide with an accepted neighbour. Revert
    # the conflict to the original times instead of pushing later words.
    changed = True
    while changed:
        changed = False
        for i in range(1, len(result)):
            if result[i]["start"] < result[i-1]["start"] or result[i]["end"] < result[i-1]["end"]:
                if result[i-1:i+1] != words[i-1:i+1]:
                    result[i-1:i+1] = words[i-1:i+1]
                    changed = True
    return result


@cache
def _simplifier():
    from opencc import OpenCC
    return OpenCC("t2s")


def simplified_lyrics(language, words):
    """Convert Chinese phrases while keeping each timed token in its original slot."""
    if not words or (language or "").lower().split("-")[0] != "zh":
        return words
    convert = _simplifier().convert
    source = "".join(word["text"] for word in words)
    text = convert(source)
    if text == source:
        return words
    result = []
    pos = 0
    for word in words:
        end = pos + len(word["text"])
        value = text[pos:end] if len(text) == len(source) else convert(word["text"])
        result.append(dict(word, text=value))
        pos = end
    return result


def language_regions(regions, active):
    """Recheck the language at breaths without cutting held vowels."""
    for start, end in regions:
        first = round(start * 100)
        for a, b in va.runs(~active[first:round(end*100)]):
            split = (first+(a+b)/2)/100
            if b-a >= 25 and split-start >= 3 and end-split >= 2:
                yield start, split
                start = split
        yield start, end


def transcribe_vocals_words(vocals_16k, language=None, model_name=None, *,
                            active=None, emission=None):
    """Transcribe separated singing on its original clock, without speech VAD."""
    audio = np.asarray(vocals_16k, dtype=np.float32)
    if len(audio) < 1600 or not np.any(audio):
        return language or "auto", []
    audio = audio * (0.9 / np.max(np.abs(audio)))
    if active is None:
        emission = acoustic_emissions(audio)
        active = va.vocal_activity(va.frame_db(audio))
    regions = va.singing_regions(active, len(audio) / 16000)
    if not regions:
        return language or "auto", []
    model = get_shared_whisper(model_name)
    if language not in LANG_CODE_TO_LABEL:
        raise ValueError("不支持的识词语言")
    allowed = tuple(language.split("+")) if language else _TARGET_LANG_CODES
    words = []
    if len(allowed)>1:
        regions = language_regions(regions, active)
    with _WHISPER_LOCK:
        for start, end in regions:
            chunk = audio[round(start * 16000):round(end * 16000)]
            if len(chunk) < 1600:
                continue
            detected_lang = allowed[0] if len(allowed)==1 else (
                _detect_vocal_language(model, chunk, allowed) or allowed[0])
            segments, info = model.transcribe(
                chunk, task="transcribe", language=detected_lang, word_timestamps=True,
                vad_filter=False, condition_on_previous_text=False,
                no_speech_threshold=0.85, beam_size=2,
            )
            segments = list(segments)
            for i, seg in enumerate(segments):
                lang = detected_lang
                if "ja" in allowed and re.search(r"[\u3040-\u30ff]", seg.text):
                    lang = "ja"
                elif lang=="en" and _CJK_RE.search(seg.text):
                    lang = next((code for code in allowed if code!="en"), lang)
                phrase = _segment_words(seg, start, lang)
                for word in phrase:
                    word.setdefault("lang", lang)
                if lang=="zh":
                    phrase = simplified_lyrics("zh", phrase)
                left = max(start, start + seg.start - 0.6)
                right = min(end, start + seg.end + 0.6)
                if i:
                    left = max(left, start + segments[i-1].end - 0.15)
                if i+1 < len(segments):
                    right = min(right, start + segments[i+1].start + 0.15)
                words.extend(_align_segment(emission, phrase, lang, left, right))
    used = "+".join(code for code in _TARGET_LANG_CODES if any(w["lang"]==code for w in words))
    return used or language or "auto", words
