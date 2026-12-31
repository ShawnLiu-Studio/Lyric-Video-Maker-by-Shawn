@echo off
title Lyric Video Maker by Shawn
cd /d "%~dp0"

echo ============================================================
echo   Starting Lyric Video Maker by Shawn ...
echo   Please wait, the app window will open automatically.
echo ============================================================
echo.

set "PY_CMD="
where python >nul 2>nul && set "PY_CMD=python"
if not defined PY_CMD (
    where py >nul 2>nul && set "PY_CMD=py"
)

if not defined PY_CMD (
    echo [ERROR] Python 3.8+ was not found on this PC.
    pause
    exit /b 1
)

%PY_CMD% "app.py" %*
if errorlevel 1 (
    echo.
    echo [ERROR] Program exited unexpectedly. See message above.
    pause
)
