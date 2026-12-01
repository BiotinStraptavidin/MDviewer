# MD Viewer

A live Markdown viewer and editor for Windows, made for writing together with an AI.
The AI edits the `.md` file; the viewer shows the formatted text and updates within half a second.

## Features

- **Live reload** with source line numbers next to the formatted text (click a number to copy "line 12").
- **Tabs**, one window for all open files, with its own title bar.
- **Edit mode**: editor and preview side by side, autosave, and a warning when the file changed underneath you.
- **Review mode**: see what changed since your last checkpoint (added text green, removed text red), then mark changes as read or undo them, one at a time or all at once.
- **Notes for the AI**: select words and attach a note; it is saved in the file as `<!-- NOTE FOR AI (about "..."): ... -->`.
- **Outline sidebar** with the word count of each section.
- **Find** (Ctrl+F), word count for the selection, font and text size, light/dark theme, full screen.
- Works offline: the JavaScript libraries are in `vendor/`.

## Requirements

- Windows with Python 3 (developed and tested on Windows 11 with Python 3.13; other versions are untested)
- `pip install pywebview` (and `pip install pillow` only if you want to redraw the icon with `make_icon.py`)

## Install

Run `install-double-click.bat`. It builds `MD Viewer.exe` (a small launcher), registers MD Viewer for `.md`
files for your user account, and adds a Start menu shortcut. Then choose MD Viewer as the default app for `.md` files
in the Settings page that opens. `uninstall-double-click.bat` removes it again.

## Run without installing

```
pyw mdviewer_app.pyw path\to\file.md
```

`mdview-browser.bat` opens the same viewer in a browser tab instead of its own window.

## Files

| File | What it is |
|---|---|
| `mdviewer_app.pyw` | The desktop app: window, tabs, title bar |
| `mdview.py` | The viewer page and its local server (also runs on its own, in a browser) |
| `launcher.cs`, `build-launcher.bat` | Source and build script for `MD Viewer.exe` |
| `make_icon.py` | Draws `mdviewer.ico` |
| `vendor/` | markdown-it, markdown-it-footnote and CodeMirror 5 (MIT licensed) |

Settings and review checkpoints are stored in `%APPDATA%\mdviewer`, not next to your documents.
