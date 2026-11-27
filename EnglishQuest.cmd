@echo off
cd /d "%~dp0"
runtime\python.exe -B server.py
if errorlevel 1 pause

