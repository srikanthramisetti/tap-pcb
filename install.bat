@echo off
rem Installs Thermal Analysis for PCBs from source into this folder. Run it again after an update.
setlocal
cd /d "%~dp0"
where uv >nul 2>nul || (echo uv is missing. Install it from https://docs.astral.sh/uv/ then open a new window and try again. & goto failed)
where node >nul 2>nul || (echo Node.js is missing. Install version 22 or newer from https://nodejs.org then open a new window and try again. & goto failed)
if not exist .venv\Scripts\python.exe (uv venv --python 3.12 .venv || goto failed)
echo Installing the Python packages, about 4 GB...
uv pip install --python .venv\Scripts\python.exe -r requirements.txt || goto failed
echo Building the interface...
pushd ui
call npm ci || (popd & goto failed)
call npm run build || (popd & goto failed)
popd
echo Running the self-test, one to two minutes...
.venv\Scripts\python.exe shell\main.py --selftest || echo A check did not pass. See "The self-test" in INSTRUCTIONS.md.
echo.
echo Installed. Start the program with run.bat
if not defined CI pause
exit /b 0
:failed
echo.
echo The installation did not finish. See "If something goes wrong" in INSTRUCTIONS.md.
if not defined CI pause
exit /b 1
