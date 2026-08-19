@echo off
setlocal
pushd "%~dp0"

set "LOBISTITCH_PYTHON=%~dp0.runtime\python311\python.exe"
if not exist "%LOBISTITCH_PYTHON%" (
  echo O runtime portatil nao foi encontrado.
  echo Baixe o ZIP da Release ou instale as dependencias descritas no README.md.
  pause
  popd
  exit /b 2
)

rem Portable Beta data is intentionally isolated from SmartStitch's legacy
rem registry settings and %LOCALAPPDATA%\SmartStitch.  Migration is never
rem automatic; projects remain available when the user opens them explicitly.
set "LOBISTITCH_PORTABLE=1"
set "LOBISTITCH_PORTABLE_DATA=%~dp0data"
if not exist "%LOBISTITCH_PORTABLE_DATA%" mkdir "%LOBISTITCH_PORTABLE_DATA%" >nul 2>nul
set "LOCALAPPDATA=%LOBISTITCH_PORTABLE_DATA%\LocalAppData"
if not exist "%LOCALAPPDATA%" mkdir "%LOCALAPPDATA%" >nul 2>nul

set "SMART_STITCH_CTD_PYTHON=%LOBISTITCH_PYTHON%"
set "SMART_STITCH_CTD_REPO=%~dp0.runtime\comic-text-detector"
set "SMART_STITCH_CTD_MODEL=%~dp0.runtime\models\comictextdetector.pt.onnx"
set "SMART_STITCH_CTD_DEVICE=cpu"
set "SMART_STITCH_CTD_INPUT_SIZE=1024"
set "SMART_STITCH_BALLOON_PYTHON=%LOBISTITCH_PYTHON%"
set "SMART_STITCH_BALLOON_MODEL=%~dp0.runtime\models\manga109-balloon-yolo11n-seg.pt"
set "SMART_STITCH_BALLOON_DEVICE=cpu"
set "SMART_STITCH_BALLOON_INPUT_SIZE=1600"
set "SMART_STITCH_BALLOON_CONFIDENCE=0.25"
set "PYTHONNOUSERSITE=1"

if not exist "%SMART_STITCH_CTD_MODEL%" goto missing_models
if not exist "%SMART_STITCH_BALLOON_MODEL%" goto missing_models
goto launch

:missing_models
echo.
echo Os modelos semanticos ainda nao foram configurados.
choice /C SN /N /M "Baixar agora das fontes oficiais? [S/N] "
if errorlevel 2 goto launch
call "%~dp0Configurar detectores.cmd"
if errorlevel 1 (
  echo O LobiStitch sera iniciado com o fallback visual disponivel.
  pause
)

:launch
"%LOBISTITCH_PYTHON%" "%~dp0main.py"
set "LOBISTITCH_EXIT=%errorlevel%"
popd
exit /b %LOBISTITCH_EXIT%
