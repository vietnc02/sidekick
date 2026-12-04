@echo off
rem Bam dup de thu nhan dien cu chi ngon tay qua webcam (khong can LLM).
chcp 65001 >nul
cd /d "%~dp0"
title Sidekick - thu cu chi

if not exist ".venv\Scripts\sidekick-gestures.exe" (
    echo [!] Chua cai dat. Mo PowerShell trong thu muc nay va chay: uv sync
    pause
    exit /b 1
)

set PYTHONIOENCODING=utf-8
".venv\Scripts\sidekick-gestures.exe"
echo.
pause
