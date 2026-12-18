@echo off
rem Builds the standalone "Broseidons Twitch Droppa.exe" into the dist folder.
rem PyInstaller is installed into a private build-env folder, only needed on this PC.
rem "build.bat nopause" is how publish.bat calls it.
cd /d "%~dp0"
rem Find Python (any of the usual install places), else fall back to "python" on PATH.
set "PY="
for %%p in ("%LOCALAPPDATA%\Python\bin\python.exe" "%LOCALAPPDATA%\Programs\Python\Python314\python.exe" "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe") do (
    if not defined PY if exist %%p set "PY=%%~p"
)
if not defined PY (
    where py >nul 2>&1 && (set "PY=py") || set "PY=python"
)

if not exist build-env "%PY%" -m venv build-env
build-env\Scripts\python -m pip install --quiet --upgrade pyinstaller || goto :fail

build-env\Scripts\pyinstaller --noconfirm --clean --onefile --windowed ^
  --name "Broseidons Twitch Droppa" ^
  --icon trident.ico ^
  --add-data "ops.json;." ^
  --add-data "trident.ico;." ^
  droppa.py || goto :fail

echo.
echo Built: dist\Broseidons Twitch Droppa.exe
echo Share the .exe and READ ME FIRST.txt - never the accounts folder (your Twitch logins).
if /i not "%~1"=="nopause" pause
exit /b 0

:fail
echo Build failed.
if /i not "%~1"=="nopause" pause
exit /b 1
