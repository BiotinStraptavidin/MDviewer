@echo off
rem Removes what install-double-click.bat added.
set "K=HKCU\Software\Classes"
reg delete "%K%\mdview.markdown" /f >nul 2>&1
reg delete "%K%\Applications\MD Viewer.exe" /f >nul 2>&1
reg delete "HKCU\Software\MDViewer" /f >nul 2>&1
reg delete "HKCU\Software\RegisteredApplications" /v "MD Viewer" /f >nul 2>&1
for %%e in (.md .markdown) do (
  reg delete "%K%\%%e\OpenWithProgids" /v mdview.markdown /f >nul 2>&1
  reg delete "%K%\%%e\OpenWithList\MD Viewer.exe" /f >nul 2>&1
  reg delete "%K%\SystemFileAssociations\%%e\shell\mdview" /f >nul 2>&1
)
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\MD Viewer.lnk" >nul 2>&1
echo MD Viewer registration removed. Pick another default app for .md files if needed.
pause
