@echo off
powershell.exe -NoProfile -File "%~dp0Select-GSM.ps1"
if errorlevel 1 pause
