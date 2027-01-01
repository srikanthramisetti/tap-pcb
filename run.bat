@echo off
rem Opens Thermal Analysis for PCBs. Run install.bat first.
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (echo Run install.bat first. & pause & exit /b 1)
if not exist ui\dist\index.html (echo Run install.bat first. & pause & exit /b 1)
start "" .venv\Scripts\pythonw.exe shell\main.py
