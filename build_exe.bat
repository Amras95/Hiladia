@echo off
rem Genera dist\AriadnaGuide\AriadnaGuide.exe (no hace falta Python para usar el .exe resultante)
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    call install.bat nopause || goto :error
)
call .venv\Scripts\activate.bat
python tools\ensure_deps.py || goto :error
python -m pip install --upgrade pyinstaller || goto :error

rem Si la app sigue abierta (por ejemplo, en la bandeja del sistema), Windows no deja borrar el .exe anterior
tasklist /fi "imagename eq AriadnaGuide.exe" 2>nul | find /i "AriadnaGuide.exe" >nul && (
    echo Cerrando Ariadna Guide, que sigue abierta...
    taskkill /im AriadnaGuide.exe /f >nul 2>nul
    timeout /t 2 /nobreak >nul
)
if exist dist\AriadnaGuide (
    rmdir /s /q dist\AriadnaGuide 2>nul
    if exist dist\AriadnaGuide (
        echo.
        echo No se puede borrar dist\AriadnaGuide: algun archivo sigue en uso.
        echo Cierra Ariadna Guide ^(icono de la bandeja ^> Salir^) y cualquier explorador abierto en esa carpeta,
        echo y vuelve a ejecutar build_exe.bat.
        goto :error
    )
)

python -m PyInstaller --noconfirm --clean --windowed ^
    --name AriadnaGuide ^
    --icon assets\ariadna_guide.ico ^
    --collect-all rapidocr_onnxruntime ^
    --collect-data wordfreq ^
    --collect-all ctranslate2 ^
    --collect-all sentencepiece ^
    --collect-all windows_capture ^
    --add-data "a11y\translate\argos_index.json;a11y\translate" ^
    --collect-all winocr ^
    --collect-submodules winrt ^
    ariadna_guide.py || goto :error

rem Acceso directo en la carpeta del proyecto
powershell -NoProfile -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%~dp0Ariadna Guide.lnk');" ^
  "$s.TargetPath='%~dp0dist\AriadnaGuide\AriadnaGuide.exe';" ^
  "$s.WorkingDirectory='%~dp0dist\AriadnaGuide';" ^
  "$s.IconLocation='%~dp0assets\ariadna_guide.ico';$s.Save()"

echo.
echo Listo: dist\AriadnaGuide\AriadnaGuide.exe  (y el acceso directo "Ariadna Guide" en esta carpeta)
echo Para llevarlo a otro PC copia la carpeta dist\AriadnaGuide entera
echo o crea un instalador con build_installer.bat.
if /i not "%~1"=="nopause" pause
exit /b 0

:error
echo.
echo Fallo la generacion del ejecutable. Revisa los mensajes de arriba.
if /i not "%~1"=="nopause" pause
exit /b 1
