@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动课件一键总结本地工作台 (http://127.0.0.1:8765) ...
python -m app.server --port 8765 --open
pause
