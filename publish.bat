@echo off
rem Builds Droppa and publishes it as a GitHub release. Every copy out there sees it
rem within a few hours and installs it by itself (or right away via "Update now").
rem First bump VERSION in updater.py, e.g. 2.0.0 -> 2.0.1.
cd /d "%~dp0"
set "REPO=traditionalstyle13/broseidons-twitch-droppa"
rem Find Python (any of the usual install places), else fall back to "python" on PATH.
set "PY="
for %%p in ("%LOCALAPPDATA%\Python\bin\python.exe" "%LOCALAPPDATA%\Programs\Python\Python314\python.exe" "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe") do (
    if not defined PY if exist %%p set "PY=%%~p"
)
if not defined PY (
    where py >nul 2>&1 && (set "PY=py") || set "PY=python"
)

for /f "usebackq delims=" %%v in (`"%PY%" -c "import updater; print(updater.VERSION)"`) do set "VER=%%v"
if not defined VER goto :fail
gh release view v%VER% -R %REPO% >nul 2>&1
if not errorlevel 1 (
    echo v%VER% is already on GitHub. Bump VERSION in updater.py first.
    pause
    exit /b 1
)
echo Publishing Broseidons Twitch Droppa v%VER%
set /p "NOTES=What's new in v%VER%? (one line, shown to friends): "

call build.bat nopause || goto :fail

rem The friends' zip: the .exe and the read-me in one folder.
if exist release rmdir /s /q release
mkdir "release\Broseidons Twitch Droppa"
copy /y "dist\Broseidons Twitch Droppa.exe" "release\Broseidons Twitch Droppa\" >nul
copy /y "READ ME FIRST.txt" "release\Broseidons Twitch Droppa\" >nul
copy /y "dist\Broseidons Twitch Droppa.exe" "release\Broseidons-Twitch-Droppa.exe" >nul
powershell -NoProfile -Command "Compress-Archive -Path 'release\Broseidons Twitch Droppa' -DestinationPath 'release\Broseidons-Twitch-Droppa.zip' -Force" || goto :fail

gh release create v%VER% -R %REPO% --title "Broseidons Twitch Droppa v%VER%" --notes "%NOTES%" ^
  "release\Broseidons-Twitch-Droppa.exe" "release\Broseidons-Twitch-Droppa.zip" || goto :fail

echo.
echo Published v%VER%: https://github.com/%REPO%/releases/tag/v%VER%
echo Send new friends release\Broseidons-Twitch-Droppa.zip (or that link). Everyone else updates by themselves.
pause
exit /b 0

:fail
echo Publishing failed - nothing was released.
pause
exit /b 1
