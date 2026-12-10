@echo off
cd /d "%~dp0\.."
where python >nul 2>&1
if errorlevel 1 (
  echo Brak python w PATH. Odpal najpierw install.bat albo zainstaluj Pythona.
  pause
  exit /b 1
)
rem Jak Plemiona: ikona w trayu odpala panel (pythonw, bez konsoli)
start "" pythonw tray_launcher.py
