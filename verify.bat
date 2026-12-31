@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0pojia-v2.1.ps1" -VerifyOnly
echo.
pause
