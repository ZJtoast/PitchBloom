import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import main
import library
import live
import tones
import singing


class Desktop(unittest.TestCase):
    def test_centered_window_inside_work_area(self):
        for x,y,width,height in [(0,0,1707,912),(0,40,1366,728),(-1920,0,1920,1040)]:
            left,top,w,h=main.centered_bounds(x,y,x+width,y+height)
            self.assertLessEqual(abs(2*(left-x)+w-width),1)
            self.assertLessEqual(abs(2*(top-y)+h-height),1)
            self.assertLess(w,width)
            self.assertLess(h,height)
            self.assertGreater(w,1.9*h)

    def test_background_processing_keeps_capture_and_library_available(self):
        started, release = threading.Event(), threading.Event()
        def slow_save(*args):
            started.set()
            release.wait(3)
        stream = live.Monitor('on')
        stream.rate,stream.channels,stream.model = 48000,2,None
        stream.record(True)
        stream.recording.append(bytes(800))
        with patch.object(main,'monitor',stream), patch.object(main,'pending',{}), \
                patch.object(main,'save_take',slow_save),patch('session_cache.pause_system_media_async'):
            try:
                result=main.dispatch('save',{'language':'ja+en'})
                self.assertTrue(started.wait(1))
                self.assertEqual(main.processing()['pending'],[result['name']])
                self.assertIs(main.monitor,stream)
                self.assertFalse(stream.stop.is_set())
                main.dispatch('record',{})
                self.assertEqual(stream.recording,[])
                self.assertTrue(library.lock.acquire(blocking=False))
                library.lock.release()
            finally:
                release.set()
            main.pending[result['name']].result(timeout=1)
            self.assertEqual(main.processing()['done'],[result['name']])

    def test_mixed_language_alignment_and_readings(self):
        import lyrics_asr
        model=unittest.mock.Mock()
        active=np.ones(800,dtype=bool)
        active[365:430]=False
        for lang,text,expected in [('ja','風は','風は'),('zh','風吹','风吹')]:
            model.detect_language.side_effect=[(lang,.9,[(lang,.9),('en',.1)]),('en',.95,[('en',.95)])]
            model.transcribe.side_effect=[([SimpleNamespace(start=.1,end=2.,text=text+' I love you',words=[])],None),
                                          ([SimpleNamespace(start=.1,end=2.,text='good morning',words=[])],None)]
            with patch.object(lyrics_asr,'get_shared_whisper',return_value=model):
                languages,words=lyrics_asr.transcribe_vocals_words(np.ones(8*16000),lang+'+en',active=active)
            self.assertEqual(languages,lang+'+en')
            self.assertEqual([w['text'] for w in words if w['lang']=='en'],['I','love','you','good','morning'])
            self.assertEqual(''.join(w['text'] for w in words if w['lang']==lang),expected)
            self.assertGreater(words[-2]['start'],3.9)
            timeline=main.timeline(dict(lyrics=words,notes=[],lyrics_lang=languages,pitches=None,rms_db=None),False)
            self.assertEqual(bool(timeline['groups']),lang=='ja')
            for a,b,hint,roman in timeline['groups']:
                self.assertTrue(all(w['lang']=='ja' for w in words[a:b]))
                self.assertTrue(hint)
                self.assertTrue(roman)
        for code in ('de','fr','es'):
            with self.assertRaises(ValueError):
                main.dispatch('ping',{'language':code})

    def test_take_rename_and_collision(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(library,'ROOT',Path(tmp)):
            for suffix in library.SUFFIXES:
                library.path('旧名',suffix).write_text(suffix)
            library.path('占用','_vocals.wav').touch()
            for name in ('占用','..','a/b','CON','123_instrumental',''):
                with self.assertRaises(ValueError):
                    library.rename('旧名',name)
            library.rename('旧名','新 名')
            for suffix in library.SUFFIXES:
                self.assertFalse(library.path('旧名',suffix).exists())
                self.assertEqual(library.path('新 名',suffix).read_text(),suffix)

    def test_partial_rename_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(library,'ROOT',Path(tmp)):
            for suffix in library.SUFFIXES:
                library.path('one',suffix).touch()
            rename=Path.rename
            def fail_second(source,destination):
                if destination.name=='two_vocals.wav':
                    raise PermissionError()
                return rename(source,destination)
            with patch.object(Path,'rename',fail_second), self.assertRaises(PermissionError):
                library.rename('one','two')
            self.assertEqual(sorted(x.name for x in Path(tmp).iterdir()),sorted('one'+s for s in library.SUFFIXES))

    def test_capture_frame_clock(self):
        m=live.Monitor('on')
        m.rate=44100
        m.channels=2
        samples=np.arange(44170*2,dtype=np.float32).reshape(-1,2)
        for i in range(0,len(samples),384):
            data=samples[i:i+384]
            m.receive(data.tobytes(),len(data),None,None)
        start,end,x=m.snapshot(63)
        self.assertEqual((start,end),(37,100))
        np.testing.assert_array_equal(x,samples[37*441:44100])

    def test_live_refinement_local_and_final(self):
        m=live.Monitor('on')
        m.publish(0,np.full(100,220.))
        m.publish(50,np.full(55,330.))
        self.assertEqual(m.latest,105)
        self.assertTrue(np.all(m.fast[:100]==220))
        self.assertTrue(np.all(m.final[82:105]==330))
        m.publish(30,np.full(65,440.),True)
        m.publish(60,np.full(50,330.))
        self.assertTrue(np.all(m.final[30:95]==440))
        self.assertEqual(m.read(90)['committed'],95)

    def test_two_notes_and_an_octave_outlier(self):
        hz=np.r_[np.full(40,220.),np.zeros(12),np.full(51,329.63)]
        hz[25]=440
        bars=tones.segments(np.arange(len(hz))*.01,hz,None,None,live=True)
        self.assertEqual([v['name'] for v in bars],['A3','E4'])
        np.testing.assert_allclose([bars[0]['end'],bars[1]['start'],bars[1]['end']],[.4,.52,1.03])

    def test_mic_has_no_recording_path(self):
        with self.assertRaises(ValueError):
            live.Monitor('on',mic=True).record(True)

    def test_singing_frequency_and_silence(self):
        for rate in (44100,48000):
            t=np.arange(round(rate*.04))/rate
            self.assertEqual(singing.detect(np.zeros_like(t),rate),0)
            for f in [82.4,130.81,220.,330.,440.,523.25,880.]:
                samples=.15*np.sin(2*np.pi*f*t)+.18*np.sin(4*np.pi*f*t)
                error=1200*np.log2(singing.detect(samples,rate)/f)
                self.assertLess(abs(error),2.)

    def test_discard_without_monitor(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(library,'ROOT',Path(tmp)), patch.object(main,'monitor',None):
            for suffix in library.SUFFIXES:
                library.path('test',suffix).touch()
            self.assertEqual(main.dispatch('discard',{'name':'test'}),{})
            self.assertEqual(len(list((Path(tmp)/'.trash').glob('*/*'))),4)
            with self.assertRaisesRegex(ValueError,'不支持的操作'):
                main.dispatch('unknown',{})

    def test_library_removal_keeps_other_takes(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(library,'ROOT',Path(tmp)):
            for name in ('remove','keep'):
                for suffix in library.SUFFIXES:
                    library.path(name,suffix).touch()
            library.discard('remove')
            for suffix in library.SUFFIXES:
                self.assertTrue(library.path('keep',suffix).exists())
                self.assertFalse(library.path('remove',suffix).exists())
