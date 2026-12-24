@echo off
rem Genera dist\Hiladia\Hiladia.exe (no hace falta Python para usar el .exe resultante)
cd /d "%~dp0"
rem En una copia de trabajo de git (worktree) se usa el entorno de la carpeta principal
set "VENV=.venv"
if not exist .venv\Scripts\python.exe for /f "delims=" %%g in ('git rev-parse --git-common-dir 2^>nul') do if exist "%%g\..\.venv\Scripts\python.exe" set "VENV=%%g\..\.venv"
if not exist "%VENV%\Scripts\python.exe" (
    call "%~dp0install.bat" nopause || goto :error
)
call "%VENV%\Scripts\activate.bat"
python tools\ensure_deps.py || goto :error
python -m pip install --upgrade pyinstaller || goto :error

rem Si la app sigue abierta (por ejemplo, en la bandeja del sistema), Windows no deja borrar el .exe anterior
tasklist /fi "imagename eq Hiladia.exe" 2>nul | find /i "Hiladia.exe" >nul && (
    echo Cerrando Hiladia, que sigue abierta...
    taskkill /im Hiladia.exe /f >nul 2>nul
    timeout /t 2 /nobreak >nul
)
if exist dist\Hiladia (
    rmdir /s /q dist\Hiladia 2>nul
    if exist dist\Hiladia (
        echo.
        echo No se puede borrar dist\Hiladia: algun archivo sigue en uso.
        echo Cierra Hiladia ^(icono de la bandeja ^> Salir^) y cualquier explorador abierto en esa carpeta,
        echo y vuelve a ejecutar build_exe.bat.
        goto :error
    )
)

python -m PyInstaller --noconfirm --clean --windowed ^
    --name Hiladia ^
    --icon assets\hiladia.ico ^
    --collect-all rapidocr_onnxruntime ^
    --collect-data wordfreq ^
    --collect-all ctranslate2 ^
    --collect-all sentencepiece ^
    --collect-all windows_capture ^
    --add-data "a11y\translate\argos_index.json;a11y\translate" ^
    --add-data "a11y\gaze\models;a11y\gaze\models" ^
    --collect-all winocr ^
    --collect-submodules winrt ^
    hiladia.py || goto :error

rem Acceso directo en la carpeta del proyecto
powershell -NoProfile -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%~dp0Hiladia.lnk');" ^
  "$s.TargetPath='%~dp0dist\Hiladia\Hiladia.exe';" ^
  "$s.WorkingDirectory='%~dp0dist\Hiladia';" ^
  "$s.IconLocation='%~dp0assets\hiladia.ico';$s.Save()"

echo.
echo Listo: dist\Hiladia\Hiladia.exe  (y el acceso directo "Hiladia" en esta carpeta)
echo Para llevarlo a otro PC copia la carpeta dist\Hiladia entera
echo o crea un instalador con build_installer.bat.
if /i not "%~1"=="nopause" pause
exit /b 0

:error
echo.
echo Fallo la generacion del ejecutable. Revisa los mensajes de arriba.
if /i not "%~1"=="nopause" pause
exit /b 1
