@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\verify-delivery.ps1"
set "gpu_exit=%errorlevel%"
echo.
echo Delivery audit exit code: %gpu_exit%
pause
exit /b %gpu_exit%
