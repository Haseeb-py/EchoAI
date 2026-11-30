@echo off
setlocal EnableExtensions
title EchoAI Development Launcher
cd /d "%~dp0" || exit /b 1

where node.exe >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Node.js was not found. Install Node.js 22 or newer and reopen the launcher.
  if not defined ECHOAI_NO_PAUSE pause
  exit /b 1
)

node "%~dp0dev.mjs" --open-browser %*
set "ECHOAI_EXIT_CODE=%ERRORLEVEL%"
if not "%ECHOAI_EXIT_CODE%"=="0" if not defined ECHOAI_NO_PAUSE pause
exit /b %ECHOAI_EXIT_CODE%
