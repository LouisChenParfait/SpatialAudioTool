@echo off
chcp 65001 >nul
echo 停止博飞空间音频工作台...
set PORT=8765
set FOUND=0
for /f "tokens=5" %%P in ('netstat -ano ^| findstr "127.0.0.1:%PORT%.*LISTENING"') do (
  echo 停止进程 PID=%%P
  taskkill /PID %%P /F >nul 2>&1
  set FOUND=1
)
if "%FOUND%"=="1" (
  echo 工作台已停止。
) else (
  echo 端口 %PORT% 上没有运行中的工作台服务。
)
pause
