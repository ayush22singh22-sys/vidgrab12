; One click: no questions, no admin rights. Installs for the current user and starts VidGrab.
Unicode true
!include MUI2.nsh
!include x64.nsh

!ifndef VERSION
  !define VERSION "0.0.0"
!endif
!define REG "Software\Microsoft\Windows\CurrentVersion\Uninstall\VidGrab"

Name "VidGrab"
BrandingText "VidGrab ${VERSION}"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\VidGrab"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 64
AutoCloseWindow true
ShowInstDetails nevershow

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "VidGrab"
VIAddVersionKey "FileDescription" "VidGrab Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "Ayush Rajput"

!define MUI_ICON "${ROOT}/vidgrab.ico"
!define MUI_UNICON "${ROOT}/vidgrab.ico"
!define MUI_INSTFILESPAGE_FINISHHEADER_TEXT "Done"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; A running VidGrab.exe cannot be opened for writing
!macro WaitUntilClosed
  retry:
  IfFileExists "$INSTDIR\VidGrab.exe" 0 closed
  ClearErrors
  FileOpen $0 "$INSTDIR\VidGrab.exe" a
  IfErrors 0 free
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "VidGrab is open. Close it, then click Retry." /SD IDCANCEL IDRETRY retry
    SetErrorLevel 1
    Quit
  free:
  FileClose $0
  closed:
!macroend

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "VidGrab needs 64-bit Windows 10 or 11." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section
  !insertmacro WaitUntilClosed
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\runtime"
  SetOutPath "$INSTDIR"
  File /r "${STAGE}/*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  CreateShortcut "$SMPROGRAMS\VidGrab.lnk" "$INSTDIR\VidGrab.exe"
  CreateShortcut "$DESKTOP\VidGrab.lnk" "$INSTDIR\VidGrab.exe"

  WriteRegStr HKCU "${REG}" "DisplayName" "VidGrab"
  WriteRegStr HKCU "${REG}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${REG}" "Publisher" "Ayush Rajput"
  WriteRegStr HKCU "${REG}" "DisplayIcon" "$INSTDIR\VidGrab.exe"
  WriteRegStr HKCU "${REG}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${REG}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${REG}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${REG}" "NoModify" 1
  WriteRegDWORD HKCU "${REG}" "NoRepair" 1
  WriteRegDWORD HKCU "${REG}" "EstimatedSize" ${SIZE_KB}

  IfSilent +2
    Exec '"$INSTDIR\VidGrab.exe"'
SectionEnd

Section "Uninstall"
  !insertmacro WaitUntilClosed
  Delete "$SMPROGRAMS\VidGrab.lnk"
  Delete "$DESKTOP\VidGrab.lnk"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\runtime"
  Delete "$INSTDIR\VidGrab.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  RMDir /r "$LOCALAPPDATA\VidGrab"      ; settings, log and yt-dlp updates; never the downloads
  DeleteRegKey HKCU "${REG}"
SectionEnd
