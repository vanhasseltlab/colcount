@echo off
rem Launcher for the lab PC (build plan 10.2): start colcount in full screen.
rem The desktop shortcut made by install_shortcut.ps1 points here.
setlocal
cd /d "%~dp0.."
uv run colcount gui --fullscreen %*
if errorlevel 1 (
  echo.
  echo colcount stopped with an error. Crash logs are in the "logs" folder of
  echo your data root ^(see Service -^> Paths in the app, or settings.toml^).
  pause
)
endlocal
