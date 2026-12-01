@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=C:\Users\Administrator\AppData\Local\Programs\Python\Python310\python.exe
if not exist "%PY%" set PY=py -3.10
start "" http://127.0.0.1:8765
"%PY%" webui\server.py
pause
