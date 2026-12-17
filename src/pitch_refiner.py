"""
Multi-Model Vocal Pitch Refinement Engine (多模型融合音高精修引擎)

Fuses outputs from:
  1. BS-RoFormer vocal separation (10 ms clean vocal RMS energy contour)
  2. RMVPE neural F0 tracker (10 ms pitch + confidence contour + raw note bars)
  3. faster-whisper + Meta MMS_FA forced alignment (syllable/word time intervals)
  4. Krumhansl-Schmuckler global musical key / scale inference

Resolves common vocal transcription artifacts while preserving genuine melismas:
  - Onset scoops / glissando staircases (e.g. B3 -> C#4 -> C4 on a single word)
  - Release droop / breath fall-off tails (e.g. F4 -> E4 at word ending)
  - Mid-word vibrato / inflection wobbles (A -> B -> A)
  - RMVPE harmonic octave-jump glitches (+/-12 semitones)
  - Out-of-scale transient chromatic fragments
"""

import copy
import math
import numpy as np

import tones


# Krumhansl-Schmuckler tonal hierarchy profiles (C=0 .. B=11)
_KS_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88], dtype=np.float64)
_KS_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17], dtype=np.float64)
_MAJOR_INTERVALS = {0, 2, 4, 5, 7, 9, 11}
_MINOR_INTERVALS = {0, 2, 3, 5, 7, 8, 10}


def infer_song_scale(notes):
    """
    Stage 1: Infer the most probable diatonic scale (7 pitch classes) using
    duration- and confidence-weighted pitch-class histograms + Krumhansl-Schmuckler profiles.
    Returns (scale_set, key_name, confidence).
    """
    if not notes or len(notes) < 4:
        return set(range(12)), "Auto", 0.0

    hist = np.zeros(12, dtype=np.float64)
    for n in notes:
        dur = max(0.01, float(n["end"]) - float(n["start"]))
        conf = max(0.1, float(n.get("conf", 0.8)))
        # Favor sustained notes so brief scoops don't pollute key estimation
        weight = (dur ** 1.15) * conf
        hist[int(n["note_val"]) % 12] += weight

    total = float(np.sum(hist))
    if total <= 1e-6:
        return set(range(12)), "Auto", 0.0

    hist_norm = hist - np.mean(hist)
    hist_std = float(np.std(hist))
    if hist_std <= 1e-6:
        return set(range(12)), "Auto", 0.0

    best_corr = -2.0
    best_scale = set(range(12))
    best_name = "Auto"

    for root in range(12):
        for mode_name, profile, intervals in (
            ("Maj", _KS_MAJOR, _MAJOR_INTERVALS),
            ("Min", _KS_MINOR, _MINOR_INTERVALS),
        ):
            rolled = np.roll(profile, root)
            p_norm = rolled - np.mean(rolled)
            p_std = float(np.std(rolled))
            corr = float(np.dot(hist_norm, p_norm) / (12.0 * hist_std * p_std))
            if corr > best_corr:
                best_corr = corr
                best_scale = {(root + iv) % 12 for iv in intervals}
                best_name = f"{tones.PITCH_CLASSES[root]} {mode_name}"

    if best_corr < 0.32:
        # Song may be chromatic/modulating heavily; don't over-constrain
        return set(range(12)), "Auto", max(0.0, best_corr)
    return best_scale, best_name, best_corr


def _frame_slice(times, t0, t1):
    """Fast binary-search frame slice for [t0, t1]."""
    if times is None or len(times) == 0:
        return 0, 0
    i0 = int(np.searchsorted(times, t0, side="left"))
    i1 = int(np.searchsorted(times, t1, side="right"))
    i0 = max(0, min(len(times), i0))
    i1 = max(i0, min(len(times), i1))
    return i0, i1


def _segment_mean_rms(times, rms_db, t0, t1):
    if times is None or rms_db is None or len(rms_db) == 0:
        return -25.0
    i0, i1 = _frame_slice(times, t0, t1)
    if i1 <= i0:
        return -40.0
    return float(np.mean(rms_db[i0:i1]))


def _make_note(start, end, note_val, conf, standard_pitch=440.0):
    nv = int(round(note_val))
    return {
        "start": float(start),
        "end": float(end),
        "note_val": nv,
        "hz": float(tones.hertz(nv, standard_pitch)),
        "name": tones.label(nv),
        "conf": float(conf),
    }


def _merge_touching_same_pitch(notes, max_gap=0.065, standard_pitch=440.0):
    if not notes:
        return []
    notes = sorted(notes, key=lambda x: (x["start"], x["end"]))
    out = []
    for n in notes:
        if n["end"] - n["start"] < 0.030:
            continue
        if out and out[-1]["note_val"] == n["note_val"] and (n["start"] - out[-1]["end"]) <= max_gap:
            prev = out[-1]
            d1 = prev["end"] - prev["start"]
            d2 = n["end"] - n["start"]
            prev["end"] = max(prev["end"], n["end"])
            prev["conf"] = (prev.get("conf", 0.8) * d1 + n.get("conf", 0.8) * d2) / max(1e-6, d1 + d2)
        else:
            out.append(_make_note(n["start"], n["end"], n["note_val"], n.get("conf", 0.8), standard_pitch))
    return out


def _fix_octave_glitches(notes, standard_pitch=440.0):
    """
    Stage 4a: Correct isolated +/-12 semitone RMVPE harmonic octave jumps.
    If a short note (<= 180 ms) leaps by 11..13 semitones away from both neighbors
    (while neighbors stay within 5 semitones of each other), fold it back by +/-12.
    """
    if len(notes) < 3:
        return notes
    res = [dict(n) for n in notes]
    for i in range(1, len(res) - 1):
        prev_n, cur_n, next_n = res[i - 1], res[i], res[i + 1]
        cur_dur = cur_n["end"] - cur_n["start"]
        if cur_dur > 0.18:
            continue
        if (cur_n["start"] - prev_n["end"]) > 0.25 or (next_n["start"] - cur_n["end"]) > 0.25:
            continue
        if abs(prev_n["note_val"] - next_n["note_val"]) > 5:
            continue
        ref_nv = 0.5 * (prev_n["note_val"] + next_n["note_val"])
        diff = cur_n["note_val"] - ref_nv
        if 10.5 <= abs(diff) <= 13.5:
            shift = -12 if diff > 0 else 12
            new_nv = cur_n["note_val"] + shift
            if 12 <= new_nv <= 108:
                res[i] = _make_note(cur_n["start"], cur_n["end"], new_nv, cur_n.get("conf", 0.8), standard_pitch)
    return _merge_touching_same_pitch(res, max_gap=0.065, standard_pitch=standard_pitch)


def _compute_syllable_frame_weights(times, pitches, confidences, rms_db, t0, t1, standard_pitch=440.0):
    """
    Compute stability- and energy-weighted MIDI distribution inside a syllable [t0, t1].
    Down-weights steep pitch glides (scoops) and quiet breath edges.
    """
    i0, i1 = _frame_slice(times, t0, t1)
    if i1 - i0 < 2:
        return None, None
    p_seg = pitches[i0:i1]
    valid = p_seg > 0.0
    if not np.any(valid):
        return None, None

    c0 = standard_pitch * math.pow(2.0, -4.75)
    midi = np.full(i1 - i0, -1.0, dtype=np.float64)
    midi[valid] = 12.0 * np.log2(p_seg[valid] / c0)

    # Frame-to-frame pitch derivative (large derivative => scoop/glissando => low weight)
    slope = np.zeros(i1 - i0, dtype=np.float64)
    for k in range(i1 - i0):
        if midi[k] < 0:
            continue
        diffs = []
        if k > 0 and midi[k - 1] >= 0:
            diffs.append(abs(midi[k] - midi[k - 1]))
        if k + 1 < i1 - i0 and midi[k + 1] >= 0:
            diffs.append(abs(midi[k + 1] - midi[k]))
        slope[k] = max(diffs) if diffs else 0.0
    stability_w = 1.0 / (1.0 + (slope / 0.22) ** 2)

    # Confidence weight
    if confidences is not None and len(confidences) >= i1:
        conf_w = np.clip(confidences[i0:i1], 0.05, 1.0)
    else:
        conf_w = np.ones(i1 - i0, dtype=np.float64)

    # Vocal RMS energy weight (linear amplitude relative to syllable peak)
    if rms_db is not None and len(rms_db) >= i1:
        r_seg = rms_db[i0:i1]
        r_peak = float(np.max(r_seg[valid]))
        energy_w = np.power(10.0, np.clip((r_seg - r_peak) / 20.0, -1.5, 0.0))
    else:
        energy_w = np.ones(i1 - i0, dtype=np.float64)

    # Gentle Tukey-like interior preference (core of syllable > extreme edges)
    pos_frac = np.linspace(0.0, 1.0, i1 - i0)
    interior_w = np.where(pos_frac < 0.18, 0.55 + 2.5 * pos_frac,
                 np.where(pos_frac > 0.82, 0.55 + 2.5 * (1.0 - pos_frac), 1.0))

    weights = np.where(valid, conf_w * energy_w * stability_w * interior_w, 0.0)
    return midi, weights


def _refine_syllable_level(notes, lyrics_words, times, pitches, confidences, rms_db,
                           scale_set, standard_pitch=440.0):
    """
    Stage 2: Syllable-Aware Multi-Model Fusion.
    Within each forced-aligned lyric word [ws, we], fuses RMVPE F0 stability,
    BS-RoFormer vocal energy, and song scale to absorb onset scoops, release droops,
    and mid-syllable vibrato wobbles into the syllable's true anchor pitch—while
    preserving genuine multi-note melismas (转音).
    """
    if not notes or not lyrics_words:
        return notes

    work = [dict(n) for n in notes]
    # Track which notes belong to each word (allow small 45ms tolerance around word edges)
    for w in lyrics_words:
        ws = float(w["start"])
        we = float(w["end"])
        w_dur = we - ws
        if w_dur < 0.04 or w_dur > 2.2:
            continue

        # Collect indices of notes whose midpoint or >=45% duration lies inside this word
        idxs = []
        for idx, n in enumerate(work):
            if n is None:
                continue
            ov = min(we + 0.045, n["end"]) - max(ws - 0.045, n["start"])
            ndur = max(0.01, n["end"] - n["start"])
            nmid = 0.5 * (n["start"] + n["end"])
            if ov > 0.0 and ((ws - 0.04 <= nmid <= we + 0.04) or (ov / ndur >= 0.45)):
                idxs.append(idx)

        if len(idxs) <= 1:
            continue

        # Score each overlapping note using multi-model evidence
        midi_seg, frame_w = _compute_syllable_frame_weights(
            times, pitches, confidences, rms_db, ws - 0.03, we + 0.03, standard_pitch
        )

        scores = []
        for idx in idxs:
            n = work[idx]
            ndur = max(0.01, n["end"] - n["start"])
            nv = n["note_val"]
            in_scale = (nv % 12) in scale_set
            scale_mult = 1.22 if in_scale else 0.72
            mean_rms = _segment_mean_rms(times, rms_db, n["start"], n["end"])
            rms_mult = math.pow(10.0, max(-1.2, min(0.0, (mean_rms + 12.0) / 25.0)))

            # Frame-level stability support for this exact semitone
            frame_support = 0.0
            if midi_seg is not None and frame_w is not None:
                near = (midi_seg >= 0.0) & (np.abs(midi_seg - nv) <= 0.55)
                frame_support = float(np.sum(frame_w[near]))

            score = (ndur * 1.4 + frame_support * 0.025) * max(0.15, n.get("conf", 0.8)) * scale_mult * rms_mult
            scores.append((score, idx))

        scores.sort(reverse=True)
        anchor_score, anchor_idx = scores[0]
        anchor = work[anchor_idx]
        anchor_nv = anchor["note_val"]
        anchor_dur = anchor["end"] - anchor["start"]
        anchor_rms = _segment_mean_rms(times, rms_db, anchor["start"], anchor["end"])
        total_score = sum(s for s, _ in scores)

        # Decide which sibling fragments inside this word are artifacts vs genuine melisma notes
        kept_idxs = {anchor_idx}
        for s_val, idx in scores[1:]:
            n = work[idx]
            ndur = n["end"] - n["start"]
            nv = n["note_val"]
            semi_diff = abs(nv - anchor_nv)
            in_scale = (nv % 12) in scale_set
            rel_score = s_val / max(1e-6, total_score)
            n_rms = _segment_mean_rms(times, rms_db, n["start"], n["end"])

            # Check if this fragment is a genuine sustained melisma note (转音)
            is_genuine_melisma = (
                ndur >= 0.16
                and rel_score >= 0.24
                and (in_scale or ndur >= 0.22)
                and (n_rms >= anchor_rms - 9.0)
            )
            if is_genuine_melisma:
                kept_idxs.add(idx)
                continue

            # Otherwise, check if it's an IMMEDIATELY ADJACENT scoop (before anchor),
            # tail droop (after anchor), or mid-word vibrato wobble (within <= 3 semitones).
            # Never jump over another kept note (prevents overlapping polyphonic bars!).
            lo_idx, hi_idx = min(idx, anchor_idx), max(idx, anchor_idx)
            has_blocker = any(
                (work[mid_i] is not None) and (mid_i in kept_idxs or abs(work[mid_i]["note_val"] - anchor_nv) > 3)
                for mid_i in range(lo_idx + 1, hi_idx)
            )
            max_absorb_dur = 0.155 if not in_scale else 0.135
            # A rest or a distinct syllable is not a pitch glide.
            gap = max(n["start"] - anchor["end"], anchor["start"] - n["end"])
            if gap > 0.065 or _crosses_word_boundary(n, anchor, lyrics_words):
                kept_idxs.add(idx)
                continue
            if not has_blocker and ndur <= max_absorb_dur and semi_diff <= 3:
                # Absorb into anchor!
                if n["end"] <= anchor["start"] + 0.06:
                    # Onset scoop -> extend anchor start leftward
                    anchor["start"] = min(anchor["start"], n["start"])
                    work[idx] = None
                elif n["start"] >= anchor["end"] - 0.06:
                    # Release droop -> extend anchor end slightly if loud enough, else trim droop
                    if n_rms >= anchor_rms - 8.0 and semi_diff <= 2:
                        anchor["end"] = max(anchor["end"], n["end"])
                    work[idx] = None
                else:
                    # Mid-word wobble -> absorb
                    anchor["start"] = min(anchor["start"], n["start"])
                    anchor["end"] = max(anchor["end"], n["end"])
                    work[idx] = None
            elif not has_blocker and ndur <= 0.095 and not in_scale and semi_diff <= 4:
                # Ultra-short out-of-scale glitch inside word
                work[idx] = None
            else:
                kept_idxs.add(idx)

    cleaned = [n for n in work if n is not None]
    return _merge_touching_same_pitch(cleaned, max_gap=0.065, standard_pitch=standard_pitch)


def _crosses_word_boundary(n1, n2, lyrics_words):
    """Return True if n1 and n2 clearly belong to two different forced-aligned lyric words."""
    if not lyrics_words:
        return False
    m1 = 0.5 * (n1["start"] + n1["end"])
    m2 = 0.5 * (n2["start"] + n2["end"])
    w1_idx = -1
    w2_idx = -1
    for idx, w in enumerate(lyrics_words):
        ws, we = float(w["start"]) - 0.03, float(w["end"]) + 0.03
        if w1_idx < 0 and ws <= m1 <= we:
            w1_idx = idx
        if w2_idx < 0 and ws <= m2 <= we:
            w2_idx = idx
    return (w1_idx >= 0 and w2_idx >= 0 and w1_idx != w2_idx)


def _refine_phrase_morphology(notes, times, rms_db, scale_set, standard_pitch=440.0, lyrics_words=None):
    """
    Stage 3: Phrase-Level Morphological Cleanup (works both with and without lyrics,
    and also powers real-time Live mode refinement).
      3a. A-B-A vibrato/inflection bridge
      3b. Staircase onset scoop absorption (e.g. B3 -> C#4 -> C4  ==>  C4)
      3c. Breath release tail-droop absorption (e.g. F4 -> E4 at phrase end  ==>  F4)
      3d. Isolated low-confidence out-of-scale micro-blip removal
    """
    if not notes:
        return []

    cur = [dict(n) for n in notes]

    # Run up to 2 passes so 2-step scoops (B3 -> C#4 -> C4) collapse cleanly into C4
    for _ in range(2):
        # 3a. A-B-A bridge (mid-note wobble / vibrato dip)
        if len(cur) >= 3:
            merged = []
            i = 0
            while i < len(cur):
                if (
                    i + 2 < len(cur)
                    and cur[i]["note_val"] == cur[i + 2]["note_val"]
                    and abs(cur[i + 1]["note_val"] - cur[i]["note_val"]) <= 2
                ):
                    mid = cur[i + 1]
                    mid_dur = mid["end"] - mid["start"]
                    in_scale = (mid["note_val"] % 12) in scale_set
                    max_wobble = 0.155 if not in_scale else 0.120
                    gap_l = mid["start"] - cur[i]["end"]
                    gap_r = cur[i + 2]["start"] - mid["end"]
                    if (mid_dur <= max_wobble and gap_l <= 0.065 and gap_r <= 0.065
                            and not _crosses_word_boundary(cur[i], mid, lyrics_words)
                            and not _crosses_word_boundary(mid, cur[i+2], lyrics_words)):
                        merged.append(_make_note(
                            cur[i]["start"], cur[i + 2]["end"], cur[i]["note_val"],
                            max(cur[i].get("conf", 0.8), cur[i + 2].get("conf", 0.8)),
                            standard_pitch,
                        ))
                        i += 3
                        continue
                merged.append(cur[i])
                i += 1
            cur = _merge_touching_same_pitch(merged, max_gap=0.065, standard_pitch=standard_pitch)

        # 3b. Onset scoop absorption: short note(s) leading directly into a longer main note
        if len(cur) >= 2:
            out = []
            i = 0
            while i < len(cur):
                if i + 1 < len(cur):
                    sc = cur[i]
                    mn = cur[i + 1]
                    sc_dur = sc["end"] - sc["start"]
                    mn_dur = mn["end"] - mn["start"]
                    gap = mn["start"] - sc["end"]
                    semi_diff = abs(mn["note_val"] - sc["note_val"])
                    sc_in_scale = (sc["note_val"] % 12) in scale_set
                    mn_in_scale = (mn["note_val"] % 12) in scale_set

                    if not sc_in_scale and mn_in_scale and mn_dur >= sc_dur * 2.0:
                        max_sc_dur = 0.165
                    elif not sc_in_scale:
                        max_sc_dur = 0.140
                    else:
                        max_sc_dur = 0.105
                    is_scoop = (
                        sc_dur <= max_sc_dur
                        and gap <= 0.055
                        and 1 <= semi_diff <= 3
                        and (mn_dur >= sc_dur * 1.45 or (not sc_in_scale and mn_in_scale and mn_dur >= sc_dur))
                        and not _crosses_word_boundary(sc, mn, lyrics_words)
                    )
                    if is_scoop:
                        # Absorb onset scoop into the main note
                        cur[i + 1] = _make_note(
                            sc["start"], mn["end"], mn["note_val"],
                            mn.get("conf", 0.8), standard_pitch,
                        )
                        i += 1
                        continue
                out.append(cur[i])
                i += 1
            cur = _merge_touching_same_pitch(out, max_gap=0.065, standard_pitch=standard_pitch)

        # 3c. Release tail-droop absorption: long note immediately followed by short trailing dip
        if len(cur) >= 2:
            out = []
            i = 0
            while i < len(cur):
                if i + 1 < len(cur):
                    mn = cur[i]
                    tl = cur[i + 1]
                    mn_dur = mn["end"] - mn["start"]
                    tl_dur = tl["end"] - tl["start"]
                    gap = tl["start"] - mn["end"]
                    semi_diff = abs(tl["note_val"] - mn["note_val"])
                    tl_in_scale = (tl["note_val"] % 12) in scale_set
                    next_gap = (cur[i + 2]["start"] - tl["end"]) if (i + 2 < len(cur)) else 9.9

                    mn_rms = _segment_mean_rms(times, rms_db, mn["start"], mn["end"])
                    tl_rms = _segment_mean_rms(times, rms_db, tl["start"], tl["end"])
                    is_quieter_or_trailing = (tl_rms <= mn_rms - 1.5) or (next_gap >= 0.075) or (not tl_in_scale)

                    if not tl_in_scale and (mn["note_val"] % 12) in scale_set and mn_dur >= 0.35:
                        max_tl_dur = 0.175
                    elif not tl_in_scale:
                        max_tl_dur = 0.135
                    else:
                        max_tl_dur = 0.105
                    is_droop = (
                        mn_dur >= 0.17
                        and tl_dur <= max_tl_dur
                        and gap <= 0.045
                        and 1 <= semi_diff <= 2
                        and is_quieter_or_trailing
                        and not _crosses_word_boundary(mn, tl, lyrics_words)
                    )
                    if is_droop:
                        # Extend main note only if tail still had decent vocal energy
                        new_end = tl["end"] if (tl_rms >= mn_rms - 7.5) else mn["end"]
                        out.append(_make_note(mn["start"], new_end, mn["note_val"], mn.get("conf", 0.8), standard_pitch))
                        i += 2
                        continue
                out.append(cur[i])
                i += 1
            cur = _merge_touching_same_pitch(out, max_gap=0.065, standard_pitch=standard_pitch)

    # 3d. Drop isolated ultra-short out-of-scale low-conf blips
    final = []
    for n in cur:
        dur = n["end"] - n["start"]
        in_scale = (n["note_val"] % 12) in scale_set
        if not in_scale and dur < 0.075 and n.get("conf", 1.0) < 0.38:
            continue
        final.append(n)
    return final


def refine_session_notes(raw_notes, times=None, pitches=None, confidences=None,
                         rms_db=None, lyrics_words=None, standard_pitch=440.0):
    """
    Full 4-stage multi-model vocal pitch refinement pipeline for cached Replay sessions.
    Returns (refined_notes, info_dict) where info_dict contains inferred key & stats.
    """
    if not raw_notes:
        return [], {"key": "Auto", "raw_count": 0, "refined_count": 0}

    # Stage 1: Global musical key & scale inference
    scale_set, key_name, key_conf = infer_song_scale(raw_notes)

    # Stage 4a early pass: Fix RMVPE octave glitches before syllable fusion
    step1 = _fix_octave_glitches(raw_notes, standard_pitch=standard_pitch)

    # Stage 2: Syllable-aware multi-model fusion (RMVPE + BS-RoFormer RMS + MMS_FA lyrics + Scale)
    step2 = _refine_syllable_level(
        step1, lyrics_words, times, pitches, confidences, rms_db,
        scale_set, standard_pitch=standard_pitch,
    )

    # Stage 3: Phrase-level morphological scoop / tail / vibrato cleanup
    step3 = _refine_phrase_morphology(
        step2, times, rms_db, scale_set, standard_pitch=standard_pitch, lyrics_words=lyrics_words,
    )

    info = {
        "key": key_name,
        "key_conf": round(float(key_conf), 2),
        "raw_count": len(raw_notes),
        "refined_count": len(step3),
    }
    return step3, info


def refine_live_notes(raw_notes, standard_pitch=440.0):
    """
    Lightweight real-time refinement for Live mode (no lyrics/future lookahead needed).
    Applies octave-glitch correction + morphological A-B-A / scoop / tail cleanup.
    """
    if not raw_notes or len(raw_notes) < 2:
        return raw_notes
    scale_set, _, _ = infer_song_scale(raw_notes)
    step1 = _fix_octave_glitches(raw_notes, standard_pitch=standard_pitch)
    return _refine_phrase_morphology(step1, None, None, scale_set, standard_pitch=standard_pitch)


def align_words_to_notes(words, notes, pitches=None, *, fixed=()):
    """Extend held syllables locally. Never move a word to fill a missing note."""
    out = [dict(w) for w in words]
    j = 0
    for i, word in enumerate(out):
        if i in fixed:
            continue
        start, end = word["start"], word["end"]
        limit = words[i+1]["start"] if i+1 < len(words) else float("inf")
        while j < len(notes) and notes[j]["end"] <= start:
            j += 1
        for k in range(j, len(notes)):
            note = notes[k]
            onset = note["start"]
            if onset >= limit or onset > end + 0.10:
                break
            if onset >= end:
                # A sung vowel may slide onto its main pitch just after
                # the last aligned phoneme. Require an actual voiced bridge.
                if pitches is None:
                    break
                bridge = pitches[max(0, round(end * 100) - 2):round(onset * 100) + 1]
                if len(bridge) == 0 or np.mean(bridge > 0) < 0.6:
                    break
            elif min(end, note["end"]) - max(start, onset) < min(0.03, (end-start)/2):
                continue
            # A note can carry several syllables. Respect every acoustic
            # onset and only lengthen the final vowel up to the next one.
            word["end"] = max(word["end"], min(limit, note["end"]))
    return out
