@echo off
setlocal
cd /d "%~dp0"

rem Locate pythonw.exe without hard-coding a machine-specific path.
set "PYW="
for /f "delims=" %%i in ('py -3 -c "import os,sys;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do set "PYW=%%i"
if not defined PYW (
  for %%p in (pythonw.exe) do if not defined PYW set "PYW=%%~$PATH:p"
)
if not defined PYW (
  echo Python 3.11+ not found. Install Python and make sure "py" or pythonw.exe is on PATH.
  pause
  exit /b 1
)
start "" "%PYW%" "quota_guard_ui.py"
endlocal
