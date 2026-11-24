@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Virtual environment .venv tidak ditemukan. Jalankan instalasi terlebih dahulu.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m sortir_foto.app
