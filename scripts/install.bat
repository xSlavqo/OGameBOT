@echo off
cd /d "%~dp0\.."
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m playwright install
echo.
echo Gotowe. Mozesz odpalic start.bat
echo Autostart z Windows: python scripts\install_startup.py
pause
