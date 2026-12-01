@echo off
rem Registers MD Viewer as an app for .md files (current user only, no admin needed).
setlocal
set "EXE=%~dp0MD Viewer.exe"
if not exist "%EXE%" call "%~dp0build-launcher.bat"
if not exist "%EXE%" (echo Could not build "MD Viewer.exe". & pause & exit /b 1)
set "ICON=%~dp0mdviewer.ico"
set "CMD=\"%EXE%\" \"%%1\""
set "K=HKCU\Software\Classes"

rem File type that MD Viewer opens
reg add "%K%\mdview.markdown" /ve /d "Markdown document" /f >nul
reg add "%K%\mdview.markdown\DefaultIcon" /ve /d "%ICON%" /f >nul
reg add "%K%\mdview.markdown\shell\open" /v FriendlyAppName /d "MD Viewer" /f >nul
reg add "%K%\mdview.markdown\shell\open\command" /ve /d "%CMD%" /f >nul

rem The app itself, so Open with / Default apps show "MD Viewer" with its icon
reg add "%K%\Applications\MD Viewer.exe" /v FriendlyAppName /d "MD Viewer" /f >nul
reg add "%K%\Applications\MD Viewer.exe\DefaultIcon" /ve /d "%ICON%" /f >nul
reg add "%K%\Applications\MD Viewer.exe\shell\open\command" /ve /d "%CMD%" /f >nul
reg add "HKCU\Software\MDViewer\Capabilities" /v ApplicationName /d "MD Viewer" /f >nul
reg add "HKCU\Software\MDViewer\Capabilities" /v ApplicationDescription /d "Live Markdown viewer and editor" /f >nul
reg add "HKCU\Software\MDViewer\Capabilities" /v ApplicationIcon /d "%ICON%" /f >nul
reg add "HKCU\Software\RegisteredApplications" /v "MD Viewer" /d "Software\MDViewer\Capabilities" /f >nul

for %%e in (.md .markdown) do (
  reg add "%K%\Applications\MD Viewer.exe\SupportedTypes" /v %%e /d "" /f >nul
  reg add "HKCU\Software\MDViewer\Capabilities\FileAssociations" /v %%e /d mdview.markdown /f >nul
  reg add "%K%\%%e\OpenWithProgids" /v mdview.markdown /d "" /f >nul
  reg add "%K%\%%e\OpenWithList\MD Viewer.exe" /f >nul
  reg add "%K%\SystemFileAssociations\%%e\shell\mdview" /ve /d "Open in MD Viewer" /f >nul
  reg add "%K%\SystemFileAssociations\%%e\shell\mdview" /v Icon /d "%ICON%" /f >nul
  reg add "%K%\SystemFileAssociations\%%e\shell\mdview\command" /ve /d "%CMD%" /f >nul
)

rem Start menu shortcut (opens a file picker)
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Programs')+'\MD Viewer.lnk'); $s.TargetPath='%EXE%'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%ICON%'; $s.Save()" >nul
ie4uinit.exe -show >nul 2>&1

echo MD Viewer is registered for .md files and added to the Start menu.
echo.
echo Last step: in the Settings page that opens now, set .md (and .markdown) to MD Viewer.
echo (If you move this folder, run this file again.)
start "" "ms-settings:defaultapps?registeredAppUser=MD Viewer"
pause
