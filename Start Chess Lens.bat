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
".venv\Scripts\python.exe" run.py
if errorlevel 1 goto :failed
exit /b 0
:failed
echo.
echo Chess Lens could not start. Read the error above. Python 3.11+ and internet are needed for first setup.
pause
exit /b 1
