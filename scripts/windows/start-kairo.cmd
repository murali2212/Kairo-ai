@echo off
rem Starts Kairo with the desktop orb and the screen overlay. First run: see docs\QUICKSTART-WINDOWS.md
cd /d "%~dp0\..\.."
if not exist desktop\orb\OrbPopup.exe (
  echo Building the orb...
  call desktop\orb\build.cmd || exit /b 1
)
if not exist desktop\overlay\KairoOverlay.exe (
  echo Building the screen overlay...
  call desktop\overlay\build.cmd || exit /b 1
)
uv run --extra assistant --extra windows kairo assistant run
