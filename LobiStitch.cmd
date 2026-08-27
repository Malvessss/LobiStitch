@echo off
setlocal
set "LOBISTITCH_CTD_PYTHON=%~dp0.runtime\python311\python.exe"
set "LOBISTITCH_CTD_REPO=%~dp0.runtime\comic-text-detector"
set "LOBISTITCH_CTD_MODEL=%~dp0.runtime\models\comictextdetector.pt.onnx"
set "LOBISTITCH_CTD_DEVICE=cpu"
set "LOBISTITCH_CTD_INPUT_SIZE=1024"
set "LOBISTITCH_BALLOON_PYTHON=%~dp0.runtime\python311\python.exe"
set "LOBISTITCH_BALLOON_MODEL=%~dp0.runtime\models\manga109-balloon-yolo11n-seg.pt"
set "LOBISTITCH_BALLOON_DEVICE=cpu"
set "LOBISTITCH_BALLOON_INPUT_SIZE=1600"
set "LOBISTITCH_BALLOON_CONFIDENCE=0.25"
python "%~dp0main.py"
exit /b %errorlevel%
