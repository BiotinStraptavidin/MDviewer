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
- **Pictures**: figures in a document or a mind map change by themselves when their file is saved again, and Ctrl+V pastes a screenshot (see below).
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
at the end of a line: a colour (red orange yellow green teal blue purple pink grey), `star`, `box=none` (what its box looks like, see
below), `size=1.5`, `width=300`, `folded`, `loose` (not connected), `left` or `right` (side of the middle), `to="Other bubble"` (an
arrow), `at=400,-200` (pinned that far from its parent) and `shift=60,-40` (nudged from its automatic place). The app places all other bubbles itself.

It can do that in five ways. The Layout button switches between them, and the title line of the file says which one it is:

| On the title line | |
|---|---|
| nothing | a mind map: the branches around the title |
| `{orgchart=down}` | an org chart from top to bottom. From the third level on, bubbles hang below each other as a list, and from the second one when the chart would get too wide to read |
| `{orgchart=right}` | an org chart from left to right |
| `{columns}` | the main branches side by side, everything under them from top to bottom, and the title as a heading above. A storyline or a chapter plan reads like a text that way |
| `{rows}` | columns turned: every main branch is a row, with its bubbles next to each other and the rest below those |

`columns=300` makes every column 300 wide, and `width=300` on a main branch only that one. `rows=300` and `width=300` do the same for the
bubbles in a row, with all that is under them.

The boxes have five looks: `round` (as usual), `square`, `outline` (only the edge), `line` (the words stand on a line) and `none` (only
the words). The Boxes button changes the whole map, the box in the toolbar one bubble. `{box=none}` in the file is that bubble alone,
`{boxes=none}` everything under it, and on the title line that is the whole map. `{main=round boxes=none}` on the title line: only the main
branches have a box. A look is only paint: nothing gets another size or place, so you can try them all.

A bubble can also hold a whole text, such as an abstract: `<br>` starts a new line in it and `**bold**` makes a heading. It is then set
like a page: normal letters, from the left, in a box (or a column) that gets wider as the text gets longer.

`- ![Survival](figures/km.png) Fewer patients alive on day 28` is a bubble with a picture on top and words under it. Without the words, the
description stands there.

In the map:

| | |
|---|---|
| Double-click a bubble, or select it and type | write in it (in a long text: where you clicked, or on at the end); Shift+Enter starts a new line |
| Select a bubble | the top bar shows how many words are in it, or under it; of words you mark while writing, only those |
| Right-click | a small ring of icons round the cursor; point at one and it says what it does. On a bubble: a new one under it or next to it, hide or show what is under it, zoom in, colour, remove, arrow, comment. On an empty spot: a new bubble there, a new branch, hide or show everything, the whole map, another layout, undo, find. On an arrow: turn it around or remove it. The menu key opens it at the selected bubble |
| Tab, Enter | new bubble under it, next to it |
| Double-click an empty spot | loose bubble; it can carry a whole map of its own |
| Drag | onto a bubble: under it; onto its top or bottom edge: before or after it; to an empty spot: pinned there |
| Layout | the five layouts as icons; point at one and it says its name. Another layout places everything afresh; choose the old one again and the bubbles you placed by hand are back in their places (until you close the map) |
| Boxes | the looks as icons: round, square, only the edge, on a line, no box, or only the main branches in a box. They stay open, so that you can try them. A bubble with a look of its own keeps it, until you choose the same one once more |
| Drag, in the other four layouts | between two bubbles, onto one, or far away to put it aside; a whole column or row to another place. In a list, more to the right is one level deeper |
| Arrows, Alt+arrows | select the next bubble; move the selected one a place along |
| Ctrl+V | a screenshot or a copied picture: a new bubble under the selected one, or in the bubble you are writing in; lines of text: a bubble for each |
| Handles on the selected bubble | size and width; a picture grows along |
| Toolbar | colour, size, star, what its box looks like (with a switch for everything under it), arrow, comment for the AI, fold, detach, take the picture out, remove |
| Ctrl+M | comment for the AI |
| Scroll, drag, Ctrl+0 | zoom, move, show the whole map |
| Space | zoom in on the selected branch and dim the rest, or fill the window with a picture; Space or Esc goes back |
| F11 | full screen, for showing it to others: a small map gets larger letters |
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
picture Neutrophils: figures/counts.png
EOF
```

In a long text, `change Abstract: two centres > three centres` and `append Abstract: One more sentence.` leave the rest as it is, and the
map marks the new words in green for a while. `words` counts them per branch, `tick` ticks a box.

One command can act on many bubbles (`color level 2 grey`, `fold all`, `star T cells/*`, `color *Ben* green`), and `layout rows` or
`layout org chart down` places the whole map. `box all none` takes all boxes away, `box level 1 square` changes those of the main branches. `undo 3` takes back the last three calls, unless you changed something in between.

A new map is one call as well: `py mindmap.py new "Sepsis" sepsis.map.md`, with its bubbles on the lines below, and `open` as the last
line to show it.

While a map is open in the app, the AI can also use what is on screen: `this` is the bubble you selected (`star this`), `zoom T cells`
fills the window with one branch and dims the rest, `point Lactate` lights a bubble up for a few seconds, `check` tells how large the
map is and whether anything overlaps, and `snapshot` saves a picture of it.

How it works: the local server answers a waiting map the moment its file changes, so a change is on screen in well under a tenth
of a second. The map is drawn on a canvas, and only the part in view, so size is hardly a limit (tried with 10,000 bubbles).
Every change you make is kept as a small action: when the AI saved in the same moment, the map takes the AI's version and does
your action again on top of it. When you are writing in a text that the AI changes at the same time, both changes are kept, and
where they are in the same words, yours. The app and `mindmap.py` take turns with the file through a Windows lock. Lines that nobody
touched are written back exactly as they were.

## Pictures

`![Survival](figures/km.png)` shows a picture from the folder of the document or below it; a name with spaces goes between `< >`, as in
`![](<figures/my figure.png>)`. It works the same in a document and in a bubble of a mind map. Png, jpg, gif, webp, svg, bmp and avif can be
shown; save a tif or a pdf as png first.

When a figure is saved again, from R, Python or Prism for example, the new one is on screen about a second later.

Ctrl+V pastes a screenshot or a copied picture file: in a document at the cursor (in Edit mode), in a mind map as a bubble. It is saved in a
folder `images` next to the document, never over another file. A copied file that is in the folder of the document already is linked where it
is. Undo takes the picture out of the text; the file stays in the folder.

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
