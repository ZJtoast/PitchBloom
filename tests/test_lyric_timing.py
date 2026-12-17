import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lyric_timing import repair_rests
from pitch_refiner import align_words_to_notes


def word(text, start, end, **fields):
    return dict(text=text, start=start, end=end, **fields)


class RestTiming(unittest.TestCase):
    def setUp(self):
        self.words = [word("hold", .1, .5), word("oh", .94, 1.34),
                      word("oh", 1.34, 1.69), word("next", 2.5, 2.7)]
        self.notes = [dict(start=a, end=b) for a, b in
                      [(.1, 1.), (1.4, 1.48), (1.48, 1.9), (1.9, 2.01), (2.01, 2.41), (2.5, 2.7)]]
        self.hz = np.full(300, 220.)
        self.hz[100:140] = 0
        self.hz[201:241] = 330
        self.conf = np.where(self.hz > 0, .95, 0.)
        self.db = np.where(self.hz > 0, -18., -38.)

    def repair(self):
        before = [dict(w) for w in self.words]
        out = repair_rests(self.words, self.notes, self.hz, self.conf, self.db)
        self.assertEqual(self.words, before)
        self.assertEqual([w['text'] for w in out], [w['text'] for w in before])
        self.assertTrue(all(a['start'] < a['end'] <= b['start'] for a, b in zip(out, out[1:])))
        return out

    def test_repeated_onsets_ignore_short_slides_and_recording_gain(self):
        for gain in (0, -30):
            self.db += gain
            out = self.repair()
            self.assertEqual(out[1:3], [word("oh", 1.4, 1.9), word("oh", 1.9, 2.41)])
            self.assertEqual(out[3], self.words[3])
            aligned = align_words_to_notes(out, self.notes, self.hz, fixed={1, 2})
            self.assertEqual(aligned[0]['end'], 1.)
            self.assertEqual(aligned[1:3], out[1:3])
            self.assertEqual(repair_rests(out, self.notes, self.hz, self.conf, self.db), out)

    def test_single_open_onset_and_fixed_next_word(self):
        self.words[1:3] = [word("风", .94, 1.34), word("吹", 1.9, 2.41)]
        self.notes[1:3] = [dict(start=1.4, end=1.9)]
        out = self.repair()
        self.assertEqual(out[1], word("风", 1.4, 1.9))
        self.assertEqual(out[2:], self.words[2:])

    def test_old_tail_and_new_scoop_within_one_timestamp(self):
        self.words[1:3] = [word("向", .88, 1.64), word("前", 1.64, 1.85)]
        self.notes[1:5] = [dict(start=1.55, end=2.1)]
        self.db[88:100] -= np.linspace(1, 12, 12)
        for gain in (0, -24):
            self.db += gain
            out = self.repair()
            self.assertEqual(out[1], word("向", 1.4, 1.64))
            self.assertEqual(out[2:], self.words[2:])
            aligned = align_words_to_notes(out, self.notes, self.hz)
            self.assertEqual(aligned[0]["end"], 1.)
            self.assertFalse(any(w["start"] <= 1.25 < w["end"] for w in aligned))

    def test_preserve_attack_before_pause_and_multi_syllable_word(self):
        self.words[1:3] = [word("again", .88, 1.7), word("now", 1.7, 2.1)]
        self.db[88:100] -= np.linspace(1, 12, 12)
        self.db[90:94] = -10
        self.assertEqual(self.repair(), self.words)
        self.db[90:94] = -20
        self.words[1]["start"] = .80
        self.assertEqual(self.repair(), self.words)

    def test_no_borrowing_pitch_from_following_word(self):
        self.words[1:3] = [word("la", .9, 1.6), word("la", 1.6, 1.9)]
        self.db[90:100] -= np.linspace(2, 14, 10)
        self.notes[1:5] = [dict(start=1.6, end=2.1)]
        self.assertEqual(self.repair(), self.words)

    def test_distinct_words_need_a_second_attack(self):
        self.words[1]["text"] = "风"
        self.words[2]["text"] = "吹"
        self.assertEqual(self.repair(), self.words)
        self.db[192:200] -= 15
        self.assertEqual(self.repair()[2]["start"], 2.01)

    def test_short_notes_in_a_kana_long_vowel(self):
        self.words[1:3] = [word("ね", .94, 1.34, roman="ne"), word("え", 1.34, 1.62, roman="e")]
        self.notes[1:5] = [dict(start=1.43, end=1.55), dict(start=1.58, end=1.76)]
        out = self.repair()
        self.assertEqual([w["start"] for w in out[1:3]], [1.4, 1.58])

    def test_unpitched_consonant_or_loud_breath_is_not_a_rest(self):
        self.db[100:140] = -21
        self.assertEqual(self.repair(), self.words)

    def test_ambiguous_tail_needs_acoustic_evidence_before_unbinding(self):
        self.notes[1:5] = [dict(start=1.4, end=2.41)]
        for level, expected in [(-38, {1}), (-21, set())]:
            self.db[100:140] = level
            tails = set()
            out = repair_rests(self.words, self.notes, self.hz, self.conf, self.db, rest_tails=tails)
            self.assertEqual(out, self.words)
            self.assertEqual(tails, expected)

    def test_unsupported_second_note_does_not_move_a_real_word(self):
        self.conf[201:241] = .08
        self.assertEqual(self.repair(), self.words)

    def test_quiet_continuous_voice_and_valid_pickup_are_protected(self):
        self.conf[100:140] = .8
        self.hz[100:140] = 165
        self.assertEqual(self.repair(), self.words)

    def test_valid_short_pickup_is_preserved(self):
        self.words[1].update(start=.89, end=1.02)
        self.assertEqual(self.repair(), self.words)

    def test_no_spare_note_and_already_aligned_lyrics(self):
        self.notes[1:5] = [dict(start=1.4, end=2.41)]
        self.assertEqual(self.repair(), self.words)
        self.words[1].update(start=1.40, end=1.75)
        self.words[2].update(start=1.75, end=2.41)
        self.assertEqual(self.repair(), self.words)

    def test_no_crossing_language_change_or_next_assigned_note(self):
        self.words[1]["lang"] = "ja"
        self.words[2]["lang"] = "en"
        self.assertEqual(self.repair(), self.words)
        self.words[2]["lang"] = "ja"
        self.words[3]["start"] = 2.12
        self.assertEqual(self.repair(), self.words)

    def test_no_fabricated_alignment_in_an_instrumental_or_missing_data(self):
        self.assertEqual(repair_rests(self.words, self.notes, self.hz, self.conf, None), self.words)
        self.hz[100:240] = 0
        self.assertEqual(self.repair(), self.words)


if __name__ == "__main__":
    unittest.main()
