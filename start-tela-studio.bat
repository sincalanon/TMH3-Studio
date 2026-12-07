@echo off
chcp 65001 >nul
set ELECTRON_RUN_AS_NODE=
cd /d "%~dp0"
rem 新目录结构：后端在 backend\，引导脚本负责找 Python、装依赖、拉起 MCP 桥接
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0backend\scripts\bootstrap.ps1"
pause
