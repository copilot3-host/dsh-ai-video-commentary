@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

where node >nul 2>nul
if errorlevel 1 (
  echo 未找到 Node.js。请先安装 Node.js 22 或 24 后再启动：https://nodejs.org/
  pause
  exit /b 1
)

node scripts\start.mjs
if errorlevel 1 (
  echo.
  echo 工作台启动失败或异常退出，请查看上方错误信息或参考 docs\MIGRATION.md。
  pause
  exit /b 1
)
