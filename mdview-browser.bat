@echo off
python "%~dp0mdview.py" %*
if errorlevel 1 pause
