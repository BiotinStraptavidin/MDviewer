@echo off
rem Opens a Markdown file in the MD Viewer app window (drag a file onto this, or use Open with).
rem The old browser version is mdview-browser.bat.
start "" pyw "%~dp0mdviewer_app.pyw" %*
