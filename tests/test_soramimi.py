import os
from pathlib import Path
import sys
from types import SimpleNamespace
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


class JapaneseReadings(unittest.TestCase):
    def test_topic_particle_and_literal_ha(self):
        import lyrics_asr as asr
        for text, hint, roman in [
            ('鳥は春', '托里瓦哈鲁', 'toriwaharu'),
            ('僕らは', '波库拉瓦', 'bokurawa'),
            ('母は走る', '哈哈瓦哈西鲁', 'hahawahashiru'),
            ('葉は', '哈瓦', 'hawa'),
            ('はなは咲く', '哈那瓦萨库', 'hanawasaku'),
            ('こんにちは', '扣嗯尼七瓦', 'konnichiwa'),
            ('ははは', '哈哈哈', 'hahaha'),
            ('空へ', '搜拉诶', 'sorae'),
        ]:
            with self.subTest(text=text):
                self.assertEqual(asr.japanese_to_soramimi(text), hint)
                self.assertEqual(asr.japanese_to_romaji(text), roman)

    def test_verb_stems_and_sung_vowels(self):
        import lyrics_asr as asr
        for text, roman in [
            ('尽きるまで', 'tsukirumade'), ('燃え尽きる', 'moetsukiru'),
            ('力が尽きた', 'chikaragatsukita'), ('尽くして', 'tsukushite'),
            ('失くして', 'nakushite'), ('ねえ', 'nee'), ('ああ', 'aa'),
            ('おはよう', 'ohayou'), ('君ははじめて', 'kimiwahajimete'),
        ]:
            with self.subTest(text=text):
                words = asr._split_cjk_chars(text, 0, 2, True)
                self.assertEqual(''.join(w['roman'] for w in words), roman)
                self.assertEqual(asr._word_to_mms_roman(text, 'ja'), roman)

    def test_whisper_token_splits_and_mismatched_spelling(self):
        import lyrics_asr as asr
        tokens = [SimpleNamespace(word=t, start=i*.2, end=(i+1)*.2)
                  for i, t in enumerate('尽きるまで')]
        for text in ('尽きるまで', 'つきるまで'):
            seg = SimpleNamespace(words=tokens, text=text, start=0, end=1)
            words = asr._segment_words(seg, 5, 'ja')
            self.assertEqual(''.join(w['soramimi'] for w in words), '次基鲁马得')
            self.assertEqual(''.join(w['roman'] for w in words), 'tsukirumade')
            self.assertAlmostEqual(words[0]['start'], 5)
            self.assertAlmostEqual(words[-1]['end'], 6)

    def test_legacy_take_with_other_languages(self):
        import main
        words = timed(['鳥', 'は', '春', 'Hello', '尽き', 'る', 'ま', 'で', '春'])
        for w in words:
            w.update(lang='ja')
        words[1].update(roman='ha', soramimi='哈')
        words[3].update(lang='en')
        words[4].update(roman='kotogotoki', soramimi='扣托勾托基')
        words[8].update(lang='zh')
        before = [dict(w) for w in words]
        data = dict(lyrics=words, notes=[], refined_lyrics=words, refined_notes=[],
                    pitches=None, rms_db=None, lyrics_lang='zh+ja+en')
        for refined in (True, False):
            payload = main.timeline(data, refined)
            result = payload['words']
            self.assertEqual([g[2] for g in payload['groups']], ['托里瓦哈鲁', '次基鲁马得'])
            self.assertEqual([result[i]['roman'] for i in (1, 4)], ['wa', 'tsuki'])
            for i in (3, 8):
                self.assertEqual(result[i], before[i])
            for w, old in zip(result, before):
                for key in ('text', 'start', 'end'):
                    self.assertEqual(w[key], old[key])
            self.assertEqual(words, before)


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
