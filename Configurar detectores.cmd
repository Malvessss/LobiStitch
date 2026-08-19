@echo off
setlocal
pushd "%~dp0"
set "LOBISTITCH_PYTHON=%~dp0.runtime\python311\python.exe"
if not exist "%LOBISTITCH_PYTHON%" (
  echo Runtime portatil ausente. Baixe o ZIP completo da Release.
  pause
  popd
  exit /b 2
)
"%LOBISTITCH_PYTHON%" "%~dp0tools\bootstrap_semantic.py"
set "LOBISTITCH_EXIT=%errorlevel%"
if not "%LOBISTITCH_EXIT%"=="0" pause
popd
exit /b %LOBISTITCH_EXIT%

