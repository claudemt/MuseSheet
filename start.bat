@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title MuseSheet
chcp 65001 >nul
echo.
echo [MuseSheet] Starting...
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\serve.ps1" %*
set "CODE=%ERRORLEVEL%"
echo.
if not "%CODE%"=="0" echo [MuseSheet] Exit code %CODE%.
if not "%~1"=="" exit /b %CODE%
echo [MuseSheet] Press any key to close.
pause >nul
exit /b %CODE%
