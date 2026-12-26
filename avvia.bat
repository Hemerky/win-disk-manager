@echo off
REM Avvia Win Disk Manager da sorgente (richiede Python 3.10+ da python.org)
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 -m windisk %*
  goto fine
)
where python >nul 2>nul
if errorlevel 1 (
  echo Python non trovato. Installalo da https://www.python.org/downloads/
  echo e mentre lo installi spunta "Add python.exe to PATH".
  pause
  exit /b 1
)
python -m windisk %*
:fine
if errorlevel 1 pause
