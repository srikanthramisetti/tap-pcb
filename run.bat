@echo off
rem Opens Thermal Analysis for PCBs. Run install.bat first.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (echo Run install.bat first. & pause & exit /b 1)
if not exist ui\dist\index.html (echo Run install.bat first. & pause & exit /b 1)
echo Thermal Analysis for PCBs is starting. The first start can take a minute.
echo Keep this window open while you use the program. You can minimize it.
rem python.exe, not pythonw.exe: pythonw did not open on a user's PC, and it hides the reason when a start fails.
.venv\Scripts\python.exe shell\main.py && exit /b 0
echo.
echo The program stopped with an error. See "The program does not open" in README.md.
pause
exit /b 1
