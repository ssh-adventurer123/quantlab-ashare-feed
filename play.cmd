@echo off
setlocal
pushd "%~dp0"
".venv\Scripts\python.exe" -B -m replay
if errorlevel 1 pause
popd
endlocal
