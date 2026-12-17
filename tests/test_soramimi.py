import os
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
os.environ.setdefault('KMP_DUPLICATE_LIB_OK', 'TRUE')
import soramimi


def timed(text, step=0.2):
    return [dict(text=char, start=i * step, end=(i + 1) * step)
            for i, char in enumerate(text)]


def chunks(words, **kwargs):
    readings = [w.get('soramimi', w['text']) for w in words]
    return [''.join(w['text'] for w in words[i:j])
            for i, j in soramimi.group_ranges(words, readings, **kwargs)]


class SoramimiGroups(unittest.TestCase):
    def test_real_rest_inside_touching_timestamps(self):
        words = timed('だいすき')
        pitch = np.full(80, 330.)
        pitch[30:50] = 0
        for gain in (0, -30):
            volume = np.full(80, -18. + gain)
            volume[30:50] -= 33
            self.assertEqual(chunks(words, pitches=pitch, rms_db=volume), ['だい', 'すき'])
            # The same missing pitch with no volume dip can be a consonant.
            volume[30:50] += 33
            self.assertEqual(chunks(words, pitches=pitch, rms_db=volume), ['だいすき'])
            volume[37:43] -= 33
            self.assertEqual(chunks(words, pitches=pitch, rms_db=volume), ['だいすき'])

    def test_held_vowel_spanning_a_timestamp_gap(self):
        words = timed('ありがとう')
        for word in words[3:]:
            word['start'] += 0.28
            word['end'] += 0.28
        self.assertEqual(chunks(words), ['ありが', 'とう'])
        self.assertEqual(chunks(words, pitches=np.full(128, 220.)), ['ありがとう'])
        self.assertEqual(chunks(words, pitches=np.zeros(128)), ['ありが', 'とう'])

    def test_pitch_change_after_a_sustained_pickup(self):
        words = timed('ねえあなた')
        pitch = np.full(100, 220.)
        self.assertEqual(chunks(words, pitches=pitch), ['ねえあなた'])
        pitch[40:] = 330.
        self.assertEqual(chunks(words, pitches=pitch), ['ねえ', 'あなた'])
        pitch[:20] = 277.
        self.assertEqual(chunks(words, pitches=pitch), ['ねえあなた'])

    def test_several_repetitions_and_varying_tempo(self):
        for step in (0.11, 0.32):
            for phrase in ('さよなら', 'いつまでも'):
                self.assertEqual(chunks(timed(phrase * 3, step)), [phrase] * 3)

    def test_phrase_edges_and_narrow_window(self):
        self.assertEqual(chunks(timed('ふたりならどこまでも')), ['ふたりなら', 'どこまでも'])
        words = timed('しんじているよ')
        self.assertEqual(chunks(words), ['しんじているよ'])
        self.assertEqual(chunks(words, fits=lambda i, j: j - i <= 4), ['しんじて', 'いるよ'])

    def test_compounds_and_missing_readings(self):
        words = timed(['青い', '空', 'を', 'A', '見上げ', 'て'])
        readings = ['阿哦伊', '搜拉', '哦', '', '米阿给', '贴']
        self.assertEqual(list(soramimi.group_ranges(words, readings)), [(0, 3), (4, 6)])
        self.assertEqual(list(soramimi.group_ranges([], [])), [])

    def test_timeline_preserves_groups_and_timestamps(self):
        import main
        words = timed('さよならさよなら')
        for word in words:
            word['soramimi'] = word['text']
        before = [dict(w) for w in words]
        data = dict(lyrics=words, notes=[], pitches=np.full(160,330.),
                    rms_db=np.full(160,-24.),lyrics_lang='ja')
        payload = main.timeline(data,False)
        self.assertEqual(payload['groups'],[[0,4,'さよなら','sa yo na ra'],[4,8,'さよなら','sa yo na ra']])
        self.assertEqual(words,before)
        data['lyrics_lang']='zh'
        self.assertEqual(main.timeline(data,False)['groups'],[])


if __name__ == '__main__':
    unittest.main()
