@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto verify
where py >nul 2>nul
if errorlevel 1 (
    python -m venv .venv
) else (
    py -3 -m venv .venv
)
if errorlevel 1 goto failed
:verify
".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info < (3,10))"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -c "import uvicorn, fastapi, requests, paramiko, multipart, imageio_ffmpeg; from pydantic import BaseModel; assert hasattr(BaseModel,'model_dump')" >nul 2>nul
if not errorlevel 1 goto ready
echo Installing Python packages in .venv ...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
:ready
".venv\Scripts\python.exe" -X utf8 start.py
if errorlevel 1 goto failed
exit /b 0
:failed
echo Start failed. Check Python 3.10+, the port and the messages above.
pause
exit /b 1
