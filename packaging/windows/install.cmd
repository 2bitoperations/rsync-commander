@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC_EC=%errorlevel%"
if "%~1"=="" if not "%RC_EC%"=="0" pause
exit /b %RC_EC%
