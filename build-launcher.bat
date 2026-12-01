@echo off
rem Builds "MD Viewer.exe" from launcher.cs with the C# compiler that ships with Windows.
"%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /win32icon:"%~dp0mdviewer.ico" /reference:System.Windows.Forms.dll /out:"%~dp0MD Viewer.exe" "%~dp0launcher.cs"
