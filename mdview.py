#!/usr/bin/env python3
"""mdview - live Markdown viewer with source line numbers.

Usage:
    python mdview.py [file.md] [--port N] [--no-browser]

With no file given, a file picker opens. The page re-renders within half a
second of the file changing on disk, keeps your scroll position, and marks
what changed. The viewer stops by itself a few seconds after you close its
browser tab (or press Ctrl+C in the console).
"""
import argparse
import codecs
import hashlib
import json
import mimetypes
import socket
import os
import re
import sys
import threading
import time
import webbrowser
from urllib.request import urlopen
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit       # not urlparse: that one cuts a file name at a ;

from mindmap import PICTURES, is_map, only_one, picture

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR_DIR = os.path.join(HERE, "vendor")
MAP_PAGE = os.path.join(HERE, "mapview.html")  # the page for mind maps (something.map.md)
VENDOR_CDN = {
    "markdown-it.min.js": "https://cdn.jsdelivr.net/npm/markdown-it@14/dist/markdown-it.min.js",
    "markdown-it-footnote.min.js": "https://cdn.jsdelivr.net/npm/markdown-it-footnote@4/dist/markdown-it-footnote.min.js",
    "codemirror.min.js": "https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.16/codemirror.min.js",
    "codemirror.min.css": "https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.16/codemirror.min.css",
    "markdown.min.js": "https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.16/mode/markdown/markdown.min.js",
    "continuelist.min.js": "https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.16/addon/edit/continuelist.min.js",
    "searchcursor.min.js": "https://cdnjs.cloudflare.com/ajax/libs/codemirror/5.65.16/addon/search/searchcursor.min.js",
}

SETTINGS_FILE = os.environ.get("MDVIEWER_SETTINGS") or os.path.join(
    os.environ.get("APPDATA") or os.path.expanduser("~"), "mdviewer", "settings.json")
_settings_lock = threading.Lock()


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def update_settings(changes):
    with _settings_lock:
        data = load_settings()
        data.update(changes)
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, SETTINGS_FILE)


def checkpoint_file(md_path):
    """Where the review checkpoint of a Markdown file is kept: with the settings, not next to the file."""
    key = hashlib.sha1(os.path.normcase(os.path.abspath(md_path)).encode("utf-8")).hexdigest()[:24]
    return os.path.join(os.path.dirname(SETTINGS_FILE), "checkpoints", key + ".md")


def vendor_file(name):
    """Local copy of a library, downloaded once if missing."""
    path = os.path.join(VENDOR_DIR, name)
    if not os.path.isfile(path) and name in VENDOR_CDN:
        try:
            with urlopen(VENDOR_CDN[name], timeout=15) as r:
                data = r.read()
            os.makedirs(VENDOR_DIR, exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        except OSError:
            return None
    return path if os.path.isfile(path) else None


def picture_kind(data):
    """The ending for a picture, told by its first bytes. None: not a picture that the pages can show."""
    for start, ending in ((b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"GIF87a", ".gif"), (b"GIF89a", ".gif")):
        if data.startswith(start):
            return ending
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return ".avif"
    if data[:2] == b"BM" and data[6:10] == bytes(4):
        return ".bmp"
    if re.match(rb"(\xef\xbb\xbf)?\s*<(\?xml|!--|!doctype svg|svg)", data[:200], re.I) and b"<svg" in data[:20000]:
        return ".svg"
    return None


def already_there(folder, name, size, changed):
    """Where a file with this name, size and time is, in this folder or below it: a picture that is copied in Explorer may be next
    to the document already, and then it is that file that has to be shown. Looks at the lists of files only, never into them."""
    end, todo = time.monotonic() + 0.4, [(folder, "")]
    for here, path in todo:  # the list grows while we walk through it: nearest folders first
        try:
            with os.scandir(here) as files:
                for f in files:
                    if f.is_dir(follow_symlinks=False):
                        if f.name[0] not in ".$" and f.name != "node_modules":
                            todo.append((f.path, path + f.name + "/"))
                    elif f.name.lower() == name.lower() and f.stat().st_size == size and abs(f.stat().st_mtime * 1000 - changed) < 2000:
                        return path + f.name
        except OSError:
            continue
        if time.monotonic() > end:
            break
    return None


def keep_picture(folder, name, ending, data, numbered):
    """Write a pasted picture to a file of its own; returns its name. Never over another file; the same picture twice is one file."""
    try:
        os.mkdir(folder)
    except FileExistsError:
        pass
    for n in range(1, 100000):
        file = f"{name}-{n}{ending}" if numbered or n > 1 else name + ending
        full = os.path.join(folder, file)
        try:
            f = open(full, "xb")
        except FileExistsError:
            if os.path.isfile(full) and os.path.getsize(full) == len(data):
                with open(full, "rb") as old:
                    if old.read() == data:
                        return file
            continue
        try:
            with f:
                f.write(data)
        except OSError:  # the disk is full
            os.remove(full)
            raise
        return file
    raise OSError("too many pictures")


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>mdview</title>
<style>
:root{
  --bg:#fbfaf7; --fg:#1f2328; --muted:#7d828b; --faint:#e3e0d9; --gutter:#aeaaa1;
  --accent:#2f6feb; --code-bg:#f1efe9; --flash:rgba(255,190,0,.30); --bar:#f4f2ed;
  --chg:#e0a100; --fs:18px; --font:Georgia,serif; color-scheme:light;
}
@media (prefers-color-scheme: dark){
  :root:not([data-theme=light]){ --bg:#16181c; --fg:#e4e2dd; --muted:#8b9099; --faint:#2c2f36; --gutter:#5c616b;
         --accent:#6ea8fe; --code-bg:#1f2228; --flash:rgba(255,190,0,.20); --bar:#1b1e23; --chg:#d29922; color-scheme:dark; }
}
:root[data-theme=dark]{ --bg:#16181c; --fg:#e4e2dd; --muted:#8b9099; --faint:#2c2f36; --gutter:#5c616b;
         --accent:#6ea8fe; --code-bg:#1f2228; --flash:rgba(255,190,0,.20); --bar:#1b1e23; --chg:#d29922; color-scheme:dark; }
*{box-sizing:border-box}
html,body{background:var(--bg)}
body{margin:0;color:var(--fg);font:var(--fs)/1.65 var(--font)}
#top{position:sticky;top:0;z-index:5}
/* review mode */
#rvbar{display:flex;align-items:center;gap:8px;padding:5px 16px;background:var(--bar);border-bottom:1px solid var(--faint);
  font:13px/1.4 system-ui,"Segoe UI",sans-serif;color:var(--muted)}
#rvinfo{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#rvbar button{font:inherit;color:var(--fg);background:transparent;border:1px solid var(--faint);border-radius:6px;padding:2px 9px;cursor:pointer;white-space:nowrap}
#rvbar button:hover{border-color:var(--gutter)}
#rvbar button:disabled{opacity:.45;cursor:default}
#doc del.rv-del{color:color-mix(in srgb, #f0453a 82%, var(--fg));background:rgba(248,81,73,.14);text-decoration:line-through;border-radius:2px;margin-right:.15em}
#doc .rv-old{color:color-mix(in srgb, #f0453a 82%, var(--fg));background:rgba(248,81,73,.10);text-decoration:line-through}
#doc .rv-old *{color:inherit}
::highlight(rv-ins){background-color:rgba(46,160,67,.28)}
.rvb{position:absolute;left:62px;width:3px;border-radius:2px;background:#2da44e}
.rvb.del{background:#cf222e}
.rvb.mod{background:var(--accent)}
.rv-undo{position:absolute;left:2px;width:18px;height:18px;padding:0;border:0;border-radius:4px;background:none;color:var(--gutter);cursor:pointer;
  display:flex;align-items:center;justify-content:center}
.rv-undo:hover{color:var(--fg);background:var(--faint)}
@media (max-width:600px){ .rvb{left:46px} #rvbar{padding:5px 8px} }
header{display:flex;align-items:center;gap:10px;padding:7px 16px;
  background:var(--bar);border-bottom:1px solid var(--faint);font:13px/1.4 system-ui,"Segoe UI",sans-serif;color:var(--muted)}
header .name{color:var(--fg);font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
header .info{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dot{width:8px;height:8px;border-radius:50%;background:#2da44e;flex:none;transition:transform .2s}
.dot.off{background:#cf222e}
.dot.hit{transform:scale(1.8)}
.spacer{flex:1}
header button,header select{font:inherit;color:var(--fg);background:transparent;border:1px solid var(--faint);border-radius:6px;
  padding:2px 9px;cursor:pointer;white-space:nowrap}
header button:hover{border-color:var(--gutter)}
header button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:#fff}
main{position:relative;max-width:840px;margin:0 auto;padding:28px 24px 45vh 80px}
#gutter{position:absolute;left:0;top:0;width:64px;height:100%}
.ln{position:absolute;left:0;width:60px;height:16px;padding-right:12px;display:flex;align-items:center;justify-content:flex-end;
  font:12px/1 ui-monospace,Consolas,monospace;color:var(--gutter);cursor:pointer;user-select:none}
.ln:hover{color:var(--accent)}
.ln.cur{color:var(--accent);font-weight:700}
#caret{position:absolute;width:2px;margin-left:-1px;border-radius:1px;background:var(--accent);pointer-events:none;animation:blink 1.06s steps(1) infinite}
@keyframes blink{50%{opacity:0}}
.bar{position:absolute;left:62px;width:3px;border-radius:2px;background:var(--chg)}
.changed{animation:flash 2.4s ease-out}
#doc img.fresh{animation:ring 2.4s ease-out}
@keyframes ring{from{box-shadow:0 0 0 5px var(--chg)} to{box-shadow:0 0 0 5px transparent}}
@keyframes flash{from{background:var(--flash)}to{background:transparent}}
.missing{color:var(--muted);font-style:italic}

/* document */
#doc h1,#doc h2,#doc h3,#doc h4,#doc h5,#doc h6{line-height:1.25;margin:1.4em 0 .5em;font-weight:700}
#doc h1{font-size:1.9em} #doc h2{font-size:1.45em} #doc h3{font-size:1.2em} #doc h4,#doc h5,#doc h6{font-size:1em}
#doc > :first-child{margin-top:0}
#doc p,#doc ul,#doc ol,#doc blockquote,#doc pre,#doc table{margin:0 0 1em}
#doc li{margin:.15em 0}
#doc li > p{margin:.3em 0}
#doc a{color:var(--accent)}
#doc blockquote{margin-left:0;padding:0 0 0 1em;border-left:3px solid var(--faint);color:var(--muted)}
#doc code{font:.85em/1.5 ui-monospace,Consolas,monospace;background:var(--code-bg);padding:.1em .3em;border-radius:4px}
#doc pre{background:var(--code-bg);padding:12px 14px;border-radius:6px;overflow:auto}
#doc pre code{display:block;padding:0;background:none;font-size:.8em;line-height:1.55}
#doc table{border-collapse:collapse;font-size:.92em}
#doc th,#doc td{border:1px solid var(--faint);padding:5px 10px;text-align:left;vertical-align:top}
#doc th{background:var(--code-bg)}
#doc img{max-width:100%}
#doc hr{border:0;border-top:1px solid var(--faint);margin:1.6em 0}
#doc .footnotes{font-size:.88em;color:var(--muted)}

/* source view */
#src{font:14px/1.6 ui-monospace,Consolas,monospace;white-space:pre-wrap;word-break:break-word}
.sl{display:grid;grid-template-columns:60px 1fr;column-gap:18px;margin-left:-80px}
.sl > .n{text-align:right;color:var(--gutter);user-select:none;cursor:pointer;box-shadow:inset -3px 0 0 transparent}
.sl > .n:hover{color:var(--accent)}
.sl.chg > .n{box-shadow:inset -3px 0 0 var(--chg)}
.sl > .t{min-height:1.6em}

/* notes for the AI */
#doc aside.note{position:relative;margin:0 0 1em;padding:7px 62px 8px 12px;border-left:3px solid var(--chg);border-radius:0 6px 6px 0;
  background:color-mix(in srgb, var(--chg) 14%, transparent);font:.8em/1.45 system-ui,"Segoe UI",sans-serif;color:var(--fg)}
#doc :is(p,h1,h2,h3,h4,h5,h6,pre,table,ul,ol,blockquote,aside) + aside.note{margin-top:-.5em}
#doc li > aside.note{margin:.3em 0}
.note-tag{display:block;font-size:.76em;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:color-mix(in srgb, var(--chg) 65%, var(--fg))}
.note q{display:block;font-style:italic;color:var(--muted)}
.note-text{white-space:pre-wrap}
#doc aside.note button{position:absolute;top:5px;width:24px;height:24px;border:0;border-radius:5px;background:none;color:var(--fg);
  font:14px/1 system-ui,"Segoe UI",sans-serif;cursor:pointer;opacity:.5}
#doc aside.note button:hover{opacity:1;background:color-mix(in srgb, var(--chg) 30%, transparent)}
#doc aside.note .note-edit{right:32px} #doc aside.note .note-del{right:6px}
#doc span.note{font:400 calc(var(--fs) * .74)/1.35 system-ui,"Segoe UI",sans-serif;font-style:normal;color:var(--fg);cursor:pointer;
  background:color-mix(in srgb, var(--chg) 22%, var(--bg));border:1px solid color-mix(in srgb, var(--chg) 60%, transparent);border-radius:9px 9px 9px 2px;
  padding:1px 7px;margin:1px 2px 1px 3px;display:inline-block;max-width:100%;vertical-align:baseline;text-indent:0}
#doc span.note::before{content:"✎ ";color:color-mix(in srgb, var(--chg) 65%, var(--fg))}
#doc span.note:hover{border-color:var(--chg)}
::highlight(note){background-color:rgba(255,196,0,.32)}
#addnote{position:absolute;right:1px;width:22px;height:22px;padding:0;border:1px solid var(--faint);border-radius:50%;background:var(--bg);color:var(--muted);
  display:flex;align-items:center;justify-content:center;cursor:pointer;opacity:.6}
#addnote svg{display:block}
#addnote:hover,#addnote.sel{opacity:1;color:#fff;background:var(--accent);border-color:var(--accent)}
#composer{position:fixed;z-index:25;width:min(380px, calc(100vw - 16px));padding:10px;background:var(--bar);border:1px solid var(--faint);border-radius:8px;
  box-shadow:0 8px 28px rgba(0,0,0,.25);font:13px/1.4 system-ui,"Segoe UI",sans-serif;color:var(--muted)}
#composer .ctitle{font-weight:600;color:var(--fg);margin-bottom:6px}
#composer #cquote{font-weight:400;font-style:italic;color:var(--muted)}
#composer textarea{display:block;width:100%;resize:vertical;font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--faint);border-radius:5px;padding:6px 8px;outline:none}
#composer textarea:focus{border-color:var(--accent)}
#composer .crow{display:flex;align-items:center;gap:8px;margin-top:8px}
#composer .crow span{flex:1}
#composer button{font:inherit;color:var(--fg);background:transparent;border:1px solid var(--faint);border-radius:6px;padding:3px 11px;cursor:pointer}
#composer #csave{background:var(--accent);border-color:var(--accent);color:#fff}
#find{position:fixed;top:52px;right:18px;z-index:20;display:flex;align-items:center;gap:6px;padding:6px 8px;
  background:var(--bar);border:1px solid var(--faint);border-radius:8px;box-shadow:0 6px 20px rgba(0,0,0,.18);
  font:13px/1.4 system-ui,"Segoe UI",sans-serif;color:var(--muted)}
#find input{width:230px;font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--faint);border-radius:5px;padding:4px 8px;outline:none}
#find input:focus{border-color:var(--accent)}
#find input.none{border-color:#cf222e}
#find button{font:inherit;color:var(--fg);background:transparent;border:1px solid transparent;border-radius:5px;padding:2px 7px;cursor:pointer;min-width:26px}
#find button:hover{border-color:var(--faint)}
#find button[aria-pressed=true]{background:var(--accent);color:#fff}
#findn{min-width:120px;text-align:right;white-space:nowrap}
::highlight(find){background-color:rgba(255,196,0,.38)}
::highlight(find-cur){background-color:rgba(255,128,0,.85);color:#111}
#editpane .cm-find{background:rgba(255,196,0,.38)}
#editpane .cm-find-cur{background:rgba(255,128,0,.85);color:#111}
@media (max-width:600px){ #find{left:8px;right:8px} #find input{flex:1;width:auto} #findn{min-width:0} }
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:var(--fg);color:var(--bg);
  font:13px system-ui,"Segoe UI",sans-serif;padding:6px 12px;border-radius:6px;opacity:0;transition:opacity .2s;pointer-events:none}
#toast.show{opacity:.92}
[hidden]{display:none!important}
header .save{white-space:nowrap}
header .sel{white-space:nowrap;color:var(--accent)}
#conflict{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:8px 16px;background:#fff4d6;color:#5c4400;
  border-bottom:1px solid #e8c56a;font:13px/1.4 system-ui,"Segoe UI",sans-serif}
#conflict button{font:inherit;border:1px solid #d4a73a;background:#fff;color:#5c4400;border-radius:6px;padding:2px 9px;cursor:pointer}
@media (prefers-color-scheme: dark){ :root:not([data-theme=light]) #conflict{background:#3a2f12;color:#f3d98b;border-color:#6b5520} :root:not([data-theme=light]) #conflict button{background:#2a2410;color:#f3d98b;border-color:#6b5520} }
:root[data-theme=dark] #conflict{background:#3a2f12;color:#f3d98b;border-color:#6b5520} :root[data-theme=dark] #conflict button{background:#2a2410;color:#f3d98b;border-color:#6b5520}

/* edit mode: editor left, formatted view right */
#editpane{display:none}
body.editing{height:100vh;display:flex;flex-direction:column;overflow:hidden}
body.editing #wrap{flex:1;min-height:0;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
body.editing #editpane{display:block;min-height:0;border-right:1px solid var(--faint)}
body.editing #view{overflow:auto;min-height:0}
@media (max-width:900px){ body.editing #wrap{grid-template-columns:1fr} body.editing #view{display:none} }
#editpane .CodeMirror{height:100%;background:var(--bg);color:var(--fg);font-family:var(--font);font-size:calc(var(--fs) * .88);line-height:1.6}
#editpane .CodeMirror-lines{padding:18px 0 40vh}
#editpane .CodeMirror pre.CodeMirror-line{padding:0 20px 0 14px}
#editpane .CodeMirror-gutters{background:var(--bar);border-right:1px solid var(--faint)}
#editpane .CodeMirror-linenumber{color:var(--gutter);font:12px/calc(var(--fs) * .88 * 1.6) ui-monospace,Consolas,monospace;padding:0 8px 0 10px}
#editpane .CodeMirror-cursor{border-left:2px solid var(--accent)}
#editpane .CodeMirror-selected,#editpane .CodeMirror-focused .CodeMirror-selected{background:rgba(110,150,240,.25)}
#editpane .cm-header{color:var(--fg);font-weight:700}
#editpane .cm-header-1{font-size:1.3em} #editpane .cm-header-2{font-size:1.15em}
#editpane .cm-strong{font-weight:700} #editpane .cm-em{font-style:italic}
#editpane .cm-link,#editpane .cm-url{color:var(--accent)}
#editpane .cm-comment{color:#b0602a;font-family:Consolas,ui-monospace,monospace;font-size:.92em}
#editpane .cm-quote{color:var(--muted);font-style:italic}
#editpane .cm-variable-2,#editpane .cm-variable-3,#editpane .cm-keyword{color:inherit}
#editpane .cm-formatting,#editpane .cm-hr{color:var(--muted)}
#editpane .cm-changed-line{animation:flash 2.4s ease-out}
@media (max-width:600px){ main{padding-left:60px;padding-right:16px} #gutter{width:48px} .ln{width:44px;padding-right:8px} .bar{left:46px} .sl{margin-left:-60px;grid-template-columns:44px 1fr;column-gap:14px} header .info{display:none} }
/* outline sidebar */
:root{--ow:250px}
#outline{flex:none;width:var(--ow);background:var(--bar);border-right:1px solid var(--faint);overflow:auto;padding:10px 6px 40px 0;
  font:13px/1.35 system-ui,"Segoe UI",sans-serif}
body.outline:not(.editing) #wrap{display:flex;align-items:flex-start}
body.outline:not(.editing) #outline{position:sticky;top:var(--toph,40px);height:calc(100vh - var(--toph,40px))}
body.outline:not(.editing) #view{flex:1;min-width:0}
body.editing.outline #wrap{grid-template-columns:var(--ow) minmax(0,1fr) minmax(0,1fr)}
body.editing #outline{min-height:0}
@media (max-width:900px){ body.editing.outline #wrap{grid-template-columns:var(--ow) minmax(0,1fr)} }
@media (max-width:700px){ :root{--ow:190px} }
.ol{display:flex;align-items:baseline;gap:8px;width:100%;border:0;border-left:3px solid transparent;border-radius:0 5px 5px 0;background:none;
  color:var(--fg);font:inherit;text-align:left;padding:4px 8px 4px 10px;cursor:pointer}
.ol:hover{background:color-mix(in srgb, var(--fg) 7%, transparent)}
.ol.cur{border-left-color:var(--accent);background:color-mix(in srgb, var(--accent) 13%, transparent)}
.ol.top{font-weight:600}
.ol .t{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ol .n{flex:none;color:var(--muted);font-size:12px;font-weight:400;font-variant-numeric:tabular-nums}
.ol .c{flex:none;min-width:17px;padding:0 5px;border-radius:9px;background:#2da44e;color:#fff;font-size:11px;font-weight:600;text-align:center}
#outline .empty{color:var(--muted);padding:6px 14px}
#outlinebtn{display:flex;align-items:center;padding:4px 6px;flex:none}
#doc :is(h1,h2,h3,h4,h5,h6){scroll-margin-top:calc(var(--toph,40px) + 14px)}
body.editing #doc :is(h1,h2,h3,h4,h5,h6){scroll-margin-top:14px}
.sl{scroll-margin-top:calc(var(--toph,40px) + 8px)}
/* review: a wider margin, for "mark as read" and "undo" next to each change */
body.review main{padding-left:102px}
body.review #gutter{width:86px}
body.review .ln{left:22px}
body.review .rvb{left:84px}
body.review .sl{margin-left:-102px;grid-template-columns:82px 1fr}
.rv-ok{position:absolute;left:2px;width:18px;height:18px;padding:0;border:0;border-radius:4px;background:rgba(46,160,67,.16);color:#2da44e;cursor:pointer;
  display:flex;align-items:center;justify-content:center}
.rv-ok:hover{color:#fff;background:#2da44e}
.rv-undo{left:22px}
@media (max-width:600px){ body.review main{padding-left:82px} body.review #gutter{width:70px} body.review .rvb{left:68px}
  body.review .sl{margin-left:-82px;grid-template-columns:66px 1fr} }
</style>
<link rel="stylesheet" href="/__vendor/codemirror.min.css">
</head>
<body>
<div id="top">
<header>
  <button id="outlinebtn" aria-pressed="false" title="Outline: headings and words per section (O)" aria-label="Outline"><svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M2 3.5h10M2 7h7M2 10.5h10" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg></button>
  <span class="dot" id="dot" title="Watching for changes"></span>
  <span class="name" id="name">…</span>
  <span class="info" id="info"></span>
  <span class="sel" id="sel"></span>
  <span class="save" id="save"></span>
  <span class="spacer"></span>
  <button id="notes" title="Jump to the next note for the AI" hidden></button>
  <select id="font" title="Font">
    <option value='Georgia,serif'>Georgia</option>
    <option value='Cambria,Georgia,serif'>Cambria</option>
    <option value='"Times New Roman",Times,serif'>Times New Roman</option>
    <option value='"Palatino Linotype","Book Antiqua",Palatino,serif'>Palatino</option>
    <option value='Aptos,Calibri,"Segoe UI",sans-serif'>Aptos</option>
    <option value='Calibri,"Segoe UI",sans-serif'>Calibri</option>
    <option value='"Segoe UI",system-ui,sans-serif'>Segoe UI</option>
    <option value='Arial,Helvetica,sans-serif'>Arial</option>
    <option value='Verdana,sans-serif'>Verdana</option>
    <option value='Consolas,ui-monospace,monospace'>Consolas (mono)</option>
    <option value="custom">Other…</option>
  </select>
  <button id="smaller" title="Smaller text">A−</button>
  <button id="bigger" title="Larger text">A+</button>
  <button id="follow" aria-pressed="false" title="Scroll to each new edit">Follow edits</button>
  <button id="asmap" title="Show this file as a mind map" hidden>Map</button>
  <button id="review" aria-pressed="false" title="Show what changed since the last checkpoint (R)">Review</button>
  <button id="source" aria-pressed="false" title="Show raw Markdown (S)">Source</button>
  <button id="edit" aria-pressed="false" title="Edit the file (E, or double-click any text)">Edit</button>
  <button id="theme" title="Light / dark (T)">◐ Auto</button>
  <button id="full" title="Full screen (F11)">⛶</button>
  <button id="open" title="Open another file (Ctrl+O)" hidden>Open…</button>
</header>
<div id="rvbar" hidden>
  <span id="rvinfo"></span>
  <button id="rvprev" title="Previous change">↑</button>
  <button id="rvnext" title="Next change">↓ Next change</button>
  <button id="rvmark" title="Set a new checkpoint: everything up to now counts as read">✓ Mark all as read</button>
</div>
</div>
<div id="conflict" hidden>
  <span>The file was changed by someone else while you were typing.</span>
  <button id="useDisk">Use the file's version</button>
  <button id="keepMine">Keep mine</button>
</div>
<div id="wrap">
  <nav id="outline" aria-label="Outline" hidden></nav>
  <div id="editpane"></div>
  <div id="view">
    <main>
      <div id="gutter"></div>
      <div id="caret" hidden></div>
      <button id="addnote" title="Add a note for the AI (N)" hidden><svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M5 1v8M1 5h8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg></button>
      <article id="doc"></article>
      <div id="src" hidden></div>
    </main>
  </div>
</div>
<div id="composer" hidden>
  <div class="ctitle">Note for the AI <span id="cquote"></span></div>
  <textarea id="ctext" rows="3" placeholder="What should the AI do here?" spellcheck="true"></textarea>
  <div class="crow"><span>Enter to save · Esc to cancel</span><button id="cremove" hidden>Remove</button><button id="ccancel">Cancel</button><button id="csave">Add note</button></div>
</div>
<div id="find" hidden>
  <input id="findq" placeholder="Find" spellcheck="false" autocomplete="off">
  <span id="findn"></span>
  <button id="findcase" aria-pressed="false" title="Match case">Aa</button>
  <button id="findprev" title="Previous (Shift+Enter)">↑</button>
  <button id="findnext" title="Next (Enter)">↓</button>
  <button id="findclose" title="Close (Esc)">×</button>
</div>
<div id="toast"></div>

<script src="/__vendor/markdown-it.min.js"></script>
<script src="/__vendor/markdown-it-footnote.min.js"></script>
<script src="/__vendor/codemirror.min.js"></script>
<script src="/__vendor/markdown.min.js"></script>
<script src="/__vendor/continuelist.min.js"></script>
<script src="/__vendor/searchcursor.min.js"></script>
<script>
const $ = id => document.getElementById(id);
const main = document.querySelector('main'), doc = $('doc'), src = $('src'), gutter = $('gutter');
const SETTINGS = __SETTINGS__;
// Inside the desktop app each file is a tab: this page then lives in an iframe under /t/<id>/.
const shell = (parent !== window && parent.tabInfo) ? parent : null;
const TAB = (location.pathname.match(/^\/t\/([^/]+)\//) || [])[1] || '';
const PV = () => window.pywebview || (shell && shell.pywebview);
const store = {
  get(k, d){ return k in SETTINGS ? SETTINGS[k] : d; },
  set(k, v){
    SETTINGS[k] = v;
    fetch('/__settings', { method: 'POST', body: JSON.stringify({ [k]: v }) }).catch(() => {});
    if (shell) shell.broadcastSetting(k, v, window);
  }
};

// ---------- Markdown renderer that remembers source lines ----------
let md = null;
if (window.markdownit) {
  md = window.markdownit({ html: true, linkify: true, typographer: true });
  if (window.markdownitFootnote) md.use(window.markdownitFootnote);
  md.core.ruler.push('source_lines', state => {
    for (const t of state.tokens) {
      if (t.map && t.nesting !== -1 && t.type !== 'inline') {
        t.attrSet('data-line', t.map[0] + 1);
        t.attrSet('data-end', t.map[1]);
        if (t.type === 'fence') t.attrSet('data-fence', '');
      }
      // Each line break inside a paragraph starts the next source line.
      if (t.type === 'inline' && t.map && t.children) {
        let n = t.map[0] + 1, notes = 0;
        for (const c of t.children) {
          if (c.type === 'softbreak' || c.type === 'hardbreak') { c.meta = { line: ++n }; notes = 0; }
          else if (c.type === 'html_inline' && NOTE_RE.test(c.content)) c.meta = { line: n, idx: notes++ };   // n-th note on that line
        }
      }
    }
  });
  const marker = t => t.meta && t.meta.line ? `<span class="lm" data-line="${t.meta.line}"></span>` : '';
  md.renderer.rules.softbreak = (ts, i, o) => (o.breaks ? '<br>\n' : '\n') + marker(ts[i]);
  md.renderer.rules.hardbreak = (ts, i) => '<br>\n' + marker(ts[i]);

  // Notes for the AI are HTML comments in the file; here they become visible boxes.
  const NOTE_RE = /^\s*<!--\s*NOTE FOR AI(?:\s*\(about "([^"]*)"\))?\s*:?\s*([\s\S]*?)\s*-->\s*$/;
  const esc = md.utils.escapeHtml, htmlBlock = md.renderer.rules.html_block, htmlInline = md.renderer.rules.html_inline;
  md.renderer.rules.html_block = (ts, i, ...rest) => {
    const m = ts[i].content.match(NOTE_RE);
    if (!m) return htmlBlock(ts, i, ...rest);
    const map = ts[i].map || [0, 1];
    return `<aside class="note" data-line="${map[0] + 1}" data-end="${map[1]}" data-quote="${esc(m[1] || '')}">` +
      '<span class="note-tag">Note for AI</span>' + (m[1] ? `<q>${esc(m[1])}</q>` : '') + `<span class="note-text">${esc(m[2])}</span>` +
      '<button class="note-edit" title="Edit note">✎</button><button class="note-del" title="Remove note">✕</button></aside>\n';
  };
  md.renderer.rules.html_inline = (ts, i, ...rest) => {
    const m = ts[i].content.match(NOTE_RE);
    if (!m) return htmlInline(ts, i, ...rest);
    const at = ts[i].meta || {};
    return `<span class="note" title="Note for AI — click to edit" data-src-line="${at.line || 0}" data-idx="${at.idx || 0}" data-quote="${esc(m[1] || '')}">` +
      `<span class="note-text">${esc(m[2])}</span></span>`;
  };
}

// ---------- pictures ----------
// The version of a picture is part of its address: the page loads it again when its file was saved again, and only then, so nothing
// flickers while you type. The server tells once a second which versions there are now.
const BASE = location.pathname.replace(/[^/]*$/, ''), pics = new Map();      // path in the address -> { v: the version on screen, seen, asked, tries, gone }
function framePictures(root){                            // gives every picture its version; true when there are new ones to ask about
  let fresh = false;
  for (const img of root.querySelectorAll('img[src]:not([data-pic])')) {
    const raw = img.getAttribute('src'); let u; try { u = new URL(raw, location.href); } catch { continue; }
    if (u.origin !== location.origin || !u.pathname.startsWith(BASE) || u.pathname === BASE) continue;          // on the web, or not in the folder of the document
    const path = u.pathname.slice(BASE.length), p = pics.get(path) || {};
    Object.assign(img.dataset, { pic: path, raw, tail: u.hash });
    if (p.v) img.setAttribute('src', addressOf(img, p.v)); else { img.removeAttribute('src'); pics.set(path, { v: '', seen: '', asked: '', tries: 0, gone: 0 }); fresh = true; }
  }
  return fresh;
}
const isThere = v => v && v !== 'missing' && v !== 'outside';
const addressOf = (img, v) => isThere(v) ? img.dataset.pic + '?v=' + encodeURIComponent(v) + img.dataset.tail : img.dataset.raw;
let picTimer = 0, askingPics = false, askAgain = false;
async function checkPictures(){
  clearTimeout(picTimer); picTimer = setTimeout(checkPictures, 1000);
  const imgs = [...doc.querySelectorAll('img[data-pic]')], paths = [...new Set(imgs.map(i => i.dataset.pic))];
  if (askingPics) { askAgain = true; return; }
  if (!paths.length || ((document.hidden || !main.clientWidth) && paths.every(p => pics.get(p).v))) return;             // out of view: later
  let soon = askAgain = false; askingPics = true;
  try {
    const r = await fetch('__images', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ paths }) }), { versions } = await r.json();
    paths.forEach((path, i) => { if (newVersion(path, versions[i])) soon = true; });
  } catch { for (const i of imgs) if (!i.hasAttribute('src')) i.setAttribute('src', i.dataset.raw); }
  askingPics = false;
  if (soon || askAgain) { clearTimeout(picTimer); picTimer = setTimeout(checkPictures, askAgain ? 0 : 250); }
}
function newVersion(path, now){                          // true: look again in a moment
  const p = pics.get(path); if (now === p.v || now === p.asked) { p.seen = now; p.gone = 0; return false; }
  if (!isThere(now)) {
    if (isThere(p.v) && performance.now() - (p.gone = p.gone || performance.now()) < 3000) return true;       // some programs take the old file away before they write the new one
    p.v = now; setPictures(path, false); return false;
  }
  p.gone = 0;
  if (!p.v) { p.v = now; setPictures(path, false); return false; }
  if (p.seen !== now) { p.seen = now; return true; }     // it may still be written: wait until it holds still
  const img = new Image(); p.asked = now;                // the old one stays until the new one is there
  img.onload = () => { if (p.asked === now) { p.asked = ''; p.tries = 0; p.v = now; setPictures(path, true); } };
  img.onerror = () => { if (p.asked === now) { p.asked = ''; if (++p.tries > 2) { p.tries = 0; p.v = now; setPictures(path, true); } } };
  img.src = path + '?v=' + encodeURIComponent(now);
  return false;
}
function setPictures(path, flash){
  const on = [...doc.querySelectorAll('img[data-pic]')].filter(i => i.dataset.pic === path);
  for (const i of on) { i.setAttribute('src', addressOf(i, pics.get(path).v)); if (flash) { i.classList.remove('fresh'); void i.offsetWidth; i.classList.add('fresh'); } }
  if (flash) changedBlocks = on.map(i => i.closest(LEAF)).filter(Boolean);
  relayout();
}
// A pasted picture becomes a file next to the document, in the folder images; one that is there already is only linked.
async function keepPicture(file){                        // what the server made of it, or { error }: why not
  const named = !(file.name === 'image.png' && Date.now() - file.lastModified < 5000);                       // a screenshot has no name of its own
  if (!/^image\/(png|jpeg|gif|webp|svg\+xml|bmp|avif)$/.test(file.type)) return { error: file.name + (/^image\//.test(file.type) ? ' cannot be shown: save it as .png first' : ' is not a picture') };
  if (file.size > 50e6) return { error: 'This picture is larger than 50 MB' };
  try {
    const r = await fetch('__paste' + (named ? `?name=${encodeURIComponent(file.name)}&time=${file.lastModified}` : ''), { method: 'POST', headers: { 'Content-Type': file.type }, body: file }), d = await r.json();
    return r.status === 200 ? d : { error: 'The picture could not be saved: ' + d.error };
  } catch { return { error: 'The picture could not be saved' }; }
}
const told = list => {                                  // what became of what was pasted, in one line
  const row = (what, on) => on.length ? what + on.map(d => d.path).join(', ') : '', good = list.filter(d => !d.error);
  return [row('Saved as ', good.filter(d => d.new)), row('Linked to ', good.filter(d => !d.new)), ...new Set(list.filter(d => d.error).map(d => d.error))].filter(Boolean).join(' · ');
};
document.addEventListener('paste', async e => {          // before the editor sees it; text is for the editor, also when there is a picture with it (Excel, Word)
  const c = e.clipboardData, files = c ? [...c.files] : [], at = e.target.closest ? e.target : document.body;
  if (!files.length || c.getData('text/plain').trim() || (at.closest('input, textarea') && !at.closest('.CodeMirror'))) return;
  e.preventDefault(); e.stopPropagation();
  if (!editing || !cm) { toast('Press Edit first, then paste the picture where you want it', 4000); return; }
  const from = cm.setBookmark(cm.getCursor('from')), to = cm.setBookmark(cm.getCursor('to')), all = [];
  for (const f of files) all.push(await keepPicture(f));
  const got = all.filter(d => !d.error), a = from.find() || cm.getCursor(), b = to.find() || a; from.clear(); to.clear();
  toast(told(all), got.length < all.length ? 5000 : 3000); if (!got.length) return;
  cm.replaceRange(got.map(d => d.code).join(' '), a, b, 'paste'); cm.focus(); pastedAt = performance.now();
}, true);

// ---------- change detection ----------
const LEAF = 'p,h1,h2,h3,h4,h5,h6,pre,hr,tr,li,dt,dd,aside';
const picsIn = el => el.tagName === 'IMG' ? '|' + (el.dataset.raw || el.getAttribute('src')) : el.getElementsByTagName ? [...el.getElementsByTagName('img')].map(picsIn).join('') : '';        // which pictures: another one is a change too
function ownText(el){
  if (el.tagName !== 'LI') return el.tagName + '|' + el.textContent + picsIn(el);
  let s = 'LI|';
  for (const n of el.childNodes) if (!(n.tagName === 'UL' || n.tagName === 'OL')) s += n.textContent + picsIn(n);
  return s;
}
function isLeaf(el){ return !(el.tagName === 'LI' && el.firstElementChild && el.firstElementChild.tagName === 'P'); }
function diffMark(els, sigs, prev){
  const pool = new Map();
  for (const s of prev) pool.set(s, (pool.get(s) || 0) + 1);
  const changed = [];
  els.forEach((el, i) => {
    const c = pool.get(sigs[i]);
    if (c) pool.set(sigs[i], c - 1); else changed.push(el);
  });
  return changed;
}

// ---------- state ----------
let version = '', text = null, prevBlockSigs = null, prevLines = null;
let mode = store.get('mode', 'doc'), follow = store.get('follow', false), fs = store.get('fs', 18), font = store.get('font', 'Georgia,serif');
let changedBlocks = [];

function render(data, quiet){
  const flash = !(text === null || quiet);   // highlight only changes made by someone else
  $('name').textContent = data.name;
  $('name').title = data.path;
  document.title = data.name + ' — MD Viewer';
  $('asmap').hidden = !/\.map\.md$/i.test(data.name);
  if (shell) shell.tabInfo(TAB, { name: data.name, path: data.path, changed: flash });
  if (data.missing) {
    doc.innerHTML = '<p class="missing">File not found. Waiting for it to appear…</p>';
    src.innerHTML = ''; text = ''; layout(); return;
  }
  text = data.text;

  // rendered view
  const html = md ? md.render(text) : ''; let fresh = false;
  if (/<img\b/i.test(html)) { const t = document.createElement('template'); t.innerHTML = html; fresh = framePictures(t.content); doc.replaceChildren(t.content); }        // the pictures get their version before they are loaded
  else if (md) doc.innerHTML = html;
  else doc.innerHTML = '<p class="missing">Markdown renderer could not load (offline?). Showing source.</p>';
  const blocks = [...doc.querySelectorAll(LEAF)].filter(isLeaf);
  const sigs = blocks.map(ownText);
  changedBlocks = flash ? diffMark(blocks, sigs, prevBlockSigs) : [];
  prevBlockSigs = sigs;
  changedBlocks.forEach(el => el.classList.add('changed'));

  // source view
  const lines = text.split(/\r?\n/);
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  const changedLines = new Set();
  if (flash) {
    const pool = new Map();
    for (const l of prevLines) pool.set(l, (pool.get(l) || 0) + 1);
    lines.forEach((l, i) => { const c = pool.get(l); if (c) pool.set(l, c - 1); else changedLines.add(i); });
  }
  prevLines = lines;
  const frag = document.createDocumentFragment();
  lines.forEach((l, i) => {
    const row = document.createElement('div');
    row.className = 'sl' + (changedLines.has(i) ? ' chg changed' : '');
    const n = document.createElement('span'); n.className = 'n'; n.textContent = i + 1; n.dataset.line = i + 1;
    const t = document.createElement('span'); t.className = 't'; t.textContent = l;
    row.append(n, t); frag.append(row);
  });
  src.replaceChildren(frag);

  applyReview();
  if (framePictures(doc) || fresh) checkPictures();      // review mode puts back what was removed, pictures too
  buildOutline();
  const noteEls = [...doc.querySelectorAll('.note')];
  const body = doc.cloneNode(true);                     // the word count leaves out notes and text shown as removed
  body.querySelectorAll('.note, .rv-del, .rv-old, .rv-old-wrap').forEach(n => n.remove());
  const words = countWords(body.textContent);
  $('notes').hidden = !noteEls.length;
  $('notes').textContent = `✎ ${noteEls.length} note${noteEls.length === 1 ? '' : 's'}`;
  if (flashNote) {
    const n = noteEls.find(el => (el.querySelector('.note-text') || {}).textContent === flashNote);
    if (n) n.classList.add('changed');
    flashNote = '';
  }
  highlightNotes();
  const now = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  $('info').textContent = `· ${lines.length} lines · ${words.toLocaleString()} words · updated ${now}`;
  if (flash) { $('dot').classList.add('hit'); setTimeout(() => $('dot').classList.remove('hit'), 250); }

  layout();
  if (flash && follow) {
    const target = mode === 'src' ? src.querySelector('.sl.chg') : changedBlocks[0];
    if (target) {
      const r = target.getBoundingClientRect();
      if (r.top < 60 || r.bottom > innerHeight) target.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }
  }
  refreshFind(false);
}

// ---------- line-number gutter for the rendered view ----------
function lineHeight(el){
  const cs = getComputedStyle(el);
  const lh = parseFloat(cs.lineHeight);
  return { lh: isNaN(lh) ? parseFloat(cs.fontSize) * 1.2 : lh, pad: parseFloat(cs.paddingTop) + parseFloat(cs.borderTopWidth) };
}
function layout(){
  gutter.replaceChildren();
  if (mode === 'src' || !md) { placeCaret(); return; }
  const base = main.getBoundingClientRect().top;
  const frag = document.createDocumentFragment();
  const marks = [];

  for (const el of doc.querySelectorAll('[data-line], .lm')) {
    const line = +el.dataset.line, end = +el.dataset.end || line;
    const tag = el.tagName;
    if (el.classList.contains('lm')) {
      const r = el.getBoundingClientRect();
      marks.push({ line, end: line, c: r.top + r.height / 2 - base });
    } else if (tag === 'CODE') {
      const { lh } = lineHeight(el), top = el.getBoundingClientRect().top - base;
      const firstLine = el.hasAttribute('data-fence') ? line + 1 : line;
      const count = el.textContent.replace(/\n$/, '').split('\n').length;
      for (let i = 0; i < count; i++) marks.push({ line: firstLine + i, end: firstLine + i, c: top + (i + 0.5) * lh });
    } else if (tag === 'HR') {
      const r = el.getBoundingClientRect();
      marks.push({ line, end, c: r.top + r.height / 2 - base });
    } else if (tag === 'TR') {
      const cell = el.firstElementChild; if (!cell) continue;
      const { lh, pad } = lineHeight(cell);
      marks.push({ line, end, c: cell.getBoundingClientRect().top - base + pad + lh / 2 });
    } else if (/^(P|H[1-6]|LI|DT|DD|ASIDE)$/.test(tag)) {
      if (tag === 'LI' && !isLeaf(el)) continue;
      const { lh, pad } = lineHeight(el);
      marks.push({ line, end, c: el.getBoundingClientRect().top - base + pad + lh / 2 });
    }
  }
  // Two source lines on one visual line: keep the lower line number.
  marks.sort((a, b) => a.c - b.c || a.line - b.line);
  const kept = [];
  for (const m of marks) {
    const prev = kept[kept.length - 1];
    if (prev && m.c - prev.c < 14) { if (m.line < prev.line) kept[kept.length - 1] = { ...m, c: prev.c }; continue; }
    kept.push(m);
  }
  for (const m of kept) {
    const n = document.createElement('div');
    n.className = 'ln';
    n.style.top = (m.c - 8) + 'px';
    n.textContent = m.line;
    n.dataset.line = m.line; n.dataset.end = m.end;
    n.title = m.end > m.line ? `Lines ${m.line}–${m.end} (click to copy)` : `Line ${m.line} (click to copy)`;
    frag.append(n);
  }
  if (review) reviewItems.forEach((it, i) => {              // review: a coloured bar and an undo button per change
    if (!it.el.isConnected) return;
    const r = ownRect(it.el);
    const b = document.createElement('div');
    b.className = 'rvb ' + it.kind; b.style.top = (r.top - base) + 'px'; b.style.height = Math.max(r.height, 6) + 'px';
    frag.append(b);
    if (it.acc && it.acc.length) {
      const ok = document.createElement('button');
      ok.className = 'rv-ok'; ok.dataset.i = i; ok.style.top = (r.top - base + 2) + 'px';
      ok.title = 'Mark this change as read'; ok.setAttribute('aria-label', ok.title);
      ok.innerHTML = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.2 6.4 4.8 9l5-6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
      frag.append(ok);
    }
    if (!it.edits || !it.edits.length) return;
    const u = document.createElement('button');
    u.className = 'rv-undo'; u.dataset.i = i; u.style.top = (r.top - base + 2) + 'px';
    u.title = it.kind === 'add' ? 'Remove this addition' : it.kind === 'del' ? 'Put this back' : 'Undo this change';
    u.setAttribute('aria-label', u.title);
    u.innerHTML = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M4.5 2.5 2 5l2.5 2.5M2 5h5a3 3 0 0 1 0 6H5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    frag.append(u);
  });
  else for (const el of changedBlocks) {
    if (!el.isConnected) continue;
    const r = el.getBoundingClientRect();
    const b = document.createElement('div');
    b.className = 'bar'; b.style.top = (r.top - base) + 'px'; b.style.height = Math.max(r.height, 6) + 'px';
    frag.append(b);
  }
  gutter.append(frag);
  placeCaret();
  placeAddBtn();
}

// ---------- polling ----------
let failures = 0;
async function poll(){
  try {
    const r = await fetch('__md?v=' + encodeURIComponent(version), { cache: 'no-store' });
    if (r.status === 200) onDisk(await r.json());
    failures = 0; $('dot').classList.remove('off'); $('dot').title = 'Watching for changes';
  } catch {
    if (++failures > 2) {
      $('dot').classList.add('off'); $('dot').title = 'Viewer is not running';
      $('info').textContent = '· viewer stopped — open the file again to resume';
    }
  }
  setTimeout(poll, 400);
}
addEventListener('pagehide', () => {
  if (cm && dirty && !conflict)
    navigator.sendBeacon('__save', new Blob([JSON.stringify({ text: cm.getValue(), base: version })], { type: 'application/json' }));
  navigator.sendBeacon('__bye');
});

// ---------- editing ----------
let cm = null, editing = false, synced = null, dirty = false, saving = false, sentText = null, conflict = null;
let saveTimer = 0, previewTimer = 0, meta = { name: '', path: '' };
const norm = t => t.replace(/\r\n?/g, '\n');
const setSave = t => {
  $('save').textContent = t ? '· ' + t : '';
  if (shell) shell.tabInfo(TAB, { dirty: !!(cm && (dirty || conflict)) });
};

function onDisk(d){
  meta = { name: d.name, path: d.path };
  if (d.v === version) return;                                   // stale reply about a version we already know
  const t = d.missing ? '' : norm(d.text);
  if (saving && t === sentText) { version = d.v; return; }         // our own save coming back
  if (cm && (dirty || saving) && t !== cm.getValue()) { showConflict(d); return; }
  version = d.v; synced = t;
  setEditorText(t);
  render(d.missing ? d : { ...d, text: t });
  if (!ckpt) loadCheckpoint();
}

function ensureEditor(){
  if (cm || !window.CodeMirror) return cm;
  cm = CodeMirror($('editpane'), {
    value: synced || '', mode: 'markdown', lineNumbers: true, lineWrapping: true, indentUnit: 2,
    extraKeys: { Enter: 'newlineAndIndentContinueMarkdownList', 'Ctrl-S': saveNow, 'Cmd-S': saveNow, Esc: () => { if (!findBox.hidden) closeFind(); else setEditing(false); },
                 'Ctrl-F': () => openFind(), 'Cmd-F': () => openFind(), F3: () => stepFind(1), 'Shift-F3': () => stepFind(-1),
                 'Ctrl-M': () => addNoteHere(), 'Cmd-M': () => addNoteHere() },
  });
  cm.on('changes', (_, changes) => {
    if (changes.every(c => c.origin === 'external')) return;
    dirty = cm.getValue() !== synced;
    setSave(dirty ? 'unsaved' : 'saved');
    clearTimeout(previewTimer);
    previewTimer = setTimeout(() => { previewTimer = 0; render({ ...meta, text: cm.getValue() }, true); syncPreview(); }, 150);
    clearTimeout(saveTimer);
    if (dirty && !conflict) saveTimer = setTimeout(saveNow, 700);
  });
  cm.on('cursorActivity', () => {
    if (!previewTimer) placeCaret();   // while typing, the coming re-render places it
    updateSelInfo();
    clearTimeout(ensureEditor.t); ensureEditor.t = setTimeout(syncPreview, 120);
  });
  return cm;
}

// Replace only the part that changed, so the cursor stays where you are.
function setEditorText(t){
  if (!cm) return;
  const cur = cm.getValue();
  if (cur === t) return;
  let a = 0; const max = Math.min(cur.length, t.length);
  while (a < max && cur[a] === t[a]) a++;
  let b = 0;
  while (b < max - a && cur[cur.length - 1 - b] === t[t.length - 1 - b]) b++;
  const ins = t.slice(a, t.length - b);
  cm.replaceRange(ins, cm.posFromIndex(a), cm.posFromIndex(cur.length - b), 'external');
  const from = cm.posFromIndex(a).line, to = cm.posFromIndex(a + ins.length).line;
  if (to - from < 400) for (let l = from; l <= to; l++) {
    const h = cm.addLineClass(l, 'wrap', 'cm-changed-line');
    setTimeout(() => cm.removeLineClass(h, 'wrap', 'cm-changed-line'), 2500);
  }
}

async function saveNow(){
  clearTimeout(saveTimer);
  if (!cm || conflict) return;
  if (saving) { saveTimer = setTimeout(saveNow, 300); return; }
  const t = cm.getValue();
  if (t === synced) { dirty = false; setSave('saved'); return; }
  saving = true; sentText = t; setSave('saving…');
  try {
    const r = await fetch('__save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: t, base: version }) });
    const d = await r.json();
    if (r.status === 200) { version = d.v; synced = t; }
    else if (r.status === 409) showConflict(d);
    else throw new Error(d.error);
  } catch {
    saving = false; setSave('save failed — retrying'); saveTimer = setTimeout(saveNow, 2000); return;
  }
  saving = false; sentText = null;
  if (conflict) return;
  dirty = cm.getValue() !== synced;
  setSave(dirty ? 'unsaved' : 'saved');
  if (dirty) saveTimer = setTimeout(saveNow, 700);
}

function showConflict(d){
  conflict = { v: d.v, text: d.missing ? '' : norm(d.text || '') };
  clearTimeout(saveTimer);
  $('conflict').hidden = false; setSave('not saved');
}
$('useDisk').onclick = () => {
  const c = conflict; conflict = null; $('conflict').hidden = true;
  version = c.v; synced = c.text; setEditorText(c.text); dirty = false;
  render({ ...meta, text: c.text }); setSave('saved');
};
$('keepMine').onclick = () => {
  const c = conflict; conflict = null; $('conflict').hidden = true;
  version = c.v; saveNow();
};

// ---------- the editor cursor, mirrored in the formatted view ----------
// Finds the rendered spot for the editor's line and column without touching the
// rendered page: start at that source line's marker, then count the visible
// characters of the text before the cursor.
const caretEl = $('caret'), scratch = document.createElement('template');
const visibleText = html => { scratch.innerHTML = html; scratch.content.querySelectorAll('.note').forEach(n => n.remove()); return scratch.content.textContent; };
const BLOCK_SYNTAX = /^\s*(?:>\s?)*(?:#{1,6}\s+|[-*+]\s+(?:\[[ xX]\]\s+)?|\d{1,9}[.)]\s+)?/;

// How many rendered characters come before column ch of a source line. The whole
// line is rendered with a placeholder at the cursor, so **bold**, links etc. that
// close after the cursor are counted correctly.
// A picture has no characters: when the cursor is in the code of one or right behind it, pic says which one of the line it is.
const PICTURE = /!\[(?:[^\[\]]|\[[^\[\]]*\])*\]\(\s*(?:<[^<>\n]*>|(?:[^\s()<>]|\([^\s()]*\))+)(?:\s+(?:"[^"]*"|'[^']*'))?\s*\)/g;
function visibleBefore(line, ch, lead){
  const skip = line.match(lead)[0].length;
  if (ch <= skip) return { k: 0, pic: 0 };
  const body = line.slice(skip), at = ch - skip, MARK = '', marked = at => visibleText(md.renderInline(body.slice(0, at) + MARK + body.slice(at)));
  if (body.lastIndexOf('![', at - 1) >= 0) {
    const m = [...body.matchAll(PICTURE)].find(m => m.index < at && at < m.index + m[0].length); marked(m ? m.index + m[0].length : at);
    const w = document.createTreeWalker(scratch.content, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let x, n = 0, last = 0; (x = w.nextNode()); ) {
      if (x.tagName === 'IMG') last = ++n;
      else if (x.nodeType === 3) { const [before, after] = x.data.split(MARK); if (before.trim()) last = 0; if (after !== undefined) { if (last) return { k: 0, pic: last }; break; } }
    }
  }
  const i = marked(at).indexOf(MARK);
  return { k: i >= 0 ? i : visibleText(md.renderInline(body.slice(0, at))).length, pic: 0 };   // cursor inside a link address etc.
}
let caretPic = null, pastedAt = -1e9;                                      // the picture that the cursor is at; when one was pasted

function placeCaret(){
  caretEl.hidden = true; caretPic = null;
  const old = gutter.querySelector('.ln.cur'); if (old) old.classList.remove('cur');
  if (!editing || !cm || mode === 'src' || !md) return;
  const c = cm.getCursor(), L = c.line + 1, prefix = cm.getLine(c.line).slice(0, c.ch);
  let root = null, start = null, k = 0, pic = 0;

  for (const code of doc.querySelectorAll('code[data-line]')) {          // inside a code block?
    const first = +code.dataset.line + (code.hasAttribute('data-fence') ? 1 : 0), last = +code.dataset.end;
    if (L < +code.dataset.line || L > last) continue;
    const lines = leafText(code).split('\n'), i = Math.min(Math.max(L - first, 0), lines.length - 1);
    root = code; start = [code, 0];
    k = L < first ? 0 : lines.slice(0, i).reduce((n, l) => n + l.length + 1, 0) + Math.min(c.ch, lines[i].length);
    break;
  }
  if (!root) {
    const lm = doc.querySelector(`.lm[data-line="${L}"]`);                // a later line of a paragraph
    if (lm) {
      root = lm.parentNode.closest('[data-line]:not(.lm)') || doc;
      start = [lm.parentNode, [...lm.parentNode.childNodes].indexOf(lm) + 1];
      ({ k, pic } = visibleBefore(cm.getLine(c.line), c.ch, CONT_LEAD));
    } else {
      const hits = [...doc.querySelectorAll(`[data-line="${L}"]`)].filter(el => el.tagName !== 'CODE');
      const el = hits[hits.length - 1];                                  // the innermost block starting here
      if (el) {
        root = el; start = [el, 0];
        if (el.tagName !== 'TR') ({ k, pic } = visibleBefore(cm.getLine(c.line), c.ch, BLOCK_SYNTAX));
      }
    }
  }
  if (!root) {                                                             // blank line: after the block above
    let prev = null;
    for (const el of doc.querySelectorAll('[data-line]:not(.lm)')) { if (+el.dataset.line <= L) prev = el; else break; }
    if (!prev) return;
    root = prev; start = [prev, prev.childNodes.length]; k = 0;
  }

  // Walk k visible characters forward from the start point.
  const nodes = [], w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n; (n = w.nextNode()); ) if (!n.parentElement.closest('.note, .rv-del')) nodes.push(n);   // only text that is in the file
  const at = document.createRange(); at.setStart(start[0], start[1]);
  let i = 0, off = 0;
  while (i < nodes.length && at.comparePoint(nodes[i], nodes[i].length) < 0) i++;
  if (i < nodes.length && at.comparePoint(nodes[i], 0) < 0) off = start[0] === nodes[i] ? start[1] : 0;
  while (i < nodes.length && k > nodes[i].length - off) { k -= nodes[i].length - off; i++; off = 0; }
  const pos = document.createRange();
  if (i < nodes.length) pos.setStart(nodes[i], Math.min(off + k, nodes[i].length));
  else if (nodes.length) { const n = nodes[nodes.length - 1]; pos.setStart(n, n.length); }
  else pos.setStart(start[0], start[1]);

  let r = pos.getClientRects()[0] || pos.getBoundingClientRect();
  for (let n = pos.startContainer, j = pos.startOffset; !(r && r.height) && n.nodeType === 3 && j > 0; j--) {       // a space that is not drawn, before a picture: behind the last letter
    pos.setStart(n, j - 1); pos.setEnd(n, j); const c = [...pos.getClientRects()].pop(); if (c && c.width && c.height) r = { left: c.right, top: c.top, height: c.height };
  }
  if (pic) caretPic = [...root.querySelectorAll('img')].filter(i => !i.closest('.note, .rv-del, .rv-old') && at.comparePoint(i, 0) > 0)[pic - 1] || null;
  if (caretPic) {                                                           // at its bottom right: that is where the next words come
    const b = caretPic.getBoundingClientRect(), h = Math.min(parseFloat(getComputedStyle(root).lineHeight) || 24, b.height || 24);
    r = { left: b.right + 3, top: b.bottom - h, height: h };
  }
  if (!r || !r.height) {                                                    // e.g. an empty block: use its first line
    const b = root.getBoundingClientRect(), lh = parseFloat(getComputedStyle(root).lineHeight) || 24;
    r = { left: b.left, top: b.top, height: Math.min(lh, b.height || lh) };
  }
  const base = main.getBoundingClientRect();
  caretEl.style.left = (r.left - base.left) + 'px';
  caretEl.style.top = (r.top - base.top) + 'px';
  caretEl.style.height = r.height + 'px';
  caretEl.hidden = false;
  caretEl.style.animation = 'none'; void caretEl.offsetWidth; caretEl.style.animation = '';   // restart the blink

  const n = gutter.querySelector(`.ln[data-line="${L}"]`); if (n) n.classList.add('cur');
}

// ---------- word count of the selection ----------
const WORD = /[\p{L}\p{N}]+(?:['’-][\p{L}\p{N}]+)*/gu;
const countWords = t => (t.match(WORD) || []).length;
function updateSelInfo(){
  let n = 0;
  const s = getSelection();
  if (s && !s.isCollapsed && (doc.contains(s.anchorNode) || src.contains(s.anchorNode))) n = countWords(s.toString());
  else if (editing && cm && cm.somethingSelected()) {
    const raw = cm.getSelection();
    n = countWords(md ? visibleText(md.render(raw)) : raw);   // count words, not markdown symbols or link addresses
  }
  $('sel').textContent = n ? `· ${n.toLocaleString()} word${n === 1 ? '' : 's'} selected` : '';
}
let selTimer = 0;
document.addEventListener('selectionchange', () => { clearTimeout(selTimer); selTimer = setTimeout(updateSelInfo, 60); });

// Keep the block you are typing in visible in the formatted view.
function syncPreview(){
  if (!editing || !cm || mode === 'src') return;
  if (!caretEl.hidden) {
    const v = $('view').getBoundingClientRect(), r = caretEl.getBoundingClientRect();
    if (r.top < v.top + 30 || r.bottom > v.bottom - 30) $('view').scrollTop += caretPic && r.top > v.top ? r.bottom - v.bottom + 60 : r.top - (v.top + v.height / 2);       // of a picture as much as possible
    return;
  }
  const line = cm.getCursor().line + 1;
  let target = null;
  for (const el of doc.querySelectorAll('[data-line]')) { if (+el.dataset.line <= line) target = el; else break; }
  if (!target) return;
  const v = $('view').getBoundingClientRect(), r = target.getBoundingClientRect();
  if (r.bottom < v.top + 40 || r.top > v.bottom - 40) target.scrollIntoView({ block: 'center' });
}

function setEditing(on, line){
  if (on && !window.CodeMirror) { toast('The editor could not load (offline?)'); return; }
  editing = on; store.set('editing', on);
  document.body.classList.toggle('editing', on);
  $('edit').setAttribute('aria-pressed', on);
  if (on) {
    ensureEditor(); cm.refresh();
    if (line) { cm.setCursor(line - 1, 0); cm.scrollIntoView(null, cm.getScrollInfo().clientHeight / 2 - 20); }
    cm.focus();
  } else if (cm && dirty) saveNow();
  relayout();
  refreshFind(true);
  updateSelInfo();
}
$('edit').onclick = () => setEditing(!editing);
doc.addEventListener('dblclick', e => {
  if (e.target.closest('.rv-old, .rv-old-wrap')) return;   // text shown as removed is not in the file
  const note = e.target.closest('.note');
  if (note) { if (!e.target.closest('button')) openComposer({ note }); return; }
  const el = e.target.closest('[data-line]'); if (!el) return;
  let line = +el.dataset.line;
  for (const m of el.querySelectorAll('.lm')) if (m.getBoundingClientRect().top <= e.clientY) line = +m.dataset.line;
  if (el.hasAttribute('data-fence')) line++;
  setEditing(true, line);
});

// ---------- notes for the AI ----------
// A note is an HTML comment in the file:  <!-- NOTE FOR AI (about "quoted words"): what to do -->
// With words selected it goes right after those words, inside the sentence; without a
// selection it goes on its own line under the block. All changes go through the editor
// (created on demand), so autosave and the conflict check work the same as for typing.
const NOTE_SRC = /<!--\s*NOTE FOR AI\b/, NOTE_ALL = /<!--\s*NOTE FOR AI\b[\s\S]*?-->/g;
const CONT_LEAD = /^\s*(?:>\s?)*\s*/, TEXT_BLOCK = /^(P|H[1-6]|LI|DT|DD)$/;
const addBtn = $('addnote'), composerBox = $('composer');
let composer = null, hoverTarget = null, flashNote = '';

const oneLine = t => t.replace(/\s+/g, ' ').replace(/-->/g, '→').trim();
function noteComment(text, quote){
  const q = oneLine(quote || '').replace(/"/g, "'");
  return `<!-- NOTE FOR AI${q ? ` (about "${q}")` : ''}: ${oneLine(text)} -->`;
}
function shortQuote(t){
  const w = t.trim().split(/\s+/);
  return w.length > 14 ? w.slice(0, 8).join(' ') + ' … ' + w.slice(-4).join(' ') : w.join(' ');
}

// Where a note about this whole element goes: after source line `end`, written like line `first`.
function noteTarget(el){
  if (!el || el.closest('.note')) return null;
  const table = el.closest('table[data-line]');
  if (table) el = table;
  if (!el.dataset.line || /^(UL|OL|BLOCKQUOTE)$/.test(el.tagName)) return null;
  const first = +el.dataset.line;
  let end = +el.dataset.end || first;
  if (el.tagName === 'LI') {                      // keep the note with the item's own text, above its sub-list
    const sub = el.querySelector(':scope > ul[data-line], :scope > ol[data-line]');
    if (sub) end = +sub.dataset.line - 1;
  }
  // A block's range can include the blank lines after it (last list items do): stay right under the text.
  while (end > first && /^[>\s]*$/.test(prevLines[end - 1] || '')) end--;
  return { el, first, end, table: !!table };
}
// Same nesting as the block: quote markers are kept, a list marker becomes spaces.
function notePrefix(line, el){
  if (!el || (el.tagName === 'CODE' && !el.hasAttribute('data-fence'))) return '';
  const m = line.match(/^((?:\s*>\s?)*\s*)((?:[-*+]|\d{1,9}[.)])\s{1,4})?/);
  return m[1] + ' '.repeat((m[2] || '').length);
}

// The selected text in the formatted view: its block, and the exact point where it ends.
function selectionContext(){
  const s = getSelection();
  if (!s || s.isCollapsed || !s.rangeCount || !doc.contains(s.anchorNode) || !doc.contains(s.focusNode)) return null;
  const r = s.getRangeAt(0), picked = r.cloneContents();
  picked.querySelectorAll('.note, .rv-del').forEach(n => n.remove());
  const text = oneLine(picked.textContent);
  if (!text) return null;
  const top = r.commonAncestorContainer.nodeType === 3 ? r.commonAncestorContainer.parentNode : r.commonAncestorContainer;
  const w = document.createTreeWalker(top, NodeFilter.SHOW_TEXT);
  let last = null, endOff = 0;
  for (let n; (n = w.nextNode()); ) {
    if (!r.intersectsNode(n)) continue;
    const a = n === r.startContainer ? r.startOffset : 0, b = n === r.endContainer ? r.endOffset : n.length;
    const part = n.data.slice(a, b);
    if (part.trim()) { last = n; endOff = a + part.trimEnd().length; }
  }
  if (!last || last.parentElement.closest('.note, .rv-del, .rv-old')) return null;
  const t = noteTarget(last.parentElement.closest('[data-line]:not(.lm)'));
  if (!t) return null;
  const rects = r.getClientRects(), rect = rects.length ? rects[rects.length - 1] : t.el.getBoundingClientRect();
  const whole = oneLine(leafText(t.el)) === text;
  return { t, last, endOff, whole, rect, quote: whole ? '' : shortQuote(text) };
}

// Rendered characters before position `at` of a piece of inline Markdown (-1: not in the visible text).
function markIndex(body, at){
  return visibleText(md.renderInline(body.slice(0, at) + '\uE000' + body.slice(at))).indexOf('\uE000');
}
// The source line and column where the selection ends, so the note can go right there.
// Returns null when that cannot be worked out safely (tables, code, unusual markup);
// the note then goes under the block instead.
function inlineAnchor(sc){
  const el = sc.t.el;
  if (sc.whole || !TEXT_BLOCK.test(el.tagName)) return null;
  const end = new Range(); end.setStart(sc.last, sc.endOff); end.collapse(true);
  let line = +el.dataset.line, startNode = el, startOff = 0, first = true;
  for (const m of el.querySelectorAll('.lm')) {                       // which source line of the block?
    if (end.comparePoint(m, 0) > 0) break;
    line = +m.dataset.line; startNode = m.parentNode; startOff = [...m.parentNode.childNodes].indexOf(m) + 1; first = false;
  }
  const span = new Range(); span.setStart(startNode, startOff); span.setEnd(sc.last, sc.endOff);
  const frag = span.cloneContents(); frag.querySelectorAll('.note, .rv-del').forEach(n => n.remove());
  const before = frag.textContent, k = before.length, src = prevLines[line - 1];
  if (src == null || !k) return null;
  const skip = src.match(first ? BLOCK_SYNTAX : CONT_LEAD)[0].length, body = src.slice(skip);
  const plain = visibleText(md.renderInline(body));
  if (plain.slice(0, k) !== before) return null;                       // this line does not render the way the page shows it
  // The last source position that still has exactly k visible characters before it:
  // that is after any closing ** or link address that belongs to the selected words.
  let best = -1, past = 0;
  for (let at = Math.min(k, body.length); at <= body.length && past < 3; at++) {
    const v = markIndex(body, at);
    if (v === k) { best = at; past = 0; } else if (best >= 0 && v > k) past++;
  }
  if (best < 0) return null;
  if (visibleText(md.renderInline(body.slice(0, best) + noteComment('x', '') + body.slice(best))) !== plain) return null;   // would disturb the text
  return { line, ch: skip + best, src };
}

// Highlight the words each note is about (drawn on top; the page itself is not changed).
function quoteRegex(q, atEnd){
  const part = t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+').replace(/'/g, `['"]`);
  const [head, tail] = q.split(' … ');
  const body = tail === undefined ? part(head) : part(head) + '[\\s\\S]*?' + part(tail);
  return new RegExp(atEnd ? `^[\\s\\S]*(${body})\\s*$` : `(${body})`, 'd');
}
function quoteRange(root, stop, q, atEnd){
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), nodes = [];
  let all = '';
  for (let n; (n = w.nextNode()); ) {
    if (stop && (stop.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING)) break;
    if (n.parentElement.closest('.note, .rv-del')) continue;
    nodes.push([n, all.length]); all += n.data;
  }
  const m = nodes.length && quoteRegex(q, atEnd).exec(all);
  if (!m) return null;
  const point = (pos, isEnd) => {
    let i = 0;
    while (i < nodes.length - 1 && (isEnd ? nodes[i][1] + nodes[i][0].length < pos : nodes[i + 1][1] <= pos)) i++;
    return [nodes[i][0], pos - nodes[i][1]];
  };
  const r = new Range(); r.setStart(...point(m.indices[1][0], false)); r.setEnd(...point(m.indices[1][1], true));
  return r;
}
function highlightNotes(){
  if (!(window.CSS && CSS.highlights)) return;
  const ranges = [];
  for (const note of doc.querySelectorAll('.note[data-quote]')) {
    const q = note.dataset.quote; if (!q) continue;
    let r = null;
    try {
      if (note.tagName === 'SPAN') r = quoteRange(note.closest('[data-line]:not(.lm)') || doc, note, q, true);   // the words right before the bubble
      else {
        let prev = note.previousElementSibling;
        while (prev && prev.classList.contains('note')) prev = prev.previousElementSibling;
        r = prev ? quoteRange(prev, null, q, false) : quoteRange(note.parentElement, note, q, false);
      }
    } catch {}
    if (r) ranges.push(r);
  }
  if (ranges.length) CSS.highlights.set('note', new Highlight(...ranges)); else CSS.highlights.delete('note');
}

// The + button in the right margin: next to the selection, else next to the block under the mouse.
function placeAddBtn(){
  addBtn.hidden = true;
  if (composer || mode === 'src' || !md) return;
  const sc = selectionContext();
  const t = sc ? sc.t : hoverTarget;
  if (!t || !t.el.isConnected) return;
  addBtn.style.top = ((sc ? sc.rect.top : t.el.getBoundingClientRect().top) - main.getBoundingClientRect().top) + 'px';
  addBtn.classList.toggle('sel', !!sc);
  addBtn.title = sc ? 'Add a note on the selected words (N)' : 'Add a note on this block (N)';
  addBtn.hidden = false;
}
main.addEventListener('mousemove', e => {
  const el = e.target.closest('#doc [data-line]:not(.lm)');
  const t = el && noteTarget(el);
  if (t && !(hoverTarget && hoverTarget.el === t.el)) { hoverTarget = t; placeAddBtn(); }
});
main.addEventListener('mouseleave', () => { hoverTarget = null; placeAddBtn(); });
let addTimer = 0;
document.addEventListener('selectionchange', () => { clearTimeout(addTimer); addTimer = setTimeout(placeAddBtn, 80); });
addBtn.addEventListener('mousedown', e => { e.preventDefault(); addNoteHere(); });   // mousedown: keeps the selection

function flushPreview(){
  if (previewTimer && cm) { clearTimeout(previewTimer); previewTimer = 0; render({ ...meta, text: cm.getValue() }, true); }
}
function addNoteHere(){
  if (composer) return;
  if (!md) { toast('Notes need the formatted view'); return; }
  flushPreview();
  if (editing && cm && cm.hasFocus()) {             // from the editor: at the end of the selection, else on the cursor's block
    const to = cm.getCursor('to'), L = to.line + 1;
    let el = null;
    for (const b of doc.querySelectorAll('[data-line]:not(.lm)')) { const a = +b.dataset.line; if (a <= L && L <= (+b.dataset.end || a)) el = b; }
    const raw = cm.somethingSelected() ? cm.getSelection() : '', trail = raw.length - raw.trimEnd().length;
    const exact = raw.trim() && el && TEXT_BLOCK.test(el.tagName) && to.ch - trail > 0 && !raw.slice(raw.length - trail).includes('\n');
    const cc = cm.cursorCoords(true, 'window');
    openComposer({ t: noteTarget(el) || { el: null, first: L, end: L, table: false },
                   inline: exact ? { line: L, ch: to.ch - trail, src: cm.getLine(to.line) } : null,
                   quote: raw.trim() ? shortQuote(visibleText(md.render(raw))) : '',
                   anchor: { left: cc.left, top: cc.top, bottom: cc.bottom, width: 1, height: cc.bottom - cc.top } });
    return;
  }
  if (mode === 'src') { toast('Switch off Source view to add a note'); return; }
  const sc = selectionContext();
  const t = sc ? sc.t : (hoverTarget && hoverTarget.el.isConnected ? hoverTarget : null);
  if (!t) { toast('Select some words or point at a paragraph first'); return; }
  openComposer({ t, inline: sc ? inlineAnchor(sc) : null, quote: sc ? sc.quote : '', anchor: sc ? sc.rect : null });
}

function openComposer(ctx){
  const n = ctx.note;
  if (n) {
    composer = n.tagName === 'SPAN'
      ? { edit: true, chip: { line: +n.dataset.srcLine, idx: +n.dataset.idx }, quote: n.dataset.quote || '' }
      : { edit: true, line: +n.dataset.line, end: +n.dataset.end, quote: n.dataset.quote || '' };
    $('ctext').value = n.querySelector('.note-text').textContent;
  } else {
    const el = ctx.t.el;
    composer = { ...ctx.t, inline: ctx.inline, quote: ctx.quote, tag: el && el.tagName.toLowerCase(), sig: el && ownText(el) };
    $('ctext').value = '';
  }
  $('cquote').textContent = composer.quote ? `about “${composer.quote}”` : '';
  $('csave').textContent = composer.edit ? 'Save' : 'Add note';
  $('cremove').hidden = !composer.edit;
  addBtn.hidden = true;
  composerBox.hidden = false;
  const a = ctx.anchor || (n || ctx.t.el || document.body).getBoundingClientRect();
  const w = composerBox.offsetWidth, h = composerBox.offsetHeight;
  let left = a.left, top = a.bottom + 6;
  if (!a.width && !a.height) { left = (innerWidth - w) / 2; top = innerHeight / 3; }          // target not on screen
  else if (top + h > innerHeight - 8) top = a.top - h - 6;
  composerBox.style.left = Math.max(8, Math.min(left, innerWidth - w - 8)) + 'px';
  composerBox.style.top = Math.max(8, Math.min(top, innerHeight - h - 8)) + 'px';
  $('ctext').focus();
}
function closeComposer(){
  composer = null; composerBox.hidden = true;
  if (editing && cm) cm.focus();
  placeAddBtn();
}

// Things may have moved while the note was being typed (the AI edits too): find them again.
function currentTarget(c){
  if (!c.sig) return c;
  let best = null;
  for (const el of doc.querySelectorAll(c.tag + '[data-line]'))
    if (ownText(el) === c.sig && (!best || Math.abs(+el.dataset.line - c.first) < Math.abs(+best.dataset.line - c.first))) best = el;
  return (best && noteTarget(best)) || c;
}
function sameLine(inl){                              // editor line that still holds the text the note was made on
  const i = inl.line - 1;
  if (cm.getLine(i) === inl.src) return i;
  let found = -1;
  for (let j = 0; j < cm.lineCount(); j++)
    if (cm.getLine(j) === inl.src && (found < 0 || Math.abs(j - i) < Math.abs(found - i))) found = j;
  return found;
}
function chipRange(chip){                            // where an inline note sits in the editor
  const i = chip.line - 1, m = [...(cm.getLine(i) || '').matchAll(NOTE_ALL)][chip.idx];
  return m ? { i, from: m.index, to: m.index + m[0].length } : null;
}

function saveComposer(){
  const c = composer, text = oneLine($('ctext').value);
  if (!c) return;
  if (!text) { closeComposer(); return; }
  if (!ensureEditor()) { toast('The editor could not load, so the note was not saved'); return; }
  flushPreview();
  const comment = noteComment(text, c.quote), gone = msg => { toast(msg); closeComposer(); };
  if (c.chip) {
    const r = chipRange(c.chip);
    if (!r) return gone('That note has just changed — try again');
    cm.replaceRange(comment, { line: r.i, ch: r.from }, { line: r.i, ch: r.to }, '+note');
  } else if (c.edit) {
    const i = c.line - 1, line = cm.getLine(i) || '', last = Math.min(c.end, cm.lineCount()) - 1;
    if (!NOTE_SRC.test(line)) return gone('That note has just changed — try again');
    cm.replaceRange(line.slice(0, line.indexOf('<!--')) + comment, { line: i, ch: 0 }, { line: last, ch: cm.getLine(last).length }, '+note');
  } else if (c.inline) {
    const i = sameLine(c.inline);
    if (i < 0) return gone('That text has just changed — select it again');
    cm.replaceRange(comment, { line: i, ch: c.inline.ch }, undefined, '+note');
  } else {
    const t = currentTarget(c);
    const prefix = notePrefix(cm.getLine(t.first - 1) || '', t.el);
    let end = Math.min(t.end, cm.lineCount());
    while (end < cm.lineCount() && NOTE_SRC.test(cm.getLine(end))) end++;                    // below notes already there
    const lines = (t.table ? [prefix.trimEnd()] : []).concat(prefix + comment);
    if (end >= cm.lineCount()) { const n = cm.lineCount() - 1; cm.replaceRange('\n' + lines.join('\n'), { line: n, ch: cm.getLine(n).length }, undefined, '+note'); }
    else cm.replaceRange(lines.join('\n') + '\n', { line: end, ch: 0 }, undefined, '+note');
  }
  flashNote = text;
  getSelection().removeAllRanges();
  closeComposer();
}

function removeBlockNote(line, end){
  const i = line - 1, last = Math.min(end, cm.lineCount()) - 1;
  if (!NOTE_SRC.test(cm.getLine(i) || '')) return false;
  if (last + 1 < cm.lineCount()) cm.replaceRange('', { line: i, ch: 0 }, { line: last + 1, ch: 0 }, '+note');
  else cm.replaceRange('', i > 0 ? { line: i - 1, ch: cm.getLine(i - 1).length } : { line: 0, ch: 0 }, { line: last, ch: cm.getLine(last).length }, '+note');
  return true;
}
function removeNote(c){                              // c: a note being edited, or { line, end } of a block note
  if (!ensureEditor()) return;
  flushPreview();
  let ok;
  if (c.chip) { const r = chipRange(c.chip); ok = !!r; if (r) cm.replaceRange('', { line: r.i, ch: r.from }, { line: r.i, ch: r.to }, '+note'); }
  else ok = removeBlockNote(c.line, c.end);
  toast(ok ? 'Note removed' : 'That note has just changed — try again');
}

doc.addEventListener('click', e => {
  const chip = e.target.closest('span.note');
  if (chip) { e.preventDefault(); openComposer({ note: chip }); return; }
  const b = e.target.closest('aside.note button'); if (!b) return;
  const note = b.closest('aside.note');
  if (b.classList.contains('note-del')) removeNote({ line: +note.dataset.line, end: +note.dataset.end }); else openComposer({ note });
});
$('csave').onclick = saveComposer;
$('ccancel').onclick = closeComposer;
$('cremove').onclick = () => { const c = composer; if (c && c.edit) { removeNote(c); closeComposer(); } };
$('ctext').addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); saveComposer(); }
  else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeComposer(); }
});
$('notes').onclick = () => {                         // jump to the next note below the middle of the view
  if (mode === 'src') $('source').click();
  const notes = [...doc.querySelectorAll('.note')]; if (!notes.length) return;
  const v = viewBox(), mid = (v.top + v.bottom) / 2;
  const n = notes.find(el => el.getBoundingClientRect().top > mid + 4) || notes[0];
  n.scrollIntoView({ block: 'center' });
  n.classList.remove('changed'); void n.offsetWidth; n.classList.add('changed');
};

// ---------- review mode: what changed since the last checkpoint ----------
// The checkpoint is a saved copy of the file, kept by the app (not next to the file).
// Review compares it with the file as it is now, block by block and then word by word,
// and draws the result over the formatted view: added words green, removed words red.
// Notes for the AI are left out of the comparison.
const TOKEN = /\s+|[\p{L}\p{N}]+|[^\s\p{L}\p{N}]/gu;
const NOTE_LINE = /^[\s>]*<!--\s*NOTE FOR AI\b[\s\S]*-->\s*$/;
let review = store.get('review', false), ckpt = null, ckptLoading = false, reviewItems = [];

// Longest-common-subsequence diff of two arrays of keys.
// Returns, in order: ['=', i, j] (same), ['-', i] (only in a), ['+', j] (only in b).
function lcsDiff(a, b){
  const ops = [];
  let s = 0, ea = a.length, eb = b.length;
  while (s < ea && s < eb && a[s] === b[s]) s++;
  while (ea > s && eb > s && a[ea - 1] === b[eb - 1]) { ea--; eb--; }
  for (let i = 0; i < s; i++) ops.push(['=', i, i]);
  const n = ea - s, m = eb - s;
  if (n * m > 4e6) {                                   // too big to compare in detail: all of the middle changed
    for (let i = s; i < ea; i++) ops.push(['-', i]);
    for (let j = s; j < eb; j++) ops.push(['+', j]);
  } else if (n || m) {
    const w = m + 1, t = new Uint16Array((n + 1) * w);
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
      t[i * w + j] = a[s + i] === b[s + j] ? t[(i + 1) * w + j + 1] + 1 : Math.max(t[(i + 1) * w + j], t[i * w + j + 1]);
    let i = 0, j = 0;
    while (i < n && j < m) {
      if (a[s + i] === b[s + j]) { ops.push(['=', s + i, s + j]); i++; j++; }
      else if (t[(i + 1) * w + j] >= t[i * w + j + 1]) ops.push(['-', s + i++]);
      else ops.push(['+', s + j++]);
    }
    while (i < n) ops.push(['-', s + i++]);
    while (j < m) ops.push(['+', s + j++]);
  }
  for (let k = 0; ea + k < a.length; k++) ops.push(['=', ea + k, eb + k]);
  return ops;
}

// The text of a block itself: no notes, nothing drawn by review, no nested list.
function ownTextNodes(el){
  const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), out = [], li = el.tagName === 'LI';
  for (let n; (n = w.nextNode()); ) {
    const parent = n.parentElement;
    if (parent.closest('.note, .rv-del, .rv-old') || (li && parent.closest('li') !== el)) continue;
    out.push(n);
  }
  return out;
}
function leafText(el){ return ownTextNodes(el).map(n => n.data).join(''); }
const leafPics = el => [...el.getElementsByTagName('img')].filter(i => el.tagName !== 'LI' || i.closest('li') === el).map(picsIn).join('');
const leafKey = el => el.tagName + '|' + leafText(el).replace(/\s+/g, ' ').trim() + leafPics(el);
const reviewLeaves = root => [...root.querySelectorAll(LEAF)].filter(el => isLeaf(el) && el.tagName !== 'ASIDE' && !el.closest('.note'));
function ownRect(el){
  const sub = el.tagName === 'LI' && el.querySelector(':scope > ul, :scope > ol');
  if (!sub) return el.getBoundingClientRect();
  const r = new Range(); r.setStart(el, 0); r.setEndBefore(sub);
  return r.getBoundingClientRect();
}
// Source lines [from, to) of the block itself, or null when it has none of its own.
function leafLines(el, lines){
  const src = el.dataset.line ? el : el.querySelector('[data-line]:not(.lm)');
  if (!src) return null;
  const from = +src.dataset.line - 1;
  let to = +src.dataset.end || from + 1;
  if (el.tagName === 'LI') {
    const sub = el.querySelector(':scope > ul[data-line], :scope > ol[data-line]');
    if (sub) to = +sub.dataset.line - 1;
  }
  while (to > from + 1 && /^[>\s]*$/.test(lines[to - 1] || '')) to--;
  return [from, to];
}

// ----- the checkpoint -----
function makeCheckpoint(t, time){
  const tpl = document.createElement('template');      // parsed but never shown, so its images are not loaded
  tpl.innerHTML = md.render(t);
  const leaves = reviewLeaves(tpl.content);
  return { text: t, time, lines: t.split('\n'), leaves, keys: leaves.map(leafKey) };
}
async function setCheckpoint(t){
  const d = await (await fetch('__base', { method: 'POST', body: JSON.stringify({ text: t }) })).json();
  if (!d.time) throw new Error(d.error || 'could not save the checkpoint');
  ckpt = makeCheckpoint(t, d.time);
}
async function loadCheckpoint(){
  if (ckptLoading || !md || text === null || version === 'missing') return;
  ckptLoading = true;
  try {
    const d = await (await fetch('__base', { cache: 'no-store' })).json();
    if (d.missing) await setCheckpoint(text);           // first time this file is opened: start from how it is now
    else ckpt = makeCheckpoint(norm(d.text), d.time);
  } catch {}
  ckptLoading = false;
  if (review) rerender();
}
function rerender(){ if (text !== null && version !== 'missing') render({ ...meta, text }, true); }

// ----- which blocks changed -----
function wordBag(el){
  const m = new Map();
  for (const w of leafText(el).toLowerCase().match(/[\p{L}\p{N}]+/gu) || []) m.set(w, (m.get(w) || 0) + 1);
  return m;
}
function similar(a, b){                                 // share of words two blocks have in common, 0..1
  let common = 0, na = 0, nb = 0;
  for (const c of a.values()) na += c;
  for (const c of b.values()) nb += c;
  for (const [w, c] of a) common += Math.min(c, b.get(w) || 0);
  return na + nb ? 2 * common / (na + nb) : 1;
}
// Removed blocks D and added blocks A between two unchanged ones: find the pairs that are
// an old and a new version of the same block (same kind, at least half the words shared).
function pairUp(D, A){
  const out = [], n = D.length, m = A.length;
  if (!n || !m || n * m > 900) return [...D.map(o => ({ t: 'del', o })), ...A.map(e => ({ t: 'add', n: e }))];
  const bd = D.map(wordBag), ba = A.map(wordBag), w = m + 1, t = new Uint16Array((n + 1) * w), ok = new Uint8Array(n * m);
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) {
    const kind = TEXT_BLOCK.test(D[i].tagName) ? TEXT_BLOCK.test(A[j].tagName) : D[i].tagName === A[j].tagName;
    ok[i * m + j] = kind && similar(bd[i], ba[j]) >= 0.5 ? 1 : 0;
    t[i * w + j] = Math.max(t[(i + 1) * w + j], t[i * w + j + 1], ok[i * m + j] ? t[(i + 1) * w + j + 1] + 1 : 0);
  }
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (ok[i * m + j] && t[i * w + j] === t[(i + 1) * w + j + 1] + 1) out.push({ t: 'mod', o: D[i++], n: A[j++] });
    else if (t[(i + 1) * w + j] >= t[i * w + j + 1]) out.push({ t: 'del', o: D[i++] });
    else out.push({ t: 'add', n: A[j++] });
  }
  while (i < n) out.push({ t: 'del', o: D[i++] });
  while (j < m) out.push({ t: 'add', n: A[j++] });
  return out;
}

// ----- drawing -----
function locate(nodes, starts, pos, atEnd){             // character position in a block -> [text node, offset]
  let i = nodes.length - 1;
  while (i > 0 && (atEnd ? starts[i] >= pos : starts[i] > pos)) i--;
  return [nodes[i], pos - starts[i]];
}
function startsOf(nodes){ const out = []; let acc = 0; for (const n of nodes) { out.push(acc); acc += n.length; } return out; }

// A block that was edited: removed words go in as red <del>, added words are collected in `ins`.
function inlineDiff(o, el, ins){
  const before = ownTextNodes(el), a = leafText(o).match(TOKEN) || [], b = before.map(n => n.data).join('').match(TOKEN) || [];
  if (!before.length || a.length * b.length > 4e6 || leafPics(o) !== leafPics(el)) return false;         // another picture: the old and the new one are both shown
  const key = t => /^\s/.test(t) ? ' ' : t;             // any white space counts as the same
  const ops = lcsDiff(a.map(key), b.map(key));
  // A space between two changed words is taken along, so a rewritten phrase reads as one change.
  for (let p = 1; p < ops.length - 1; p++)
    if (ops[p][0] === '=' && /^\s/.test(b[ops[p][2]]) && ops[p - 1][0] !== '=' && ops[p + 1][0] !== '=') ops[p] = ['~', ops[p][1], ops[p][2]];
  const runs = [];
  let run = null, off = 0;
  for (const op of ops) {
    if (op[0] === '=') { run = null; off += b[op[2]].length; continue; }
    if (!run) runs.push(run = { at: off, to: off, del: '' });
    if (op[0] !== '+') run.del += a[op[1]];
    if (op[0] !== '-') { off += b[op[0] === '+' ? op[1] : op[2]].length; run.to = off; }
  }
  let starts = startsOf(before);
  for (const r of [...runs].reverse()) {                // back to front, so earlier positions stay valid
    if (!r.del.trim()) continue;
    const d = document.createElement('del');
    d.className = 'rv-del'; d.textContent = r.del.replace(/\s+/g, ' ');
    const [node, at] = locate(before, starts, r.at, false), where = new Range();
    where.setStart(node, at); where.insertNode(d);
  }
  const after = ownTextNodes(el), full = after.map(n => n.data).join('');
  starts = startsOf(after);
  for (const r of runs) {
    if (r.to <= r.at || !full.slice(r.at, r.to).trim()) continue;
    const g = new Range();
    g.setStart(...locate(after, starts, r.at, false)); g.setEnd(...locate(after, starts, r.to, true));
    ins.push(g);
  }
  return true;
}
// A copy of a block from the checkpoint, to show where it was removed.
function oldCopy(o){
  const c = o.cloneNode(true);
  c.querySelectorAll('.lm, .note' + (c.tagName === 'LI' ? ', ul, ol' : '')).forEach(x => x.remove());
  for (const x of [c, ...c.querySelectorAll('[data-line]')]) ['data-line', 'data-end', 'data-fence'].forEach(k => x.removeAttribute(k));
  c.classList.add('rv-old');
  return c;
}
function placeOld(c, o, anchor, prev){                  // anchor: the next block of the page; prev: the one before
  const tag = c.tagName, top = el => { while (el.parentElement && el.parentElement !== doc) el = el.parentElement; return el; };
  let wrapped = false;
  if (tag === 'LI' || tag === 'TR') {
    if (anchor && anchor.tagName === tag) return anchor.before(c);
    if (prev && prev.tagName === tag) return prev.after(c);
    const wrap = document.createElement(tag === 'TR' ? 'table' : o.parentElement && o.parentElement.tagName === 'OL' ? 'ol' : 'ul');
    wrap.className = 'rv-old-wrap';
    if (tag === 'TR') wrap.createTBody().append(c); else wrap.append(c);
    c = wrap; wrapped = true;
  }
  if (!anchor) return doc.append(c);
  (wrapped || !o.parentElement || /^(LI|TR)$/.test(anchor.tagName) ? top(anchor) : anchor).before(c);
}

// ----- undo: line ranges that differ between the checkpoint and the file -----
function lineHunks(oldLines, newLines){
  const strip = lines => {                              // notes are not part of the comparison
    const keys = [], idx = [];
    lines.forEach((l, i) => { if (!NOTE_LINE.test(l)) { keys.push(l.replace(NOTE_ALL, '')); idx.push(i); } });
    return { keys, idx };
  };
  const o = strip(oldLines), n = strip(newLines), ops = lcsDiff(o.keys, n.keys), out = [];
  const realO = k => k < o.idx.length ? o.idx[k] : oldLines.length, realN = k => k < n.idx.length ? n.idx[k] : newLines.length;
  const piece = (a0, a1, b0, b1) => out.push({ o0: realO(a0), o1: a1 > a0 ? o.idx[a1 - 1] + 1 : realO(a0), n0: realN(b0), n1: b1 > b0 ? n.idx[b1 - 1] + 1 : realN(b0) });
  let i = 0, j = 0;
  for (let p = 0; p < ops.length; ) {
    if (ops[p][0] === '=') { i++; j++; p++; continue; }
    const i0 = i, j0 = j;
    while (p < ops.length && ops[p][0] !== '=') { if (ops[p][0] === '-') i++; else j++; p++; }
    if (i - i0 === j - j0) for (let k = 0; k < i - i0; k++) piece(i0 + k, i0 + k + 1, j0 + k, j0 + k + 1);   // same number of lines: one by one
    else piece(i0, i, j0, j);
  }
  return out;
}
function replaceLines(a, b, lines){                     // editor lines [a, b) become `lines`
  const n = cm.lineCount(), txt = lines.join('\n'), end = { line: n - 1, ch: cm.getLine(n - 1).length };
  if (b < n) cm.replaceRange(lines.length ? txt + '\n' : '', { line: a, ch: 0 }, { line: b, ch: 0 }, '+review');
  else if (a > 0) cm.replaceRange(lines.length ? '\n' + txt : '', { line: a - 1, ch: cm.getLine(a - 1).length }, end, '+review');
  else cm.replaceRange(txt, { line: 0, ch: 0 }, end, '+review');
}
// What one change means in lines. Undo edits the file so that it matches the checkpoint again;
// "mark as read" (toCheckpoint) edits the checkpoint so that it matches the file. Either way the
// result is [{ a, b, lines }]: lines [a, b) of the text being edited become `lines`.
// An edited block is exchanged as a whole. A block that exists on one side only is taken out or
// put in on its own, so other changes in the same stretch of changed lines are left alone.
function editsFor(it, hunks, cur, toCheckpoint){
  const old = ckpt.lines, blank = l => /^[>\s]*$/.test(l || ''), out = [];
  const nl = it.n ? leafLines(it.n, cur) : null, ol = it.o ? leafLines(it.o, old) : null;
  const T = toCheckpoint ? old : cur, S = toCheckpoint ? cur : old;             // T is edited; S is what it should become
  const tr = toCheckpoint ? ol : nl, sr = toCheckpoint ? nl : ol, coming = toCheckpoint ? it.n : it.o;
  const exchange = it.kind === 'mod' || it.whole, takeOut = !exchange && (it.kind === 'add') !== !!toCheckpoint;
  const within = (k, r) => k >= r[0] && k < r[1];
  const own = (lines, r, lo, hi, all) => {            // the block's lines inside [lo, hi), with the blank line that goes with it
    if (all) return [lo, hi];
    let a = Math.max(lo, r[0]), b = Math.min(hi, r[1]);
    const b0 = b;
    while (b < hi && blank(lines[b])) b++;
    if (b === b0) while (a > lo && blank(lines[a - 1])) a--;
    return [a, b];
  };
  for (const h of hunks) {
    if (!((nl && h.n0 < nl[1] && h.n1 > nl[0]) || (ol && h.o0 < ol[1] && h.o1 > ol[0]))) continue;
    const [t0, t1, s0, s1] = toCheckpoint ? [h.o0, h.o1, h.n0, h.n1] : [h.n0, h.n1, h.o0, h.o1];
    if (exchange) { out.push({ a: t0, b: t1, lines: S.slice(s0, s1) }); continue; }
    if (takeOut) {
      if (!tr) continue;
      const all = s0 === s1 && T.slice(t0, t1).every((l, k) => blank(l) || within(t0 + k, tr));   // the whole stretch is this block
      const [a, b] = own(T, tr, t0, t1, all);
      if (b > a) out.push({ a, b, lines: [] });
    } else {
      if (!sr) continue;
      const all = t0 === t1 && S.slice(s0, s1).every((l, k) => blank(l) || within(s0 + k, sr));
      const [a, b] = own(S, sr, s0, s1, all), lines = S.slice(a, b), at = toCheckpoint ? t1 : t0;
      if (!lines.length) continue;
      if (!all && !/^(LI|TR)$/.test(coming.tagName)) {   // goes in among other lines: keep it a block of its own
        const quote = (lines[0].match(/^(?:\s*>)+/) || [''])[0];
        if (!blank(lines[lines.length - 1]) && at < T.length && !blank(T[at])) lines.push(quote);
        if (!blank(lines[0]) && at > 0 && !blank(T[at - 1])) lines.unshift(quote);
      }
      out.push({ a: at, b: at, lines });
    }
  }
  return out;
}
// Mark one change as read: the checkpoint takes over just that change; the others stay.
async function acceptItem(it){
  if (!it || !it.acc || !it.acc.length || !ckpt) { toast('Nothing to mark here'); return; }
  if (previewTimer || (cm && cm.getValue() !== text)) { flushPreview(); rerender(); toast('The text just changed — try again'); return; }
  const lines = ckpt.lines.slice();
  for (const e of [...it.acc].sort((x, y) => y.a - x.a)) lines.splice(e.a, e.b - e.a, ...e.lines);   // bottom up
  try { await setCheckpoint(lines.join('\n')); toast('Marked as read'); }
  catch { toast('Could not save the checkpoint'); }
  rerender();
}
function revertItem(it){
  if (!it || !it.edits || !it.edits.length || !ckpt) { toast('Nothing to undo here'); return; }
  if (!ensureEditor()) { toast('The editor could not load, so nothing was changed'); return; }
  if (previewTimer || cm.getValue() !== text) { flushPreview(); rerender(); toast('The text just changed — try again'); return; }
  const edits = [...it.edits].sort((x, y) => y.a - x.a);     // bottom up, so line numbers above stay right
  cm.operation(() => { for (const e of edits) replaceLines(e.a, e.b, e.lines); });
  toast(it.kind === 'add' ? 'Addition removed' : it.kind === 'del' ? 'Put back' : 'Change undone');
}

// ----- called on every render -----
function applyReview(){
  reviewItems = [];
  if (window.CSS && CSS.highlights) CSS.highlights.delete('rv-ins');
  $('rvbar').hidden = !review;
  document.body.classList.toggle('review', review);     // makes room in the margin for the two buttons per change
  setTopHeight();
  if (!review || !md) return;
  if (ckpt) {
    const news = reviewLeaves(doc), ops = lcsDiff(ckpt.keys, news.map(leafKey)), seq = [];
    for (let p = 0; p < ops.length; ) {                 // the blocks of both versions, in reading order
      if (ops[p][0] === '=') { seq.push({ t: '=', n: news[ops[p][2]] }); p++; continue; }
      const D = [], A = [];
      for (; p < ops.length && ops[p][0] !== '='; p++) { if (ops[p][0] === '-') D.push(ckpt.leaves[ops[p][1]]); else A.push(news[ops[p][1]]); }
      seq.push(...pairUp(D, A));
    }
    const next = [];                                    // for each entry: the next block that is on the page
    for (let q = seq.length - 1, nn = null; q >= 0; q--) { next[q] = nn; if (seq[q].n) nn = seq[q].n; }
    const ins = [];
    let prev = null;
    seq.forEach((e, q) => {
      if (e.t === '=') { prev = e.n; return; }
      if (e.t === 'mod' && TEXT_BLOCK.test(e.o.tagName) && TEXT_BLOCK.test(e.n.tagName) && inlineDiff(e.o, e.n, ins)) {
        reviewItems.push({ kind: 'mod', el: e.n, n: e.n, o: e.o }); prev = e.n; return;
      }
      const whole = e.t === 'mod';                      // an old and a new version shown one above the other
      if (e.o) {                                        // removed
        const c = oldCopy(e.o);
        placeOld(c, e.o, e.n || next[q], prev);
        reviewItems.push({ kind: 'del', el: c, o: e.o, n: whole ? e.n : null, whole }); prev = c;
      }
      if (e.n) {                                        // added: all of its text is new
        for (const node of ownTextNodes(e.n)) if (node.data.trim()) { const g = new Range(); g.selectNodeContents(node); ins.push(g); }
        reviewItems.push({ kind: 'add', el: e.n, n: e.n, o: whole ? e.o : null, whole }); prev = e.n;
      }
    });
    if (ins.length && window.CSS && CSS.highlights) { const h = new Highlight(...ins); h.priority = -1; CSS.highlights.set('rv-ins', h); }
    const cur = text.split('\n'), hunks = lineHunks(ckpt.lines, cur);
    for (const it of reviewItems) { it.edits = editsFor(it, hunks, cur, false); it.acc = editsFor(it, hunks, cur, true); }
  }
  const n = reviewItems.length;
  const when = ckpt ? new Date(ckpt.time).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '';
  $('rvinfo').textContent = !ckpt ? 'Loading the checkpoint…'
    : n ? `${n} unread change${n === 1 ? '' : 's'} · ✓ in the margin marks one as read · last marked as read ${when}`
        : `Nothing unread: no changes since ${when}`;
  $('rvnext').disabled = $('rvprev').disabled = $('rvmark').disabled = !n;
  $('rvinfo').title = n ? 'Next to each change in the left margin: ✓ marks only that change as read, ↩ undoes it' : '';
}

function gotoChange(dir){
  const els = reviewItems.map(it => it.el).filter(el => el.isConnected);
  if (!els.length) return;
  if (mode === 'src') $('source').click();
  const v = viewBox(), mid = (v.top + v.bottom) / 2;
  const el = dir > 0 ? els.find(x => x.getBoundingClientRect().top > mid + 4) || els[0]
                     : [...els].reverse().find(x => x.getBoundingClientRect().bottom < mid - 4) || els[els.length - 1];
  el.scrollIntoView({ block: 'center' });
  el.classList.remove('changed'); void el.offsetWidth; el.classList.add('changed');
}
$('review').onclick = () => {
  review = !review; store.set('review', review);
  $('review').setAttribute('aria-pressed', review);
  if (review && !ckpt) loadCheckpoint();
  rerender();
};
$('rvnext').onclick = () => gotoChange(1);
$('rvprev').onclick = () => gotoChange(-1);
$('rvmark').onclick = async () => {
  if (text === null || version === 'missing') return;
  try { await setCheckpoint(text); toast('Checkpoint set — everything is marked as read'); }
  catch { toast('Could not save the checkpoint'); }
  rerender();
};

function setTopHeight(){ document.documentElement.style.setProperty('--toph', $('top').offsetHeight + 'px'); }

// ---------- outline: the headings, with the words in each section ----------
let outlineOn = store.get('outline', false), heads = [];
const outlineBox = $('outline');

function buildOutline(){
  document.body.classList.toggle('outline', outlineOn);
  outlineBox.hidden = !outlineOn;
  $('outlinebtn').setAttribute('aria-pressed', outlineOn);
  heads = [];
  if (!outlineOn) return;
  // Walk the blocks in reading order: a heading starts a section, everything else counts towards the current one.
  let cur = null;
  for (const el of doc.querySelectorAll(LEAF)) {
    if (!isLeaf(el) || el.tagName === 'ASIDE' || el.closest('.note, .rv-old, .rv-old-wrap')) continue;   // notes and removed text are not counted
    if (/^H[1-6]$/.test(el.tagName)) heads.push(cur = { el, level: +el.tagName[1], title: oneLine(leafText(el)) || '(no title)', own: 0, changes: 0 });
    else if (cur) cur.own += countWords(leafText(el));
  }
  if (review) for (const it of reviewItems) {           // which section each change is in
    let k = -1;
    for (let i = 0; i < heads.length; i++) {
      if (heads[i].el === it.el || (heads[i].el.compareDocumentPosition(it.el) & Node.DOCUMENT_POSITION_FOLLOWING)) k = i; else break;
    }
    if (k >= 0) heads[k].changes++;
  }
  const min = Math.min(...heads.map(h => h.level)), frag = document.createDocumentFragment();
  heads.forEach((h, i) => {
    h.words = h.own; h.chg = h.changes;                 // a section includes its subsections
    for (let j = i + 1; j < heads.length && heads[j].level > h.level; j++) { h.words += heads[j].own; h.chg += heads[j].changes; }
    const b = document.createElement('button');
    b.className = 'ol' + (h.level === min ? ' top' : ''); b.dataset.i = i;
    b.style.paddingLeft = (10 + (h.level - min) * 14) + 'px';
    b.title = `${h.title} — ${h.words.toLocaleString()} words in this section (headings not counted)`;
    const t = document.createElement('span'); t.className = 't'; t.textContent = h.title; b.append(t);
    if (h.chg) { const c = document.createElement('span'); c.className = 'c'; c.textContent = h.chg; c.title = `${h.chg} change${h.chg === 1 ? '' : 's'} since the checkpoint`; b.append(c); }
    const n = document.createElement('span'); n.className = 'n'; n.textContent = h.words.toLocaleString(); b.append(n);
    frag.append(b);
  });
  if (!heads.length) { const e = document.createElement('div'); e.className = 'empty'; e.textContent = 'No headings in this document yet.'; frag.append(e); }
  outlineBox.replaceChildren(frag);
  markSection();
}

// Highlight the section at the top of the view, and keep it visible in the sidebar.
function markSection(){
  if (!outlineOn || !heads.length || mode === 'src') return;
  const limit = viewBox().top + 90;
  let k = -1;
  for (let i = 0; i < heads.length; i++) { if (heads[i].el.getBoundingClientRect().top <= limit) k = i; else break; }
  const sc = editing ? $('view') : document.documentElement;   // scrolled to the very end: the last section, even if its heading is lower
  if (sc.scrollHeight - sc.clientHeight > 2 && sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 2) k = heads.length - 1;
  [...outlineBox.children].forEach((b, i) => b.classList.toggle('cur', i === k));
  const cur = outlineBox.children[k];
  if (!cur) return;
  const box = outlineBox.getBoundingClientRect(), r = cur.getBoundingClientRect();
  if (r.top < box.top + 4) outlineBox.scrollTop -= box.top - r.top + 12;
  else if (r.bottom > box.bottom - 4) outlineBox.scrollTop += r.bottom - box.bottom + 12;
}
let spyFrame = 0;
const spy = () => { cancelAnimationFrame(spyFrame); spyFrame = requestAnimationFrame(markSection); };
addEventListener('scroll', spy, { passive: true });
$('view').addEventListener('scroll', spy, { passive: true });
addEventListener('resize', spy);

outlineBox.addEventListener('click', e => {
  const b = e.target.closest('.ol'), h = b && heads[+b.dataset.i];
  if (!h || !h.el.isConnected) return;
  const line = +h.el.dataset.line;
  if (mode === 'src') { const row = src.children[line - 1]; if (row) row.scrollIntoView({ block: 'start' }); }
  else h.el.scrollIntoView({ block: 'start' });
  if (editing && cm && line) { cm.setCursor(line - 1, 0); cm.scrollIntoView({ line: line - 1, ch: 0 }, 80); }   // the editor goes there too
  spy();
});
function setOutline(on){
  outlineOn = on;
  buildOutline();
  if (cm) cm.refresh();
  relayout();
}
$('outlinebtn').onclick = () => { store.set('outline', !outlineOn); setOutline(!outlineOn); };

// ---------- find (Ctrl+F) ----------
// Searches what you are looking at: the editor in edit mode, otherwise the formatted
// text or the source view. Highlights use the CSS Highlight API, so the page itself
// (and its line numbers) is never modified.
const findBox = $('find'), findQ = $('findq');
let findMatches = [], findIdx = -1, findCase = false, findIn = null, cmFindMarks = [], cmFindCur = null;

window.openFind = () => {
  const sel = (editing && cm && cm.hasFocus()) ? cm.getSelection() : String(getSelection());
  if (sel && !sel.includes('\n') && sel.length < 200) findQ.value = sel;
  findBox.hidden = false;
  findBox.style.top = ($('top').getBoundingClientRect().bottom + 8) + 'px';
  findQ.focus(); findQ.select();
  runFind(true);
};
function closeFind(){
  findBox.hidden = true;
  clearFind();
  $('findn').textContent = '';
  if (editing && cm) cm.focus();
}
function refreshFind(fromHere){ if (!findBox.hidden) runFind(fromHere); }

function clearFind(){
  if (window.CSS && CSS.highlights) { CSS.highlights.delete('find'); CSS.highlights.delete('find-cur'); }
  cmFindMarks.forEach(m => m.clear()); cmFindMarks = [];
  if (cmFindCur) { cmFindCur.clear(); cmFindCur = null; }
  findMatches = []; findIdx = -1;
}

// All matches of q in the text under root, as DOM Ranges (they may cross bold/italic tags).
function textMatches(root, q){
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes = []; let all = '';
  for (let n; (n = walker.nextNode()); ) { if (n.parentElement.closest('.sl > .n, .rv-del, .rv-old')) continue; nodes.push([n, all.length]); all += n.data; }
  const hay = findCase ? all : all.toLowerCase(), needle = findCase ? q : q.toLowerCase();
  const out = []; let ni = 0;
  const at = pos => { while (ni < nodes.length - 1 && nodes[ni + 1][1] <= pos) ni++; return [nodes[ni][0], pos - nodes[ni][1]]; };
  for (let i = hay.indexOf(needle); i !== -1 && out.length < 5000; i = hay.indexOf(needle, i + needle.length)) {
    const r = new Range();
    r.setStart(...at(i));
    r.setEnd(...at(i + needle.length));
    out.push(r);
  }
  return out;
}

function runFind(fromHere){
  const q = findQ.value, keep = findIdx;
  clearFind();
  findIn = editing && cm ? 'cm' : (mode === 'src' ? 'src' : 'doc');
  if (q) {
    if (findIn === 'cm') {
      const cur = cm.getSearchCursor(q, CodeMirror.Pos(cm.firstLine(), 0), { caseFold: !findCase });
      while (cur.findNext() && findMatches.length < 5000) {
        findMatches.push({ from: cur.from(), to: cur.to() });
        cmFindMarks.push(cm.markText(cur.from(), cur.to(), { className: 'cm-find' }));
      }
    } else {
      findMatches = textMatches(findIn === 'src' ? src : doc, q);
    }
  }
  if (findMatches.length) findIdx = fromHere ? firstFromHere() : Math.min(Math.max(keep, 0), findMatches.length - 1);
  paintFind(fromHere);
}

// The first match at or after what is on screen (or the editor cursor).
function firstFromHere(){
  if (findIn === 'cm') {
    const c = cm.getCursor('from');
    const i = findMatches.findIndex(m => CodeMirror.cmpPos(m.from, c) >= 0);
    return i === -1 ? 0 : i;
  }
  const top = viewBox().top;
  const i = findMatches.findIndex(r => r.getBoundingClientRect().bottom > top);
  return i === -1 ? 0 : i;
}
function viewBox(){
  if (editing) return $('view').getBoundingClientRect();
  return { top: $('top').getBoundingClientRect().bottom, bottom: innerHeight };
}

function paintFind(scroll){
  if (findIn === 'cm') {
    if (findIdx >= 0) {
      const m = findMatches[findIdx];
      cmFindCur = cm.markText(m.from, m.to, { className: 'cm-find-cur' });
      if (scroll) { cm.setSelection(m.from, m.to, { scroll: false }); cm.scrollIntoView({ from: m.from, to: m.to }, 120); }
    }
  } else if (window.CSS && CSS.highlights) {
    if (findMatches.length) CSS.highlights.set('find', new Highlight(...findMatches));
    if (findIdx >= 0) {
      const cur = new Highlight(findMatches[findIdx]);
      cur.priority = 1;
      CSS.highlights.set('find-cur', cur);
      if (scroll) {
        const r = findMatches[findIdx], box = r.getBoundingClientRect(), v = viewBox();
        if (box.top < v.top + 30 || box.bottom > v.bottom - 30) r.startContainer.parentElement.scrollIntoView({ block: 'center' });
      }
    }
  }
  const n = findMatches.length, none = findQ.value && !n;
  findQ.classList.toggle('none', !!none);
  $('findn').textContent = !findQ.value ? '' : none ? 'No results'
    : `${findIdx + 1} of ${n >= 5000 ? '5000+' : n} · line ${findLine()}`;
}

// Source line of the current match, so you can point the AI at it.
function findLine(){
  if (findIdx < 0) return '';
  if (findIn === 'cm') return findMatches[findIdx].from.line + 1;
  const r = findMatches[findIdx], node = r.startContainer.parentElement;
  if (findIn === 'src') { const row = node.closest('.sl'); return row ? row.querySelector('.n').dataset.line : ''; }
  const el = node.closest('[data-line]');
  if (!el) return '';
  let line = +el.dataset.line;
  if (el.tagName === 'CODE') {
    const before = new Range(); before.setStart(el, 0); before.setEnd(r.startContainer, r.startOffset);
    return line + (el.hasAttribute('data-fence') ? 1 : 0) + before.toString().split('\n').length - 1;
  }
  for (const m of el.querySelectorAll('.lm')) if (r.comparePoint(m, 0) <= 0) line = +m.dataset.line;
  return line;
}

function stepFind(d){
  if (findBox.hidden) return openFind();
  if (!findMatches.length) return;
  if (cmFindCur) { cmFindCur.clear(); cmFindCur = null; }
  findIdx = (findIdx + d + findMatches.length) % findMatches.length;
  paintFind(true);
}

let findTimer = 0, findPending = false;
findQ.addEventListener('input', () => {
  clearTimeout(findTimer); findPending = true;
  findTimer = setTimeout(() => { findPending = false; runFind(true); }, 80);
});
findQ.addEventListener('keydown', e => {
  if (e.key === 'Enter') {
    e.preventDefault();
    if (findPending) { clearTimeout(findTimer); findPending = false; runFind(true); }   // still typing: jump to the first match
    else stepFind(e.shiftKey ? -1 : 1);
  }
  else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeFind(); }
});
$('findnext').onclick = () => stepFind(1);
$('findprev').onclick = () => stepFind(-1);
$('findclose').onclick = closeFind;
$('findcase').onclick = () => {
  findCase = !findCase;
  $('findcase').setAttribute('aria-pressed', findCase);
  runFind(false); findQ.focus();
};

// ---------- UI ----------
function toast(msg, ms = 1300){ const t = $('toast'); t.textContent = msg; t.classList.add('show'); clearTimeout(toast.h); toast.h = setTimeout(() => t.classList.remove('show'), ms); }
function copyLine(line, end){
  const s = end > line ? `lines ${line}–${end}` : `line ${line}`;
  (navigator.clipboard ? navigator.clipboard.writeText(s) : Promise.reject()).then(() => toast(`Copied “${s}”`), () => toast(s));
}
gutter.addEventListener('click', e => {
  const ok = e.target.closest('.rv-ok');
  if (ok) { acceptItem(reviewItems[+ok.dataset.i]); return; }
  const u = e.target.closest('.rv-undo');
  if (u) { revertItem(reviewItems[+u.dataset.i]); return; }
  const n = e.target.closest('.ln'); if (n) copyLine(+n.dataset.line, +n.dataset.end);
});
src.addEventListener('click', e => { const n = e.target.closest('.n'); if (n) copyLine(+n.dataset.line, +n.dataset.line); });

function applyMode(){
  if (!md) mode = 'src';
  $('source').setAttribute('aria-pressed', mode === 'src');
  doc.hidden = mode === 'src'; src.hidden = mode !== 'src';
  layout();
  refreshFind(true);
}
function applyFont(){
  const root = document.documentElement.style;
  root.setProperty('--fs', fs + 'px');
  root.setProperty('--font', font);
  const sel = $('font');
  if (![...sel.options].some(o => o.value === font)) {   // a custom font typed earlier
    const o = new Option(font.split(',')[0].replace(/"/g, ''), font);
    sel.insertBefore(o, sel.lastElementChild);
  }
  sel.value = font;
  layout();
}
$('font').onchange = e => {
  let v = e.target.value;
  if (v === 'custom') {
    const name = prompt('Name of any font installed on your computer (e.g. "Garamond"):');
    if (!name || !name.trim()) { e.target.value = font; return; }
    v = `"${name.trim().replace(/"/g, '')}",Georgia,serif`;
  }
  font = v; store.set('font', font); applyFont();
  if (cm) cm.refresh();
};
$('source').onclick = () => { mode = mode === 'src' ? 'doc' : 'src'; store.set('mode', mode); applyMode(); };
$('follow').onclick = () => { follow = !follow; store.set('follow', follow); $('follow').setAttribute('aria-pressed', follow); };
$('smaller').onclick = () => { fs = Math.max(12, fs - 1); store.set('fs', fs); applyFont(); if (cm) cm.refresh(); };
$('bigger').onclick = () => { fs = Math.min(30, fs + 1); store.set('fs', fs); applyFont(); if (cm) cm.refresh(); };
function openFile(){ if (shell) shell.openFiles(); }
function toggleFullscreen(){
  if (shell && shell.toggleFullscreen) return shell.toggleFullscreen();
  if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen().catch(() => {});
}
$('full').onclick = toggleFullscreen;
$('open').onclick = openFile;
if (shell) $('open').hidden = false;

$('asmap').onclick = async () => { await flushSave(); location.href = location.pathname; };

// Hooks the tab shell calls.
window.flushSave = async () => { if (cm && dirty && !conflict) await saveNow(); };
window.onTabShown = () => { if (cm) cm.refresh(); relayout(); checkPictures(); };
window.onSetting = (k, v) => {
  SETTINGS[k] = v;
  if (k === 'theme') { theme = v; applyTheme(); }
  if (k === 'fs') { fs = v; applyFont(); if (cm) cm.refresh(); }
  if (k === 'font') { font = v; applyFont(); if (cm) cm.refresh(); }
  if (k === 'follow') { follow = v; $('follow').setAttribute('aria-pressed', follow); }
  if (k === 'review') { review = v; $('review').setAttribute('aria-pressed', review); rerender(); }
  if (k === 'outline') setOutline(v);
};

// ---------- theme ----------
const THEMES = { auto: '◐ Auto', light: '☀ Light', dark: '☾ Dark' };
const systemDark = matchMedia('(prefers-color-scheme: dark)');
let theme = store.get('theme', 'auto');
function applyTheme(){
  if (theme === 'auto') delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  $('theme').textContent = THEMES[theme];
  const dark = theme === 'dark' || (theme === 'auto' && systemDark.matches);
  const pv = PV();
  if (pv && pv.api && pv.api.set_dark) pv.api.set_dark(dark);
}
$('theme').onclick = () => {
  theme = { auto: 'light', light: 'dark', dark: 'auto' }[theme];
  store.set('theme', theme); applyTheme();
};
systemDark.addEventListener('change', applyTheme);
applyTheme();
// Dropping a file must never navigate the app away from itself.
addEventListener('dragover', e => e.preventDefault());
addEventListener('dragenter', () => { if (shell) shell.showDropZone(); });
addEventListener('drop', e => e.preventDefault());
addEventListener('keydown', e => {
  if (shell && (e.ctrlKey || e.metaKey) && shell.tabKey(e)) { e.preventDefault(); return; }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') { e.preventDefault(); openFind(); return; }
  if (e.key === 'F3') { e.preventDefault(); if (findBox.hidden) openFind(); else stepFind(e.shiftKey ? -1 : 1); return; }
  if (e.key === 'Escape' && !findBox.hidden) { closeFind(); return; }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'm') { e.preventDefault(); addNoteHere(); return; }
  if (e.key === 'F11' && shell) { e.preventDefault(); toggleFullscreen(); return; }   // in a browser, F11 is the browser's own
  if (e.key === 'Escape' && shell && shell.isFullscreen()) { shell.toggleFullscreen(); return; }
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest('.CodeMirror, input, textarea, select')) return;
  const k = e.key.toLowerCase();
  if (k === 's') $('source').click();
  if (k === 'e') { e.preventDefault(); $('edit').click(); }
  if (k === 't') $('theme').click();
  if (k === 'n') { e.preventDefault(); addNoteHere(); }
  if (k === 'r') $('review').click();
  if (k === 'o') $('outlinebtn').click();
});
$('follow').setAttribute('aria-pressed', follow);
$('review').setAttribute('aria-pressed', review);
$('rvbar').hidden = !review;

let raf = 0;
const relayout = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(layout); };
new ResizeObserver(relayout).observe(doc);
// The sidebar and "jump to heading" need to know how tall the sticky top rows are.
new ResizeObserver(setTopHeight).observe($('top'));
doc.addEventListener('load', e => { relayout(); if (editing && e.target === caretPic && performance.now() - pastedAt < 4000) { placeCaret(); syncPreview(); } }, true);   // images; one that you just pasted comes in view
if (document.fonts) document.fonts.ready.then(relayout);

document.addEventListener('visibilitychange', () => { if (!document.hidden) checkPictures(); });
applyFont(); applyMode(); buildOutline(); poll(); checkPictures();
if (store.get('editing', false)) setEditing(true);
</script>
</body>
</html>
"""


def pick_file():
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title="Open a Markdown file to watch",
            filetypes=[("Markdown", "*.md *.markdown *.txt"), ("All files", "*.*")],
        )
        root.destroy()
        return path or None
    except Exception:
        return None


TAB_PATH = re.compile(r"^/t/([^/]+)/(.*)$")
LARGEST = 50_000_000  # bytes, of a picture that is pasted


def make_handler(state, activity, extra=None):
    """Serves the viewer for one or more files.

    state["tabs"] maps a tab id to a file path. URLs under /t/<id>/ belong to that
    tab; any other URL belongs to state["default"]. `extra(handler, method, url)`
    may answer app-only routes first (return True when it did).
    """
    save_lock = threading.Lock()
    asked = {}  # map file -> a question from mindmap.py to the page that shows it: how does it look, what is selected, zoom in on this
    watched = {}  # map file -> until when we can be sure that a page shows it as a map
    ask_lock = threading.Lock()

    def ask_page(path, want):
        """Let the page that shows this map answer a question. None when no page answers."""
        question = {"want": want, "answer": None, "done": threading.Event()}
        with ask_lock:  # one question at a time
            if time.monotonic() > watched.get(path, 0):
                return None
            asked[path] = question
            question["done"].wait(5)
            asked.pop(path, None)
        return question["answer"]

    def current_version(path):
        try:
            st = os.stat(path)
        except OSError:
            return "missing"
        return f"{st.st_mtime_ns}-{st.st_size}"

    def wait_for_change(path, seen, seconds):
        end, version = time.monotonic() + seconds, current_version(path)
        while time.monotonic() < end and not (version == seen and path in asked):
            if version != seen:
                time.sleep(0.015)  # some programs empty a file before they fill it: wait until it holds still
                now = current_version(path)
                if now == version and (not now.endswith("-0") or time.monotonic() > end - 1):
                    return now
                version = now
                continue
            time.sleep(0.03)
            version = current_version(path)
        return version

    def patiently(path, mode, data=None):
        """Read or write the whole file. Another program may hold it for a moment (saving, syncing, scanning)."""
        for left in range(30, -1, -1):
            try:
                with open(path, mode) as f:
                    return f.read() if data is None else f.write(data)
            except PermissionError:
                if not left:
                    raise
                time.sleep(0.01)

    def next_to(md_path, rest):
        """The full path of a file in the folder of the document or below it. None for anything outside it."""
        folder = os.path.realpath(os.path.dirname(md_path))
        try:
            full = os.path.realpath(os.path.join(folder, rest))
        except (OSError, ValueError):
            return None
        return full if full.startswith(os.path.join(folder, "")) else None

    def picture_version(md_path, path):
        """What the page compares to see that a picture was saved again."""
        full = next_to(md_path, unquote(path)) if isinstance(path, str) else None
        return "outside" if not full else current_version(full) if os.path.isfile(full) else "missing"

    def read_text(path):
        return patiently(path, "rb").decode("utf-8-sig", errors="replace")

    def write_text(path, text):
        # Keep the file's existing line endings and BOM.
        crlf = bom = False
        try:
            old = patiently(path, "rb")
            crlf, bom = b"\r\n" in old, old.startswith(codecs.BOM_UTF8)
        except OSError:
            pass
        text = text.replace("\r\n", "\n")
        if crlf:
            text = text.replace("\n", "\r\n")
        patiently(path, "wb", (codecs.BOM_UTF8 if bom else b"") + text.encode("utf-8"))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, body=b"", ctype="text/plain; charset=utf-8", keep=False):
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "private, max-age=31536000, immutable" if keep else "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body:
                    self.wfile.write(body)
            except ConnectionError:  # the page stopped waiting (its tab was closed or hidden)
                self.close_connection = True

        def send_json(self, obj, code=200):
            self.send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

        def read_json(self):
            return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8"))

        def target(self):
            """(url, path inside the tab, file of that tab or None)"""
            url = urlsplit(self.path)
            m = TAB_PATH.match(unquote(url.path))
            tab, rest = (m.group(1), m.group(2)) if m else (state.get("default"), unquote(url.path).lstrip("/"))
            return url, rest, state["tabs"].get(tab)

        def do_GET(self):
            if extra and extra(self, "GET", urlsplit(self.path)):
                return
            url, rest, md_path = self.target()

            if rest.startswith("__vendor/"):
                path = vendor_file(os.path.basename(rest))
                if not path:
                    return self.send(404, b"not found")
                with open(path, "rb") as f:
                    body = f.read()
                return self.send(200, body, mimetypes.guess_type(path)[0] or "application/octet-stream")

            if md_path is None:
                return self.send(404, b"no such file")
            name = os.path.basename(md_path)

            if rest == "":
                settings, page = json.dumps(load_settings()).replace("<", "\\u003c"), HTML
                if is_map(md_path) and parse_qs(url.query).get("view") != ["text"]:
                    with open(MAP_PAGE, encoding="utf-8") as f:
                        page = f.read()
                return self.send(200, page.replace("__SETTINGS__", settings).encode("utf-8"), "text/html; charset=utf-8")

            if rest == "__base":  # the text as it was at the last review checkpoint
                try:
                    cp = checkpoint_file(md_path)
                    with open(cp, "rb") as f:
                        text = f.read().decode("utf-8", errors="replace")
                    return self.send_json({"text": text, "time": int(os.path.getmtime(cp) * 1000)})
                except OSError:
                    return self.send_json({"missing": True})

            if rest == "__md":
                activity["poll"] = time.monotonic()
                query = parse_qs(url.query)
                seen = query.get("v", [""])[0]
                version = current_version(md_path)
                if "wait" in query:  # the map asks once and gets its answer the moment the file changes
                    wait = min(25, int(query["wait"][0]))
                    watched[md_path] = time.monotonic() + wait + 4
                    version = wait_for_change(md_path, seen, wait)
                    if md_path in watched:
                        watched[md_path] = time.monotonic() + 4
                    question = asked.get(md_path)
                    if question and version == seen:  # first let the page catch up with the file
                        return self.send_json({**question["want"], "look": True})
                if version == seen:
                    return self.send(204)
                if version == "missing":
                    return self.send_json({"v": "missing", "missing": True, "name": name, "path": md_path})
                try:
                    text = read_text(md_path)
                except OSError:
                    return self.send(204)  # file locked mid-save; the next poll picks it up
                return self.send_json({"v": version, "text": text, "name": name, "path": md_path})

            # Anything else: serve files next to the Markdown file (images etc.).
            full = next_to(md_path, rest)
            if not full or not os.path.isfile(full):
                return self.send(404, b"not found")
            version = current_version(full)
            try:
                body = patiently(full, "rb")
            except OSError:
                return self.send(503, b"in use by another program")
            kind = PICTURES.get(os.path.splitext(full)[1].lower()) or mimetypes.guess_type(full)[0] or "application/octet-stream"
            # with its version in the address a picture never changes, so the page has to load it only once
            self.send(200, body, kind, keep=parse_qs(url.query).get("v") == [version] == [current_version(full)])

        def do_POST(self):
            if extra and extra(self, "POST", urlsplit(self.path)):
                return
            url, rest, md_path = self.target()
            if url.path == "/__look":  # mindmap.py asks the page something
                try:
                    want = self.read_json()
                    key = os.path.normcase(os.path.abspath(want.pop("path")))
                except (ValueError, KeyError, TypeError):
                    return self.send_json({"error": "bad request"}, 400)
                shown = next((p for p in list(state["tabs"].values()) if os.path.normcase(os.path.abspath(p)) == key), None)
                answer = ask_page(shown, {"picture": False, **want}) if shown else None
                return self.send_json(answer or {"error": "not on screen"}, 200 if answer else 404)
            if rest == "__looks":  # the page answers
                question = asked.get(md_path)
                try:
                    answer = self.read_json()
                except ValueError:
                    answer = None
                if question and isinstance(answer, dict) and (answer.get("picture") or not question["want"]["picture"]):
                    question["answer"] = answer
                    question["done"].set()
                return self.send(204)
            if rest == "__images":  # the page asks once a second whether its pictures were saved again
                try:
                    paths = self.read_json()["paths"][:5000]
                except (ValueError, KeyError, TypeError):
                    return self.send_json({"error": "bad request"}, 400)
                return self.send_json({"versions": [picture_version(md_path, p) if md_path else "missing" for p in paths]})
            if rest == "__paste":  # a picture from the clipboard becomes a file next to the document
                host, size = self.headers.get("Host") or "", int(self.headers.get("Content-Length") or 0)
                data = self.rfile.read(size) if 0 < size <= LARGEST else b""  # also when it is refused: with the rest still on its way, the answer would get lost
                if self.headers.get("Origin") != "http://" + host or not re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d+)?", host) or not (self.headers.get("Content-Type") or "").startswith("image/"):
                    return self.send_json({"error": "not allowed"}, 403)  # only our own pages may write files
                if md_path is None:
                    return self.send_json({"error": "this file is no longer open"}, 404)
                if not 0 < size <= LARGEST:
                    return self.send_json({"error": f"larger than {LARGEST // 1_000_000} MB"}, 413)
                query, ending = parse_qs(url.query), picture_kind(data)
                name = os.path.basename(query.get("name", [""])[0].replace("\\", "/"))  # a screenshot has no name
                if not ending or len(data) != size:
                    return self.send_json({"error": "this is not a picture that can be shown"}, 415)
                folder = os.path.realpath(os.path.dirname(md_path))
                try:
                    path = there = already_there(folder, name, size, float(query.get("time", ["0"])[0])) if name else None
                    if not path or os.path.splitext(path)[1].lower() not in PICTURES:  # .jfif is a jpg that a page cannot name
                        there = None
                        own = os.path.splitext(name)[0] if name else re.sub(r"(\.map)?\.[^.]+$", "", os.path.basename(md_path), flags=re.I)
                        own = re.sub(r"[^\w.-]+", "-", own).strip("-.")[:60] or "picture"
                        path = "images/" + keep_picture(os.path.join(folder, "images"), own, ending, data, numbered=not name)
                    version = current_version(os.path.join(folder, path))
                except (OSError, ValueError) as e:
                    return self.send_json({"error": getattr(e, "strerror", None) or str(e)}, 500)
                return self.send_json({"path": path, "code": picture(path.replace("%", "%25").replace("#", "%23")), "v": version, "new": not there})
            if rest == "__save":
                activity["poll"] = time.monotonic()
                if md_path is None:
                    return self.send_json({"error": "this file is no longer open"}, 404)
                try:
                    req = self.read_json()
                    text, base = req["text"], req["base"]
                except (ValueError, KeyError, TypeError):
                    return self.send_json({"error": "bad request"}, 400)
                with save_lock, only_one(md_path):
                    current = current_version(md_path)
                    if current != base:  # changed on disk since the editor last saw it
                        body = {"v": current, "missing": current == "missing", "text": "" if current == "missing" else read_text(md_path)}
                        return self.send_json(body, 409)
                    try:
                        write_text(md_path, text)
                    except OSError as e:
                        return self.send_json({"error": getattr(e, "strerror", None) or str(e)}, 500)
                    return self.send_json({"v": current_version(md_path)})
            if rest == "__base":
                if md_path is None:
                    return self.send_json({"error": "this file is no longer open"}, 404)
                try:
                    text = self.read_json()["text"]
                    cp = checkpoint_file(md_path)
                    os.makedirs(os.path.dirname(cp), exist_ok=True)
                    with open(cp, "wb") as f:
                        f.write(text.encode("utf-8"))
                    return self.send_json({"time": int(os.path.getmtime(cp) * 1000)})
                except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
                    return self.send_json({"error": getattr(e, "strerror", None) or str(e)}, 500)
            if rest == "__settings":
                try:
                    changes = self.read_json()
                    if isinstance(changes, dict):
                        update_settings(changes)
                except (ValueError, OSError):
                    pass
                return self.send(204)
            if rest == "__bye":
                activity["bye"] = time.monotonic()
                watched.pop(md_path, None)
            self.send(204)

    return Handler


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows reuse would let two copies share one port

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def watchdog(server, activity):
    """Stop the server once no browser tab is watching any more."""
    started = time.monotonic()
    while True:
        time.sleep(2)
        now, last, bye = time.monotonic(), activity["poll"], activity["bye"]
        if last is None:
            if now - started > 120:  # the browser never connected
                break
        elif bye and bye > last and now - bye > 6:  # tab closed (a reload would have polled again)
            break
        elif now - last > 300:  # tab gone without saying goodbye (crash, sleep)
            break
    server.shutdown()


def main():
    if sys.stderr is None:  # started via pythonw (double-click): keep errors in a log
        sys.stdout = sys.stderr = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mdview.log"), "a", encoding="utf-8")

    ap = argparse.ArgumentParser(description="Live Markdown viewer with source line numbers.")
    ap.add_argument("file", nargs="?", help="Markdown file to watch (a picker opens if omitted)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    args = ap.parse_args()

    path = args.file or pick_file()
    if not path:
        print("No file chosen.")
        return 1
    path = os.path.abspath(path)

    activity = {"poll": None, "bye": None}
    handler = make_handler({"tabs": {"0": path}, "default": "0"}, activity)
    try:
        server = Server(("127.0.0.1", args.port), handler)
    except OSError:
        server = Server(("127.0.0.1", 0), handler)  # port busy (another viewer): pick a free one
    url = f"http://localhost:{server.server_address[1]}/"

    print(f"Watching  {path}")
    print(f"Viewer at {url}")
    print("Stops by itself when you close the browser tab (or press Ctrl+C).")
    threading.Thread(target=watchdog, args=(server, activity), daemon=True).start()
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
