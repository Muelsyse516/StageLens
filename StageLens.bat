@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto failed
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import backend.app, av, silero_vad_lite, imageio_ffmpeg" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" download_models.py
if errorlevel 1 echo Check the visual models. Starting with available features.
".venv\Scripts\python.exe" run.py
if not errorlevel 1 exit /b
:failed
echo StageLens could not start. Check Python 3.14 and the installation log.
pause
