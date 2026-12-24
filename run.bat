@echo off
cd /d "%~dp0"
rem En una copia de trabajo de git (worktree) se usa el entorno de la carpeta principal
set "VENV=.venv"
if not exist .venv\Scripts\python.exe for /f "delims=" %%g in ('git rev-parse --git-common-dir 2^>nul') do if exist "%%g\..\.venv\Scripts\python.exe" set "VENV=%%g\..\.venv"
if not exist "%VENV%\Scripts\pythonw.exe" (
    echo Primero ejecuta install.bat
    pause
    exit /b 1
)
"%VENV%\Scripts\python.exe" tools\ensure_deps.py || (pause & exit /b 1)
rem pythonw = sin ventana de consola. Para ver errores usa: run.bat debug
if /i "%1"=="debug" (
    "%VENV%\Scripts\python.exe" -m a11y
    pause
) else (
    start "" "%VENV%\Scripts\pythonw.exe" -m a11y
)
