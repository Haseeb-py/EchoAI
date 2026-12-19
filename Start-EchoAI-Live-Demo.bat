@echo off
setlocal EnableExtensions
title EchoAI Live Demo Launcher
cd /d "%~dp0" || exit /b 1

echo Live demo: configured Groq, Deepgram and LiveKit may incur charges when used.
call "%~dp0Start-EchoAI.bat" --demo-live %*
exit /b %ERRORLEVEL%
