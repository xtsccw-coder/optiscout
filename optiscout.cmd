@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"
python -B -X utf8 "%~dp0optiscout.py" %*
set "OPTISCOUT_RC=%ERRORLEVEL%"
exit /b %OPTISCOUT_RC%
