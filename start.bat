@echo off
rem OCReader 启动脚本（Windows）
setlocal
cd /d "%~dp0"

set "PY=D:\Application\Python\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" run.py %*
if errorlevel 1 pause
