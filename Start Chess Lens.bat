@echo off
setlocal
cd /d "%~dp0"
rem The app found something missing; give it a moment to close.
if "%~1"=="wait" ping -n 3 127.0.0.1 >nul
set "RESULT="
rem Holding this file open keeps a second setup from running at the same time.
9>"%TEMP%\chess-lens-setup.lock" call :setup
if not defined RESULT (
    echo Chess Lens is already being set up in another window.
    ping -n 5 127.0.0.1 >nul
    exit /b 0
)
if "%RESULT%"=="failed" (
    echo.
    echo Chess Lens could not start. Read the error above. Python 3.11+ and internet are needed for setup.
    echo If Chess Lens is open, close its page and try again.
    pause
    exit /b 1
)
rem pythonw has no terminal. The app stops by itself after its page is closed.
start "" ".venv\Scripts\pythonw.exe" "%~dp0run.py" --installed
exit /b 0

:setup
set "RESULT=failed"
set "OFFERED="
if exist ".venv\.chess-lens-shortcut" set "OFFERED=1"
rem Raise the number when the libraries change, so older installs are rebuilt.
if not exist ".venv\.chess-lens-ready-2" (
    echo Installing Chess Lens. This takes a minute or two.
    py -3 -m venv --clear .venv
    if errorlevel 1 exit /b 1
    ".venv\Scripts\python.exe" -m pip install --no-compile --disable-pip-version-check -r requirements.txt
    if errorlevel 1 exit /b 1
    ".venv\Scripts\python.exe" scripts\trim.py ".venv\.chess-lens-ready-2"
    if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" setup_app.py
if errorlevel 1 exit /b 1
if defined OFFERED echo created>".venv\.chess-lens-shortcut"
rem Offer the desktop shortcut once; deleting it later is respected.
if not exist ".venv\.chess-lens-shortcut" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\create_shortcut.ps1"
    if not errorlevel 1 echo created>".venv\.chess-lens-shortcut"
)
set "RESULT=ready"
exit /b 0
