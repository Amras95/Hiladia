; Instalador de Hiladia para quien quiera probarla sin instalar Python.
; Se genera con build_installer.bat (que primero crea dist\Hiladia con build_exe.bat).
;
; - Se instala solo para el usuario actual (no pide permisos de administrador):
;   %LOCALAPPDATA%\Programs\Hiladia
; - Accesos directos en el menú Inicio y (opcional) en el escritorio.
; - Desinstalable desde Configuración → Aplicaciones. Los ajustes y traducciones guardadas
;   (%APPDATA%\AriadnaGuide) solo se borran si el usuario lo pide.

Unicode true
SetCompressor /SOLID lzma
ManifestDPIAware true

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!ifndef DIST
  !define DIST "..\dist\Hiladia"
!endif
!ifndef OUTDIR
  !define OUTDIR "..\dist"
!endif

!define APPNAME "Hiladia"
!define EXE "Hiladia.exe"
; Hasta la 0.20.0 se llamaba Ariadna Guide. Las claves del registro y la carpeta de datos conservan ese nombre para
; que instalar esta versión actualice la antigua en vez de dejar dos.
!define OLDNAME "Ariadna Guide"
!define OLDEXE "AriadnaGuide.exe"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\AriadnaGuide"

Name "${APPNAME}"
OutFile "${OUTDIR}\Hiladia-Setup-${VERSION}.exe"
InstallDir "$LOCALAPPDATA\Programs\${APPNAME}"
InstallDirRegKey HKCU "Software\AriadnaGuide" "InstallDir"
RequestExecutionLevel user
BrandingText "${APPNAME} ${VERSION}"

VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=1034 "ProductName" "${APPNAME}"
VIAddVersionKey /LANG=1034 "FileDescription" "Instalador de ${APPNAME}"
VIAddVersionKey /LANG=1034 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=1034 "ProductVersion" "${VERSION}"
VIAddVersionKey /LANG=1034 "LegalCopyright" "Hiladia"

!include "MUI2.nsh"
!include "FileFunc.nsh"

!define MUI_ICON "..\assets\hiladia.ico"
!define MUI_UNICON "..\assets\hiladia.ico"
!define MUI_ABORTWARNING

!define MUI_WELCOMEPAGE_TITLE "Bienvenido a ${APPNAME} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "Hiladia traduce el texto de los juegos en pantalla y puede leerlo en voz alta.$\r$\n$\r$\nEsta es una versión de prueba. Se instalará solo para tu usuario y no necesita permisos de administrador.$\r$\n$\r$\nPulsa Siguiente para continuar."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Abrir ${APPNAME} ahora"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "Spanish"

Var Actualizando      ; "1" si lo ha abierto la propia app para actualizarse (/S /ABRIR)

Function .onInit
  StrCpy $Actualizando ""
  ClearErrors
  ${GetParameters} $0
  ${GetOptions} $0 "/ABRIR" $1
  IfErrors +2
    StrCpy $Actualizando "1"
FunctionEnd

Function .onInstSuccess
  StrCmp $Actualizando "1" 0 +2
    Exec '"$INSTDIR\${EXE}"'
FunctionEnd

Function .onInstFailed
  StrCmp $Actualizando "1" 0 +2
    MessageBox MB_OK|MB_ICONSTOP "No se ha podido actualizar ${APPNAME}. Descarga el instalador y ábrelo a mano."
FunctionEnd

Function CloseRunning
  StrCmp $Actualizando "1" 0 +2
    Sleep 4000         ; que termine de guardar y se cierre sola
  ; Si la app está abierta (p. ej. en la bandeja del sistema) no se pueden sustituir sus archivos
  nsExec::Exec 'taskkill /im ${EXE} /f'
  Pop $0
  nsExec::Exec 'taskkill /im ${OLDEXE} /f'
  Pop $0
  Sleep 800
FunctionEnd

Function un.CloseRunning
  nsExec::Exec 'taskkill /im ${EXE} /f'
  Pop $0
  Sleep 800
FunctionEnd

Section "${APPNAME} (necesario)" SecMain
  SectionIn RO
  Call CloseRunning
  ; Una versión anterior se sustituye entera (evita mezclar archivos viejos y nuevos)
  RMDir /r "$INSTDIR\_internal"
  SetOutPath "$INSTDIR"
  File /r "${DIST}\*.*"
  File "/oname=hiladia.ico" "..\assets\hiladia.ico"

  ; Restos de cuando se llamaba Ariadna Guide
  Delete "$INSTDIR\${OLDEXE}"
  Delete "$INSTDIR\ariadna_guide.ico"
  RMDir /r "$SMPROGRAMS\${OLDNAME}"
  IfFileExists "$DESKTOP\${OLDNAME}.lnk" 0 +3
    Delete "$DESKTOP\${OLDNAME}.lnk"
    CreateShortcut "$DESKTOP\${APPNAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\hiladia.ico"

  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  WriteRegStr HKCU "Software\AriadnaGuide" "InstallDir" "$INSTDIR"

  CreateDirectory "$SMPROGRAMS\${APPNAME}"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\${APPNAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\hiladia.ico"
  CreateShortcut "$SMPROGRAMS\${APPNAME}\Desinstalar ${APPNAME}.lnk" "$INSTDIR\Desinstalar.exe"

  ; Aparece en Configuración → Aplicaciones (para desinstalarla)
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "Hiladia"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\hiladia.ico"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegStr HKCU "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\Desinstalar.exe" /S'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" "$0"
SectionEnd

Section "Acceso directo en el escritorio" SecDesktop
  StrCmp $Actualizando "1" +2      ; al actualizar no se vuelve a crear si se había borrado
  CreateShortcut "$DESKTOP\${APPNAME}.lnk" "$INSTDIR\${EXE}" "" "$INSTDIR\hiladia.ico"
SectionEnd

LangString DESC_Main ${LANG_SPANISH} "La aplicación."
LangString DESC_Desktop ${LANG_SPANISH} "Un icono de Hiladia en el escritorio."
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMain} $(DESC_Main)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} $(DESC_Desktop)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  Call un.CloseRunning
  Delete "$DESKTOP\${APPNAME}.lnk"
  RMDir /r "$SMPROGRAMS\${APPNAME}"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNINST_KEY}"
  DeleteRegKey HKCU "Software\AriadnaGuide"
  IfSilent done
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 \
    "¿Borrar también tus ajustes, glosarios, traducciones guardadas y modelos descargados?$\r$\n$\r$\n(Si vas a volver a instalarla, mejor conservarlos.)" \
    IDNO done
  RMDir /r "$APPDATA\AriadnaGuide"
  done:
SectionEnd
