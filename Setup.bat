@echo off
rem Neural Nexus - one-time setup. Needs internet once; afterwards the app runs offline.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1" %*
pause
