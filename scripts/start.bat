@echo off
title OGameBOT
cd /d "%~dp0\.."
where python >nul 2>&1
if errorlevel 1 (
  echo Brak python w PATH. Odpal najpierw install.bat albo zainstaluj Pythona.
  pause
  exit /b 1
)
rem Panel w tle po 2 s — bez drugiego okna CMD
powershell -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:8766/'"
python main_ogamebot.py
if errorlevel 1 pause
