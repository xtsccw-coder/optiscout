@echo off
setlocal DisableDelayedExpansion
set "PYTHONUTF8=1"
chcp 65001 >nul 2>nul
if "%~1"=="" goto :open_web
python -B -X utf8 "%~dp0optiscout.py" %* --open
set "OPTISCOUT_RC=%ERRORLEVEL%"
goto :done
:open_web
python -B -X utf8 "%~dp0optiscout.py" web
set "OPTISCOUT_RC=%ERRORLEVEL%"
:done
if not "%OPTISCOUT_RC%"=="0" echo.
if not "%OPTISCOUT_RC%"=="0" echo [提示] 侦察未完成（退出码 %OPTISCOUT_RC%），可复制上方续跑命令继续。
if not defined OPTISCOUT_NO_PAUSE pause
exit /b %OPTISCOUT_RC%
