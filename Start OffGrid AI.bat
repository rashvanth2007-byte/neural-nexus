@echo off
rem Start OffGrid AI (web version in Chrome)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_app.ps1" %*
