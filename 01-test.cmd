@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\launch.ps1" -Mode test
set "gpu_exit=%errorlevel%"
echo.
echo Test exit code: %gpu_exit%
pause
exit /b %gpu_exit%
