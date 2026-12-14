@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.13 -m venv .venv || goto failed
)
set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import torch,torchaudio" 2>nul || (
  "%PY%" -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.11.0 torchaudio==2.11.0 || goto failed
)
"%PY%" -m pip install -r src\requirements.txt || goto failed
if not exist models mkdir models
"%PY%" -c "import sys; sys.path.insert(0,'src'); from model_store import model_file; p=model_file('rmvpe.pt'); print('RMVPE:',p if p.is_file() else 'Add models/rmvpe.pt for system audio or set PITCHBLOOM_MODELS.')"
echo Setup finished. Restart PitchBloom.exe.
pause
exit /b 0
:failed
echo Setup failed. Check Python 3.13 x64, the Python launcher and your internet connection.
pause
exit /b 1
