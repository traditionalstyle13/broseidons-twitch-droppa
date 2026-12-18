@echo off
cd /d "%~dp0"
rem Find Python (any of the usual install places), else fall back to "python" on PATH.
set "PY="
for %%p in ("%LOCALAPPDATA%\Python\bin\python.exe" "%LOCALAPPDATA%\Programs\Python\Python314\python.exe" "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe") do (
    if not defined PY if exist %%p set "PY=%%~p"
)
if not defined PY (
    where py >nul 2>&1 && (set "PY=py") || set "PY=python"
)
"%PY%" droppa.py
pause
