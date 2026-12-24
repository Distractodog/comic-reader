@echo off
title Dokusha - Uninstall
if not exist "%~dp0files\setup.ps1" (
    echo Right-click the zip, choose Extract All, and run this from the new folder.
    pause
    exit /b 1
)
powershell -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0files\setup.ps1" -Remove
echo.
echo Press any key to close this window.
pause >nul
