@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   启动 A 股数据看板  https://127.0.0.1:8848
echo   停止服务：在这个窗口按 Ctrl+C
echo ============================================
python -m app.server
pause
