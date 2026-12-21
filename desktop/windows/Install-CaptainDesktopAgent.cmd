@echo off
rem Captain desktop agent: double-click to install. No key, no PowerShell commands to type.
rem It sets up a background task for this user and opens a page where you approve this computer.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Register-CaptainDesktopAgent.ps1"
if errorlevel 1 (echo. & echo Installation failed - see the message above. & pause & exit /b 1)
echo.
echo Captain desktop agent installed. Approve the code in the page that opened.
pause
