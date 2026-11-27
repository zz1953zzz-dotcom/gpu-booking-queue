@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\launch.ps1" -Mode export
set "gpu_exit=%errorlevel%"
echo.
echo Export exit code: %gpu_exit%
pause
exit /b %gpu_exit%
