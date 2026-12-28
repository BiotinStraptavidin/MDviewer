"""MD Viewer - live Markdown viewer and editor in its own window, with tabs.

Usage:
    pyw mdviewer_app.pyw [file.md ...]

Same viewer as mdview.py, shown in a desktop window (Edge WebView2). One window
holds every open file as a tab: opening another file while MD Viewer is running
adds a tab to that window. Started without a file, it reopens the last session.
"""
import ctypes
import json
import os
import sys
import threading
import time
from ctypes import wintypes
from urllib.request import Request, urlopen

HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(HERE, "mdviewer.ico")
PORT = int(os.environ.get("MDVIEWER_PORT") or 47317)  # fixed, so a second launch can find the running window
sys.path.insert(0, HERE)

if sys.stderr is None:  # started via pyw / double-click: keep errors in a log
    sys.stdout = sys.stderr = open(os.path.join(HERE, "mdviewer.log"), "a", encoding="utf-8")

import webview  # noqa: E402

import mdview  # noqa: E402
import mindmap  # noqa: E402

FILE_TYPES = ("Markdown files (*.md;*.markdown;*.txt)", "All files (*.*)")

SHELL_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>MD Viewer</title>
<style>
:root{ --bg:#fbfaf7; --fg:#1f2328; --muted:#7d828b; --faint:#dcd8d0; --strip:#e6e3dc; --tab:#f4f2ed;
       --accent:#2f6feb; --chg:#e0a100; color-scheme:light; }
@media (prefers-color-scheme: dark){
  :root:not([data-theme=light]){ --bg:#16181c; --fg:#e4e2dd; --muted:#8b9099; --faint:#2c2f36; --strip:#0f1114; --tab:#1b1e23;
       --accent:#6ea8fe; --chg:#d29922; color-scheme:dark; }
}
:root[data-theme=dark]{ --bg:#16181c; --fg:#e4e2dd; --muted:#8b9099; --faint:#2c2f36; --strip:#0f1114; --tab:#1b1e23;
       --accent:#6ea8fe; --chg:#d29922; color-scheme:dark; }
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--fg);font:13px/1.3 system-ui,"Segoe UI",sans-serif;overflow:hidden}
body{display:flex;flex-direction:column}
[hidden]{display:none!important}
/* The top row is the window's title bar: tabs on the left, window buttons on the right, empty space drags the window. */
#bar{display:flex;align-items:stretch;height:38px;background:var(--strip);flex:none;user-select:none}
#tabs{display:flex;align-items:flex-end;gap:2px;padding:6px 8px 0;overflow-x:auto;scrollbar-width:none;flex:1 1 auto;min-width:0}
#grip{flex:0 0 56px}
#winbtns{display:flex;flex:none}
#winbtns button{width:46px;height:100%;border:0;border-radius:0;background:none;color:var(--fg);cursor:default;
  font:10px "Segoe Fluent Icons","Segoe MDL2 Assets",sans-serif;-webkit-font-smoothing:antialiased}
#winbtns button:hover{background:color-mix(in srgb, var(--fg) 10%, transparent)}
#winbtns button:active{background:color-mix(in srgb, var(--fg) 16%, transparent)}
#winbtns #wclose:hover{background:#c42b1c;color:#fff}
#winbtns #wclose:active{background:#b3261a;color:#fff}
.rs{position:fixed;top:0;z-index:40}
#rs-t{left:10px;right:10px;height:4px;cursor:ns-resize}
#rs-tl{left:0;width:10px;height:10px;cursor:nwse-resize}
#rs-tr{right:0;width:10px;height:10px;cursor:nesw-resize}
body.max .rs, body.full .rs, body.nochrome .rs, body.nochrome #winbtns, body.nochrome #grip{display:none}
.tab{display:flex;align-items:center;gap:7px;min-width:96px;max-width:230px;height:32px;padding:0 6px 0 12px;
     border-radius:8px 8px 0 0;color:var(--muted);flex:0 1 auto}
.tab:hover{background:color-mix(in srgb, var(--tab) 55%, transparent)}
.tab.active{background:var(--tab);color:var(--fg)}
.tab .label{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tab .dot{width:7px;height:7px;border-radius:50%;flex:none;background:transparent}
.tab.dirty .dot{background:var(--muted)}
.tab.changed .dot{background:var(--chg)}
.tab .x{border:0;background:none;color:inherit;width:22px;height:22px;border-radius:5px;font-size:16px;line-height:1;cursor:pointer;opacity:.55;flex:none}
.tab .x:hover{background:var(--faint);opacity:1}
#add{border:0;background:none;color:var(--muted);font-size:19px;width:30px;height:28px;border-radius:6px;cursor:pointer;margin:0 0 2px 2px;flex:none}
#newmap{border:0;background:none;color:var(--muted);width:30px;height:28px;border-radius:6px;cursor:pointer;margin:0 0 2px;padding:0;flex:none;display:flex;align-items:center;justify-content:center}
#add:hover,#newmap:hover{background:var(--faint);color:var(--fg)}
#frames{flex:1;position:relative;min-height:0}
#frames iframe{position:absolute;inset:0;width:100%;height:100%;border:0;display:none;background:var(--bg)}
#frames iframe.on{display:block}
#empty{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;color:var(--muted);font-size:14px}
#empty button{font:inherit;font-size:15px;padding:8px 18px;border-radius:8px;border:1px solid var(--faint);background:var(--tab);color:var(--fg);cursor:pointer}
#drop{position:fixed;inset:0;z-index:10;display:none;align-items:center;justify-content:center;font-size:18px;
      background:color-mix(in srgb, var(--accent) 12%, transparent);border:3px dashed var(--accent);color:var(--accent)}
#drop.on{display:flex}
</style>
</head>
<body>
<div id="bar">
  <div id="tabs"><button id="add" title="Open files (Ctrl+O)">+</button><button id="newmap" title="New mind map (Ctrl+N)" aria-label="New mind map"><svg width="17" height="17" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 8h2.5M5.6 7l3.1-3M5.6 9l3.1 3" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/><rect x="1.2" y="6" width="4.8" height="4" rx="2" fill="currentColor"/><g fill="none" stroke="currentColor" stroke-width="1.2"><rect x="9" y="1.8" width="5.6" height="3.4" rx="1.7"/><rect x="9" y="6.3" width="5.6" height="3.4" rx="1.7"/><rect x="9" y="10.8" width="5.6" height="3.4" rx="1.7"/></g></svg></button></div>
  <div id="grip"></div>
  <div id="winbtns">
    <button id="wmin" title="Minimize" aria-label="Minimize">&#xE921;</button><button id="wmax" title="Maximize" aria-label="Maximize">&#xE922;</button><button id="wclose" title="Close" aria-label="Close">&#xE8BB;</button>
  </div>
</div>
<div class="rs" id="rs-t"></div><div class="rs" id="rs-tl"></div><div class="rs" id="rs-tr"></div>
<div id="frames">
  <div id="empty"><span>No file open</span><button id="emptyOpen">Open a Markdown file…</button><button id="emptyMap">New mind map…</button><span>or drop one here</span></div>
</div>
<div id="drop">Drop to open in a new tab</div>
<script>
const SETTINGS = __SETTINGS__;
const $ = id => document.getElementById(id);
const tabs = new Map();          // id -> { btn, label, frame, name, path }
let active = null, seq = 0;

// ---------- theme (the tabs set it; the strip and title bar follow) ----------
const systemDark = matchMedia('(prefers-color-scheme: dark)');
function applyTheme(){
  const t = SETTINGS.theme || 'auto';
  if (t === 'auto') delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
  const dark = t === 'dark' || (t === 'auto' && systemDark.matches);
  if (window.pywebview && pywebview.api && pywebview.api.set_dark) pywebview.api.set_dark(dark);
}
systemDark.addEventListener('change', applyTheme);
addEventListener('pywebviewready', () => { applyTheme(); setTitle(); });
applyTheme();

// ---------- hooks the tab pages call ----------
window.broadcastSetting = (k, v, from) => {
  SETTINGS[k] = v;
  if (k === 'theme') applyTheme();
  for (const t of tabs.values()) {
    const w = t.frame.contentWindow;
    if (w && w !== from && w.onSetting) w.onSetting(k, v);
  }
};
window.tabInfo = (id, info) => {
  const t = tabs.get(id); if (!t) return;
  if (info.name) { t.name = info.name; t.label.textContent = info.name; }
  if (info.path) t.btn.title = info.path;
  if (info.changed && id !== active) t.btn.classList.add('changed');
  if ('dirty' in info) t.btn.classList.toggle('dirty', info.dirty);
  if (id === active) setTitle();
};
window.showDropZone = () => $('drop').classList.add('on');
window.say = msg => { const t = tabs.get(active); if (t && t.frame.contentWindow.toast) t.frame.contentWindow.toast(msg, 6000); };

// ---------- tabs ----------
function setTitle(){
  const t = tabs.get(active);
  document.title = t ? t.name + ' — MD Viewer' : 'MD Viewer';
  if (window.pywebview && pywebview.api && pywebview.api.set_title) pywebview.api.set_title(document.title);
}
function addTab(id, name, path){
  if (tabs.has(id)) return;
  const btn = document.createElement('div'); btn.className = 'tab'; btn.title = path;
  const dot = document.createElement('span'); dot.className = 'dot';
  const label = document.createElement('span'); label.className = 'label'; label.textContent = name;
  const x = document.createElement('button'); x.className = 'x'; x.textContent = '×'; x.title = 'Close (Ctrl+W)';
  btn.append(dot, label, x);
  btn.addEventListener('mousedown', e => { if (e.button === 1) { e.preventDefault(); closeTab(id); } });
  btn.addEventListener('click', e => { if (e.target === x) closeTab(id); else activate(id); });
  $('tabs').insertBefore(btn, $('add'));
  const frame = document.createElement('iframe'); frame.src = `/t/${id}/`;
  $('frames').append(frame);
  tabs.set(id, { btn, label, frame, name, path });
  $('empty').hidden = true;
}
function activate(id){
  if (!tabs.has(id)) return;
  if (active && active !== id && tabs.has(active)) try { const w = tabs.get(active).frame.contentWindow; if (w.onTabHidden) w.onTabHidden(); } catch {}
  active = id;
  for (const [tid, t] of tabs) { const on = tid === id; t.btn.classList.toggle('active', on); t.frame.classList.toggle('on', on); }
  const t = tabs.get(id);
  t.btn.classList.remove('changed');
  t.btn.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  try { const w = t.frame.contentWindow; if (w.onTabShown) w.onTabShown(); w.focus(); } catch {}
  setTitle();
}
async function closeTab(id){
  const t = tabs.get(id); if (!t) return;
  try { const w = t.frame.contentWindow; if (w.flushSave) await w.flushSave(); } catch {}
  const order = [...tabs.keys()], i = order.indexOf(id);
  t.btn.remove(); t.frame.remove(); tabs.delete(id);
  fetch('/__close', { method: 'POST', body: JSON.stringify({ id }) });
  if (active === id) {
    active = null;
    const next = order[i + 1] || order[i - 1];
    if (next && tabs.has(next)) activate(next); else setTitle();
  }
  $('empty').hidden = tabs.size > 0;
}
window.openFiles = async () => {
  if (!window.pywebview) return;
  const paths = await pywebview.api.pick_files();
  if (paths && paths.length) {
    await fetch('/__open', { method: 'POST', body: JSON.stringify({ paths }) });
    poll();
  }
};
window.openPath = async path => { await fetch('/__open', { method: 'POST', body: JSON.stringify({ paths: [path] }) }); poll(); };
window.newMap = async () => {
  if (!window.pywebview) return;
  const path = await pywebview.api.new_map();
  if (path) openPath(path);
};
window.tabKey = e => {   // Ctrl+<key>; returns true when handled
  const k = e.key.toLowerCase(), ids = [...tabs.keys()], i = ids.indexOf(active);
  if (k === 'o' || k === 't') { openFiles(); return true; }
  if (k === 'n') { newMap(); return true; }
  if (k === 'f') { const t = tabs.get(active); try { if (t) t.frame.contentWindow.openFind(); } catch {} return true; }
  if (k === 'w' || k === 'f4') { if (active) closeTab(active); return true; }
  if (k === 'tab' || k === 'pagedown' || k === 'pageup') {
    if (ids.length) {
      const back = (k === 'tab' && e.shiftKey) || k === 'pageup';
      activate(ids[(i + (back ? -1 : 1) + ids.length) % ids.length]);
    }
    return true;
  }
  if (/^[1-9]$/.test(k)) { const j = k === '9' ? ids.length - 1 : +k - 1; if (ids[j]) activate(ids[j]); return true; }
  return false;
};
let fullscreen = false;
window.isFullscreen = () => fullscreen;
window.toggleFullscreen = () => {
  if (!(window.pywebview && pywebview.api && pywebview.api.toggle_fullscreen)) return;
  fullscreen = !fullscreen;
  document.body.classList.toggle('full', fullscreen);
  pywebview.api.toggle_fullscreen();
};

// ---------- the top row acts as the title bar ----------
const winApi = () => window.pywebview && pywebview.api && pywebview.api.win ? pywebview.api : null;
$('bar').addEventListener('mousedown', e => {
  const api = winApi();
  if (!api || e.button !== 0 || e.target.closest('.tab, button')) return;
  e.preventDefault();
  if (e.detail === 2) { api.win('max'); setTimeout(poll, 200); }      // double-click: maximize / restore
  else if (!fullscreen) api.win_drag('move');                          // Windows moves the window itself, so snapping works
});
for (const [id, edge] of [['rs-t', 'top'], ['rs-tl', 'topleft'], ['rs-tr', 'topright']])
  $(id).addEventListener('mousedown', e => { const api = winApi(); if (api && e.button === 0) { e.preventDefault(); api.win_drag(edge); } });
for (const [id, action] of [['wmin', 'min'], ['wmax', 'max'], ['wclose', 'close']])
  $(id).onclick = () => { const api = winApi(); if (api) { api.win(action); setTimeout(poll, 200); } };
addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && tabKey(e)) e.preventDefault();
  else if (e.key === 'F11') { e.preventDefault(); toggleFullscreen(); }
  else if (e.key === 'Escape' && fullscreen) toggleFullscreen();
});
$('add').onclick = openFiles;
$('emptyOpen').onclick = openFiles;
$('newmap').onclick = $('emptyMap').onclick = () => newMap();

// ---------- drag and drop: the overlay catches the drop so the app can open it ----------
const drop = $('drop');
addEventListener('dragenter', () => drop.classList.add('on'));
addEventListener('dragover', e => e.preventDefault());
addEventListener('drop', e => { e.preventDefault(); drop.classList.remove('on'); setTimeout(poll, 300); });
drop.addEventListener('dragleave', e => { if (e.target === drop) drop.classList.remove('on'); });
drop.addEventListener('mousemove', () => drop.classList.remove('on'));

// ---------- files opened from outside (second launch, drop, Open dialog) ----------
let pollTimer = 0;
async function poll(){
  clearTimeout(pollTimer);
  try {
    const d = await (await fetch('/__events?after=' + seq, { cache: 'no-store' })).json();
    seq = d.seq;
    for (const t of d.open) addTab(t.id, t.name, t.path);
    if (d.active && tabs.has(d.active)) activate(d.active);
    $('empty').hidden = tabs.size > 0;
    document.body.classList.toggle('nochrome', !d.chrome);
    document.body.classList.toggle('max', !!d.max);
    $('wmax').innerHTML = d.max ? '&#xE923;' : '&#xE922;';
    $('wmax').title = d.max ? 'Restore' : 'Maximize';
    $('wmax').setAttribute('aria-label', $('wmax').title);
  } catch {}
  pollTimer = setTimeout(poll, 500);
}
poll();
</script>
</body>
</html>
"""


# ---------- open files ----------
class Tabs:
    """Files open in the window. Opening the same file twice reuses its tab."""

    def __init__(self):
        self.lock = threading.Lock()
        self.paths = {}  # tab id -> file path, in tab order
        self.events = []  # tab ids in the order they were opened or re-opened
        self.next_id = 1

    def open(self, path):
        path = os.path.abspath(path)
        key = os.path.normcase(path)
        with self.lock:
            tab = next((t for t, p in self.paths.items() if os.path.normcase(p) == key), None)
            if tab is None:
                tab = str(self.next_id)
                self.next_id += 1
                self.paths[tab] = path
            self.events.append(tab)
            return tab

    def close(self, tab):
        with self.lock:
            self.paths.pop(tab, None)

    def since(self, after):
        """Tabs the window has not shown yet (all of them on a fresh page)."""
        with self.lock:
            if after <= 0:
                ids = list(self.paths)
            else:
                ids = list(dict.fromkeys(t for t in self.events[after:] if t in self.paths))
            items = [{"id": t, "name": os.path.basename(self.paths[t]), "path": self.paths[t]} for t in ids]
            latest = next((t for t in reversed(self.events) if t in self.paths), None)
            return {"seq": len(self.events), "open": items, "active": latest if (after <= 0 or ids) else None}


def make_extra(tabs):
    """App-only routes, answered before the viewer's own."""

    def extra(handler, method, url):
        if method == "GET" and url.path == "/":
            settings = json.dumps(mdview.load_settings()).replace("<", "\\u003c")
            handler.send(200, SHELL_HTML.replace("__SETTINGS__", settings).encode("utf-8"), "text/html; charset=utf-8")
        elif method == "GET" and url.path == "/__ping":
            handler.send(200, b"mdviewer")
        elif method == "GET" and url.path == "/__events":
            after = int((url.query.partition("after=")[2] or "0").split("&")[0] or 0)
            handler.send_json({**tabs.since(after), "max": chrome["max"], "chrome": bool(chrome["hwnd"])})
        elif method == "POST" and url.path == "/__open":
            try:
                paths = handler.read_json().get("paths") or []
            except (ValueError, AttributeError):
                paths = []
            for p in paths:
                tabs.open(p)
            bring_to_front()
            handler.send(204)
        elif method == "POST" and url.path == "/__close":
            try:
                tabs.close(str(handler.read_json().get("id")))
            except (ValueError, AttributeError):
                pass
            handler.send(204)
        else:
            return False
        return True

    return extra


def send_to_running(paths):
    """If MD Viewer is already open, hand it the files and return True."""
    try:
        with urlopen(f"http://127.0.0.1:{PORT}/__ping", timeout=1) as r:
            if r.read() != b"mdviewer":
                return False
        ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)  # let it come to the front
        body = json.dumps({"paths": [os.path.abspath(p) for p in paths]}).encode("utf-8")
        urlopen(Request(f"http://127.0.0.1:{PORT}/__open", data=body, method="POST"), timeout=3).read()
        return True
    except OSError:
        return False


# ---------- Win32 helpers: find our window, set its icon and title-bar colour ----------
user32 = ctypes.windll.user32
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.GetWindowLongPtrW.restype = ctypes.c_void_p
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]


LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.CallWindowProcW.restype = LRESULT
user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetWindowLongPtrW.restype = ctypes.c_void_p
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.IsZoomed.argtypes = [wintypes.HWND]

user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]

chrome = {"hwnd": None, "max": False, "proc": None, "old": None, "depth": 0, "was_normal": True, "size": None}


def remove_title_bar(hwnd):
    """Let the page cover the title-bar area.

    The window keeps its normal frame (resize borders, snapping, shadow, rounded
    corners); only the strip with the title and the system buttons is given to the
    page, which draws its own tabs and buttons there.
    """
    WM_SIZE, WM_WINDOWPOSCHANGED, WM_NCCALCSIZE, WM_NCLBUTTONDOWN, WS_CAPTION = 0x0005, 0x0047, 0x0083, 0x00A1, 0x00C00000

    def is_normal(h):  # not maximized, minimized or full screen
        return not user32.IsZoomed(h) and not user32.IsIconic(h) and user32.GetWindowLongW(h, -16) & WS_CAPTION == WS_CAPTION

    def window_size(h):
        r = wintypes.RECT()
        user32.GetWindowRect(h, ctypes.byref(r))
        return r.right - r.left, r.bottom - r.top

    def keep_size(h):
        """WinForms restores a window to 'page size + a title bar'. There is no title bar any
        more, so that would make the window a bit taller after every maximize or minimize:
        put back the size it had before."""
        normal = is_normal(h)
        was, chrome["was_normal"] = chrome["was_normal"], normal
        if not normal:
            return
        if was or not chrome["size"]:
            chrome["size"] = window_size(h)
        elif window_size(h) != chrome["size"]:
            user32.SetWindowPos(h, None, 0, 0, chrome["size"][0], chrome["size"][1], 0x0002 | 0x0004 | 0x0010)  # size only

    def proc(h, msg, wp, lp):
        old = chrome["old"]
        if msg == WM_NCLBUTTONDOWN:
            # Sent by win_drag. The web view still holds the mouse from the click, and Windows refuses to
            # start a move or resize while anything does; it can only be let go from this (the window's) thread.
            user32.ReleaseCapture()
        if msg == WM_NCCALCSIZE and wp and not user32.IsIconic(h):
            rect = ctypes.cast(lp, ctypes.POINTER(wintypes.RECT))  # the new window rectangle
            top = rect[0].top
            user32.CallWindowProcW(old, h, msg, wp, lp)  # default: takes off the borders and the title bar
            if user32.GetWindowLongW(h, -16) & WS_CAPTION == WS_CAPTION:  # a normal window, not full screen
                # Put the top back. A maximized window sticks out past the screen by the frame width.
                inset = user32.GetSystemMetrics(33) + user32.GetSystemMetrics(92) if user32.IsZoomed(h) else 0
                if top + inset < rect[0].bottom:
                    rect[0].top = top + inset
            return 0
        if msg == WM_SIZE:
            chrome["max"] = wp == 2
        if msg != WM_WINDOWPOSCHANGED:
            return user32.CallWindowProcW(old, h, msg, wp, lp)
        chrome["depth"] += 1
        try:
            result = user32.CallWindowProcW(old, h, msg, wp, lp)
        finally:
            chrome["depth"] -= 1
        if chrome["depth"] == 0:  # only once the whole change, including WinForms' own resize, is done
            try:
                keep_size(h)
            except Exception as e:  # never let an error here take the window down
                print("title bar hook:", e)
        return result

    chrome["proc"] = WNDPROC(proc)  # keep a reference: Windows calls it for as long as the window lives
    chrome["old"] = user32.GetWindowLongPtrW(hwnd, -4)
    user32.SetWindowLongPtrW(hwnd, -4, ctypes.cast(chrome["proc"], ctypes.c_void_p))  # GWLP_WNDPROC
    chrome["hwnd"] = hwnd
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)  # recalculate the frame


def work_area():
    """(left, top, right, bottom) of the main screen without the taskbar, in physical pixels."""
    r = wintypes.RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
    return r.left, r.top, r.right, r.bottom


def on_a_screen(x, y, width):
    """True when the title bar starting at (x, y) can be grabbed on a connected screen."""
    points = [(x + width // 2, y + 10), (x + 100, y + 10), (x + width - 100, y + 10)]
    return any(user32.MonitorFromPoint(wintypes.POINT(px, py), 0) for px, py in points)  # 0 = MONITOR_DEFAULTTONULL


def our_window():
    """The main window of this process (not a file dialog)."""
    found = []
    pid = os.getpid()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def check(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title, 512)
            if "MD Viewer" in title.value:
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(check, 0)
    return found[0] if found else None


def bring_to_front():
    hwnd = our_window()
    if hwnd:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        if not user32.MonitorFromWindow(hwnd, 0):  # stranded on a screen that is gone: centre it on the main one
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            left, top, right, bottom = work_area()
            w, h = min(r.right - r.left, right - left), min(r.bottom - r.top, bottom - top)
            user32.SetWindowPos(hwnd, None, left + (right - left - w) // 2, top + (bottom - top - h) // 2, w, h, 0x0004)
        user32.SetForegroundWindow(hwnd)


def set_icon(hwnd):
    if not hwnd or not os.path.isfile(ICON):
        return
    for which, metric_x, metric_y in ((1, 11, 12), (0, 49, 50)):  # ICON_BIG / SM_CXICON, ICON_SMALL / SM_CXSMICON
        icon = user32.LoadImageW(None, ICON, 1, user32.GetSystemMetrics(metric_x), user32.GetSystemMetrics(metric_y), 0x10)
        if icon:
            user32.SendMessageW(hwnd, 0x80, which, icon)  # WM_SETICON


def set_title_bar_dark(hwnd, dark):
    if not hwnd:
        return
    value = ctypes.c_int(1 if dark else 0)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 20, ctypes.byref(value), ctypes.sizeof(value))  # DWMWA_USE_IMMERSIVE_DARK_MODE
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)  # redraw the frame


class Api:
    """Functions the page can call through window.pywebview.api."""

    def __init__(self):
        self._window = None  # underscore: not exposed to the page
        self._last_dir = None

    def pick_files(self):
        result = self._window.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=True, directory=self._last_dir or "", file_types=FILE_TYPES
        )
        paths = list(result or [])
        if paths:
            self._last_dir = os.path.dirname(paths[0])
        return paths

    def new_map(self):
        """Ask where a new mind map should go, make it, and return its path."""
        result = self._window.create_file_dialog(
            webview.FileDialog.SAVE, directory=self._last_dir or "", save_filename="Mind map.map.md", file_types=("Mind map (*.map.md)",)
        )
        path = result if isinstance(result, str) else (list(result or []) or [None])[0]
        if not path:
            return None
        path = mindmap.map_path(path)
        self._last_dir = os.path.dirname(path)
        if not os.path.exists(path):  # an existing map is opened, never overwritten
            mindmap.new_map(path)
        return path

    def toggle_fullscreen(self):
        hwnd = chrome["hwnd"] or our_window()
        entering = not getattr(self, "_full", False)
        if entering:
            # Enter full screen from the normal size, so that leaving it puts the window back properly.
            self._was_max = bool(hwnd and user32.IsZoomed(hwnd))
            if self._was_max:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        self._full = entering
        self._window.toggle_fullscreen()
        if not entering and getattr(self, "_was_max", False):
            user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE

    def win(self, action):
        """The page's own minimize / maximize / close buttons."""
        hwnd = chrome["hwnd"] or our_window()
        if action == "min":
            user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        elif action == "max":
            user32.ShowWindow(hwnd, 9 if user32.IsZoomed(hwnd) else 3)  # SW_RESTORE / SW_MAXIMIZE
        elif action == "close":
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE

    def win_drag(self, edge):
        """Mouse went down on the top row: hand over to Windows' own move or resize."""
        hit = {"move": 2, "top": 12, "topleft": 13, "topright": 14}.get(edge)  # HTCAPTION, HTTOP, ...
        button = 0x02 if user32.GetSystemMetrics(23) else 0x01  # left button (right if the buttons are swapped)
        hwnd = chrome["hwnd"]
        if not (hit and hwnd and user32.GetAsyncKeyState(button) & 0x8000):  # already released: nothing to drag
            return
        if hit != 2 and user32.IsZoomed(hwnd):
            return
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.PostMessageW(hwnd, 0x00A1, hit, ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF))  # WM_NCLBUTTONDOWN

    def set_title(self, title):
        if self._window:
            self._window.title = title

    def set_dark(self, dark):
        set_title_bar_dark(our_window(), bool(dark))


def window_geometry():
    """Last window size and position, as long as that position is on a screen that is still connected."""
    g = mdview.load_settings().get("window") or {}
    user32.SetProcessDPIAware()  # same pixel units pywebview uses
    scale = user32.GetDpiForSystem() / 96 if hasattr(user32, "GetDpiForSystem") else 1
    left, top, right, bottom = work_area()
    # Saved values are in scaled pixels; never larger than the main screen.
    width = min(int(g.get("width", 1300)), int((right - left) / scale))
    height = min(int(g.get("height", 850)), int((bottom - top) / scale))
    geo = {"width": width, "height": height}
    if "x" in g and "y" in g and on_a_screen(int(g["x"] * scale), int(g["y"] * scale), int(width * scale)):
        geo.update(x=int(g["x"]), y=int(g["y"]))
    # Otherwise pywebview centres the window on the main screen.
    return geo


def starts_dark():
    theme = mdview.load_settings().get("theme", "auto")
    return theme == "dark" or (theme == "auto" and system_dark())


def main():
    paths = sys.argv[1:]
    if send_to_running(paths):
        return 0

    tabs = Tabs()
    handler = mdview.make_handler({"tabs": tabs.paths, "default": None}, {"poll": None, "bye": None}, make_extra(tabs))
    try:
        server = mdview.Server(("127.0.0.1", PORT), handler)
    except OSError:
        # Port taken: another MD Viewer may be starting this very moment (several files opened at once).
        for _ in range(20):
            time.sleep(0.25)
            if send_to_running(paths):
                return 0
        server = mdview.Server(("127.0.0.1", 0), handler)  # some other program has the port; run on our own
    threading.Thread(target=server.serve_forever, daemon=True).start()

    # Own taskbar entry (with our icon) instead of being grouped under Python.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MDViewer.App")

    if not paths:  # started from the Start menu: reopen the last session
        paths = [p for p in mdview.load_settings().get("session", []) if os.path.isfile(p)]
    for p in paths:
        tabs.open(p)

    dark = starts_dark()
    api = Api()
    if paths:
        api._last_dir = os.path.dirname(os.path.abspath(paths[-1]))
    window = webview.create_window(
        "MD Viewer",
        f"http://127.0.0.1:{server.server_address[1]}/",
        js_api=api,
        min_size=(520, 400),
        background_color="#16181c" if dark else "#fbfaf7",
        text_select=True,
        **window_geometry(),
    )
    api._window = window

    def on_before_show():  # runs on the window's own thread, before it is visible
        try:
            remove_title_bar(window.native.Handle.ToInt64())
        except Exception as e:
            print("could not remove the title bar:", e)

    def on_shown():
        hwnd = our_window()
        set_icon(hwnd)
        set_title_bar_dark(hwnd, dark)

    def on_closing():
        changes = {"session": list(tabs.paths.values())}
        try:
            if window.x > -2000 and window.y > -2000 and not getattr(api, "_full", False):  # keep the normal size
                changes["window"] = {"width": window.width, "height": window.height, "x": window.x, "y": window.y}
        except Exception:
            pass
        mdview.update_settings(changes)

    window.events.before_show += on_before_show
    window.events.shown += on_shown
    window.events.closing += on_closing
    window.events.loaded += lambda: bind_drop(window, tabs)

    webview.start(private_mode=False, storage_path=os.path.join(os.path.dirname(mdview.SETTINGS_FILE), "webview"))
    server.shutdown()
    return 0


def bind_drop(window, tabs):
    """Files dropped on the window open as tabs. Not pictures: opened as text, one save would spoil them."""
    try:
        from webview.dom import DOMEventHandler

        def on_drop(e):
            for f in (e.get("dataTransfer") or {}).get("files") or []:
                full = f.get("pywebviewFullPath")
                if full and os.path.splitext(full)[1].lower() in (*mdview.PICTURES, ".tif", ".tiff", ".heic", ".ico"):
                    window.evaluate_js("say('To put a picture in a document or a mind map: copy it (Ctrl+C) and paste it there (Ctrl+V)')")
                elif full and os.path.isfile(full):
                    tabs.open(full)

        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
    except Exception as e:  # drag and drop is a nicety; never let it break the app
        print("drop support unavailable:", e)


def system_dark():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


if __name__ == "__main__":
    sys.exit(main())
