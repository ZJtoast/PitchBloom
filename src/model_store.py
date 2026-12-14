"""Find existing model files without copying weights between installations."""
from functools import wraps
import os
from pathlib import Path
import threading
import time

HOME = Path(os.environ.get('PITCHBLOOM_HOME') or Path(__file__).resolve().parents[1])
LOCAL = HOME / 'models'


def model_file(relative):
    # Keep the weights of existing installations unless explicitly overridden.
    custom = os.environ.get('PITCHBLOOM_MODELS')
    user_dir = Path(os.environ.get('LOCALAPPDATA') or Path.home()/'.local/share')
    roots = [LOCAL, user_dir/'PitchBloom/models']
    if custom:
        roots.insert(0, Path(custom).expanduser())
    for root in roots:
        if (root/relative).is_file():
            return root/relative
    return LOCAL/relative


class IdleModels:
    """One timer per group. Never evict a model during an active job."""

    def __init__(self, release, seconds=120):
        self.release = release
        self.seconds = seconds
        self.lock = threading.Lock()
        self.active = 0
        self.timer = None
        self.deadline = 0

    def _schedule(self, delay):
        self.timer = threading.Timer(delay, self._check)
        self.timer.daemon = True
        self.timer.start()

    def _check(self):
        with self.lock:
            self.timer = None
            if self.active:
                return
            remaining = self.deadline - time.monotonic()
            if remaining > 0:
                self._schedule(remaining)
            else:
                self.release()

    def __call__(self, function):
        @wraps(function)
        def run(*args, **kwargs):
            with self.lock:
                self.active += 1
            try:
                return function(*args, **kwargs)
            finally:
                with self.lock:
                    self.active -= 1
                    if not self.active:
                        self.deadline = time.monotonic() + self.seconds
                        if self.timer is None:
                            self._schedule(self.seconds)
        return run
