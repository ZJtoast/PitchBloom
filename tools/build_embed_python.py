"""Build a relocatable, self-contained Windows Python 3.13 CPU analysis runtime for Electron."""
from pathlib import Path
import shutil
import subprocess
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "embed-python"
PY_VER = "3.13.5"
EMBED_URL = f"https://www.python.org/ftp/python/{PY_VER}/python-{PY_VER}-embed-amd64.zip"
EMBED_ZIP = ROOT / "build" / f"python-{PY_VER}-embed-amd64.zip"
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"


def run(cmd):
    print(">>", " ".join(map(str, cmd)))
    subprocess.run(list(map(str, cmd)), check=True)


def main():
    EMBED_ZIP.parent.mkdir(parents=True, exist_ok=True)
    if not EMBED_ZIP.exists():
        print("Downloading", EMBED_URL)
        urllib.request.urlretrieve(EMBED_URL, EMBED_ZIP)

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(EMBED_ZIP) as z:
        z.extractall(OUT)

    # Enable site-packages & src discovery in embedded python313._pth
    pth = OUT / "python313._pth"
    pth.write_text("python313.zip\n.\nLib\\site-packages\nimport site\n", encoding="utf-8")

    site_dir = OUT / "Lib" / "site-packages"
    site_dir.mkdir(parents=True, exist_ok=True)

    # Install CPU PyTorch + torchaudio + requirements.txt cleanly into site-packages
    pip_base = [
        VENV_PY, "-m", "pip", "install",
        "--disable-pip-version-check", "--no-warn-script-location",
        "--target", str(site_dir),
    ]
    run(pip_base + [
        "--index-url", "https://download.pytorch.org/whl/cpu",
        "torch==2.11.0", "torchaudio==2.11.0",
    ])
    run(pip_base + [
        "--no-deps",
        "faster-whisper>=1.1", "pypinyin", "opencc-python-reimplemented==0.1.7",
        "pykakasi==2.3.0", "Janome==0.5.0", "budoux==0.10.5", "PyAudioWPatch",
        "sentencepiece==0.2.1",
        "winrt-Windows.Media.Control", "winrt-Windows.Foundation", "winrt-runtime",
    ])
    # Install transitive dependencies of faster-whisper/pykakasi without overwriting torch
    run(pip_base + [
        "ctranslate2>=4.0,<5", "huggingface-hub>=0.13", "tokenizers>=0.13,<1",
        "onnxruntime>=1.14,<2", "av>=11", "jaconv", "deprecated",
        "numpy>=1.26,<2.3", "tqdm", "pyyaml", "requests", "typing-extensions",
        "filelock", "fsspec", "jinja2", "sympy", "networkx", "packaging",
    ])

    # Copy ffmpeg.exe if present in .venv/Scripts so slow playback works out of the box
    ff = ROOT / ".venv" / "Scripts" / "ffmpeg.exe"
    if ff.exists():
        shutil.copy2(ff, OUT / "ffmpeg.exe")

    # Trim caches, tests, and static headers to keep EXE compact
    for pattern in ("__pycache__", "tests", "test", "include"):
        for d in list(site_dir.rglob(pattern)):
            if d.is_dir() and d.name == pattern and "torch" in str(d) or d.name == "__pycache__":
                shutil.rmtree(d, ignore_errors=True)
    for ext in ("*.pyc", "*.pyo", "*.lib", "*.pdb"):
        for f in site_dir.rglob(ext):
            try:
                f.unlink()
            except OSError:
                pass

    # Verify ping via the embedded python!
    out_py = OUT / "python.exe"
    proc = subprocess.run(
        [str(out_py), "-E", "-X", "utf8", "-u", str(ROOT / "src" / "main.py")],
        input='{"action":"ping"}\n{"action":"exit"}\n',
        text=True, capture_output=True, check=True,
    )
    print("EMBED PYTHON PING:", proc.stdout.strip())
    total_mb = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file()) / (1024 * 1024)
    print(f"Embedded runtime ready: {OUT} ({total_mb:.1f} MB uncompressed)")


if __name__ == "__main__":
    main()
