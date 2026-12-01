@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Building Spatial Audio Tool...
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "SpatialAudioTool" ^
  --icon "assets/appicon.ico" ^
  --add-data "assets/yolov8n.onnx;assets" ^
  --add-data "assets/simhei.ttf;assets" ^
  --add-data "assets/appicon.ico;assets" ^
  --hidden-import onnxruntime ^
  --hidden-import dearpygui ^
  main.py
echo.
if exist "dist\SpatialAudioTool.exe" (
  echo OK: dist\SpatialAudioTool.exe
  dir "dist\SpatialAudioTool.exe"
) else (
  echo BUILD FAILED
)
pause
