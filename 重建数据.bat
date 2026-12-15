@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在用本地原始数据重建：质量校验 -^> 特征工程 -^> 分析 -^> 建模
echo （不联网，约 3-5 分钟）
python -m src.pipeline --skip-crawl
pause
