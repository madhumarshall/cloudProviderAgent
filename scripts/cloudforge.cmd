@echo off
rem Run CloudForge with the bundled portable Python (no install needed). Works from cmd and PowerShell.
rem Usage: <repo>\scripts\cloudforge.cmd run "your goal"
set "ROOT=%~dp0.."
if not exist "%ROOT%\.venv\Scripts\python.exe" if not exist "%ROOT%\runtime\python\python.exe" (
  echo CloudForge is not installed yet. 1>&2
  set /p "ANS=Create .venv and install now? [Y/n] "
  if /i "%ANS%"=="n" exit /b 1
  powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\scripts\setup.ps1" -NoTests -NoWizard
  if errorlevel 1 exit /b 1
)
if exist "%ROOT%\.venv\Scripts\python.exe" (
  "%ROOT%\.venv\Scripts\python.exe" -m cloudforge.cli %*
) else (
  "%ROOT%\runtime\python\python.exe" -m cloudforge.cli %*
)
