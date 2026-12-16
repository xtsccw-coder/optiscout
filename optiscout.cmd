@echo off
setlocal
set PYTHONUTF8=1
python -B "%~dp0optiscout.py" %*
exit /b %errorlevel%
