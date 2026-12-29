Unicode true
!ifdef CLOUDTV_FAST_COMPRESSION
SetCompressor /SOLID zlib
!else
SetCompressor /SOLID lzma
SetCompressorDictSize 64
!endif

!include "MUI2.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

!ifndef VERSION
  !error "Pass the repository VERSION through build-installer.ps1 or tools/cross_build.py."
!endif
!ifndef STAGE
  !define STAGE "..\dist\Release\CloudTV"
!endif
!ifndef OUT_FILE
  !define OUT_FILE "..\dist\CloudTV-Setup-${VERSION}-x64.exe"
!endif
!ifndef STAGE_SIZE_KB
  !define STAGE_SIZE_KB 0
!endif

!ifndef UNINSTALL_KEY
  !define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\CloudTV"
!endif
!ifndef APP_REG_KEY
  !define APP_REG_KEY "Software\CloudTV"
!endif
!ifndef APP_DISPLAY_NAME
  !define APP_DISPLAY_NAME "CloudTV"
!endif
!ifndef SHORTCUT_NAME
  !define SHORTCUT_NAME "CloudTV"
!endif

Var AppGuard

; Hold the same mutex as the frozen client throughout file replacement.
!macro RequireClosed
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\CloudTV.Windows.main") p.r0 ?e'
  Pop $1
  ${If} $0 == 0
  ${OrIf} $1 == 183
    MessageBox MB_OK|MB_ICONSTOP "请先退出正在运行的 CloudTV 和其他安装程序，再重试。" /SD IDOK
    Abort
  ${EndIf}
  StrCpy $AppGuard $0
!macroend

!macro ReleaseGuard
  System::Call 'kernel32::CloseHandle(p $AppGuard)'
!macroend

!macro ValidateInstallDir
  IfFileExists "$INSTDIR\.cloudtv-install" cloudtv_installdir_registered
  IfFileExists "$INSTDIR\*.*" cloudtv_installdir_conflict cloudtv_installdir_ok
cloudtv_installdir_registered:
  ReadRegStr $0 HKCU "${APP_REG_KEY}" "InstallDir"
  StrCmp "$0" "$INSTDIR" cloudtv_installdir_ok
cloudtv_installdir_conflict:
  MessageBox MB_OK|MB_ICONSTOP "请选择空文件夹，或选择当前账户已有的 CloudTV 安装目录。" /SD IDOK
  Abort
cloudtv_installdir_ok:
!macroend

Name "${APP_DISPLAY_NAME} ${VERSION}"
Caption "安装 ${APP_DISPLAY_NAME} ${VERSION}"
OutFile "${OUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\CloudTV"
InstallDirRegKey HKCU "${APP_REG_KEY}" "InstallDir"
RequestExecutionLevel user

Function .onInit
  GetWinVer $0 Build
  ${IfNot} ${IsNativeAMD64}
  ${OrIfNot} ${AtLeastWin10}
  ${OrIf} $0 < 17763
    MessageBox MB_OK|MB_ICONSTOP "此安装程序需要 Windows 10 1809 或更高版本的 x64 系统。" /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

!define MUI_ABORTWARNING
!define MUI_ICON "..\CloudTv.Desktop\Assets\app.ico"
!define MUI_UNICON "..\CloudTv.Desktop\Assets\app.ico"
Icon "..\CloudTv.Desktop\Assets\app.ico"
UninstallIcon "..\CloudTv.Desktop\Assets\app.ico"
!define MUI_WELCOMEPAGE_TITLE "安装 CloudTV ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "CloudTV 桌面客户端支持查找影片、网盘播放、磁力播放和本地字幕。$\r$\n$\r$\n下一步可以选择安装位置。默认安装到当前用户目录，无需管理员权限。也可以点「浏览」选择其它你有写权限的文件夹。$\r$\n$\r$\n应用数据单独保存，卸载时会保留本机资料和下载的文件。"
!define MUI_DIRECTORYPAGE_TEXT_TOP "请选择 CloudTV 的安装位置。默认是当前用户目录。可点「浏览」选其它位置。卸载时只应移除 CloudTV 自己安装的文件。"
!define MUI_FINISHPAGE_RUN "$INSTDIR\CloudTV.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动 CloudTV"
!define MUI_FINISHPAGE_LINK "项目说明（README）"
!define MUI_FINISHPAGE_LINK_LOCATION "$INSTDIR\README.md"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "..\licenses\LICENSE"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "CloudTV"
VIAddVersionKey "FileDescription" "CloudTV Windows 安装程序"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "CompanyName" "CloudTV contributors"
VIAddVersionKey "LegalCopyright" "GPL-3.0"

Section "CloudTV 主程序" SecCore
  SectionIn RO
  !insertmacro ValidateInstallDir
  !insertmacro RequireClosed
  SetOutPath "$INSTDIR"
  CreateDirectory "$INSTDIR"
  File /r "${STAGE}\*"
  SetOutPath "$INSTDIR"
  File "..\licenses\LICENSE"
  File "..\README.md"
  FileOpen $0 "$INSTDIR\.cloudtv-install" w
  FileWrite $0 "CloudTV ${VERSION}$\r$\n"
  FileClose $0
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  WriteRegStr HKCU "${APP_REG_KEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "${APP_DISPLAY_NAME}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "CloudTV contributors"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\CloudTV.exe,0"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "URLInfoAbout" "https://github.com/BombingSquid/CloudTV"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Comments" "CloudTV for Windows — TMDB 搜索、磁力与网盘播放客户端"
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "EstimatedSize" ${STAGE_SIZE_KB}
  !insertmacro ReleaseGuard
SectionEnd

Section "桌面快捷方式" SecDesktop
  CreateShortcut "$DESKTOP\${SHORTCUT_NAME}.lnk" "$INSTDIR\CloudTV.exe"
SectionEnd

Section "开始菜单快捷方式" SecStartMenu
  CreateDirectory "$SMPROGRAMS\${SHORTCUT_NAME}"
  CreateShortcut "$SMPROGRAMS\${SHORTCUT_NAME}\${SHORTCUT_NAME}.lnk" "$INSTDIR\CloudTV.exe"
  CreateShortcut "$SMPROGRAMS\${SHORTCUT_NAME}\卸载 ${SHORTCUT_NAME}.lnk" "$INSTDIR\Uninstall.exe"
SectionEnd

Section "Uninstall"
  !insertmacro RequireClosed
  ReadRegStr $0 HKCU "${APP_REG_KEY}" "InstallDir"
  StrCmp "$0" "$INSTDIR" 0 invalid_uninstall_dir
  IfFileExists "$INSTDIR\.cloudtv-install" valid_uninstall_dir
invalid_uninstall_dir:
  MessageBox MB_OK|MB_ICONSTOP "无法确认本次安装的位置，已停止卸载。" /SD IDOK
  Abort
valid_uninstall_dir:

  ; Keep %LOCALAPPDATA%\CloudTV\desktop and downloads, even in silent mode.
  Delete "$DESKTOP\${SHORTCUT_NAME}.lnk"
  Delete "$SMPROGRAMS\${SHORTCUT_NAME}\${SHORTCUT_NAME}.lnk"
  Delete "$SMPROGRAMS\${SHORTCUT_NAME}\卸载 ${SHORTCUT_NAME}.lnk"
  RMDir "$SMPROGRAMS\${SHORTCUT_NAME}"

  ; This manifest is generated from the exact publish tree at build time.
  ; Unrelated files added by the user stay in place.
  !include "${REMOVE_FILES}"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\.cloudtv-install"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"

  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  DeleteRegKey HKCU "${APP_REG_KEY}"
  !insertmacro ReleaseGuard
SectionEnd
