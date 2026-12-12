@echo off
rem Windows shim: lets you type  premanterminal-performancetest --help  once this folder is on PATH.
where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 "%~dp0premanterminal-performancetest.py" %*
) else (
  python "%~dp0premanterminal-performancetest.py" %*
)
exit /b %ERRORLEVEL%
