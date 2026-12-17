@echo off
setlocal
pushd "%~dp0"
".venv\Scripts\python.exe" -X utf8 -B -m replay --assistant
if errorlevel 1 pause
popd
endlocal
