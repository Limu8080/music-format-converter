@echo off
chcp 65001 >nul
title MusicFormatConverter

echo ========================================
echo MusicFormatConverter - MIDI转乐谱
echo ========================================
echo.

cd /d "%~dp0MusicFormatConverter\python-backend"

echo [1/2] 检查 Python 依赖...
py -c "import fastapi" 2>nul
if errorlevel 1 (
    echo 正在安装依赖...
    py -m pip install -r requirements.txt
)

echo.
echo [2/2] 启动 FastAPI 后端...
echo 浏览器稍后打开 http://localhost:8001
echo.

start "" http://localhost:8001

py main.py

pause
