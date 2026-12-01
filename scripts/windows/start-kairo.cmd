@echo off
rem Starts Kairo with the desktop orb. First run: see docs/QUICKSTART-WINDOWS.md
cd /d "%~dp0\..\.."
if not exist desktop\orb\OrbPopup.exe (
  echo Building the orb...
  call desktop\orb\build.cmd || exit /b 1
)
uv run --extra assistant --extra windows kairo assistant run
