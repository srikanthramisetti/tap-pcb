@echo off
rem Builds dist\pcbsim\pcbsim.exe. Needs Node.js and the .venv described in README.md.
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (echo Create .venv first, see README.md & exit /b 1)
pushd ui
call npm ci || (popd & exit /b 1)
call npm run build || (popd & exit /b 1)
popd
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean pcbsim.spec || exit /b 1
echo Running the built-in validation suite...
start /wait "" dist\pcbsim\pcbsim.exe --selftest
set RESULT=%ERRORLEVEL%
type "%APPDATA%\PCBThermalSim\selftest.txt"
if not "%RESULT%"=="0" (echo SELFTEST FAILED & exit /b %RESULT%)
echo Built dist\pcbsim\pcbsim.exe
