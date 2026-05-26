@echo off
cd /d C:\Users\Ye-Lab\labrad_tools

echo Stopping existing instance on port 8090...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8090 " ^| findstr "LISTENING" 2^>nul') do (
    taskkill /PID %%a /F >nul 2>&1
)
timeout /t 1 /nobreak >nul

echo Starting Lab Script Manager...
python -u nicegui_launcher.py
pause
