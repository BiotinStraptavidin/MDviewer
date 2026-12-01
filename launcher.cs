// "MD Viewer.exe": a tiny launcher so Windows can list the app by name and icon
// (Open with, default apps, Start menu). It starts mdviewer_app.pyw with Python.
// Rebuild with build-launcher.bat.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("MD Viewer")]
[assembly: AssemblyProduct("MD Viewer")]
[assembly: AssemblyDescription("Live Markdown viewer and editor")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

class Launcher
{
    [STAThread]
    static int Main(string[] args)
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string app = Path.Combine(dir, "mdviewer_app.pyw");
        string pyw = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Python\Launcher\pyw.exe");
        if (!File.Exists(pyw)) pyw = "pyw.exe";  // fall back to PATH

        string arguments = "\"" + app + "\"";
        foreach (string a in args) arguments += " \"" + a.Replace("\"", "") + "\"";
        try
        {
            Process.Start(new ProcessStartInfo(pyw, arguments) { UseShellExecute = false, WorkingDirectory = dir });
            return 0;
        }
        catch (Exception e)
        {
            MessageBox.Show("MD Viewer could not start Python (" + pyw + "):\n\n" + e.Message, "MD Viewer");
            return 1;
        }
    }
}
