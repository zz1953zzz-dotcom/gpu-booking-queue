@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\launch.ps1" -Mode start
set "gpu_exit=%errorlevel%"
pause
exit /b %gpu_exit%
