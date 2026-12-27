Unicode true
SetCompressor /SOLID lzma
SetCompressorDictSize 64

!include "MUI2.nsh"

!ifndef VERSION
  !define VERSION "0.7.0"
!endif
!ifndef STAGE
  !define STAGE "..\dist\CloudTv-win-x64"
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

; The marker lets upgrade/uninstall distinguish a dedicated CloudTV folder
; from a user-selected shared folder. Older installs lack it; their
; CloudTv.exe is accepted as proof of ownership.
!macro StopRunningCloudTV
  ; Try a normal close first (the app still has ~1s to flush state), then
  ; make sure old versions / stuck windows cannot keep files locked.
  nsExec::ExecToStack '"$SYSDIR\taskkill.exe" /IM CloudTv.exe /T'
  Pop $0
  Pop $1
  Sleep 1500
  nsExec::ExecToStack '"$SYSDIR\taskkill.exe" /IM CloudTv.exe /T /F'
  Pop $0
  Pop $1
  Sleep 400
!macroend

!macro ValidateInstallDir
  IfFileExists "$INSTDIR\.cloudtv-install" cloudtv_installdir_ok
  IfFileExists "$INSTDIR\CloudTv.exe" cloudtv_installdir_ok
  IfFileExists "$INSTDIR\*.*" cloudtv_installdir_conflict cloudtv_installdir_ok
cloudtv_installdir_conflict:
  MessageBox MB_OK|MB_ICONSTOP "所选安装文件夹不是空的，也没有已有的 CloudTV 安装。$\r$\n$\r$\n$INSTDIR$\r$\n$\r$\n为避免卸载时误删其他文件，请选择一个空文件夹或单独的 CloudTV 子文件夹。" /SD IDOK
  Abort
cloudtv_installdir_ok:
!macroend

Name "${APP_DISPLAY_NAME} ${VERSION}"
Caption "安装 ${APP_DISPLAY_NAME} ${VERSION}"
OutFile "${OUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\CloudTV"
InstallDirRegKey HKCU "${APP_REG_KEY}" "InstallDir"
RequestExecutionLevel user

!define MUI_ABORTWARNING
!define MUI_ICON "..\CloudTv.Desktop\Assets\app.ico"
!define MUI_UNICON "..\CloudTv.Desktop\Assets\app.ico"
Icon "..\CloudTv.Desktop\Assets\app.ico"
UninstallIcon "..\CloudTv.Desktop\Assets\app.ico"
!define MUI_WELCOMEPAGE_TITLE "安装 CloudTV ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "CloudTV for Windows 是一款 TMDB 搜索、磁力 P2P 流媒体、夸克 / 百度网盘播放客户端。$\r$\n$\r$\n下一步可以选择安装位置。默认安装到当前用户目录，无需管理员权限；也可以点「浏览」选择其它你有写权限的文件夹。$\r$\n$\r$\n安装不会删除已有的登录会话、收藏、历史和设置。"
!define MUI_DIRECTORYPAGE_TEXT_TOP "请选择 CloudTV 的安装位置。默认是当前用户目录；可点「浏览」选其它位置。卸载时只应移除 CloudTV 自己安装的文件。"
!define MUI_FINISHPAGE_RUN "$INSTDIR\CloudTv.exe"
!define MUI_FINISHPAGE_RUN_TEXT "启动 CloudTV"
!define MUI_FINISHPAGE_LINK "项目说明（README）"
!define MUI_FINISHPAGE_LINK_LOCATION "$INSTDIR\README.md"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "..\..\LICENSE"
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
VIAddVersionKey "FileVersion" "${VERSION}.0"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "CompanyName" "CloudTV contributors"
VIAddVersionKey "LegalCopyright" "GPL-3.0"

Section "CloudTV 主程序" SecCore
  SectionIn RO
  !insertmacro ValidateInstallDir
  !insertmacro StopRunningCloudTV
  SetOutPath "$INSTDIR"
  CreateDirectory "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  WriteRegStr HKCU "${APP_REG_KEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "${APP_DISPLAY_NAME}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "CloudTV contributors"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\CloudTv.exe,0"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "URLInfoAbout" "https://github.com/BombingSquid/CloudTV"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Comments" "CloudTV for Windows — TMDB 搜索、磁力与网盘播放客户端"
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "EstimatedSize" ${STAGE_SIZE_KB}
SectionEnd

Section "桌面快捷方式" SecDesktop
  CreateShortcut "$DESKTOP\${SHORTCUT_NAME}.lnk" "$INSTDIR\CloudTv.exe"
SectionEnd

Section "开始菜单快捷方式" SecStartMenu
  CreateDirectory "$SMPROGRAMS\${SHORTCUT_NAME}"
  CreateShortcut "$SMPROGRAMS\${SHORTCUT_NAME}\${SHORTCUT_NAME}.lnk" "$INSTDIR\CloudTv.exe"
  CreateShortcut "$SMPROGRAMS\${SHORTCUT_NAME}\卸载 ${SHORTCUT_NAME}.lnk" "$INSTDIR\Uninstall.exe"
SectionEnd

Section "复制程序文件" SecFiles
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r "${STAGE}\*.*"
  File "..\..\LICENSE"
  File "..\README.md"
  FileOpen $0 "$INSTDIR\.cloudtv-install" w
  FileWrite $0 "CloudTV ${VERSION}$\r$\n"
  FileClose $0
SectionEnd

Section "Uninstall"
  !insertmacro StopRunningCloudTV

  ; Interactive uninstall offers to remove the per-user data root. Silent
  ; uninstall (/S) keeps it, matching the historical "uninstall is safe" behavior.
  IfSilent cloudtv_un_skip_userdata
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "是否同时删除 CloudTV 的本机用户数据？$\r$\n$\r$\n选择「是」会删除收藏、播放历史、设置、网盘登录会话、缓存和日志：$\r$\n$LOCALAPPDATA\CloudTV$\r$\n$\r$\n选择「否」会保留这些数据，重新安装后可继续使用。" IDNO cloudtv_un_skip_userdata
  RMDir /r "$LOCALAPPDATA\CloudTV"
  IfFileExists "$LOCALAPPDATA\CloudTV\*.*" cloudtv_un_retry_userdata cloudtv_un_skip_userdata
cloudtv_un_retry_userdata:
  ; WebView2 child processes can take a moment to release their data dir.
  Sleep 900
  RMDir /r "$LOCALAPPDATA\CloudTV"
cloudtv_un_skip_userdata:

  Delete "$DESKTOP\${SHORTCUT_NAME}.lnk"
  Delete "$SMPROGRAMS\${SHORTCUT_NAME}\${SHORTCUT_NAME}.lnk"
  Delete "$SMPROGRAMS\${SHORTCUT_NAME}\卸载 ${SHORTCUT_NAME}.lnk"
  RMDir "$SMPROGRAMS\${SHORTCUT_NAME}"

  ; Only recursively remove a folder that we installed into (marker or the
  ; older installer's CloudTv.exe). Never wipe an arbitrary user directory.
  IfFileExists "$INSTDIR\.cloudtv-install" cloudtv_un_remove_installdir
  IfFileExists "$INSTDIR\CloudTv.exe" cloudtv_un_remove_installdir
  Goto cloudtv_un_after_installdir
cloudtv_un_remove_installdir:
  RMDir /r "$INSTDIR"
cloudtv_un_after_installdir:

  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  DeleteRegKey HKCU "${APP_REG_KEY}"
SectionEnd
