@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\handoff.ps1"
set "course_exit=%errorlevel%"
pause
exit /b %course_exit%
