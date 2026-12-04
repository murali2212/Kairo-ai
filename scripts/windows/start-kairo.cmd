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
rem Kairo's own voice engine (enabled in %USERPROFILE%\.kairo\config.toml)
if exist D:\uv\hf set "HF_HOME=D:\uv\hf"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"
uv run --extra assistant --extra windows --extra voice-engine --extra voice-local --extra speech kairo assistant run
