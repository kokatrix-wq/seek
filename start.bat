@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" goto dependencies
py -3 -c "import sys; assert sys.version_info >= (3,11) and sys.maxsize > 2**32" >nul 2>nul
if errorlevel 1 goto pythonpath
py -3 -m venv .venv || goto failed
goto dependencies
:pythonpath
python -c "import sys; assert sys.version_info >= (3,11) and sys.maxsize > 2**32" || goto failed
python -m venv .venv || goto failed
:dependencies
set "PY=.venv\Scripts\python.exe"
fc /b requirements.txt .venv\requirements.installed >nul 2>nul
if not errorlevel 1 goto chromium
"%PY%" -m pip install -r requirements.txt || goto failed
copy /y requirements.txt .venv\requirements.installed >nul
:chromium
"%PY%" -m playwright install chromium || goto failed
"%PY%" -m backend.desktop_launcher || goto failed
exit /b 0
:failed
echo Echec du demarrage. Verifiez Python 3.11+ 64 bits et les messages ci-dessus.
pause
exit /b 1
