@echo off
cd /d "%~dp0"
.venv\Scripts\python.exe -c "" >nul 2>nul
if errorlevel 1 (
  echo Execute instalar.bat primeiro.
  pause
  exit /b 1
)
.venv\Scripts\python.exe app\main.py
if errorlevel 1 pause
