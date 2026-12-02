@echo off
REM 双击启动 TUI 控制台（演示模式，不需要真机）
chcp 65001 >nul
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -m tui --mock %*
pause
