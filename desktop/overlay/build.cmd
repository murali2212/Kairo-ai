@echo off
rem Builds KairoOverlay.exe with the compiler built into Windows. Exit the overlay first.
cd /d "%~dp0"
set "NET=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319"
"%NET%\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /warn:4 /win32manifest:app.manifest /r:System.Web.Extensions.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll /out:KairoOverlay.exe KairoOverlay.cs
if errorlevel 1 (echo Build failed.) else (echo Built KairoOverlay.exe)
