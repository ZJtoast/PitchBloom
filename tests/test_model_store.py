from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import model_store


class ModelStore(unittest.TestCase):
    def test_each_weight_uses_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared = root/'PitchBloom/models'
            shared.mkdir(parents=True)
            (shared/'rmvpe.pt').touch()
            with patch.object(model_store,'LOCAL',root/'local'), patch.dict(
                    'os.environ', LOCALAPPDATA=tmp, PITCHBLOOM_MODELS=str(root/'custom')):
                self.assertEqual(model_store.model_file('rmvpe.pt'),shared/'rmvpe.pt')
                (root/'local').mkdir()
                local = root/'local/rmvpe.pt'
                local.touch()
                self.assertEqual(model_store.model_file('rmvpe.pt'),local)
                (root/'custom').mkdir()
                custom = root/'custom/rmvpe.pt'
                custom.touch()
                self.assertEqual(model_store.model_file('rmvpe.pt'),custom)
                self.assertFalse(model_store.model_file('separator/model.ckpt').exists())

    def test_idle_release_waits_for_all_jobs_even_on_error(self):
        released = []
        pool = model_store.IdleModels(lambda: released.append(True))
        @pool
        def inner():
            pool._check()
            raise ValueError()
        @pool
        def outer():
            with self.assertRaises(ValueError):
                inner()
            pool._check()
            self.assertFalse(released)
        with patch('model_store.threading.Timer'), patch('model_store.time.monotonic') as now:
            now.return_value = 0
            outer()
            now.return_value = 100
            with self.assertRaises(ValueError):
                inner()
            now.return_value = 120
            pool._check()
            self.assertFalse(released)
            now.return_value = 221
            pool._check()
            self.assertEqual(released,[True])
