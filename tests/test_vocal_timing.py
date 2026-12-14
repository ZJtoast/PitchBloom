import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
import lyrics_asr
import pitch_refiner
import session_cache
import vocal_activity as va


class VocalTiming(unittest.TestCase):
    def test_simplified_chinese_preserves_timestamps_and_other_languages(self):
        words = [dict(text=s, start=i*.2, end=(i+1)*.2, soramimi="") for i,s in enumerate("風吹過臺灣")]
        simplified = lyrics_asr.simplified_lyrics("zh", words)
        self.assertEqual("".join(w["text"] for w in simplified), "风吹过台湾")
        self.assertEqual("".join(w["text"] for w in words), "風吹過臺灣")
        for original, converted in zip(words, simplified):
            self.assertEqual(dict(converted, text=original["text"]), original)
        self.assertIs(lyrics_asr.simplified_lyrics("ja", words), words)
        self.assertIs(lyrics_asr.simplified_lyrics("en", words), words)

    def test_vocal_playback_leaves_pickups_and_original_track_intact(self):
        active = np.zeros(500, bool)
        active[:100] = active[400:] = True
        gaps = session_cache._vocal_gaps(active, active)
        self.assertEqual(gaps, ((1.5, 3.5),))
        self.assertEqual(session_cache._vocal_gaps(active, None), ())
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "clip.wav")
            session_cache._write_wav(path, np.full((80000, 2), 0.1), 16000)
            player = session_cache.AudioReplayer()
            player.load(path, vocal_gaps=gaps)
            player.seek(2.5)
            self.assertLess(player._pcm[40000, 0], 0.01)
            self.assertAlmostEqual(player._pcm[62500, 0], 0.1, places=3)
            player.load(path, preserve_pos=True)
            self.assertAlmostEqual(player.get_position(), 2.5)
            self.assertAlmostEqual(player._pcm[40000, 0], 0.1, places=3)

    def test_fractional_samples_per_frame(self):
        for sr in [16000, 22050, 44100, 48000]:
            self.assertEqual(len(va.frame_db(np.ones(sr * 10), sr)), 1000)

    def test_quiet_pickup_and_short_final_frame(self):
        x = np.zeros(16000 * 8 + 75, np.float32)
        x[:16000] = 0.8
        x[80000:81600] = 0.004
        x[-75:] = 0.03
        for gain in [1, 0.02]:
            active = va.vocal_activity(va.frame_db(x * gain))
            self.assertTrue(active[500:510].all())
            self.assertTrue(active[-1])
            self.assertFalse(active[150:490].any())
            self.assertEqual(len(va.singing_regions(active, len(x) / 16000)), 3)

    def test_long_vowel_and_instrumental_bleed(self):
        db = np.full(1000, -120.)
        db[:100], db[100:300], db[420:730], db[825:] = -18, -42, -35, -19
        conf = np.full(len(db), 0.35)
        conf[:300] = conf[825:] = 0.92
        phones = np.zeros(len(db), bool)
        phones[[25, 65, 850, 945]] = True
        for gain in [0, -20]:
            active = va.vocal_activity(db + gain, conf, phones, np.full(len(db), -17 + gain))
            self.assertTrue(active[:300].all())
            self.assertFalse(active[420:730].any())
            self.assertTrue(active[825:].all())

    def test_weak_articulated_phrase_survives_loud_mix(self):
        db = np.full(600, -16.)
        db[120:450] = -55
        phones = np.zeros(len(db), bool)
        phones[::30] = True
        conf = np.full(len(db), 0.9)
        conf[120:450] = 0.25
        active = va.vocal_activity(db, conf, phones, np.full(len(db), -15.))
        self.assertTrue(active[120:450].all())

    def test_japanese_whisper_boundaries_with_mixed_script(self):
        tokens = [SimpleNamespace(word=t, start=s, end=e)
                  for t, s, e in [("あい", 0.2, 0.6), ("空", 3.0, 3.4), ("へ", 3.4, 3.8)]]
        seg = SimpleNamespace(words=tokens, text="あい、空へ", start=0.2, end=3.8)
        words = lyrics_asr._segment_words(seg, 8.0, "ja")
        self.assertEqual("".join(w["text"] for w in words), "あい空へ")
        self.assertAlmostEqual(words[1]["end"], 8.6)
        self.assertAlmostEqual(words[2]["start"], 11.)

    def test_missing_note_does_not_pull_next_line_back(self):
        words = [dict(start=0.1, end=0.23), dict(start=0.24, end=0.4),
                 dict(start=0.45, end=0.6), dict(start=5.1, end=5.5)]
        notes = [dict(start=0., end=0.44), dict(start=5.1, end=6.)]
        out = pitch_refiner.align_words_to_notes(words, notes)
        self.assertEqual([w["start"] for w in words], [w["start"] for w in out])
        self.assertEqual(out[0]["end"], 0.24)
        self.assertEqual(out[2], words[2])
        self.assertEqual(out[3]["end"], 6.)

    def test_pitch_glide_requires_continuous_audio(self):
        words = [dict(start=0., end=0.2), dict(start=1.4, end=1.6)]
        notes = [dict(start=0., end=0.21), dict(start=0.26, end=1.5)]
        for pitch, expected in [(0, 0.21), (330, 1.4)]:
            out = pitch_refiner.align_words_to_notes(words, notes, np.full(200, pitch))
            self.assertAlmostEqual(out[0]["end"], expected)

    def test_centered_pitch_frames_across_chunks(self):
        class FakePitch:
            def infer_sequence(self, audio, threshold):
                return np.r_[audio[::160], -1], np.ones(len(audio)//160 + 1)

        samples = np.arange(160 * 6000 + 1, dtype=np.float32)
        pitch, conf = session_cache._pitch_frames(FakePitch(), samples, 0.04)
        np.testing.assert_array_equal(pitch, samples[::160])
        self.assertEqual(len(conf), len(pitch))

    def test_reanalysis_restores_pitch_even_when_no_words_are_recognized(self):
        with tempfile.TemporaryDirectory() as folder:
            stem = str(Path(folder) / "clip")
            audio = np.sin(np.arange(16000) * 2 * np.pi * 660 / 16000) * 0.1
            for suffix in [".wav", "_vocals.wav"]:
                session_cache._write_wav(stem + suffix, audio, 16000)
            session = dict(wav_path=stem + ".wav", vocals_wav_path=stem + "_vocals.wav",
                           npz_path=stem + ".npz", duration=1., sample_rate=16000,
                           channels=1, pitches=np.zeros(100))
            with patch.object(session_cache, "get_shared_rmvpe") as engine, \
                    patch.object(lyrics_asr, "acoustic_emissions", return_value=None), \
                    patch.object(lyrics_asr, "transcribe_vocals_words", return_value=("en", [])):
                engine.return_value.infer_sequence.return_value = (np.full(101, 660), np.ones(101))
                session_cache.transcribe_cached_session(session)
            restored = session_cache.load_session("clip", stem + ".wav", stem + ".npz")
            self.assertEqual(restored["notes"][0]["name"], "E5")
            self.assertEqual(restored["refined_notes"], session["refined_notes"])
            self.assertEqual(restored["lyrics"], [])


if __name__ == "__main__":
    unittest.main()
