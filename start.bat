@echo off
rem ============================================================
rem  Voice Agent Replay Console - Windows launcher
rem
rem  Usage:
rem      start.bat                            port 8848, this machine only
rem      start.bat 8849                       use another port
rem      start.bat 8848 0.0.0.0               allow LAN access
rem      start.bat 8848 127.0.0.1 nobrowser   do not open the browser
rem
rem  Requires Windows 10/11 + Python 3.9 or newer.
rem  Standard library only: nothing to pip install.
rem  Docs (Chinese): docs folder, see the deploy guide and the user guide.
rem
rem  Note: this file is ASCII on purpose. cmd.exe reads batch files in
rem  blocks, and non-ASCII characters get cut in half and run as commands.
rem ============================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "PORT=%~1"
if not defined PORT set "PORT=8848"
set "HOST=%~2"
if not defined HOST set "HOST=127.0.0.1"
set "OPEN_HOST=%HOST%"
if "%HOST%"=="0.0.0.0" set "OPEN_HOST=127.0.0.1"

rem ---- locate Python 3.9+ ----
set "PY="
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if not defined PY (
    py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
    echo [ERROR] Python 3.9 or newer was not found.
    echo         Install it from https://www.python.org/downloads/
    echo         and tick "Add python.exe to PATH", then run this file again.
    pause
    endlocal
    exit /b 1
)

rem ---- entry point present? ----
if not exist "app\server.py" (
    echo [ERROR] app\server.py not found.
    echo         Keep start.bat in the project root, next to the app folder.
    pause
    endlocal
    exit /b 1
)

rem ---- port already taken? ----
netstat -ano | findstr /R /C:":%PORT% .*LISTENING" >nul
if not errorlevel 1 (
    echo [STOP] Port %PORT% is already in use.
    echo        Close the program that is using it, or start again
    echo        with another port: start.bat [port]
    pause
    endlocal
    exit /b 1
)

echo ============================================================
echo  Starting the replay console
echo  Console : http://%OPEN_HOST%:%PORT%
echo  Models  : http://%OPEN_HOST%:%PORT%/models
echo  Press Ctrl+C to stop.
echo ============================================================

if /I not "%~3"=="nobrowser" start "" "http://%OPEN_HOST%:%PORT%"

%PY% app\server.py --port %PORT% --host %HOST%
if errorlevel 1 (
    echo.
    echo [ERROR] The server stopped unexpectedly. See the message above.
    pause
    endlocal
    exit /b 1
)

endlocal
exit /b 0
