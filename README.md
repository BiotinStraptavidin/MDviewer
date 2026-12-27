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
- **Mind maps**: a file called `something.map.md` opens as a map that you and the AI change at the same time (see below).
- **Find** (Ctrl+F), word count for the selection, font and text size, light/dark theme, full screen.
- Works offline: the JavaScript libraries are in `vendor/`.

## Mind maps

A map is still a Markdown file, with one line per bubble. "New mind map" (Ctrl+N) makes one, or let the AI do it.

```markdown
# Immunosuppression in sepsis
- Neutrophils {green size=1.5}
  - Less killing
- Glutamine {to="Neutrophils"} <!-- NOTE FOR AI: is this right? -->
- An idea without a place yet {loose}
```

The title is the bubble in the middle, and a bubble hangs under the line it is indented under. Options go in one `{...}` block
at the end of a line: a colour (red orange yellow green teal blue purple pink grey), `star`, `size=1.5`, `width=300`, `folded`,
`loose` (not connected), `left` or `right` (side of the middle), `to="Other bubble"` (an arrow), `at=400,-200` (pinned that far
from its parent) and `shift=60,-40` (nudged from its automatic place). The app places all other bubbles itself.

It can do that in two ways. Normally the branches go around the title. With `{columns}` on the title line (the Columns button) the
main branches stand side by side in the order of the file, with everything under them from top to bottom and the title as a heading
above, so a storyline or a chapter plan reads like a text: left to right, then down. `columns=300` makes every column 300 wide,
`width=300` on a main branch only that one.

In the map:

| | |
|---|---|
| Double-click a bubble, or select it and type | write in it |
| Tab, Enter | new bubble under it, next to it |
| Double-click an empty spot | loose bubble; it can carry a whole map of its own |
| Drag | onto a bubble: under it; onto its top or bottom edge: before or after it; to an empty spot: pinned there |
| Columns | main branches side by side, or around the title again; bubbles you placed by hand go back in line (Ctrl+Z undoes it) |
| Drag, in columns | a whole column to another place in the row; a bubble between two others (more to the right: one level deeper), or out of the columns to put it aside |
| Alt+arrows | move the selected bubble up or down, or its column left or right |
| Handles on the selected bubble | size and width |
| Toolbar | colour, size, star, arrow, comment for the AI, fold, detach, remove |
| Ctrl+M | comment for the AI |
| Scroll, drag, Ctrl+0 | zoom, move, show the whole map |
| Ctrl+Z, Ctrl+Y | undo and redo, also of what the AI did |
| Ctrl+click on a link | opens it; `[Monocytes](monocytes.map.md)` leads to another map |

For the AI, `mindmap.py` changes a map in one short call, without reading or rewriting the file. It answers with what was done,
what the user changed since the last call, and the comments that are waiting. `py mindmap.py help` lists all commands.

```
py mindmap.py ideas.map.md <<'EOF'
add T cells: Exhaustion | Apoptosis {star}
move Monocytes > Innate immunity
size Neutrophils bigger
link Glutamine > Neutrophils
EOF
```

One command can act on many bubbles (`color level 2 grey`, `fold all`, `star T cells/*`), and `layout columns` or `layout map` places
the whole map. While a map is open in the app, `check` tells how large it is and whether anything overlaps, and `snapshot` saves a
picture of it.

How it works: the local server answers a waiting map the moment its file changes, so a change is on screen in well under a tenth
of a second. The map is drawn on a canvas, and only the part in view, so size is hardly a limit (tried with 10,000 bubbles).
Every change you make is kept as a small action: when the AI saved in the same moment, the map takes the AI's version and does
your action again on top of it. The app and `mindmap.py` take turns with the file through a Windows lock. Lines that nobody
touched are written back exactly as they were.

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
| `mapview.html` | The mind map page |
| `mindmap.py` | The mind map format, and the command line for the AI |
| `launcher.cs`, `build-launcher.bat` | Source and build script for `MD Viewer.exe` |
| `make_icon.py` | Draws `mdviewer.ico` |
| `vendor/` | markdown-it, markdown-it-footnote and CodeMirror 5 (MIT licensed) |

Settings, review checkpoints and the copies `mindmap.py` needs for undo are stored in `%APPDATA%\mdviewer`, not next to your documents.
