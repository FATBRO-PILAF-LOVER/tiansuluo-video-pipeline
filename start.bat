@echo off
setlocal
set "PYTHONUTF8=1"
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto verify
rem Some Windows installations have py.exe without a registered interpreter.
py -3 -c "import sys, venv; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 goto try_path
py -3 -m venv .venv
if errorlevel 1 goto failed
goto verify
:try_path
python -c "import sys, venv; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 goto failed
python -m venv .venv
if errorlevel 1 goto failed
:verify
".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info < (3,10))"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -c "import uvicorn, fastapi, requests, paramiko, multipart, imageio_ffmpeg; from pydantic import BaseModel; assert hasattr(BaseModel,'model_dump')" >nul 2>nul
if not errorlevel 1 goto ready
echo Installing Python packages in .venv ...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
:ready
if /i "%~1"=="--check" goto check
".venv\Scripts\python.exe" -X utf8 start.py
if errorlevel 1 goto failed
exit /b 0
:check
".venv\Scripts\python.exe" -X utf8 doctor.py
exit /b %errorlevel%
:failed
echo Start failed. Check Python 3.10+, the port and the messages above.
if /i "%~1"=="--check" exit /b 1
pause
exit /b 1
