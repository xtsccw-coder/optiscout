@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"
if "%~1"=="" goto :panel
python -B -X utf8 "%~dp0optiscout.py" %*
set "OPTISCOUT_RC=%ERRORLEVEL%"
exit /b %OPTISCOUT_RC%

:panel
python -B -X utf8 "%~dp0optiscout.py" web
set "OPTISCOUT_RC=%ERRORLEVEL%"
if not "%OPTISCOUT_RC%"=="0" if not defined OPTISCOUT_NO_PAUSE pause
exit /b %OPTISCOUT_RC%
