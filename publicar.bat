@echo off
rem Genera el instalador y publica la version en GitHub. Quien tenga Hiladia instalada vera el aviso al abrirla.
cd /d "%~dp0"
rem En una copia de trabajo de git (worktree) se usa el entorno de la carpeta principal
set "VENV=.venv"
if not exist .venv\Scripts\python.exe for /f "delims=" %%g in ('git rev-parse --git-common-dir 2^>nul') do if exist "%%g\..\.venv\Scripts\python.exe" set "VENV=%%g\..\.venv"
if not exist "%VENV%\Scripts\python.exe" (
    call "%~dp0install.bat" nopause || goto :error
)
"%VENV%\Scripts\python.exe" tools\publish.py --check || goto :error
call "%~dp0build_installer.bat" nopause || goto :error
"%VENV%\Scripts\python.exe" tools\publish.py || goto :error
pause
exit /b 0

:error
echo.
echo No se ha publicado la version. Revisa los mensajes de arriba.
pause
exit /b 1
