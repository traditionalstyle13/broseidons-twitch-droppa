@echo off
rem Builds the standalone "Broseidons Twitch Droppa.exe" into the dist folder.
rem PyInstaller is installed into a private build-env folder, only needed on this PC.
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"

if not exist build-env "%PY%" -m venv build-env
build-env\Scripts\python -m pip install --quiet --upgrade pyinstaller || goto :fail

build-env\Scripts\pyinstaller --noconfirm --clean --onefile --console ^
  --name "Broseidons Twitch Droppa" ^
  --add-data "ops.json;." ^
  droppa.py || goto :fail

echo.
echo Built: dist\Broseidons Twitch Droppa.exe
echo Share ONLY that .exe - never your auth.json (it's your Twitch login).
pause
exit /b 0

:fail
echo Build failed.
pause
exit /b 1
