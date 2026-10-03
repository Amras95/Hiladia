@echo off
rem Crea el entorno virtual e instala dependencias (solo hace falta una vez)
cd /d "%~dp0"
where py >nul 2>nul && (set PY=py -3) || (set PY=python)
if not exist .venv (
    echo Creando entorno virtual...
    %PY% -m venv .venv || goto :error
)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt || goto :error
python -m pip install -r requirements-optional.txt
echo ok> .venv\requirements.stamp
echo.
echo Listo. Ejecuta run.bat para abrir la aplicacion, o build_exe.bat para crear el .exe.
if /i not "%1"=="nopause" pause
exit /b 0

:error
echo.
echo Algo fallo durante la instalacion. Necesitas Python 3.11 o 3.12 (python.org).
if /i not "%1"=="nopause" pause
exit /b 1
