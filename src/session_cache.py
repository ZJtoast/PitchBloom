import os
import json
import time
import wave
import asyncio
import subprocess
import threading
from datetime import datetime

import numpy as np
import torch
import torchaudio

import tones
import lyrics_asr
import lyric_timing
import pitch_refiner
import vocal_activity as va
from rmvpe_model import get_shared_rmvpe
from model_store import HOME, model_file, IdleModels


CACHE_DIR = os.path.join(str(HOME), "cache")


async def _pause_playing_sessions():
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as SessionManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
    )
    mgr = await SessionManager.request_async()
    for session in mgr.get_sessions():
        info = session.get_playback_info()
        if info is not None and info.playback_status == PlaybackStatus.PLAYING:
            await session.try_pause_async()


def pause_system_media_async():
    """
    Auto-pause any currently playing Windows media player (e.g. NetEase Cloud Music, Spotify)
    directly via native Python WinRT SMTC (no PowerShell subprocess).
    """
    def _runner():
        try:
            asyncio.run(_pause_playing_sessions())
        except Exception:
            pass

    threading.Thread(target=_runner, daemon=True).start()

_HDEMUCS_MODEL = None
_HDEMUCS_SR = 44100
_HDEMUCS_LOCK = threading.Lock()

VENV_SCRIPTS_DIR = os.path.join(str(HOME), ".venv", "Scripts")
if os.path.isdir(VENV_SCRIPTS_DIR) and VENV_SCRIPTS_DIR not in os.environ.get("PATH", ""):
    os.environ["PATH"] = VENV_SCRIPTS_DIR + os.pathsep + os.environ.get("PATH", "")

_BSR_SEP = None
_BSR_LOCK = threading.Lock()
_BSR_MODEL_NAME = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
SEP_MODEL_DIR = str(model_file("separator/" + _BSR_MODEL_NAME).parent)


def _release_analysis():
    global _BSR_SEP
    with _BSR_LOCK:
        _BSR_SEP = None
    lyrics_asr.release_speech_models()
    if torch.cuda.is_initialized():
        torch.cuda.empty_cache()


def _release_demucs():
    global _HDEMUCS_MODEL
    with _HDEMUCS_LOCK:
        _HDEMUCS_MODEL = None
    if torch.cuda.is_initialized():
        torch.cuda.empty_cache()


# Live deep refinement can still be running after offline analysis ends.
_analysis_job = IdleModels(_release_analysis)
_demucs_job = IdleModels(_release_demucs)


def get_shared_bs_roformer():
    """Singleton GPU BS-RoFormer (SDR 12.97 dB) SOTA vocal separator."""
    global _BSR_SEP
    with _BSR_LOCK:
        if _BSR_SEP is None:
            from audio_separator.separator import Separator
            os.makedirs(SEP_MODEL_DIR, exist_ok=True)
            sep = Separator(
                model_file_dir=SEP_MODEL_DIR,
                output_dir=CACHE_DIR,
                output_single_stem="Vocals",
                use_autocast=True,
                mdxc_params={"segment_size": 256, "overlap": 2, "batch_size": 4, "pitch_shift": 0},
            )
            sep.load_model(_BSR_MODEL_NAME)
            _BSR_SEP = sep
        return _BSR_SEP


def separate_vocals_bs_roformer(wav_path, out_vocals_path, target_sr):
    """
    Separate clean acapella vocals from a saved WAV using GPU BS-RoFormer.
    Falls back to HDEMUCS if BS-RoFormer is unavailable.
    Returns vocals_mono_16k (float32 numpy array).
    """
    try:
        if not torch.cuda.is_available() or not os.path.isfile(os.path.join(SEP_MODEL_DIR, _BSR_MODEL_NAME)):
            raise FileNotFoundError("Using Demucs")
        sep = get_shared_bs_roformer()
        with _BSR_LOCK:
            outputs = sep.separate(wav_path)
        if outputs:
            gen_path = outputs[0] if os.path.isabs(outputs[0]) else os.path.join(CACHE_DIR, outputs[0])
            if os.path.exists(gen_path):
                if os.path.abspath(gen_path) != os.path.abspath(out_vocals_path):
                    if os.path.exists(out_vocals_path):
                        os.remove(out_vocals_path)
                    os.replace(gen_path, out_vocals_path)
                with wave.open(out_vocals_path, "rb") as wf:
                    ch = wf.getnchannels()
                    sr = wf.getframerate()
                    raw = wf.readframes(wf.getnframes())
                pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                mono = pcm.reshape(-1, ch).mean(axis=1) if ch > 1 else pcm
                if sr != 16000:
                    return torchaudio.functional.resample(
                        torch.from_numpy(mono).unsqueeze(0), sr, 16000
                    ).squeeze(0).numpy().astype(np.float32)
                return mono
    except Exception:
        pass

    with wave.open(wav_path, "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    stereo = (np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0).reshape(-1, ch)
    v_stereo, v_16k = separate_vocals_hdemucs(stereo, sr)
    _write_wav(out_vocals_path, v_stereo, target_sr)
    return v_16k


def build_instrumental_wav(wav_path, vocals_wav_path, out_inst_path):
    """
    Generate a phase-accurate pure instrumental (伴奏) WAV by subtracting the
    BS-RoFormer separated vocal stem from the original mix. Runs in ~0.3s on CPU.
    """
    if not wav_path or not vocals_wav_path:
        return None
    if not (os.path.exists(wav_path) and os.path.exists(vocals_wav_path)):
        return None

    def _read_stereo(p):
        with wave.open(p, "rb") as wf:
            ch = wf.getnchannels()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        arr = (np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0).reshape(-1, ch)
        return arr, sr

    orig, sr_o = _read_stereo(wav_path)
    voc, sr_v = _read_stereo(vocals_wav_path)

    if orig.shape[1] != voc.shape[1]:
        if orig.shape[1] == 1 and voc.shape[1] == 2:
            orig = np.repeat(orig, 2, axis=1)
        elif orig.shape[1] == 2 and voc.shape[1] == 1:
            voc = np.repeat(voc, 2, axis=1)

    if sr_o != sr_v:
        orig = torchaudio.functional.resample(
            torch.from_numpy(orig.T.copy()), sr_o, sr_v
        ).T.numpy()
        sr_o = sr_v

    m = min(len(orig), len(voc))
    inst = np.clip(orig[:m] - voc[:m], -1.0, 1.0)
    _write_wav(out_inst_path, inst, sr_o)
    return out_inst_path


def ensure_instrumental_wav(session):
    """Ensure `<stem>_instrumental.wav` exists for a cached session (builds on demand for older caches)."""
    if session is None:
        return None
    ipath = session.get("instrumental_wav_path")
    if ipath and os.path.exists(ipath):
        return ipath
    vpath = session.get("vocals_wav_path")
    wpath = session.get("wav_path")
    if not (wpath and vpath and os.path.exists(wpath) and os.path.exists(vpath)):
        return None
    out_p = os.path.join(CACHE_DIR, session["name"] + "_instrumental.wav")
    built = build_instrumental_wav(wpath, vpath, out_p)
    if built:
        session["instrumental_wav_path"] = built
    return built


def ensure_cache_dir():
    os.makedirs(CACHE_DIR, exist_ok=True)
    return CACHE_DIR


def get_shared_hdemucs():
    global _HDEMUCS_MODEL, _HDEMUCS_SR
    with _HDEMUCS_LOCK:
        if _HDEMUCS_MODEL is None:
            bundle = torchaudio.pipelines.HDEMUCS_HIGH_MUSDB_PLUS
            _HDEMUCS_SR = bundle.sample_rate
            device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            _HDEMUCS_MODEL = bundle.get_model().to(device).eval()
        return _HDEMUCS_MODEL, _HDEMUCS_SR


@_demucs_job
@torch.inference_mode()
def separate_vocals_hdemucs(audio_stereo, sample_rate):
    """
    Separate clean acapella vocals from stereo music using GPU HDEMUCS.
    Uses 8s overlap-add chunks to handle songs of any length smoothly.
    Returns (vocals_stereo_at_orig_sr, vocals_mono_16k).
    """
    model, model_sr = get_shared_hdemucs()
    device = next(model.parameters()).device

    if audio_stereo.ndim == 1:
        stereo = np.column_stack([audio_stereo, audio_stereo])
    elif audio_stereo.shape[1] == 1:
        stereo = np.column_stack([audio_stereo[:, 0], audio_stereo[:, 0]])
    else:
        stereo = audio_stereo[:, :2]

    # Tensor shape: [2, T]
    wav = torch.from_numpy(stereo.T.astype(np.float32, copy=False)).to(device)
    if sample_rate != model_sr:
        wav_in = torchaudio.functional.resample(wav, int(sample_rate), model_sr)
    else:
        wav_in = wav

    # Normalize per HDEMUCS convention
    ref = wav_in.mean(0)
    mean = ref.mean()
    std = ref.std() + 1e-8
    wav_norm = (wav_in - mean) / std

    total_len = wav_norm.shape[-1]
    seg_len = int(model_sr * 8.0)
    overlap = int(model_sr * 1.0)
    step = seg_len - overlap

    vocals_idx = model.sources.index("vocals")
    out_vocals = torch.zeros_like(wav_norm)
    weight = torch.zeros(total_len, device=device)

    fade = torch.ones(seg_len, device=device)
    ramp = torch.linspace(0.0, 1.0, overlap, device=device)
    fade[:overlap] = ramp
    fade[-overlap:] = ramp.flip(0)

    for start in range(0, total_len, step):
        end = min(start + seg_len, total_len)
        chunk = wav_norm[:, start:end]
        cur_len = chunk.shape[-1]
        if cur_len < seg_len:
            chunk = torch.nn.functional.pad(chunk, (0, seg_len - cur_len))
        separated = model(chunk.unsqueeze(0))[0, vocals_idx, :, :cur_len]

        w = fade[:cur_len].clone()
        if start == 0:
            w[:min(overlap, cur_len)] = 1.0
        if end == total_len:
            w[max(0, cur_len - overlap):] = 1.0

        out_vocals[:, start:end] += separated * w.unsqueeze(0)
        weight[start:end] += w

    out_vocals = (out_vocals / weight.clamp(min=1e-6).unsqueeze(0)) * std + mean

    # Convert separated vocals to 16 kHz mono for RMVPE
    vocals_mono_16k = torchaudio.functional.resample(
        out_vocals.mean(dim=0, keepdim=True), model_sr, 16000
    ).squeeze(0).cpu().numpy().astype(np.float32)

    # Convert separated vocals back to original sample_rate for optional acapella replay
    if sample_rate != model_sr:
        vocals_orig = torchaudio.functional.resample(out_vocals, model_sr, int(sample_rate))
    else:
        vocals_orig = out_vocals
    vocals_stereo = vocals_orig.T.cpu().numpy().astype(np.float32)

    return vocals_stereo, vocals_mono_16k


def _write_wav(path, audio_stereo, sample_rate):
    if audio_stereo.ndim == 1:
        audio_stereo = audio_stereo[:, None]
    channels = audio_stereo.shape[1]
    pcm16 = (np.clip(audio_stereo, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())


def _median_clean_voiced(f0, kernel=3):
    out = f0.copy()
    half = kernel // 2
    n = len(f0)
    for i in range(half, n - half):
        if f0[i] <= 0.0:
            continue
        win = f0[i - half:i + half + 1]
        voiced = win[win > 0.0]
        if len(voiced) >= 2:
            out[i] = float(np.median(voiced))
        else:
            out[i] = 0.0
    return out


def _align_words_to_voiced_vocals(words, active):
    """Trim rests on the original clock without shifting subsequent words."""
    if active is None:
        return [dict(w) for w in words]
    cleaned = []
    for w in words:
        first = max(0, round(w["start"] * 100))
        last = min(len(active), max(first + 1, round(w["end"] * 100)))
        voiced = np.flatnonzero(active[first:last]) + first
        if not len(voiced):
            continue
        # Split only at a real pause. A trailing click must not steal a word.
        islands = np.split(voiced, np.flatnonzero(np.diff(voiced) > 15) + 1)
        best = max(islands, key=len)
        start, end = best[0] / 100, (best[-1] + 1) / 100
        if cleaned and start < cleaned[-1]["end"]:
            prev = cleaned[-1]
            if start <= prev["start"] and end <= prev["end"]:
                start = (prev["start"] + prev["end"]) / 2
                end = prev["end"]
            else:
                start = max(start, (prev["start"] + min(end, prev["end"])) / 2)
            prev["end"] = start
        cleaned.append(dict(w, start=float(start), end=float(end)))
    # CTC timestamps locate phonemes, not the whole sung vowel. Fill
    # brief spaces only when the vocal stem actually continues through them.
    for word, following in zip(cleaned, cleaned[1:]):
        left = round(word["end"] * 100)
        right = round(following["start"] * 100)
        if 0 < right - left <= 15 and np.mean(active[left:right]) >= 0.8:
            word["end"] = following["start"]
    return cleaned


def _pitch_frames(engine, audio, threshold):
    """Use one 10 ms grid. Discard the extra centered STFT frame per chunk."""
    n = (len(audio) + 159) // 160
    pitches = np.zeros(n, np.float32)
    confidence = np.zeros(n, np.float32)
    for first in range(0, n, 3000):
        last = min(n, first + 3000)
        left = max(first - 50, 0)
        window = audio[left * 160:(last + 50) * 160]
        f0, conf = engine.infer_sequence(window, threshold=min(0.04, threshold))
        pitches[first:last] = f0[first-left:last-left]
        confidence[first:last] = conf[first-left:last-left]
    return pitches, confidence


def _read_mono(path):
    with wave.open(path, "rb") as wf:
        sr, channels = wf.getframerate(), wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, np.int16).reshape(-1, channels)
    return pcm.mean(axis=1, dtype=np.float32) / 32768.0, sr


def _vocal_gaps(active, articulation):
    """Only soften long gaps with no phonemes, never individual syllables."""
    if articulation is None or not np.any(articulation):
        return ()
    # Allow half a second for breaths, pickups and reverb on both sides.
    return tuple(((s + 50) / 100, (e - 50) / 100)
                 for s, e in va.runs(~(active | articulation)) if e - s >= 200)


def _soften_bleed(pcm, frames_per_second, gaps):
    """Fade the playback buffer only. Never change the stored vocal stem."""
    for start, end in gaps:
        section = pcm[round(start * frames_per_second):round(end * frames_per_second)]
        fade = min(len(section) // 2, round(0.20 * frames_per_second))
        if not fade:
            continue
        ramp = np.linspace(1, 0.06, fade, dtype=np.float32)[:, None]
        section[:fade] *= ramp
        section[fade:-fade] *= 0.06
        section[-fade:] *= ramp[::-1]


def _analysis(vocals, mix_db, engine, threshold, language, allow_asr_failure=False):
    gain = 0.9 / max(1e-6, float(np.max(np.abs(vocals))))
    audio = np.asarray(vocals * gain, dtype=np.float32)
    rms = va.frame_db(audio)
    if mix_db is not None:
        mix_db = np.pad(mix_db, (0, max(0, len(rms)-len(mix_db))), mode="edge")
        mix_db = mix_db[:len(rms)] + 20 * np.log10(gain)
    pitches, conf = _pitch_frames(engine, audio, threshold)
    emission = lyrics_asr.acoustic_emissions(audio)
    articulation = lyrics_asr.articulation_frames(emission, len(rms))
    active = va.vocal_activity(rms, conf, articulation, mix_db)
    pitches[~active] = 0
    pitches = _median_clean_voiced(pitches)
    try:
        lang, words = lyrics_asr.transcribe_vocals_words(
            audio, language=language, active=active, emission=emission)
    except Exception as exc:
        if not allow_asr_failure:
            raise
        print(f"Lyrics unavailable: {exc}")
        lang, words = language or "auto", []
    return dict(times=np.arange(len(rms), dtype=np.float32) * 0.01, pitches=pitches,
                confidences=conf, rms_db=rms, lyrics_lang=lang,
                vocal_gaps=_vocal_gaps(active, articulation),
                base_lyrics=_align_words_to_voiced_vocals(words, active))


def _build_tracks(session, standard_pitch):
    times, pitches = session["times"], session["pitches"]
    conf, rms = session["confidences"], session["rms_db"]
    words = session["base_lyrics"]
    # Vocal activity was already applied before saving the pitch frames.
    notes = tones.segments(
        times, pitches, rms_db=rms, confidences=conf,
        standard_pitch=standard_pitch)
    refined, info = pitch_refiner.refine_session_notes(
        notes, times, pitches, conf, rms, words, standard_pitch=standard_pitch)
    # Keep pitch correction and the saved transcription independent of
    # display repairs, even after reopening or toggling the corrected track.
    rest_tails = set()
    timed = lyric_timing.repair_rests(words, notes, pitches, conf, rms, rest_tails=rest_tails)
    # Only lock explicitly repaired endings. A corrected onset can still
    # carry a held vowel up to the next untouched syllable.
    fixed = {i for i, (old, new) in enumerate(zip(words, timed)) if old["end"] != new["end"]}
    session.update(notes=notes, refined_notes=refined, refine_info=info, rest_tails=sorted(rest_tails),
                   lyrics=pitch_refiner.align_words_to_notes(timed, notes, pitches, fixed=fixed),
                   refined_lyrics=pitch_refiner.align_words_to_notes(timed, refined, pitches, fixed=fixed))


def _save_analysis(session):
    # Persist acoustic times, not display extensions. Reopening must be idempotent.
    payload = {"language": session["lyrics_lang"], "words": session["base_lyrics"],
               "vocal_gaps": session.get("vocal_gaps", ())}
    fields = {key: session[key] for key in ("times", "pitches", "confidences",
              "rms_db", "sample_rate", "channels", "duration") if session.get(key) is not None}
    path = session["npz_path"]
    temp = path + ".tmp.npz"
    np.savez_compressed(temp, **fields, lyrics_json=json.dumps(payload, ensure_ascii=False))
    os.replace(temp, path)


@_analysis_job
def save_recording(audio_stereo, sample_rate, rmvpe_engine, vocal_threshold=0.08,
                   language=None, name=None, standard_pitch=440.0):
    """
    Save the original loopback WAV, separate vocals,
    then run full-context GPU RMVPE + Whisper word-timestamp lyrics ASR on the clean vocal track.
    """
    ensure_cache_dir()
    if name is None:
        name = "rec_" + datetime.now().strftime("%Y%m%d_%H%M%S")

    wav_path = os.path.join(CACHE_DIR, name + ".wav")
    vocals_wav_path = os.path.join(CACHE_DIR, name + "_vocals.wav")
    instrumental_wav_path = os.path.join(CACHE_DIR, name + "_instrumental.wav")
    npz_path = os.path.join(CACHE_DIR, name + ".npz")

    if audio_stereo.ndim == 1:
        audio_stereo = audio_stereo[:, None]
    channels = audio_stereo.shape[1]

    # Save original mix WAV
    _write_wav(wav_path, audio_stereo, int(sample_rate))

    # Separate clean vocal stem on GPU with SOTA BS-RoFormer (SDR 12.97 dB)
    vocals_mono_16k = separate_vocals_bs_roformer(wav_path, vocals_wav_path, int(sample_rate))
    # Immediately derive phase-accurate pure instrumental stem for karaoke playback
    try:
        build_instrumental_wav(wav_path, vocals_wav_path, instrumental_wav_path)
    except Exception:
        instrumental_wav_path = None

    session = dict(name=name, wav_path=wav_path, npz_path=npz_path,
                   vocals_wav_path=vocals_wav_path, instrumental_wav_path=instrumental_wav_path,
                   sample_rate=int(sample_rate), channels=int(channels),
                   duration=len(audio_stereo) / float(sample_rate))
    mix_db = va.frame_db(audio_stereo.mean(axis=1), sample_rate)
    session.update(_analysis(vocals_mono_16k, mix_db, rmvpe_engine, vocal_threshold,
                             language, allow_asr_failure=True))
    _build_tracks(session, standard_pitch)
    _save_analysis(session)
    return session


@_analysis_job
def transcribe_cached_session(session, language=None, vocal_threshold=0.08, standard_pitch=440.0):
    """Recompute from the saved stem, including pitches discarded by older gates."""
    updated = dict(session)
    mix, sr = _read_mono(session["wav_path"])
    if session.get("vocals_wav_path"):
        vocals, rate = _read_mono(session["vocals_wav_path"])
        if rate != 16000:
            vocals = torchaudio.functional.resample(torch.from_numpy(vocals), rate, 16000).numpy()
    else:
        path = os.path.splitext(session["wav_path"])[0] + "_vocals.wav"
        vocals = separate_vocals_bs_roformer(session["wav_path"], path, sr)
        updated["vocals_wav_path"] = path
    updated.update(_analysis(vocals, va.frame_db(mix, sr), get_shared_rmvpe(),
                             vocal_threshold, language))
    _build_tracks(updated, standard_pitch)
    _save_analysis(updated)
    session.update(updated)
    return updated["lyrics_lang"], updated["lyrics"]


def list_cached_sessions():
    ensure_cache_dir()
    items = []
    for fname in os.listdir(CACHE_DIR):
        if fname.endswith(".npz"):
            stem = fname[:-4]
            wav_path = os.path.join(CACHE_DIR, stem + ".wav")
            npz_path = os.path.join(CACHE_DIR, fname)
            if os.path.exists(wav_path):
                dur = 0.0
                try:
                    with np.load(npz_path) as d:
                        dur = float(d["duration"])
                except Exception:
                    pass
                items.append((os.path.getmtime(npz_path), stem, wav_path, npz_path, dur))
    items.sort(key=lambda x: x[0], reverse=True)
    return [(stem, wav_path, npz_path, dur) for _, stem, wav_path, npz_path, dur in items]


def load_session(stem, wav_path, npz_path, standard_pitch=440.0):
    with np.load(npz_path) as data:
        session = {key: data[key].astype(np.float32) for key in ("times", "pitches", "confidences")}
        session["rms_db"] = data["rms_db"].astype(np.float32) if "rms_db" in data else None
        payload = json.loads(data["lyrics_json"].item()) if "lyrics_json" in data else {}
        session.update(name=stem, wav_path=wav_path, npz_path=npz_path,
                       lyrics_lang=payload.get("language", "auto"),
                       base_lyrics=lyrics_asr.simplified_lyrics(payload.get("language"), payload.get("words", [])),
                       vocal_gaps=tuple(map(tuple, payload.get("vocal_gaps", ()))),
                       sample_rate=int(data["sample_rate"]), channels=int(data["channels"]),
                       duration=float(data["duration"]))
    # Read legacy lyrics on the original clock, before either view extends
    # sustained notes. Both views then share the same pronunciation.
    if "ja" in session["lyrics_lang"].split("+"):
        session["base_lyrics"] = lyrics_asr.with_japanese_readings(
            session["base_lyrics"], session["lyrics_lang"])
    for stem_type in ("vocals", "instrumental"):
        path = os.path.splitext(wav_path)[0] + "_" + stem_type + ".wav"
        session[stem_type + "_wav_path"] = path if os.path.exists(path) else None
    _build_tracks(session, standard_pitch)
    return session


class AudioReplayer:
    """Callback-driven WAV audio replayer with accurate playback clock, seek, and pitch-preserving slow speed."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pcm = None
        self._sample_rate = 48000
        self._channels = 2
        self._total_frames = 0
        self._frame_pos = 0
        self._is_playing = False
        self._last_cb_time = 0.0
        self._smooth_pos = 0.0
        self._last_pos_time = 0.0

        self._wav_path = None
        self._speed = 1.0
        self._orig_duration = 0.0
        self._vocal_gaps = ()
        self._pcm_cache = {}

        self._pyaudio = None
        self._stream = None

    def _load_pcm_at_speed(self, wav_path, speed):
        key = (wav_path, round(float(speed), 3), self._vocal_gaps)
        if key in self._pcm_cache:
            return self._pcm_cache[key]

        with wave.open(wav_path, "rb") as wf:
            ch = wf.getnchannels()
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            orig_dur = n_frames / float(sr) if sr > 0 else 0.0
            if abs(speed - 1.0) < 0.01:
                raw = wf.readframes(n_frames)
                pcm = (np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0).reshape(-1, ch)
            else:
                pcm = None

        if pcm is None:
            ffmpeg_bin = os.path.join(VENV_SCRIPTS_DIR, "ffmpeg.exe")
            if not os.path.exists(ffmpeg_bin):
                ffmpeg_bin = "ffmpeg"
            # Chain atempo filters if speed < 0.5 (ffmpeg atempo supports [0.5, 2.0])
            spd = max(0.25, min(2.0, float(speed)))
            filters = []
            rem = spd
            while rem < 0.5:
                filters.append("atempo=0.5")
                rem /= 0.5
            filters.append(f"atempo={rem:.4f}")
            cmd = [
                ffmpeg_bin, "-v", "error", "-i", wav_path,
                "-filter:a", ",".join(filters),
                "-f", "s16le", "-acodec", "pcm_s16le",
                "-ac", str(ch), "-ar", str(sr), "pipe:1",
            ]
            kwargs = {"capture_output": True}
            if os.name == "nt":
                kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            proc = subprocess.run(cmd, **kwargs)
            if proc.returncode == 0 and len(proc.stdout) >= ch * 2:
                n_s = (len(proc.stdout) // (ch * 2)) * ch * 2
                pcm = (np.frombuffer(proc.stdout[:n_s], dtype=np.int16).astype(np.float32) / 32768.0).reshape(-1, ch)
            else:
                with wave.open(wav_path, "rb") as wf:
                    raw = wf.readframes(wf.getnframes())
                pcm = (np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0).reshape(-1, ch)

        if self._vocal_gaps and orig_dur:
            _soften_bleed(pcm, len(pcm) / orig_dur, self._vocal_gaps)
        if len(self._pcm_cache) >= 6:
            self._pcm_cache.pop(next(iter(self._pcm_cache)))
        entry = (pcm, sr, ch, orig_dur)
        self._pcm_cache[key] = entry
        return entry

    def load(self, wav_path, preserve_pos=False, speed=None, vocal_gaps=()):
        old_pos = self.get_position() if preserve_pos else 0.0
        was_playing = self.is_playing() if preserve_pos else False
        if speed is not None:
            self._speed = max(0.5, min(1.5, float(speed)))
        self._wav_path = wav_path
        self._vocal_gaps = vocal_gaps
        self.stop()
        pcm, sr, ch, orig_dur = self._load_pcm_at_speed(wav_path, self._speed)
        self._channels = ch
        self._sample_rate = sr
        self._orig_duration = orig_dur
        with self._lock:
            self._pcm = pcm
            self._total_frames = pcm.shape[0]
            stretched_pos = (old_pos / self._speed) if preserve_pos else 0.0
            self._frame_pos = min(self._total_frames, int(round(stretched_pos * self._sample_rate))) if preserve_pos else 0
            self._smooth_pos = self._frame_pos / float(self._sample_rate)
            self._last_pos_time = time.time()
            self._is_playing = False
        if was_playing:
            self.play()

    def set_speed(self, speed):
        new_spd = max(0.5, min(1.5, float(speed)))
        if abs(new_spd - self._speed) < 0.01:
            return
        if self._wav_path and os.path.exists(self._wav_path):
            self.load(self._wav_path, preserve_pos=True, speed=new_spd, vocal_gaps=self._vocal_gaps)
        else:
            self._speed = new_spd

    def get_speed(self):
        return self._speed

    def _callback(self, in_data, frame_count, time_info, status):
        with self._lock:
            if not self._is_playing or self._pcm is None:
                out = np.zeros((frame_count, self._channels), dtype=np.float32)
                return (out.tobytes(), 0)

            start = self._frame_pos
            end = min(start + frame_count, self._total_frames)
            chunk = self._pcm[start:end]
            self._frame_pos = end
            self._last_cb_time = time.time()

            if end >= self._total_frames:
                self._is_playing = False

        if chunk.shape[0] < frame_count:
            pad = np.zeros((frame_count - chunk.shape[0], self._channels), dtype=np.float32)
            chunk = np.vstack([chunk, pad])
        return (chunk.tobytes(), 0)

    def _ensure_stream(self):
        if self._stream is not None:
            return
        import pyaudiowpatch as pyaudio
        self._pyaudio = pyaudio.PyAudio()
        self._stream = self._pyaudio.open(
            format=pyaudio.paFloat32,
            channels=self._channels,
            rate=self._sample_rate,
            output=True,
            frames_per_buffer=1024,
            stream_callback=self._callback,
        )
        self._stream.start_stream()

    def play(self):
        if self._pcm is None:
            return
        self._ensure_stream()
        with self._lock:
            if self._frame_pos >= self._total_frames:
                self._frame_pos = 0
                self._smooth_pos = 0.0
            self._is_playing = True
            now = time.time()
            self._last_cb_time = now
            self._last_pos_time = now

    def pause(self):
        with self._lock:
            self._is_playing = False

    def toggle_play(self):
        if self.is_playing():
            self.pause()
        else:
            self.play()

    def seek(self, seconds):
        with self._lock:
            if self._pcm is None:
                return
            stretched_sec = float(seconds) / max(0.25, self._speed)
            frame = int(round(stretched_sec * self._sample_rate))
            self._frame_pos = max(0, min(self._total_frames, frame))
            self._smooth_pos = self._frame_pos / float(self._sample_rate)
            now = time.time()
            self._last_cb_time = now
            self._last_pos_time = now

    def seek_relative(self, delta_seconds):
        self.seek(self.get_position() + delta_seconds)

    def is_playing(self):
        with self._lock:
            return self._is_playing

    def get_position(self):
        with self._lock:
            if self._total_frames == 0:
                return 0.0
            stretched_dur = self._total_frames / float(self._sample_rate)
            orig_dur = self._orig_duration if self._orig_duration > 0 else stretched_dur * self._speed
            if not self._is_playing:
                return max(0.0, min(orig_dur, self._smooth_pos * self._speed))
            now = time.time()
            dt = max(0.0, min(0.05, now - self._last_pos_time))
            self._last_pos_time = now
            self._smooth_pos += dt
            # Gently phase-lock to hardware audio buffer without sawtooth jumps
            hw_pos = self._frame_pos / float(self._sample_rate)
            drift = hw_pos - self._smooth_pos
            if abs(drift) > 0.15:
                self._smooth_pos = hw_pos
            else:
                self._smooth_pos += drift * 0.08
            return max(0.0, min(orig_dur, self._smooth_pos * self._speed))

    def get_duration(self):
        with self._lock:
            if self._orig_duration > 0:
                return self._orig_duration
            return (self._total_frames / float(self._sample_rate) * self._speed) if self._total_frames > 0 else 0.0

    def stop(self):
        with self._lock:
            self._is_playing = False
            self._frame_pos = 0
        if self._stream is not None:
            try:
                if self._stream.is_active():
                    self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._pyaudio is not None:
            try:
                self._pyaudio.terminate()
            except Exception:
                pass
            self._pyaudio = None
