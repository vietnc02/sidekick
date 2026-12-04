@echo off
rem Bam dup de chay Sidekick (giong noi + cu chi). Co the them tham so, vd: Sidekick.bat --show-camera
chcp 65001 >nul
cd /d "%~dp0"
title Sidekick

if not exist ".venv\Scripts\sidekick.exe" (
    echo [!] Chua cai dat. Mo PowerShell trong thu muc nay va chay: uv sync
    pause
    exit /b 1
)

curl -s -o nul http://127.0.0.1:11434/api/version
if errorlevel 1 (
    echo Dang bat Ollama...
    start "" /min ollama serve
    timeout /t 4 >nul
)

set PYTHONIOENCODING=utf-8
".venv\Scripts\sidekick.exe" %*
echo.
pause
