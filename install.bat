@echo off
rem Installs Thermal Analysis for PCBs from source into this folder. Run it again after an update.
setlocal
cd /d "%~dp0"
if not exist requirements.txt (echo Unpack the zip first: right-click it, choose Extract All, and run install.bat in the new folder. & goto failed)
where uv >nul 2>nul || call :get uv astral-sh.uv
where uv >nul 2>nul || (echo uv is missing. Install it from https://docs.astral.sh/uv/ then run install.bat again. & goto failed)
where node >nul 2>nul || call :get Node.js OpenJS.NodeJS.LTS
where node >nul 2>nul || (echo Node.js is missing. Install version 22 or newer from https://nodejs.org then run install.bat again. & goto failed)
if not exist .venv\Scripts\python.exe (uv venv --python 3.12 .venv || goto failed)
echo Installing the Python packages, about 4 GB...
uv pip install --python .venv\Scripts\python.exe -r requirements.txt || goto failed
echo Building the interface...
pushd ui
call npm ci || (popd & goto failed)
call npm run build || (popd & goto failed)
popd
echo Running the self-test, one to two minutes...
.venv\Scripts\python.exe shell\main.py --selftest && (echo. & echo Installed. Start the program with run.bat) || (echo. & echo Installed, but a check did not pass. See "Problems with the installation" in README.md.)
if not defined CI pause
exit /b 0
:failed
echo.
echo The installation did not finish. See "If something goes wrong" in INSTRUCTIONS.md.
if not defined CI pause
exit /b 1

:get
if defined CI exit /b 1
echo.
echo This program needs %1, a free tool that is not on this computer yet.
choice /m "Download and install %1 now"
if errorlevel 2 exit /b 1
winget install -e --id %2 --source winget
rem A new tool is only on the PATH of new windows, so read the PATH again.
for /f "delims=" %%p in ('powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine')+';'+[Environment]::GetEnvironmentVariable('Path','User')"') do set "PATH=%PATH%;%%p"
exit /b 0
