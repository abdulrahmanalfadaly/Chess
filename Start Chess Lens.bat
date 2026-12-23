@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 goto :failed
)
if not exist ".venv\.chess-lens-ready" (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :failed
)
".venv\Scripts\python.exe" setup_app.py
if errorlevel 1 goto :failed
echo ready>".venv\.chess-lens-ready"
rem Offer the desktop shortcut once; deleting it later is respected.
if not exist ".venv\.chess-lens-shortcut" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\create_shortcut.ps1"
    if not errorlevel 1 echo created>".venv\.chess-lens-shortcut"
)
rem pythonw has no terminal. The app stops by itself after its page is closed.
start "" ".venv\Scripts\pythonw.exe" "%~dp0run.py"
exit /b 0
:failed
echo.
echo Chess Lens could not start. Read the error above. Python 3.11+ and internet are needed for first setup.
pause
exit /b 1
