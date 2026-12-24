@echo off
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
    echo Project Python environment .venv is missing.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" backend\scripts\serve_graph_lab.py %*
if errorlevel 1 pause
