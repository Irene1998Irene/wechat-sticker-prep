@echo off
setlocal
cd /d "%~dp0"
python -B "%~dp0scripts\open_workbench.py"
if errorlevel 1 pause
