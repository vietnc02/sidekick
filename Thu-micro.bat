@echo off
rem Bam dup de thu micro: ghi am giong ban, do am luong, xem may nghe ra chu gi.
chcp 65001 >nul
cd /d "%~dp0"
title Sidekick - thu micro
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" scripts\mic_test.py
echo.
pause
