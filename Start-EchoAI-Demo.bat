@echo off
setlocal EnableExtensions
call "%~dp0Start-EchoAI.bat" --demo %*
exit /b %ERRORLEVEL%
