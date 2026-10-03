@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\pythonw.exe (
    echo Primero ejecuta install.bat
    pause
    exit /b 1
)
.venv\Scripts\python.exe tools\ensure_deps.py || (pause & exit /b 1)
rem pythonw = sin ventana de consola. Para ver errores usa: run.bat debug
if /i "%1"=="debug" (
    .venv\Scripts\python.exe -m a11y
    pause
) else (
    start "" .venv\Scripts\pythonw.exe -m a11y
)
