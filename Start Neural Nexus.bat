@echo off
rem Start Neural Nexus (web version in Chrome)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_app.ps1" %*
