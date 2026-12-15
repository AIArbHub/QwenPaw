@echo off
REM Double-click launcher for start-dev.ps1 (bypasses execution policy).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-dev.ps1" %*
