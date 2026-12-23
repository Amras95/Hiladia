@echo off
rem Crea dist\Hiladia-Setup-<version>.exe: un instalador para dar a quien vaya a probar la app.
rem Quien lo reciba solo tiene que abrirlo (no necesita Python ni permisos de administrador).
setlocal
cd /d "%~dp0"
rem En una copia de trabajo de git (worktree) se usa el entorno de la carpeta principal
set "VENV=.venv"
if not exist .venv\Scripts\python.exe for /f "delims=" %%g in ('git rev-parse --git-common-dir 2^>nul') do if exist "%%g\..\.venv\Scripts\python.exe" set "VENV=%%g\..\.venv"

echo [1/3] Generando el ejecutable...
call "%~dp0build_exe.bat" nopause || goto :error

for /f "usebackq delims=" %%v in (`call "%VENV%\Scripts\python.exe" -c "import a11y; print(a11y.VERSION)"`) do set VER=%%v
if not defined VER set VER=0.0.0

echo [2/3] Buscando NSIS (el programa que crea el instalador)...
call :find_nsis
if not defined MAKENSIS (
    echo NSIS no esta instalado. Instalandolo con winget ^(solo esta vez^)...
    winget install -e --id NSIS.NSIS --accept-package-agreements --accept-source-agreements
    call :find_nsis
)
if not defined MAKENSIS (
    echo.
    echo No se ha encontrado NSIS. Instalalo desde https://nsis.sourceforge.io/Download
    echo y vuelve a ejecutar build_installer.bat.
    goto :error
)

echo [3/3] Creando el instalador %VER%...
"%MAKENSIS%" /V2 /DVERSION=%VER% installer\Hiladia.nsi || goto :error

echo.
echo Listo: dist\Hiladia-Setup-%VER%.exe
echo Pasaselo a quien lo vaya a probar. Como no esta firmado, Windows puede avisar
echo ("Windows protegio su PC"): hay que pulsar "Mas informacion" ^> "Ejecutar de todas formas".
if /i not "%~1"=="nopause" pause
exit /b 0

:find_nsis
set MAKENSIS=
for %%p in ("%ProgramFiles(x86)%\NSIS\makensis.exe" "%ProgramFiles%\NSIS\makensis.exe") do (
    if exist %%p set "MAKENSIS=%%~p"
)
if not defined MAKENSIS (
    for /f "delims=" %%m in ('where makensis 2^>nul') do if not defined MAKENSIS set "MAKENSIS=%%m"
)
exit /b 0

:error
echo.
echo No se pudo crear el instalador. Revisa los mensajes de arriba.
if /i not "%~1"=="nopause" pause
exit /b 1
