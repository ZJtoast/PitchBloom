"""Local take names are shared by the audio, stems and analysis."""
from pathlib import Path
import re
import threading
import uuid
import wave

SUFFIXES = ('.wav', '_vocals.wav', '_instrumental.wav', '.npz')
from model_store import HOME
ROOT = HOME / 'cache'
lock = threading.RLock()


def validate(name):
    if (not name or len(name) > 120 or name != name.strip(' .')
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or re.match(r'(?i)^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\.|$)', name)
            or name.lower().endswith(('_vocals','_instrumental'))):
        raise ValueError('名称无效，请换一个文件名')
    return name


def path(name, suffix):
    candidate = ROOT / (validate(name) + suffix)
    if suffix not in SUFFIXES or candidate.is_symlink():
        raise ValueError('录音路径无效')
    return candidate


def catalog():
    ROOT.mkdir(exist_ok=True)
    result = []
    with lock:
        for entry in ROOT.glob('*.npz'):
            try:
                name = entry.stem
                if entry.is_symlink():
                    continue
                with wave.open(str(path(name, '.wav'))) as f:
                    seconds = f.getnframes() / f.getframerate()
                result.append(dict(name=name, duration=seconds, date=entry.stat().st_mtime,
                                   tracks=[i for i,s in enumerate(SUFFIXES[:3]) if path(name,s).is_file()]))
            except (ValueError, OSError, wave.Error, EOFError):
                continue
    return sorted(result, key=lambda row: -row['date'])


def rename(old, new):
    with lock:
        sources = [(path(old,s),path(new,s)) for s in SUFFIXES]
        if not sources[0][0].is_file() or not sources[-1][0].is_file():
            raise ValueError('未找到录音')
        if old == new:
            return
        for src,dst in sources:
            if dst.exists() and not (src.exists() and src.samefile(dst) and old.casefold()==new.casefold()):
                raise ValueError('这个名称已被使用')
        # Move through unique names so a change of case also works on Windows.
        undo = []
        try:
            for src,dst in sources:
                if src.exists():
                    tmp = ROOT / uuid.uuid4().hex
                    src.rename(tmp)
                    undo.append((tmp,src))
            for tmp,src in list(undo):
                dst = ROOT / (new + src.name[len(old):])
                if dst.exists():
                    raise FileExistsError(dst)
                tmp.rename(dst)
                undo.append((dst,tmp))
        except OSError:
            for a,b in reversed(undo):
                a.rename(b)
            raise

def discard(name):
    """Remove the whole take from the library, keeping a local recovery copy."""
    with lock:
        files=[path(name,s) for s in SUFFIXES]
        trash=ROOT/'.trash'/uuid.uuid4().hex
        trash.mkdir(parents=True)
        moved=[]
        try:
            for file in files:
                if file.is_file():
                    file.rename(trash/file.name)
                    moved.append(file)
        except OSError:
            for file in reversed(moved):
                (trash/file.name).rename(file)
            raise
