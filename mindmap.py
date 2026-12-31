"""Mind maps for MD Viewer: the file format, and a command line to change a map in one short call.

A map is a Markdown file called something.map.md. Every "- " line is a bubble, indented under its
parent; "# Title" is the bubble in the middle. Options go in one {...} block at the end of a line:

    # Immunosuppression in sepsis
    - Neutrophils {green size=1.5}
      - Less killing
    - Glutamine {to="Neutrophils"} <!-- NOTE FOR AI: is this right? -->

The map view (mapview.html) reads and writes the same format; keep the two in step.
Run "py mindmap.py help" for the commands.
"""
import bisect
import functools
import os
import re
import sys
import time
import zlib
from collections import Counter

SUFFIX = ".map.md"
COLORS = ("red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "grey")
FLAGS = ("star", "left", "right", "folded", "loose")
FORMS = {"round": "a round box", "square": "a square box", "outline": "only an edge", "line": "on a line, without a box", "none": "no box"}
COMMENT = re.compile(r"<!--.*?-->", re.S)
NOTE = re.compile(r'^<!--\s*NOTE FOR AI(?:\s*\(about "[^"]*"\))?\s*:?\s*(.*?)\s*-->$', re.S)
BULLET = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])(?:\s+(.*))?$", re.S)
RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
PICTURE = re.compile(r"""!\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(\s*(?:<([^<>\n]*)>|((?:[^\s()<>]|\([^\s()]*\))+))(?:\s+(?:"[^"]*"|'[^']*'))?\s*\)""")
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
            ".svg": "image/svg+xml", ".bmp": "image/bmp", ".avif": "image/avif"}  # what MD Viewer can show

HELP = """Change a mind map without reading or rewriting it. One command per line; several per call is fine.

  py mindmap.py [file.map.md] <<'EOF'        (the file can be left out when the folder has only one map)
  add T cells                                new bubbles under "T cells": indent the lines below it
    Exhaustion
      PD-1 up {star}
    Apoptosis
  add T cells: Low counts | Less IFN-gamma   the same on one line
  add                                        with indented lines: new main branches
  add loose: Idea one | Idea two             loose bubbles, not connected to anything yet; the app parks them below the map
  layout columns                             main branches side by side, everything under them from top to bottom, the title as a
                                             heading; the app places all of it (layout columns 300: that wide; layout map: back)
  layout rows                                every main branch is a row: its bubbles next to each other, the rest below those (rows 300)
  layout org chart down                      the title on top and every level below the one before it; layout org chart right: the title
                                             at the left and every level to the right of the one before it
  move Monocytes > Innate immunity           hang a bubble (and all under it) under another one
  move Monocytes before Neutrophils          or: after, up, down, left, right (side of the middle; in another layout one place along)
  loose Low counts                           detach it (connect it again with: move Low counts > T cells)
  rename Low counts > Lymphopenia            a new text in the place of the old one
  change Abstract: two units > three units   only these words, in the text of Abstract or under it (nothing after the > takes them
                                             out; change all: IL6 > IL-6 does it everywhere)
  change Abstract: A simple ... risk. > Text the same, for all from the first of these words to the last
  append Abstract: One more sentence.        put it at the end of that text
  add Results: ![Survival](figures/km.png)   a picture with a description; the file is in the folder of the map or below it
  picture Results: figures/km.png            put it in a bubble that is there, above its words (or another one in its place; none: out)
  del Low counts
  size Neutrophils 1.5                       or: bigger, smaller, normal
  width Neutrophils 300                      or: auto
  color Neutrophils red                      red orange yellow green teal blue purple pink grey, or auto
  star Neutrophils                           make it stand out (unstar)
  box Neutrophils none                       only the words, without a box; or: round (as usual), square, outline (only the edge),
                                             line (the words on a line), auto (like the others)
  box all none                               the whole map; box level 1 round: the main branches; box T cells/** line: everything under it
  tick Send the draft                        tick its box (untick; [ ] in front of a new bubble gives it one)
  link Glutamine > Neutrophils               arrow between two bubbles (unlink)
  nudge Neutrophils 60,-40                   shift it right 60 and up 40 from where the app puts it
  at Neutrophils 400,-200                    pin it 400 right of and 200 above its parent (or: auto)
  fold T cells                               hide what is under it (unfold); fold all, unfold all
  done Neutrophils                           clear the user's comments on it (done all)
  undo                                       take back the last call (undo 3: the last three)
  zoom T cells                               fill the window with this branch and dim the rest (zoom all: the whole map again)
  point Low counts                           light it up for a few seconds, and bring it into view
  EOF

  py mindmap.py [file] show [bubble] [depth]   print the map or one branch; without commands: an overview
  py mindmap.py [file] find lactate            where a word is used
  py mindmap.py [file] words [bubble]          how many words, per part
  py mindmap.py [file] check                   size of the map on screen, what overlaps, what is placed by hand
  py mindmap.py [file] snapshot [out.png]      a picture of the whole map as the user sees it
  py mindmap.py new "Title" [file.map.md]      a new map, with all its bubbles in the same call: on the lines below it add, as above, or
                                               only the bubbles (a line without an indent is a main branch); layout columns can go along
  py mindmap.py open [file.map.md]             show it in MD Viewer; open can also be the last line of a call

A bubble can hold a whole text, like an abstract: write it on one line, <br> starts a new line in it, **bold** makes a heading.
A picture (png, jpg, gif, webp, svg) shows up again by itself when its file is saved again. size and width make it larger, zoom fills
the window with it.

Several bubbles at once: Lactate | Glutamine, all, loose, level 2 (1: the main branches), X/* (right under X), X/** (everything
under X), *Ben* (everything with Ben in it). A name may be shortened when it stays clear, also without the number in front; when two
bubbles have the same name, write Parent > Name; "title" is the one in the middle, "this" the one the user has selected in the app:
star this, add this: one | two. Options work in new lines too: {green star box=none size=1.5 width=300 folded loose to="Other bubble"}."""


# ---------- the file format ----------
class Bubble:
    def __init__(self, text="", mark="- "):
        self.text, self.mark, self.indent = text, mark, ""
        self.kids, self.parent = [], None
        self.color, self.star, self.size, self.width = "", False, 1, 0
        self.at, self.shift, self.side, self.folded, self.loose = None, None, "", False, False
        self.layout, self.wide = "", 0  # on the title: "" (around it), columns, rows, down or right (org charts); how wide a column or card is, 0: as usual
        self.to, self.to_names, self.check, self.notes, self.extra = [], [], None, [], ""
        self.box, self.boxes, self.main = "", "", ""  # what the box looks like (FORMS): of this one, of everything under it, on the title: of the main branches
        self.head = 0  # a Markdown heading (##) used as a bubble
        self.raw, self.src, self.after, self.dirty = "", None, [], False

    def branch(self):
        """This bubble and everything under it, in reading order."""
        yield self
        for kid in self.kids:
            yield from kid.branch()

    def count(self):
        return sum(1 for _ in self.branch()) - 1


class Map:
    def __init__(self):
        self.lead = []  # lines before the first bubble (the guide, front matter)
        self.root = Bubble(mark="# ")
        self.hidden = set()  # folded in this very call: they stay folded, also when something is put under them
        self.selected = None  # what the user has selected in the app, when a command says "this"

    def all(self):
        return list(self.root.branch())


def apart(text):
    """A bubble's text in two: its pictures, as [(description, path, the rest of the code)], and its words.
    ![Survival](figures/km.png) is a file next to the map. A picture on the web is not shown: it stays a link among the words."""
    if "![" not in text:
        return [], text
    pictures = []

    def take(m):
        path = (m[2] or m[3] or "").strip()
        if not path or re.match(r"[a-z][a-z0-9+.-]+:", path, re.I):
            return m[0]
        pictures.append((m[1].strip(), path, m[0][2 + len(m[1]):]))
        return "\x01"

    rest = PICTURE.sub(take, text)
    if not pictures:
        return [], text
    rest = re.sub(r"\[\s*\x01\s*\]\([^()\s]*\)", "\x01", rest)  # a picture that is a link too
    rest = re.sub(r"(?:\s|<br\s*/?>)*\x01(?:\s|\x01|<br\s*/?>)*", lambda m: "<br>" if "<br" in m[0].lower() else " ", rest, flags=re.I)
    return pictures, re.sub(r"^(?:\s|<br\s*/?>)+|(?:\s|<br\s*/?>)+$", "", rest, flags=re.I)


def shown(text):
    """The words of a bubble. Under a picture without any words, that is its description."""
    pictures, words = apart(text)
    return words or " ".join(d for d, _, _ in pictures if d)


def with_words(text, words):
    """The same pictures, with these words under them. A description that stood there as the words gives way to them."""
    pictures, old = apart(text)
    return " ".join([f"![{d if old else ''}{rest}" for d, _, rest in pictures] + [words] * bool(words))


def decoded(path):
    """A path as it is written in a file (my%20figure.png), as Windows knows it."""
    def fits(m):  # what is not a letter stays as it is written
        try:
            return unquote(m[0], errors="strict")
        except UnicodeDecodeError:
            return m[0]
    if "%" in path:
        from urllib.parse import unquote
        path = re.sub(r"(?:%[0-9a-f]{2})+", fits, path, flags=re.I)
    return path.replace("\\", "/")


def pictures_of(b):
    return [decoded(path) for _, path, _ in apart(b.text)[0]]


def picture(path, description=""):
    """The code for a picture in a file."""
    return f"![{description}](<{path}>)" if re.search(r"[\s()]", path) else f"![{description}]({path})"


def plain(text):
    """A bubble's text without Markdown marks, on one line: its name. A picture without words is called after its file."""
    if "![" in text:
        pictures, words = apart(text)
        if pictures:
            return plain(words or " ".join(d for d, _, _ in pictures)) or ", ".join(decoded(p).rsplit("/", 1)[-1] for _, p, _ in pictures)
    return re.sub(r"\s+", " ", re.sub(r"[*_`\"]", "", re.sub(r"<br\s*/?>", " ", text, flags=re.I))).strip()


def norm(text):
    name = plain(text).lower()
    return re.sub(r"[*_`\"]", "", name) if "![" in text else name


LONG = 70  # longer than this is a text to read, not a name


def words_in(text):
    """Counted like Word does, and so like a journal does. The name of a picture file is not a word."""
    return len(plain(shown(text)).split())


def brief(text):
    """A text for an answer: of a long one only the first words, and how many there are."""
    name = plain(text)
    return name if len(name) <= LONG else f"{name[:46].rsplit(' ', 1)[0].rstrip(' ,.;:(')}… ({words_in(name)} words)"


def called(b):
    return brief(b.text)


def number(value):
    value = round(float(value), 2)
    return int(value) if value == int(value) else value


def read_options(body):
    """The inside of a {...} block as a dict, or None when it is not an option block but text."""
    out, to, pos = {}, [], 0
    token = re.compile(r'[\s,]*([a-z]+)(?:\s*=\s*(?:"([^"]*)"|([^\s"]+)))?', re.I)
    while body[pos:].strip(" ,\t"):
        m = token.match(body, pos)
        if not m:
            return None
        pos = m.end()
        key, value = m[1].lower(), m[2] if m[2] is not None else (m[3] or "").rstrip(",")
        key = "grey" if key == "gray" else key
        try:
            if key in COLORS and not value:
                out["color"] = key
            elif key in ("left", "right") and not value:
                out["side"] = key
            elif key in FLAGS and not value:
                out[key] = True
            elif key == "size":
                out["size"] = number(min(6, max(0.3, float(value))))
            elif key == "width":
                out["width"] = int(min(2000, max(40, float(value))))
            elif key in ("columns", "rows"):
                out["layout"], out["wide"] = key, int(min(900, max(120, float(value)))) if value else 0
            elif key == "orgchart" and value.lower() in ("", "down", "right"):
                out["layout"], out["wide"] = value.lower() or "down", 0
            elif key in ("box", "boxes", "main") and value.lower() in FORMS:
                out[key] = value.lower()
            elif key == "boxless" and not value:
                out["box"] = "none"
            elif key in ("at", "shift"):
                x, y = value.split(",")
                out[key] = (number(x), number(y))
            elif key == "to" and value:
                to.append(value)
            else:
                return None
        except ValueError:
            return None
    if to:
        out["to_names"] = to
    return out or None


def read_line(b, raw):
    """Split a line into the bubble's text, options and comments."""

    def comment(m):
        note = NOTE.match(m[0])
        if note:
            b.notes.append(re.sub(r"\s+", " ", note[1]))
        else:
            b.extra += " " + m[0]
        return ""

    text = COMMENT.sub(comment, raw).strip()
    m = re.match(r"\[([ xX])\]\s+", text)
    if m:
        b.check, text = m[1] != " ", text[m.end():]
    m = re.search(r"\s*\{([^{}]*)\}$", text)
    options = read_options(m[1]) if m else None
    if options:
        for key, value in options.items():
            setattr(b, key, value)
        text = text[:m.start()]
    b.text = text.strip()
    return b


def width_of(space):
    return len(space.replace("\t", "    "))


def parse(text):
    """Text to Map. Lines that are not bubbles are kept word for word with the bubble above them."""
    lines, m = text.split("\n"), Map()
    heads, stack, last, i, fence = [(1, m.root)], [], None, 0, ""

    def keep(*some):
        (last.after if last else m.lead).extend(some)

    if lines[0].strip() == "---" and "---" in [s.strip() for s in lines[1:]]:  # front matter
        i = [s.strip() for s in lines].index("---", 1) + 1
        m.lead = lines[:i]
    while i < len(lines):
        start, s = i, lines[i]
        i += 1
        if fence:
            keep(s)
            fence = "" if s.strip().startswith(fence) else fence
            continue
        while s.rfind("<!--") > s.rfind("-->") and i < len(lines):  # a comment over several lines
            s += "\n" + lines[i]
            i += 1
        src, bare = lines[start:i], COMMENT.sub("", s)
        if not bare.strip():
            if last and any(NOTE.match(c) for c in COMMENT.findall(s)):  # a comment on its own line: about the bubble above
                last.raw += " " + s.strip()
                last.src += last.after + src
                last.after = []
            else:
                keep(*src)
            continue
        opening = re.match(r"\s*(```|~~~)", bare)
        if opening:
            fence = opening[1]
            keep(*src)
            continue
        h = re.match(r"(#{1,6})\s+(.*)$", s, re.S)
        if h:
            level = len(h[1])
            if level == 1 and m.root.src is None and not m.root.kids:
                b = m.root
            else:
                while len(heads) > 1 and heads[-1][0] >= level:
                    heads.pop()
                b = Bubble(mark=h[1] + " ")
                b.head, b.parent = level, heads[-1][1]
                b.parent.kids.append(b)
                heads.append((level, b))
                stack = []
            b.raw, b.src, last = h[2], src, b
            continue
        r = BULLET.match(s)
        if r and not RULE.match(bare):
            col = width_of(r[1])
            while stack and stack[-1][0] >= col:
                stack.pop()
            b = Bubble(mark=r[2] + " ")
            b.indent, b.raw, b.src = r[1], r[3] or "", src
            b.parent = stack[-1][1] if stack else heads[-1][1]
            b.parent.kids.append(b)
            stack.append((col, b))
            last = b
            continue
        space = width_of(s[: len(s) - len(s.lstrip())])
        if stack and last is stack[-1][1] and not last.after and space > stack[-1][0]:  # the bubble's text goes on
            last.raw += " " + s.strip()
            last.src += src
        else:
            keep(*src)
    for b in m.all():
        read_line(b, b.raw)
    find = finder(m)
    for b in m.all():
        b.to = [find(name) or name for name in b.to_names]
    return m


def finder(m):
    """Exact lookup of a name, or of "Parent > Name"."""
    names = {}
    for b in m.all():
        names.setdefault(norm(b.text), []).append(b)

    def find(name):
        hit = names.get(norm(name))
        if hit:
            return hit[0]
        path = [norm(p) for p in re.split(r"\s+>\s+", name)]
        for b in names.get(path[-1], []) if len(path) > 1 else []:
            p, ok = b.parent, True
            for want in reversed(path[:-1]):
                ok = ok and p is not None and norm(p.text) == want
                p = p.parent if p else None
            if ok:
                return b
        return None

    return find


def name_of(b, find):
    """The shortest name that leads back to this bubble."""
    name, p = plain(b.text), b.parent
    while find(name) is not b and p is not None:
        name, p = plain(p.text) + " > " + name, p.parent
    return name


def layout_of(b):
    """The layout, as it is written on the title line."""
    return f"orgchart={b.layout}" if b.layout in ("down", "right") else b.layout + (f"={b.wide}" if b.wide else "")


def compose(b, name):
    o = [layout_of(b)] if b.layout else []
    if b.color:
        o.append(b.color)
    if b.star:
        o.append("star")
    o += [f"{key}={getattr(b, key)}" for key in ("box", "main", "boxes") if getattr(b, key)]
    if b.size != 1:
        o.append(f"size={b.size}")
    if b.width:
        o.append(f"width={b.width}")
    if b.side:
        o.append(b.side)
    if b.at:
        o.append("at=%s,%s" % tuple(b.at))
    if b.shift:
        o.append("shift=%s,%s" % tuple(b.shift))
    o += [flag for flag in ("folded", "loose") if getattr(b, flag)]
    o += ['to="%s"' % (t if isinstance(t, str) else name(t)) for t in b.to]
    check = "" if b.check is None else "[x] " if b.check else "[ ] "
    notes = "".join(f" <!-- NOTE FOR AI: {n} -->" for n in b.notes)
    return b.indent + b.mark + check + b.text + (" {" + " ".join(o) + "}" if o else "") + b.extra + notes


def write(m):
    """Map to text. Bubbles that were not touched come out exactly as they were."""
    out, find = list(m.lead), finder(m)
    here = {id(b) for b in m.all()}
    for b in m.all():
        kept = [t for t in b.to if isinstance(t, str) or id(t) in here]  # arrows to bubbles that are gone go too
        if len(kept) != len(b.to) or [n for n, t in zip(b.to_names, b.to) if not isinstance(t, str) and find(n) is not t]:
            b.dirty = True
        b.to = kept
        if b.src is not None and not b.dirty:
            out += b.src
        elif b is not m.root or b.dirty:
            out.append(compose(b, lambda t: name_of(t, find)))
        out += b.after
    return "\n".join(out)


# ---------- changing the tree ----------
def last_of(b):
    while b.kids:
        b = b.kids[-1]
    return b


def pass_blanks(source, target):
    """Blank lines after a group stay after the group when something is added to it or taken away."""
    n = len(source.after)
    while n and not source.after[n - 1].strip():
        n -= 1
    source.after, target.after = source.after[:n], target.after + source.after[n:]


def reindent(b, indent):
    old = b.indent
    for c in b.branch():
        c.indent = indent + (c.indent[len(old):] if c.indent.startswith(old) else "  ")
        c.dirty = True
        if c.head:  # a moved heading becomes an ordinary bubble
            c.head, c.mark = 0, "- "


def insert(parent, index, b):
    kids = parent.kids
    first_head = next((i for i, k in enumerate(kids) if k.head), len(kids))
    index = max(0, min(index, first_head))  # bullets go before headings, or they would end up under one
    model = next((k for k in kids if not k.head), None)
    indent = model.indent if model else "" if parent.mark.startswith("#") else parent.indent + " " * max(2, len(parent.mark))
    reindent(b, indent)
    before = last_of(kids[index - 1]) if index else parent
    pass_blanks(before, last_of(b))
    b.parent = parent
    kids.insert(index, b)


def take_out(b):
    kids = b.parent.kids
    i = kids.index(b)
    before = last_of(kids[i - 1]) if i else b.parent
    if not any(s.strip() for s in before.after):
        pass_blanks(last_of(b), before)
    kids.pop(i)
    return i


AUTO = ("blue", "green", "orange", "purple", "teal", "pink", "yellow", "red")  # the order in which the map hands out colours


def freeze_sides(m, leaving=None):
    """Write down the side and colour of every main branch, so moving one does not change the others.
    The same rules as in the map view: the emptiest side, the least used colour. Only a map around the title has sides."""
    used = {c: sum(k.color == c for k in m.root.kids if not k.loose) for c in AUTO}
    for k in m.root.kids:
        if not k.color and not k.loose and k is not leaving:
            k.color, k.dirty = min(AUTO, key=lambda c: used[c]), True
            used[k.color] += 1
    mains = [k for k in m.root.kids if not k.at and not k.loose]
    left, right = (sum(k.side == s for k in mains) for s in ("left", "right"))
    for k in [] if m.root.layout else mains:
        if not k.side:
            k.side = "right" if right <= left else "left"
            k.dirty = True
            left, right = left + (k.side == "left"), right + (k.side == "right")


# ---------- finding a bubble by (part of) its name ----------
class Oops(Exception):
    pass


def alike(a, b):
    """How much two short texts look alike, 0..1 (shared letter pairs)."""
    def pairs(t):
        t = norm(t)
        return [t[i:i + 2] for i in range(len(t) - 1)] or [t]
    a, b = pairs(a), pairs(b)
    rest, same = list(b), 0
    for p in a:
        if p in rest:
            rest.remove(p)
            same += 1
    return 2 * same / (len(a) + len(b))


GREEK = dict(zip("αβγδεζηθικλμνξοπρστυφχψως", (
    "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega sigma").split()))
LATIN = dict(zip("αβγδεζηθικλμνξοπρστυφχψως", "abgdezhtiklmnxoprstufcpos"))  # how they are typed: NF-kB, IL-1b
SMALL = {"the", "a", "an", "of", "de", "het", "een", "van"}
ENDINGS = {"", "s", "es", "e", "d", "ed", "en", "ing", "ion", "ions", "ation", "ive", "ory", "al", "ly", "ment", "y", "ies", "ic", "ous", "ious", "sis", "tic"}


def said(text, letters=GREEK):
    """The words of a name as they are spoken: "IL-1β" is il, 1, beta."""
    if not text.isascii():
        import unicodedata
        text = unicodedata.normalize("NFKC", text)
    text = norm(text)
    text = "".join((f" {letters[c]} " if letters is GREEK else letters[c]) if c in letters else c for c in text)
    return re.findall(r"[^\W\d_]+|\d+", text)


def same_word(a, b):
    """Two forms of one word: exhaustion and exhausted, cell and cells."""
    n = len(os.path.commonprefix((a, b)))
    return a == b or n >= 4 and a[n:] in ENDINGS and b[n:] in ENDINGS


def sounds_like(want):
    """Tests for a name that is not written like this in the map, from strict to loose."""
    words = [w for w in said(want) if w not in SMALL] or said(want)
    short, known = "".join(words), {}

    def heard(t):  # its words, and the whole name in one go in both spellings; worked out once
        if t not in known:
            full = said(t)
            known[t] = full, ("".join(full), "".join(said(t, LATIN)))
        return known[t]

    def every_word(t):
        left = list(heard(t)[0])
        for w in words:
            i = next((i for i, x in enumerate(left) if same_word(w, x)), None)
            if i is None:
                return False
            left.pop(i)
        return True

    if len(short) < 2:
        return ()
    return (lambda t: short in heard(t)[1], lambda t: len(short) > 2 and any(x.startswith(short) for x in heard(t)[1]), every_word)


def path_of(b):
    return " > ".join(called(p) for p in ([b.parent] if b.parent and b.parent.parent else []) + [b])


def look_up(m, name):
    """One bubble for a name as a person would say it, or as an answer writes it. Raises Oops when it is not clear which."""
    try:
        return search(m, name)
    except Oops:
        want = norm(name.strip().strip('"'))
        if " > " in want:  # not only between a parent and a name, but in the name itself: p > 0.05
            hits = [b for b in m.all() if norm(b.text).startswith(want) or norm(path_of(b)).startswith(want)]
            hits = [b for b in hits if not any(b.parent is x for x in hits)]
            if len(hits) == 1:
                return hits[0]
        raise


def search(m, name):
    name = name.strip().strip('"').strip()
    exact = finder(m)(name)
    everyone = m.all()
    if exact:
        same = [b for b in everyone if norm(b.text) == norm(name)]
        if len(same) > 1:
            raise Oops(f'{len(same)} bubbles are called "{brief(name)}": ' + "; ".join(path_of(b) for b in same[:6]))
        return exact
    name = re.sub(r"\s*(?:…|\.\.\.)\s*(?:\(\d+ words\))?$", "", name)  # as answers write a long text
    if norm(name) in ("centre", "center", "middle", "root", "title"):
        return m.root
    if norm(name) in THIS:
        return this_one(m)
    pool, want = everyone, norm(name)
    if " > " in name:  # Parent > Name, both possibly shortened
        parent, want = name.rsplit(" > ", 1)
        top = look_up(m, parent)
        pool, want = [b for b in top.branch() if b is not top], norm(want)
    if not want:
        raise Oops("a bubble name is missing")
    words, texts = want.split(), [(b, norm(b.text)) for b in pool]
    labels, long = [x for x in texts if len(x[1]) <= LONG], [x for x in texts if len(x[1]) > LONG]
    bare = lambda t: re.sub(r"^\d{1,3}[.)]?\s+", "", t)  # "Methods" is what "2. Methods" is called
    for test in (lambda t: t == want, lambda t: bare(t) == want, lambda t: t.startswith(want), lambda t: bare(t).startswith(want), lambda t: want in t, lambda t: all(w in t for w in words), *sounds_like(want)):
        for some in (labels, long):  # a text that has the word in it, only when there is no bubble that is called so
            hits = [b for b, t in some if test(t)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                raise Oops(f'"{brief(name)}" fits {len(hits)} bubbles: ' + "; ".join(path_of(b) for b in hits[:6]))
    scored = sorted(((alike(want, b.text), i) for i, b in enumerate(pool)), reverse=True)
    if scored and scored[0][0] >= 0.7 and (len(scored) < 2 or scored[0][0] - scored[1][0] > 0.12):
        best = pool[scored[0][1]]
        if len(want) <= len(plain(best.text)) * 1.25 + 1:  # a spelling mistake; with more words than that, something else is meant
            return best
    close = "; ".join(path_of(pool[i]) for score, i in scored[:3] if score > 0.3)
    raise Oops(f'no bubble called "{brief(name)}"' + (f" (closest: {close})" if close else ""))


THIS = ("this", "this one", "this bubble", "selected", "the selected one", "selection")
OLDER = "the MD Viewer that is open is an older version: the user has to close it and open it again"


def this_one(m):
    """The bubble the user has selected in the app."""
    if isinstance(m.selected, dict):
        i, name, everyone = m.selected["at"], m.selected["name"], m.all()
        b = everyone[i] if 0 <= i < len(everyone) and norm(everyone[i].text) == norm(name) else finder(m)(name)
        if b:
            return b
    raise Oops(m.selected if isinstance(m.selected, str) else "it is not clear which bubble is selected; ask the user, or use its name")


def split_name(m, rest, sep):
    """'A > B' where a name may contain the separator itself: cut where the first part is a bubble."""
    parts = rest.split(sep)
    if len(parts) < 2:
        raise Oops(f'write it as: name{sep}...')
    problem, exact = None, finder(m)
    for i in range(len(parts) - 1, 0, -1):  # a full name first, the longest one that fits
        if exact(sep.join(parts[:i])):
            return many(m, sep.join(parts[:i])), sep.join(parts[i:]).strip()
    for i in range(1, len(parts)):
        left, right = sep.join(parts[:i]), sep.join(parts[i:])
        try:
            return many(m, left), right.strip()
        except Oops as e:
            problem = problem or e
    raise problem


def split_colon(m, rest):
    """'Name: text', where the name may have a colon in it too: a full name first, the longest one that fits."""
    parts, exact, problem = rest.split(": "), finder(m), None
    for i in [i for i in range(len(parts) - 1, 0, -1) if exact(": ".join(parts[:i]))] + list(range(1, len(parts))):
        try:
            return look_up(m, ": ".join(parts[:i])), ": ".join(parts[i:]).strip()
        except Oops as e:
            problem = problem or e
    raise problem


def group(m, name):
    """Bubbles named by where they are: all, loose, level 2, X/* (right under X), X/** (everything under X); or by a word in
    them: *Ben*. None: not a group."""
    name, everyone = name.strip(), [b for b in m.all() if b.parent]
    if finder(m)(name):
        return None
    if name.lower() == "all":
        return everyone
    if name.lower() == "loose":
        return [b for b in everyone if b.loose and b.parent is m.root]
    level = re.fullmatch(r"level (\d+)", name, re.I)
    if level:
        return [b for b in everyone if len(chain(b)) == int(level[1]) and not (b.loose and b.parent is m.root)]
    under = re.fullmatch(r"(.+?)\s*/\s*(\*\*?)", name)
    if under:
        top = look_up(m, under[1])
        return list(top.kids) if under[2] == "*" else list(top.branch())[1:]
    with_word = re.fullmatch(r"\*\s*([^*|]+?)\s*\*", name)
    if with_word:
        return [b for b in everyone if places(b.text, with_word[1])] or [b for b in everyone if norm(with_word[1]) in norm(b.text)]
    return None


def many(m, names):
    found = group(m, names)
    if found is not None:
        if not found:
            raise Oops(f'there is nothing in "{names.strip()}"')
        return found
    if "|" not in names or finder(m)(names):  # with a | in it: a list, unless a bubble is really called that
        return [look_up(m, names)]
    out = []
    for n in names.split("|"):
        out += [b for b in (many(m, n) if n.strip() else []) if not any(b is x for x in out)]
    return out


def tops(bubbles):
    """Without the ones that are under another one in the list: they come along by themselves."""
    chosen = {id(b) for b in bubbles}
    return [b for b in bubbles if not any(id(p) in chosen for p in chain(b)[:-1])]


def names(bubbles):
    """The names for an answer; a long list is cut short."""
    return " | ".join(called(b) for b in bubbles[:6]) + (f" and {len(bubbles) - 6} more" if len(bubbles) > 6 else "")


# ---------- the words inside a text ----------
DOTS = re.compile(r"\s*(?:…|\.\.\.)\s*")
KINDS = [("-", "-‐‑–—−"), ("'", "'’‘`´"), ('"', '"“”„')]


@functools.lru_cache(maxsize=256)
def ways(words):
    """How to look for these words: as they are written; as 'these words ... those words'; or without minding capitals, line
    breaks, bold marks and the kind of dash or quote."""
    edges = (r"(?<!\w)" if re.match(r"\w", words) else "", r"(?!\w)" if re.search(r"\w$", words) else "")
    ends = DOTS.split(words)
    kind = {c: f"[{re.escape(same)}]" for _, same in KINDS for c in same}
    bare = re.sub(r"<br\s*/?>", " ", words, flags=re.I)
    letters = [[kind.get(c, re.escape(c)) for c in w if c not in "*_"] for w in bare.split()]
    loose = r"(?:\s|[*_]|<br\s*/?>)+".join("[*_]*".join(w) for w in letters if w)
    return re.compile(edges[0] + re.escape(words) + edges[1]), ends if len(ends) == 2 and all(ends) else None, re.compile(edges[0] + loose + edges[1], re.I) if loose else None


def places(text, words):
    """Where these words are in a text: [(start, end)]."""
    words = words.strip()
    if not words:
        return []
    exact, ends, loose = ways(words)
    paths = [(x.end(1), x.end()) for x in PICTURE.finditer(text)] if "![" in text else []
    free = lambda found: [s for s in found if not any(s[0] < z and s[1] > a for a, z in paths)]  # the path of a picture is not words
    hits = free([x.span() for x in exact.finditer(text)])
    if not hits and ends:  # only when it is clear where it begins
        begin = places(text, ends[0])
        return [(begin[0][0], z) for x, z in places(text, ends[1]) if x >= begin[0][1]][:1] if len(begin) == 1 else []
    return hits or (free([x.span() for x in loose.finditer(text)]) if loose else [])


def around(text, start, end, room=34):
    """These words with some of the text on both sides."""
    left, right = plain(text[max(0, start - room):start] + "\0")[:-1], plain("\0" + text[end:end + room])[1:]
    if start > room:
        left = "…" + left.partition(" ")[2]
    if end + room < len(text):
        right = right.rpartition(" ")[0] + "…"
    return left + plain("\0" + text[start:end] + "\0")[1:-1] + right


def text_of(b):
    """The bubble itself; or, when it is only a heading with one text under it, that text."""
    texts = [] if len(plain(b.text)) > LONG else [k for k in b.kids if len(plain(k.text)) > LONG]
    if len(texts) > 1:
        raise Oops(f'which text under "{called(b)}"? ' + "; ".join(called(k) for k in texts[:8]))
    return texts[0] if texts else b


def change_words(m, verb, rest):
    """change X: old words > new words. All of these may have a colon or a > in them: cut where the old words are in the text."""
    cuts = [x.start() for x in re.finditer(r"(?= > )", rest)] + ([len(rest) - 2] if rest.endswith(" >") else [])
    if not cuts:
        raise Oops(f"write it as: {verb} X: old words > new words")
    best, named, tried, lost = None, {}, None, {}
    for cut in cuts:
        left, new = rest[:cut], rest[cut + 3:].strip()
        twin = new.split(": ")[0] if ": " in new else ""
        colons = [x.start() for x in re.finditer(": ", left)]
        for colon in colons + [None]:
            if colon is None:
                if best and best[5]:
                    continue
                name, old = "", left
            else:
                name, old = left[:colon], left[colon + 2:]
                # Table 1: patients > Table 1: participants, and day 1: stop > day 2: go on: these are words, not a name and words
                if norm(new).startswith(norm(name) + ":") or twin and alike(name, twin) > 0.6 and any(places(b.text, left) for b in m.all()):
                    continue
            if name not in named:
                try:
                    found, whole = many(m, name) if name else m.all(), not name or group(m, name) is not None
                    named[name] = found, list({id(x): x for b in found for x in ([b] if whole else b.branch())}.values()), bool(name) and (whole or len(found) > 1)
                except Oops as e:
                    named[name], lost[name] = ([], [], False), e
            found, where, several = named[name]  # several: everywhere in all of them
            if name and where and not tried:
                tried = name, old, where
            spots, more = [(b, at) for b in where for at in places(b.text, old)], 0
            if name and not several and any(b is found[0] for b, _ in spots):  # in the bubble itself: then that is what is meant
                own = [x for x in spots if x[0] is found[0]]
                spots, more = own, len(spots) - len(own)
            # a bubble that has the words goes before the words alone: in "Results > Table 1: IL6 > IL-6" the first > is part of the name
            if spots and (best is None or (bool(name), several or len(spots) == 1, len(old)) > (bool(best[5]), best[0], len(best[2]))):
                best = several or len(spots) == 1, spots, old, new, more, name
    problem = [e for n, e in lost.items() if (n.startswith(best[2] + " > ") if best and not best[5] else not best and (norm(n) in THIS or not tried and not str(e).startswith("no bubble")))]
    if problem:  # it does look like Parent > Name: old > new, but there is no such bubble: never change the parent instead
        raise problem[0]
    if not best:
        name, old, where = tried or ("", rest[:cuts[0]], m.all())
        ends, in_path = DOTS.split(old), [b for b in where if any(places(p, old) for p in pictures_of(b))]
        if in_path:
            raise Oops(f'"{brief(old)}" is in the path of a picture. Another picture in its place: picture {called(in_path[0])}: the new path')
        if len(ends) == 2 and all(ends):
            n = sum(len(places(b.text, ends[0])) for b in where)
            if n:
                raise Oops(f'"{ends[0]}" is there {n} times: begin with a few more words' if n > 1 else f'"{ends[1]}" does not come after "{ends[0]}"' + closest(where, ends[1]))
        raise Oops(f'"{brief(old)}" is not in {f"{chr(34)}{brief(name)}{chr(34)}" if name else "the map"}' + closest(where, old))
    clear, spots, old, new, more, name = best
    if not clear:
        everywhere = f'; or for all of them: {verb} {brief(name) + "/**" if name else "all"}: {old} > {new}' if len({id(b) for b, _ in spots}) > 1 and len(old + new) < 90 else ""
        raise Oops(f'"{brief(old)}" is there {len(spots)} times: ' + " / ".join(around(b.text, *at) for b, at in spots[:4]) + ". Write a few of the words around it too" + everywhere)
    new = new.replace("<!--", "‹!--")
    for b, (start, end) in reversed(spots):
        was, put, before, after = b.text[start:end], new, b.text[:start], b.text[end:]
        if was.count("**") % 2 and not new.count("**") % 2:  # one half of a pair of bold marks: the other half goes too
            before, after = ("".join(before.rsplit("**", 1)), after) if before.count("**") % 2 else (before, after.replace("**", "", 1))
        if any(x.start() < start and end <= x.end(1) for x in PICTURE.finditer(b.text)):  # in the description of a picture
            put = new = new.replace("[", "(").replace("]", ")")
        if was[:1].isupper() and old[:1].islower() and new[:1].islower():  # the first word of a sentence
            put = new[:1].upper() + new[1:]
        if not put:  # words taken out: no double space, no space before a comma
            before, after = before.rstrip(" "), after.lstrip(" ")
            put = "" if not before or not after or after[0] in ",.;:)!?" or before[-1] == "(" or after.startswith("<br") or before.endswith(">") else " "
        if not (before + put + after).strip():
            raise Oops(f"that is all there is in it; to remove the bubble: del {called(b)}")
        b.text, b.dirty = (before + put + after).strip(), True
    changed = list({id(b): b for b, _ in spots}.values())
    what = f'"{brief(was)}" -> ' + (f'"{brief(new)}"' if new else "taken out")
    return f"{path_of(changed[0])}: {what}" + (f" ({more} more under it, not changed)" if more else "") if len(spots) == 1 else f"{what}, {len(spots)} times in {len(changed)} bubble{'s' if len(changed) > 1 else ''}"


def closest(bubbles, old):
    """The part of these texts that looks most like the words that were not found."""
    want, best = set(said(old)), (0, "")
    for b in bubbles[:3000]:
        words = plain(b.text).split()
        same = [len(want & set(said(w))) for w in words] if want & set(said(b.text)) else []
        n = len(old.split()) + 1
        for i in range(len(same)):
            score = sum(same[i:i + n])
            if same[i] and score > best[0]:
                best = score, " ".join(words[max(0, i - 3):i + n + 2])
    return f'. It does say: "{best[1]}"' if best[0] * 2 >= len(want) else ""


# ---------- commands ----------
def pieces(text):
    """'one | two' in two. A | without a space on both sides is part of the text, as in |z| > 2."""
    return [t.strip() for t in re.split(r"\s+\|(?:\s+|$)", text) if t.strip()]


def outline(lines):
    """Indented lines, with or without '- ', to loose bubbles. A number in front (1. Introduction) is part of the name."""
    bullet = lambda s: (BULLET.match(s) or [""] * 3)[2] in ("-", "*", "+")
    text = "\n".join(s if bullet(s) else re.sub(r"^(\s*)", r"\1- ", s, count=1) for s in lines if s.strip())
    top = parse(text).root if text else Bubble()
    return top.kids


def add(m, parent, kids):
    for kid in kids:
        insert(parent, len(parent.kids), kid)
        m.hidden |= {id(b) for b in kid.branch() if b.folded}
    n = sum(words_in(b.text) for k in kids for b in k.branch() if len(plain(b.text)) > LONG)
    return f"+{sum(k.count() + 1 for k in kids)} under {called(parent) or 'the middle'}" + (f" ({n} words)" if n else "") + in_sight(m, parent)


def in_sight(m, parent):
    """What is put under a folded bubble would not be seen: unfold it. Unless it was folded in this same call, that is on purpose."""
    if parent.folded and id(parent) not in m.hidden:
        parent.folded, parent.dirty = False, True
        return f" (it was folded, now unfolded; to keep it hidden, add this line: fold {called(parent)})"
    shut = folded_in(parent)
    return f' (not in sight: "{called(shut)}" is folded)' if shut else ""


def folded_in(b):
    """The folded bubble that hides this one, or None."""
    return next((p for p in chain(b)[:-1] if p.folded), None)


def set_all(bubbles, **values):
    for b in bubbles:
        for key, value in values.items():
            setattr(b, key, value)
        b.dirty = True
    return names(bubbles)


ONE_HIDDEN = "not possible: hiding or showing single bubbles. fold X hides everything under X, unfold X shows it; for one answer at a time, add them one by one"
LAYOUTS = {"": "map around the middle", "columns": "columns", "rows": "rows", "down": "org chart (top down)", "right": "org chart (left to right)"}
LAYOUT_HELP = "write it as: layout columns, layout rows (or columns 300, rows 300: that wide), layout org chart down, layout org chart right, or layout map"
INSTEAD = {
    **dict.fromkeys(("hide", "cover", "reveal", "uncover"), ONE_HIDDEN),
    "label": "not possible: text on an arrow; put it in a bubble",
    "number": "rename them: rename Lungs > 1. Lungs (one line each)",
    **dict.fromkeys(("copy", "duplicate"), "not possible: copying. show X gives the full text; add it again with add Y: ..."),
    "insert": "change X: words that are there > the same words and the new ones; append X: ... puts it at the end",
    "highlight": "star X makes it stand out for good, point X lights it up for a few seconds",
    "undo": "undo goes on the first line of a call: undo, or undo 3 for the last three calls",
    **dict.fromkeys(("columns", "rows", "orgchart", "org", "chart", "tree"), LAYOUT_HELP),
}


def run_command(m, line, block):
    verb, _, rest = line.strip().partition(" ")
    verb, rest = verb.lower(), rest.strip()
    if verb == "add:":  # no parent named: main branches
        return add(m, m.root, outline(pieces(rest) + block))
    if verb == "add" and re.match(r"loose(:|$)", rest, re.I) and not finder(m)("loose"):
        fresh = outline(pieces(rest[6:]) + block)
        for b in fresh:
            b.loose = True
        return add(m, m.root, fresh).replace("under " + called(m.root), "loose")
    if verb == "add":
        if block:
            parent = look_up(m, rest.rstrip(":")) if rest else m.root
            return add(m, parent, outline(block))
        if ": " not in rest:
            raise Oops("nothing to add: indent the new bubbles on the lines below, or write add Parent: one | two")
        parent, text = split_colon(m, rest)
        return add(m, parent, outline(pieces(text)))
    if verb in ("change", "replace"):
        return change_words(m, verb, rest)
    if verb == "append":
        if ": " not in rest:
            raise Oops("write it as: append X: the sentence that comes at the end")
        b, text = split_colon(m, rest)
        b, text = text_of(b), text.replace("<!--", "‹!--")
        after = lambda old, new: old + ("" if re.match(r"<br", new, re.I) or re.search(r"<br\s*/?>$", old, re.I) or not old else " ") + new
        more, words = apart(text)
        if words and apart(b.text)[0]:  # under a picture: after the words that stand there, also when those are its description
            b.text = " ".join([with_words(b.text, after(shown(b.text), words))] + [f"![{d}{tail}" for d, _, tail in more])
        else:
            b.text = after(b.text, text)
        b.dirty = True
        return f"added to {path_of(b)}"
    if verb in ("picture", "image"):
        if ": " not in rest:
            raise Oops("write it as: picture X: figures/name.png (or: picture X: none). For a bubble of its own: add X: ![what it shows](figures/name.png)")
        b, value = split_colon(m, rest)
        fresh = read_line(Bubble(), value)  # options may follow, as in: picture X: figures/name.png {width=500}
        value, old, words = fresh.text, apart(b.text)[0], shown(b.text)
        dress(b, fresh)
        if value.lower() in ("none", "no", "off", "remove", "auto"):
            if not old:
                raise Oops(f'there is no picture in "{called(b)}"')
            if not words:
                raise Oops(f"that is all there is in it; to remove the bubble: del {called(b)}")
            b.text, b.dirty = words, True
            return f'took the picture out of "{called(b)}"'
        b.text, b.dirty = " ".join([p if PICTURE.search(p) else picture(p.strip("\"'`<> ")) for p in pieces(value)] + [words] * bool(words)), True
        return f'{"another" if old else "a"} picture in "{called(b)}"'
    if verb == "layout":
        return layout(m, rest.lower())
    if verb == "move":
        for word in ("before", "after"):
            if f" {word} " in rest and " > " not in rest.split(f" {word} ")[0]:
                try:
                    movers, target = split_name(m, rest, f" {word} ")
                    other = look_up(m, target)
                except Oops:
                    continue
                return move_next_to(m, movers, other, word)
        tail = rest.rsplit(" ", 1)
        if " > " not in rest and len(tail) == 2 and tail[1].lower() in ("up", "down", "left", "right"):
            return move_step(m, many(m, tail[0]), tail[1].lower())
        movers, target = split_name(m, rest, " > ")
        parent, movers = look_up(m, target), tops(movers)
        for b in movers:
            check_move(b, parent)
            if b.parent is m.root and not b.loose:
                freeze_sides(m, None if parent is m.root else b)
            take_out(b)
            b.at = b.shift = None
            b.side, b.loose = "", False
            insert(parent, len(parent.kids), b)
        return f"{names(movers)} -> under {called(parent)}" + in_sight(m, parent)
    if verb == "loose":
        chosen = tops(many(m, rest))
        for b in chosen:
            check_move(b, Bubble())
            if b.parent is m.root and not b.loose:
                freeze_sides(m, b)
            take_out(b)
            b.at, b.shift, b.side, b.loose = None, None, "", True
            insert(m.root, len(m.root.kids), b)
        return names(chosen) + ": loose, parked below the " + {"": "map", "down": "chart", "right": "chart"}.get(m.root.layout, m.root.layout)
    if verb == "rename":
        (b, *_), text = split_name(m, rest, " > ")
        old, was, fresh = called(b), words_in(b.text), read_line(Bubble(), text)
        if len(plain(b.text)) > LONG and any(places(b.text, text[:x.start()]) for x in re.finditer(r"(?= > )", text)):
            raise Oops(f"rename puts a new text in the place of all {was} words. For only a few of them: change {old}: {brief(text)}")
        stays = bool(apart(b.text)[0]) and not apart(fresh.text)[0]
        b.text, b.dirty = with_words(b.text, fresh.text) if stays else fresh.text, True
        dress(b, fresh)
        return f'"{old}" is now "{called(b)}"' + (" (the picture stays)" if stays else "") + (f" (undo brings the {was} words back)" if was > 20 and words_in(b.text) * 2 < was else "")
    if verb in ("del", "delete", "remove"):
        gone = tops(many(m, rest))
        for b in gone:
            if b is m.root:
                raise Oops("the middle bubble cannot be removed")
            if b.parent is m.root and not b.loose:
                freeze_sides(m, b)
            if any(b is k for k in b.parent.kids):
                take_out(b)
        under = sum(b.count() for b in gone)
        return "removed " + names(gone) + (f" (+{under} under {'it' if len(gone) == 1 else 'them'})" if under else "")
    if verb in ("size", "width", "color", "colour", "at", "nudge"):
        who, _, value = rest.rpartition(" ")
        if not who:
            raise Oops(f"write it as: {verb} name value")
        return restyle(verb, many(m, rest[:-len(value)].strip()), value.lower(), m.root.layout)
    if verb in ("box", "boxes", "shape", "look", "style", "frame", "border", "unbox", "boxless"):
        if verb in ("unbox", "boxless"):
            rest += " none"
        return box(m, "all " + rest if verb == "boxes" and FORM_WORDS.fullmatch(" " + rest) else rest)
    if verb in ("star", "unstar"):
        return ("starred " if verb == "star" else "no star: ") + set_all(many(m, rest), star=verb == "star")
    if verb in ("tick", "untick"):
        return ("ticked " if verb == "tick" else "not ticked: ") + set_all([b for b in many(m, rest) if b.parent], check=verb == "tick")
    if verb in ("fold", "unfold"):
        found = many(m, rest)
        chosen, shut = [b for b in found if b.kids and b.parent], next((p for p in map(folded_in, found) if p), None)
        if verb == "unfold" and shut and not any(b.folded for b in chosen):
            raise Oops(f'"{called(found[0])}" is inside "{called(shut)}", which is folded: unfold {called(shut)} shows all of it, not single ones')
        if not chosen:
            raise Oops(f'nothing is under "{rest}"')
        if verb == "unfold":
            chosen = [b for b in chosen if b.folded]
            if not chosen:
                return f"{names(found)}: not folded"
        m.hidden = m.hidden | {id(b) for b in chosen} if verb == "fold" else m.hidden - {id(b) for b in chosen}
        return f"{verb}ed " + set_all(chosen, folded=verb == "fold")
    if verb in ("link", "unlink"):
        sources, target = split_name(m, rest, " > ")
        try:
            other = look_up(m, target)
        except Oops:
            end, colon, _ = target.rpartition(": ")
            if colon and finder(m)(end):
                raise Oops(f"not possible: text on an arrow. Without it: {verb} {rest[: -len(target)]}{end}") from None
            raise
        for b in sources:
            b.to = [t for t in b.to if t is not other] + ([other] if verb == "link" else [])
            b.to_names, b.dirty = [], True
        return f"{names(sources)} {'->' if verb == 'link' else 'no longer ->'} {called(other)}"
    if verb == "done":
        chosen = [b for b in m.all() if b.notes] if rest.lower() in ("", "all") else many(m, rest)
        n = sum(len(b.notes) for b in chosen)
        if not n and chosen:
            raise Oops(f"no comments on {names(chosen)}" + (f"; to tick its box: tick {rest}" if any(b.check is not None for b in chosen) else ""))
        set_all(chosen, notes=[])
        return f"cleared {n} comment{'' if n == 1 else 's'}"
    raise Oops(INSTEAD.get(verb) or f'unknown command "{verb}" (py mindmap.py help lists them)')


FORM_WORDS = re.compile(  # how people say it, at the end of the line
    r"(?:^|\s)(?:(?P<round>round(?:ed)?|normal)|(?P<square>squared?|rectang(?:les?|ular))|(?P<outline>outlined?|(?:only )?(?:an? |the )?(?:edge|border)|open)"
    r"|(?P<line>(?:on )?(?:an? )?line|underlined?)|(?P<none>none|no (?:box(?:es)?|border|frame)|without (?:an? |the )?(?:box(?:es)?|border|frame)|boxless|off|plain"
    r"|(?:words|text) only|only (?:words|text))|(?P<auto>auto(?:matic)?))\s*$", re.I)
BOX_HELP = "write it as: box X none (or round, square, outline, line, auto); box all none for the whole map, box level 1 square for the main branches, box X/** none for everything under X"


def look_under(b):
    """What the boxes under this bubble look like without boxes=... on it."""
    while b.parent:
        b = b.parent
        if b.boxes:
            return b.boxes
    return "round"


def look_given(m, b):
    """What the box of a bubble looks like without box=... on it. In columns and rows the title is a heading, without a box."""
    r = m.root
    if b is r:
        return "none" if r.layout in ("columns", "rows") else r.main or r.boxes or "round"
    return b.parent is r and r.main or look_under(b)


def box(m, rest):
    """What the boxes look like. Of single bubbles it stands in their own line (box=none); of everything under one, of the main
    branches and of the whole map it stands in one place (boxes=none, main=square), so that new bubbles get it too.
    The same as Boxes in the map view."""
    r, real, said, gone = m.root, finder(m), [], []
    found = None if real(rest) else FORM_WORDS.search(rest)  # "box Dotted line": that is a name, how it should look is not there
    if not found or not rest[:found.start()].strip():
        raise Oops(BOX_HELP)
    who, form = re.sub(r"\s*[:>]$", "", rest[:found.start()].strip()), found.lastgroup
    form = "" if form == "auto" else form
    needed = lambda given: "" if form == given else form  # what looks like that anyway needs no option

    def let_go(bubbles):
        """These had a look of their own; it would hide the new one."""
        own = [b for b in bubbles if b.box or b.boxes]
        gone.extend(b for b in own if {b.box, b.boxes} - {"", form or "round"})
        set_all(own, box="", boxes="")

    for part in [who] if "|" not in who or real(who) else [p.strip() for p in who.split("|") if p.strip()]:
        under = None if real(part) else re.fullmatch(r"(.+?)\s*/\s*\*\*", part)
        top = look_up(m, under[1]) if under else None
        if top is r or not real(part) and re.fullmatch(r"all|(?:(?:the )?whole )?map|everything", part, re.I):
            let_go(list(r.branch())[1:])
            gone.extend([r] * (r.box not in ("", form)))
            r.box, r.main, r.boxes, r.dirty = "", "", needed("round"), True
            said.append("the whole map")
        elif top:
            let_go(list(top.branch())[1:])
            top.boxes, top.dirty = needed(look_under(top)), True
            said.append(f"everything under {called(top)}")
        elif not real(part) and re.fullmatch(r"level 1|(?:the )?(?:main(?: branches)?|headings?)", part, re.I):
            gone.extend(b for b in r.kids if b.box not in ("", form))
            set_all([b for b in r.kids if b.box], box="")
            r.main, r.dirty = needed(r.boxes or "round"), True
            said.append("the main branches")
        else:
            chosen = many(m, part)
            for b in chosen:
                set_all([b], box=needed(look_given(m, b)))
            said.append(names(chosen))
    return " | ".join(said) + ": " + (FORMS[form] if form else "a round box, as usual" if said == ["the whole map"] else "the same box as the others") + (
        f"; {len(gone)} that had another look of {'its' if len(gone) == 1 else 'their'} own changed too: {names(gone)} (undo brings that back)" if gone else "")


def layout_named(how):
    """Which layout is meant, and the width behind it, as written. Also in the words people use: org chart, left to right."""
    said = " ".join(w for w in re.findall(r"[a-z]+|\d+", how.lower()) if w not in ("view", "layout", "the", "a", "an", "as", "in", "from"))
    m = re.fullmatch(r"(?:(columns?)|(rows?)|(?:mind ?)?map)(?: (\d+|auto|normal))?", said)
    if m:
        return "columns" if m[1] else "rows" if m[2] else "", m[3] or ""
    m = re.fullmatch(r"(?:(?:org(?:ani[sz]ation(?:al)?)? ?)?(?:chart|tree)|org|organogram)? ?(?:(top down|top to bottom|down|vertical)|(left to right|left right|right|horizontal))?", said)
    if not m or not said:
        raise Oops(LAYOUT_HELP)
    return "right" if m[2] else "down", ""


def layout(m, how):
    """Which way the app places the bubbles. It does so afresh: places made by hand (at, nudge) are let go.
    The same as the Layout button in the map view."""
    name, wide = layout_named(how)
    r, let_go = m.root, []
    turn = name != r.layout
    for b in m.all():
        if (b.at or b.shift) and (turn or not (b.loose and b.parent is r)):  # loose bubbles keep their place unless the layout changes
            let_go.append(b)
            b.at, b.shift, b.dirty = None, None, True
    joined = [b for b in r.kids if b.loose] if name and all(b.loose for b in r.kids) else []
    set_all(joined, loose=False)  # only loose bubbles: they are the main branches
    if name in ("columns", "rows") and wide:  # a width for all of them: also for a column or card that had its own
        mains = [b for b in r.kids if not b.loose]
        set_all([b for b in (mains if name == "columns" else [c for b in mains for c in b.kids]) if b.width], width=0)
    r.wide = min(900, max(120, int(wide))) if wide.isdigit() and name in ("columns", "rows") else 0 if turn or wide else r.wide
    r.layout, r.dirty = name, True
    n = sum(not b.loose for b in r.kids)
    return {
        "": "map: branches around the middle",
        "columns": f"columns: {n} main branches side by side, everything under them from top to bottom" if n else "columns: every main branch becomes one",
        "rows": f"rows: {n} main branches below each other, the bubbles of each one next to each other" if n else "rows: every main branch becomes one",
        "down": "org chart, top down: the title on top, every level below the one before it",
        "right": "org chart, left to right: the title at the left, every level to the right of the one before it",
    }[name] + (f"; {len(joined)} loose bubbles are now {name if name in ('columns', 'rows') else 'main branches'}" if joined else "") + (
        f"; let go of {len(let_go)} place{'s' if len(let_go) > 1 else ''} made by hand (undo brings them back)" if let_go else "")


def restyle(verb, bubbles, value, way=""):
    if verb in ("color", "colour"):
        value = "grey" if value == "gray" else "" if value in ("auto", "none") else value
        if value and value not in COLORS:
            raise Oops(f'"{value}" is not one of the colours: ' + " ".join(COLORS))
        return set_all(bubbles, color=value) + f": {value or 'automatic colour'}"
    if verb == "size":
        steps = {"bigger": 1.25, "larger": 1.25, "smaller": 0.8}
        for b in bubbles:
            size = 1 if value in ("normal", "auto", "1") else b.size * steps[value] if value in steps else as_number(value)
            set_all([b], size=number(round(min(6, max(0.3, size)), 1)))
        sizes = sorted({b.size for b in bubbles})
        return names(bubbles) + f": size {sizes[0]}" + (f" to {sizes[-1]}" if len(sizes) > 1 else "")
    if verb == "width":
        width = 0 if value in ("auto", "normal", "0") else int(min(2000, max(40, as_number(value))))
        if way in ("columns", "rows") and width and not all(b.parent and len(chain(b)) <= (1 if way == "columns" else 2) for b in bubbles):
            raise Oops("a column has one width: write width <main branch> 300, or layout columns 300 for all of them" if way == "columns"
                       else "everything under one bubble of a row is as wide as that bubble: give that one a width, or all of them with layout rows 300")
        return set_all(bubbles, width=width) + f": width {width or 'automatic'}"
    if value in ("auto", "0,0"):
        return set_all(bubbles, at=None, shift=None) + ": placed by the app"
    pair = [as_number(x) for x in value.split(",")]
    if len(pair) != 2:
        raise Oops(f"write it as: {verb} name 60,-40 (right, down; negative is left, up)")
    for b in bubbles:
        old = b.at if verb == "nudge" and b.at else b.shift if verb == "nudge" and b.shift else (0, 0)
        place = (number(old[0] + pair[0]), number(old[1] + pair[1]))
        pinned = verb == "at" or bool(b.at)
        set_all([b], at=place if pinned else None, shift=None if pinned else place)
    return names(bubbles) + f": {'pinned at' if verb == 'at' else 'moved by'} {value}"


def as_number(value):
    try:
        return float(value)
    except ValueError:
        raise Oops(f'"{value}" is not a number') from None


def check_move(b, target):
    if b.parent is None:
        raise Oops("the middle bubble cannot be moved")
    if any(x is target for x in b.branch()):
        raise Oops(f'"{called(target)}" is under "{called(b)}" itself')


def move_next_to(m, movers, other, word):
    if other is m.root:
        raise Oops("nothing can be next to the middle bubble")
    movers = tops(movers)
    for b in reversed(movers) if word == "after" else movers:
        check_move(b, other)
        among_mains, was_main = other.parent is m.root and not other.loose, b.parent is m.root and not b.loose
        if among_mains or was_main:
            freeze_sides(m, None if among_mains else b)
        take_out(b)
        b.at = b.shift = None
        b.side, b.loose = other.side if among_mains else "", other.parent is m.root and other.loose
        insert(other.parent, other.parent.kids.index(other) + (word == "after"), b)
    return f"{names(movers)} -> {word} {plain(other.text)}"


SIDEWAYS = {  # in which layouts bubbles stand next to each other: on which levels (1: the main branches), and what to say for the others
    "columns": ((1,), "in columns, left and right are for main branches; put it in another column with: move X > Y, or move X after Y"),
    "rows": ((2,), "in rows, left and right are for the bubbles right under a main branch; here it is up or down, or: move X > Y, move X after Y"),
    "down": ((1, 2), "in this chart, left and right are for the main branches and what is right under them; here it is up or down, or: move X > Y"),
    "right": ((), "in this chart, bubbles under the same one stand above each other: up or down, or: move X > Y"),
}


def move_step(m, movers, way):
    lies = m.root.layout
    for b in reversed(movers) if way in ("down", "right") else movers:
        if b.parent is None:
            raise Oops("the middle bubble cannot be moved")
        if way in ("left", "right") and lies and (b.loose or len(chain(b)) not in SIDEWAYS[lies][0]):
            raise Oops(SIDEWAYS[lies][1])
        if way in ("left", "right") and not lies and (b.parent is not m.root or b.loose):
            raise Oops("left and right are for main branches; " + ("connect it first with move, or place it with at" if b.loose else "use nudge for other bubbles"))
        if b.parent is m.root and not b.loose:
            freeze_sides(m)
        if way in ("left", "right") and not lies:
            set_all([b], side=way, at=None, shift=None)
            continue
        later = way in ("down", "right")
        row = [k for k in b.parent.kids if not k.at and (lies or k.side == b.side) and k.loose == b.loose]
        i = next((n for n, k in enumerate(row) if k is b), 0) + (1 if later else -1)
        if 0 <= i < len(row):
            other, parent = row[i], b.parent
            take_out(b)
            insert(parent, parent.kids.index(other) + later, b)
    return f"{names(movers)} moved {way}"


# ---------- what to tell the AI ----------
def show(m, b=None, depth=99, limit=150):
    """The map, or one branch. Of long texts only the first words, unless one branch is asked for."""
    top = b or m.root
    out = [("# " if top is m.root else "") + describe(top, b is not None)]

    def walk(x, level):
        for kid in x.kids:
            if len(out) >= limit:
                return
            more = kid.count() if kid.kids and level >= depth else 0
            n = count(kid) if more and any(len(plain(x.text)) > LONG for x in kid.branch()) else 0
            out.append("  " * (level - 1) + "- " + describe(kid, b is not None) + (f"  (+{more} under it{f', {n} words' if n else ''})" if more else ""))
            if level < depth:
                walk(kid, level + 1)

    walk(top, 1)
    if len(out) >= limit:
        out.append(f"... {top.count()} bubbles in all; use: show <bubble> or show 2 for less")
    return "\n".join(out)


def count(b):
    """The words of a part: everything under it, the heading itself not counted."""
    return sum(words_in(x.text) for x in b.branch() if x is not b) if b.kids else words_in(b.text)


def describe(b, full=False):
    box = "" if b.check is None else "[x] " if b.check else "[ ] "
    style = [layout_of(b)] * bool(b.layout) + [b.color] * bool(b.color) + ["star"] * b.star + [f"{key}={getattr(b, key)}" for key in ("box", "main", "boxes") if getattr(b, key)] + [f"size={b.size}"] * (b.size != 1) + ["folded"] * b.folded + ["loose"] * b.loose
    arrows = [f'to="{brief(t) if isinstance(t, str) else called(t)}"' for t in b.to]
    notes = "".join(f"  [comment: {n}]" for n in b.notes)
    return box + (b.text if full else called(b) + framed(b)) + (" {" + " ".join(style + arrows) + "}" if style or arrows else "") + notes


def dress(b, fresh):
    """Give b the options that were written behind its new text."""
    for key in ("color", "star", "box", "main", "boxes", "size", "width", "check"):
        if getattr(fresh, key) != getattr(Bubble(), key):
            setattr(b, key, getattr(fresh, key))


def framed(b):
    """Which picture is in a bubble, for an answer."""
    paths = pictures_of(b)
    return f" [picture: {', '.join(paths)}]" if paths else ""


def comments(m):
    found = [f'on "{path_of(b)}": {n}' for b in m.all() for n in b.notes]
    return ["Comments from the user:"] + ["  " + f for f in found] if found else []


def pair_up(old, new):
    """Which bubble of the new version is which in the old one: the same words in the same place, then reworded, then moved
    elsewhere. The same rules as in the map view. Returns {id(new bubble): old bubble}."""
    was, used, counts = {id(new.root): old.root}, {id(old.root)}, []

    def extra(b, mine, other):  # words that are in both versions as often did not change: that bubble is somewhere else
        if not counts:
            counts.extend(Counter(norm(b.text) for b in m.all()) for m in (old, new))
        return counts[mine][norm(b.text)] > counts[other][norm(b.text)]

    def take(o, n):
        was[id(n)] = o
        used.add(id(o))

    def match(o, n):
        left, rest = {}, []
        for c in o.kids:
            if id(c) not in used:
                left.setdefault(norm(c.text), []).append(c)
        for c in n.kids:
            if id(c) in was:
                continue
            same = left.get(norm(c.text))
            take(same.pop(0), c) if same else rest.append(c)
        over = [c for same in left.values() for c in same]
        if rest and over:
            over, rest = [c for c in over if extra(c, 0, 1)], [c for c in rest if extra(c, 1, 0)]
        if len(rest) * len(over) < 20000:
            for c in rest:
                best = max((x for x in over if id(x) not in used), key=lambda x: alike(x.text, c.text), default=None)
                only = len(rest) == len(over) == 1 and place(best) == place(c)
                if best and (alike(best.text, c.text) > 0.45 or only):
                    take(best, c)
        for c in n.kids:
            if id(c) in was:
                match(was[id(c)], c)

    match(old.root, new.root)
    lost = {}
    for o in old.all():
        if id(o) not in used:
            lost.setdefault(norm(o.text), []).append(o)
    for n in new.all():
        o = next((x for x in lost.get(norm(n.text), []) if id(x) not in used), None) if id(n) not in was else None
        if o:
            take(o, n)
            match(o, n)
    return was


def place(b):
    return next(i for i, k in enumerate(b.parent.kids) if k is b)


def out_of_order(places):
    """Which items moved, as few as possible, when these are the places the items of a row used to have."""
    ends, last, before = [], [], []  # the longest run that is still in order; the rest moved
    for i, p in enumerate(places):
        n = bisect.bisect_left(ends, p)
        before.append(last[n - 1] if n else -1)
        ends[n:n + 1], last[n:n + 1] = [p], [i]
    stay, i = set(), last[-1] if last else -1
    while i >= 0:
        stay.add(i)
        i = before[i]
    return [i for i in range(len(places)) if i not in stay]


def rewording(o, n):
    """How the user changed the text of a bubble. Of a long text only the words that are different, with two on both sides."""
    if max(len(plain(o.text)), len(plain(n.text))) <= LONG:
        return f'renamed "{plain(o.text)}" to "{plain(n.text)}"'
    import difflib
    a, b = plain(o.text).split(), plain(n.text).split()
    same = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if same.ratio() < 0.5:
        return f'rewrote "{called(o)}": now "{called(n)}"'
    edits, last = [], None
    for tag, i, j, k, l in same.get_opcodes():
        if tag == "equal":
            continue
        if last and i - last[1] < 3:  # close together: one change
            last[1], last[3] = j, l
        else:
            edits.append(last := [i, j, k, l])
    what = [f'"{" ".join(a[max(0, i - 2):j + 2])}" -> "{" ".join(b[max(0, k - 2):l + 2])}"' for i, j, k, l in edits]
    return f'in "{called(n)}": ' + ", ".join(what[:6]) + (f" and {len(what) - 6} more changes" if len(what) > 6 else "")


def news(old, new):
    """What changed between two versions, in a few short lines."""
    was = pair_up(old, new)
    now = {id(o): n for n in new.all() for o in [was.get(id(n))] if o}
    own = {id(b): (b.color, b.side) for b in old.root.kids}
    freeze_sides(old)  # moving a main branch makes the app write down all sides and colours: that is not the user's doing
    moved, renamed, added, looks, turned = [], [], [], {}, old.root.layout != new.root.layout
    is_loose = lambda b, m: b.loose and b.parent is m.root
    look = lambda say, b: looks.setdefault(say, []).append(b)
    for n in new.all():
        o, name = was.get(id(n)), called(n)
        if o is None:
            if id(n.parent) in was:
                more = n.count()
                added.append(f'added "{name}"{framed(n)} ' + ("as a loose bubble" if is_loose(n, new) else f"under {called(n.parent)}") + (f" (+{more} under it)" if more else ""))
            continue
        same = [k for k in n.kids if id(k) in was and was[id(k)].parent is o and not is_loose(k, new) and not is_loose(was[id(k)], old)]
        spot = {id(k): i for i, k in enumerate(o.kids)}
        for i in out_of_order([spot[id(was[id(k)])] for k in same]):
            ahead = [k for k in n.kids[:place(same[i])] if not is_loose(k, new)]
            moved.append(f'moved "{called(same[i])}" ' + (f'after "{called(ahead[-1])}"' if ahead else "to the front"))
        had, has = pictures_of(o), pictures_of(n)
        if has != had:
            renamed.append(f'took the picture out of "{name}"' if not has else f'put {"another" if had else "a"} picture in "{name}"{framed(n)}')
        if plain(o.text) != plain(n.text) and (shown(o.text) or shown(n.text) or not has):
            renamed.append(rewording(o, n) if n.parent else f'renamed the middle to "{name}"')
        freed = n.parent and is_loose(n, new) != is_loose(o, old)
        if freed:
            look("made loose" if is_loose(n, new) else "connected to the middle" if n.parent is new.root else f"moved to {called(n.parent)}", n)
        elif n.parent and o.parent is not was.get(id(n.parent)):
            moved.append(f'moved "{name}" to {called(n.parent)}')
        color, side = own.get(id(o), (o.color, o.side))
        if n.color not in (color, o.color):
            look(f"coloured {n.color}" if n.color else "automatic colour", n)
        if n.side and n.side not in (side, o.side) and not new.root.layout:
            look(f"moved to the {n.side} side", n)
        if n.star != o.star:
            look("starred" if n.star else "star taken off", n)
        if n.box != o.box:
            look(FORMS.get(n.box, "the same box as the others again"), n)
        if n.boxes != o.boxes and n.parent:
            renamed.append(f'everything under "{name}": {FORMS.get(n.boxes, "the same boxes as the rest again")}')
        if n.size != o.size:
            look(f"made {'bigger' if n.size > o.size else 'smaller'} (size {n.size})", n)
        if n.width != o.width:
            look(f"made {n.width} wide" if n.width else "automatic width", n)
        if (n.at, n.shift) != (o.at, o.shift) and not turned and not freed:
            look("placed by hand" if n.at or n.shift else "placed by the app again", n)
        if n.folded != o.folded:
            look("folded" if n.folded else "unfolded", n)
        if n.check != o.check:
            look("tick box removed" if n.check is None else "ticked" if n.check else "got a tick box" if o.check is None else "unticked", n)
        ends = [t if isinstance(t, str) else plain(t.text) for t in n.to]
        old_ends = [t if isinstance(t, str) else plain(now[id(t)].text) if id(t) in now else "" for t in o.to]
        renamed += [f'drew an arrow from "{name}" to "{brief(t)}"' for t in ends if t not in old_ends]
        renamed += [f'took away the arrow from "{name}" to "{brief(t)}"' for t in old_ends if t and t not in ends]
    gone = [f'removed "{called(o)}"' for o in old.all() if id(o) not in now and id(o.parent) in now]
    said = {name: "an " * (name in ("down", "right")) + what for name, what in LAYOUTS.items()}
    first = [f"switched to {said[new.root.layout]}" if new.root.layout else f"switched from {said[old.root.layout]} to the map layout"] if turned else [
        f"changed the width of the {new.root.layout}"] if old.root.wide != new.root.wide else []
    if (old.root.main, old.root.boxes) != (new.root.main, new.root.boxes):
        rest = new.root.boxes or "round"
        first.append("boxes of the whole map: " + (f"the main branches {FORMS[new.root.main]}, the others {FORMS[rest]}" if new.root.main not in ("", rest) else FORMS[rest]))
    return first + moved + renamed + added + gone + [f"{say}: {names(b)}" for say, b in looks.items()]


# ---------- files ----------
def is_map(path):
    return path.lower().endswith(SUFFIX)


def map_path(path):
    """The name a new map gets, whatever was typed: ideas, ideas.md -> ideas.map.md"""
    return re.sub(r"(\.map)?(\.(md|markdown|txt))?$", "", path, flags=re.I) + SUFFIX


def command():
    """How to call this tool from anywhere. -SE skips start-up work it does not need."""
    tool, home = os.path.abspath(__file__).replace("\\", "/"), os.path.expanduser("~").replace("\\", "/")
    if tool.lower().startswith(home.lower() + "/"):
        tool = "$HOME" + tool[len(home):]
    return f'py -SE "{tool}"'


def guide():
    """The first line of every new map: tells any AI that opens the file how it works."""
    return (
        '<!-- MIND MAP for MD Viewer. Every "- " line is a bubble, indented under its parent. Options in one {...} at the end of a line: '
        'a colour, star, size=1.5, width=300, folded, loose (not connected), to="Other bubble" (arrow), box=none (or square, outline, line; boxes=none: everything under it); '
        'on the title line the layout: columns, rows, orgchart=down or orgchart=right. '
        'A picture in this folder: ![what it shows](images/name.png). Change single lines, never rewrite the file: '
        f'the user edits it too. Fastest, without reading the map: {command()} help -->'
    )


def new_map(path, title=""):
    title = title or os.path.basename(path)[: -len(SUFFIX)]
    with open(path, "x", encoding="utf-8", newline="\n") as f:
        f.write(guide() + "\n# " + title + "\n")
    return path


def read_file(path):
    with open(path, "rb") as f:
        data = f.read()
    text = data.decode("utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n"), b"\r\n" in data, data.startswith(b"\xef\xbb\xbf")


def write_file(path, text, crlf=False, bom=False):
    """Swap the new version in at once, so the viewer never sees a half-written file."""
    data = (b"\xef\xbb\xbf" if bom else b"") + (text.replace("\n", "\r\n") if crlf else text).encode("utf-8")
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    for _ in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # someone is reading it this very moment
            time.sleep(0.01)
    with open(path, "wb") as f:
        f.write(data)
    os.remove(tmp)


ANY_PICTURE = re.compile(r"""!\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(\s*(?:<([^<>\n]*)>|((?:[^<>\n"\[\]]|\[[^<>\n"\[\]]*\](?!\())*?\.(?:png|jpe?g|gif|webp|svg|bmp|avif|tiff?|pdf|eps|emf|heic)))\s*\)""", re.I)


def neat(text, folder):
    """Pictures as people write them, put down the way every program reads them: a path from the folder of the map, with < > around
    it when there are spaces in it."""
    def fix(m):
        path = (m[2] if m[2] is not None else m[3]).strip()
        if not path or re.match(r"[a-z][a-z0-9+.-]+:", path, re.I):
            return m[0]
        path = re.sub(r"^/([a-z])/", r"\1:/", path.replace("\\", "/"))  # /c/Users is how Git Bash writes C:/Users
        full = os.path.normpath(os.path.expanduser(path))
        if re.match(r"[a-z]:|/|~", path, re.I) and os.path.normcase(full).startswith(os.path.normcase(os.path.join(folder, ""))):
            path = os.path.relpath(full, folder).replace("\\", "/")
        if re.search(r"%[0-9a-f]{2}|#", path, re.I) and os.path.isfile(os.path.join(folder, path)):  # the file is really called that
            path = path.replace("%", "%25").replace("#", "%23")
        return picture(path, m[1])
    return ANY_PICTURE.sub(fix, text)


def picture_problems(text, folder, known=""):
    """Which pictures in this text cannot be shown (yet), and what to do about it. Not the ones that were there already (known)."""
    out = []
    for m in PICTURE.finditer(COMMENT.sub("", text)) if "![" in text else ():
        path = decoded((m[2] or m[3] or "").strip())
        if not path or m[0] in known or re.match(r"[a-z][a-z0-9+.-]+:", path, re.I):
            continue
        full, name = os.path.normpath(os.path.join(folder, os.path.expanduser(path))), path.rsplit("/", 1)[-1]
        ending, inside = os.path.splitext(name)[1].lower(), os.path.normcase(full).startswith(os.path.normcase(os.path.join(folder, "")))
        if ending not in PICTURES:
            out.append(f"{path}: cannot be shown, save it as .png")
        elif not inside:
            there = os.path.join(folder, "images").replace("\\", "/")
            out.append(f'{path}: cannot be shown, a picture has to be in the folder of the map. First mkdir -p "{there}" && cp "{full.replace(chr(92), "/")}" "{there}/", then use images/{name}')
        elif not os.path.isfile(full):
            near = sorted(f for f in (os.listdir(os.path.dirname(full)) if os.path.isdir(os.path.dirname(full)) else []) if os.path.splitext(f)[1].lower() in PICTURES)
            out.append(f"{path}: there is no such file yet; it comes in the map when it is there" + (f" (in that folder: {', '.join(near[:8])}{' ...' if len(near) > 8 else ''})" if near else ""))
    return list(dict.fromkeys(out))


def file_key(path):
    full = os.path.normcase(os.path.abspath(path))
    return re.sub(r"[^a-z0-9]+", "-", os.path.basename(full))[:40] + f"-{zlib.crc32(full.encode('utf-8')):08x}"


class only_one:
    """The app and this tool take turns with a file, so neither can overwrite what the other is just writing.
    A named Windows lock; Windows frees it by itself when a program stops."""

    def __init__(self, path):
        self.name, self.lock, self.mine = "Local\\mdviewer-" + file_key(path), None, False

    def __enter__(self):
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes
        k = self.k = ctypes.WinDLL("kernel32")
        k.CreateMutexW.restype, k.CreateMutexW.argtypes = wintypes.HANDLE, (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k.ReleaseMutex.argtypes = k.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.lock = k.CreateMutexW(None, False, self.name)
        self.mine = bool(self.lock) and k.WaitForSingleObject(self.lock, 5000) in (0, 0x80)  # 0x80: the last one stopped without letting go

    def __exit__(self, *problem):
        if self.mine:
            self.k.ReleaseMutex(self.lock)
        if self.lock:
            self.k.CloseHandle(self.lock)


def memory(path, kind):
    """Copies kept outside the folder: the map as the AI last saw it, and as it was before its last change."""
    key = file_key(path)
    base = os.path.dirname(os.environ.get("MDVIEWER_SETTINGS") or "") or os.path.join(
        os.environ.get("APPDATA") or os.path.expanduser("~"), "mdviewer")
    return os.path.join(base, "maps", f"{key}.{kind}.md")


def remember(path, kind, text):
    target = memory(path, kind)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def recall(path, kind):
    try:
        with open(memory(path, kind), encoding="utf-8", newline="") as f:
            return f.read()
    except OSError:
        return None


def forget(path, kind):
    try:
        os.remove(memory(path, kind))
    except OSError:
        pass


def fingerprint(text):
    data = text.encode("utf-8")
    return f"{len(data)}-{zlib.crc32(data):08x}"


def steps_of(path):
    """What can be taken back: the fingerprint of the map after the last call, and the calls, oldest first: each the number
    of the copy from before it, and what it did."""
    after, *lines = (recall(path, "steps") or "").split("\n")
    return after, [line.split("\t", 1) for line in lines if "\t" in line]


def set_steps(path, after, steps, old):
    remember(path, "steps", "\n".join([fingerprint(after)] + ["\t".join(step) for step in steps]))
    for n, _ in old:
        forget(path, "before-" + n)


def keep_step(path, before, result, commands):
    """Remember how to take this call back. What came before a change by the user cannot be taken back any more: that would undo theirs too."""
    after, steps = steps_of(path)
    first = commands[0][0].strip().replace("\t", " ")[:70] + (f" (+{len(commands) - 1})" if len(commands) > 1 else "")
    number = str(int(steps[-1][0]) + 1) if steps else "1"
    keep = max(3, min(30, 6_000_000 // (len(before) + 1))) - 1 if after == fingerprint(before) else 0
    cut = max(0, len(steps) - keep)
    remember(path, "before-" + number, before)
    set_steps(path, result, steps[cut:] + [[number, first]], steps[:cut])
    if not steps:  # from earlier versions
        forget(path, "before")
        forget(path, "after")


def undo(path, text, crlf, bom, count):
    after, steps = steps_of(path)
    if not steps:
        raise Oops("nothing to undo (any more)")
    if after != fingerprint(text):
        raise Oops("not undone: the map was changed after your last call, and that would be lost")
    back = steps[-count:]
    before = recall(path, "before-" + back[0][0])
    if before is None:
        raise Oops("nothing to undo")
    write_file(path, before, crlf, bom)
    remember(path, "seen", before)
    set_steps(path, before, steps[: -len(back)], back)
    fewer = f" ({len(back)} call{'s' if len(back) > 1 else ''}; further back is not possible, or a change by the user would be lost)" if len(back) < count else ""
    print("undone" + fewer + ": " + "; ".join(what for _, what in reversed(back)))


def open_in_app(path):
    """Show a file in MD Viewer. When that is the program for .md files, let Explorer start it, like a double-click:
    started straight from an AI app it could get that app's private copy of the settings folder."""
    import ctypes
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    exe, program, size = os.path.join(here, "MD Viewer.exe"), ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
    ctypes.windll.shlwapi.AssocQueryStringW(0, 2, ".md", None, program, ctypes.byref(size))  # 2: the program's path
    if os.path.basename(program.value).lower() == "md viewer.exe":
        subprocess.Popen(["explorer", path])
    else:
        subprocess.Popen([exe, path] if os.path.isfile(exe) else ["pyw", os.path.join(here, "mdviewer_app.pyw"), path])


def ask(path, **question):
    """A question to the page that shows this map in MD Viewer: only the page knows how large its bubbles are, and what is selected."""
    import http.client
    import json
    port, d, status = int(os.environ.get("MDVIEWER_PORT") or 47317), None, 0
    try:
        app = http.client.HTTPConnection("127.0.0.1", port, timeout=1)  # when nothing is open, Windows takes two seconds to say so
        app.connect()
        app.sock.settimeout(12)
        app.request("POST", "/__look", json.dumps({"path": os.path.abspath(path), **question}))
        answer = app.getresponse()
        status, body = answer.status, answer.read()
        d = json.loads(body) if status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        pass
    if status == 204:  # it does not know the question
        raise Oops(OLDER)
    if not d:
        raise Oops("MD Viewer does not show this map now. Open it first (open), and try again a few seconds later")
    return d


def look(path, picture=""):
    """How the map looks on screen, and a picture of it."""
    d = ask(path, picture=bool(picture))
    if picture:
        import base64
        with open(picture, "wb") as f:
            f.write(base64.b64decode(d["picture"]))
        print("saved", os.path.abspath(picture))
    facts = [LAYOUTS.get(d.get("layout"), "columns" if d["columns"] else LAYOUTS[""]), f"{d['width']} x {d['height']}"]
    facts += [f"{d[key]} {say}" for key, say in (("placed", "placed by hand"), ("loose", "loose"), ("folded", "folded")) if d[key]]
    print(", ".join(facts))
    pairs = "; ".join(" / ".join(map(brief, p)) for p in d["pairs"])
    print(f"{d['overlaps']} overlaps: {pairs}" if d["overlaps"] else "nothing overlaps")
    for line in picture_problems(read_file(path)[0], os.path.dirname(os.path.abspath(path))):
        print(line)
    return 0


def view(path, verb, who):
    """Zoom in on a branch, or point at a bubble. Only the view moves: nothing in the file changes."""
    m = parse(read_file(path)[0])
    m.selected = selection(path) if THIS_WORD.search(who) else None
    whole = verb == "zoom" and norm(who) in ("", "all", "out", "map", "the map", "whole map", "the whole map", "everything") and not (who and finder(m)(who))
    chosen = [] if whole else many(m, who)
    for b in chosen:
        if folded_in(b):
            raise Oops(f'"{called(b)}" is inside "{called(folded_in(b))}", which is folded: unfold {called(folded_in(b))} first')
    place_of = {id(b): i for i, b in enumerate(m.all())}
    if ask(path, **{verb: [[place_of[id(b)], plain(b.text)] for b in chosen[:60]]}).get("did") != verb:
        raise Oops(OLDER)
    print("showing the whole map" if whole else ("zoomed in on " if verb == "zoom" else "pointing at ") + names(chosen))
    return 0


THIS_WORD = re.compile(r"\b(this|selected|selection)\b", re.I)


def says_this(line):
    """Whether a command is about the bubble that is selected. In the text of a new bubble it is just a word."""
    verb, _, rest = line.strip().partition(" ")
    cut = {"add:": 0, "rename": rest.find(" > "), **dict.fromkeys(("add", "append", "picture", "image"), rest.find(":")), **dict.fromkeys(("change", "replace"), max(0, rest.find(":")))}.get(verb.lower(), -1)
    return bool(THIS_WORD.search(rest[:cut] if cut >= 0 else rest))


def selection(path):
    """What the user has selected in the app: {"at": number in the file, "name": ...}, or in words why that is not known."""
    try:
        d = ask(path, selected=True)
    except Oops as problem:
        return str(problem)
    if "selected" not in d:
        return OLDER
    return d["selected"] or ("the user is still writing in that bubble" if d.get("writing") else "no bubble is selected in the app: the user has to click on one first")


def pick_file(args):
    """The map to work on: named, or the only one in this folder."""
    for i, a in enumerate(args):
        if a.lower().endswith((".md", ".markdown")):
            return a, args[:i] + args[i + 1:]
    here = sorted(f for f in os.listdir(".") if is_map(f))
    if len(here) == 1:
        return here[0], args
    raise Oops("which map? " + (", ".join(here) if here else 'there is none in this folder; make one with: new "Title"'))


def split_commands(lines):
    """Each command with the indented lines that belong to it."""
    out = []
    for s in lines:
        if not s.strip():
            continue
        if out and (s[0] in " \t" or re.match(r"(?:[-*+]|\d{1,3}[.)])\s", s)):
            out[-1][1].append(s)
        else:
            out.append((s, []))
    return out


def sent_along(wait):
    """The text that comes in with the call (<<'END', or |). When there is none, some programs leave that line open without a word,
    and reading it would take forever: so first see whether anything comes."""
    if not sys.stdin or sys.stdin.isatty():
        return ""
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes
        peek, waiting, until = ctypes.WinDLL("kernel32").PeekNamedPipe, wintypes.DWORD(), time.monotonic() + wait
        peek.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID)
        while peek(msvcrt.get_osfhandle(sys.stdin.fileno()), None, 0, None, ctypes.byref(waiting), None) and not waiting.value:
            if time.monotonic() > until:
                return ""
            time.sleep(0.01)  # when peek fails it is a file, or closed: reading that ends by itself
    return sys.stdin.buffer.read().decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


HEADING = re.compile(r"(#{1,6})\s+(\S.*)$")


def about_all(line):
    """A line between the bubbles of a new map that is not a bubble, but about the whole map: layout columns, box all none."""
    verb, _, rest = line.partition(" ")
    if verb.lower() == "layout":
        try:
            return bool(layout_named(rest))
        except Oops:
            return False
    return verb.lower() == "box" and bool(re.match(r"(?:all|level \d+)\s", rest, re.I) and FORM_WORDS.search(rest))


def begin(args):
    """new "Title" [file.map.md]: a new map, with everything that comes along behind it or on the lines below. Those are commands, as in
    any other call, when the main branches are put in with add; otherwise they are the bubbles themselves."""
    import textwrap
    rest = list(args)
    file = next((a for a in rest if a.lower().endswith((".md", ".markdown"))), "")
    if file:
        rest.remove(file)
    title = rest.pop(0) if rest else ""
    if rest and not file and not about_all(rest[0]) and not re.search(r'[|<>*?"\n]|:(?![\\/])|^(?:add|open)$', rest[0]):  # a file name without .md
        file = rest.pop(0)
    lines = textwrap.dedent("\n".join(rest + [sent_along(0 if rest else 0.5)])).split("\n")
    lines = [s.rstrip() for s in lines if s.strip() and not s.startswith("<!-- MIND MAP")]
    marks = [h[1] for h in map(HEADING.match, lines) if h]
    if marks and marks.count("#") == 1 and lines[0].startswith("# "):  # the title, as it stands in the file of a map
        title = lines.pop(0)[2:]
        marks.pop(0)
    title = " ".join(title.split())
    name = re.sub(r'[\\/:*?"<>|]+', " ", plain(parse("# " + title).root.text))  # without {columns}
    path = map_path(file or " ".join(name.split()) or "Mind map")
    if os.path.exists(path):
        raise Oops(f"{path} already exists, and is left as it is. Take another file name, or put the bubbles in that map with add")
    text = read_file(new_map(path, title))[0]
    remember(path, "seen", text)

    tops, called_so = [s for s in lines if s[0] not in " \t" and not about_all(s)], norm(parse(text).root.text)
    adds = [re.match(r"[Aa]dd\s*(?::|$)|add\s+([^:]*)", s) for s in tops]
    if tops and all(adds) or any(a and (norm(a[1] or "") in ("", "loose", "title", called_so) or norm(s[4:].rstrip(":")) == called_so) for s, a in zip(tops, adds)):
        print("made", path)
        return carry_out(path, split_commands(lines))
    last, about = [], [s for s in lines if about_all(s)]
    while lines and lines[-1] in ("open", "check", "snapshot"):
        last.insert(0, lines.pop())
    depth, bubbles = 0, []
    for s in lines:
        h = HEADING.match(s)
        depth = len(h[1]) - len(min(marks)) + 1 if h else depth  # what stands under a heading goes under its bubble
        if not about_all(s):
            bubbles.append("  " * (depth - 1) + "- " + h[2] if h else "  " * depth + s)
    bubbles = pieces(bubbles[0]) if len(bubbles) == 1 else bubbles
    top = outline(bubbles)
    if len(top) == 1 and top[0].kids and norm(top[0].text) == called_so:  # the title once more, with everything under it
        bubbles, top = textwrap.dedent("\n".join(bubbles[1:])).split("\n"), top[0].kids
    mains = [called(b) for b in top]
    print(f"made {path}" + (": " + " | ".join(mains[:20]) + (f" and {len(mains) - 20} more" if len(mains) > 20 else "") if mains else ", with only the title in it"))
    commands = ([("add", bubbles)] if bubbles else []) + [(s, []) for s in about + last]
    return carry_out(path, commands) if commands else 0


def main(args):
    if args and args[0] in ("help", "--help", "-h"):
        print(HELP.replace("py mindmap.py", command()))
        return 0
    if args and args[0] == "new":
        return begin(args[1:])
    opening = bool(args) and args[0] == "open"
    path, rest = pick_file(args[1:] if opening else args)
    if not os.path.isfile(path):
        raise Oops(f"{path} does not exist" + ("" if opening else f'; to make it: new "Title" {os.path.basename(path)}'))
    if opening:
        open_in_app(os.path.abspath(path))
        print("opened", path)
        return 0
    if rest and rest[0] == "check":
        return look(path)
    if rest and rest[0] == "snapshot":  # without a name: a temporary file, not in the user's folder
        name = " ".join(rest[1:]) or os.path.join(os.environ.get("TEMP") or os.path.expanduser("~"), file_key(path) + ".png")
        return look(path, name if name.lower().endswith(".png") else name + ".png")
    if rest and rest[0].lower() in ("zoom", "focus", "point"):
        return view(path, "point" if rest[0].lower() == "point" else "zoom", " ".join(rest[1:]))
    if rest and rest[0] in ("show", "find", "comments", "words"):
        selected = selection(path) if rest[0] == "show" and THIS_WORD.search(" ".join(rest[1:])) else None
        with only_one(path):
            return tell(path, rest, selected)
    commands = split_commands([s for a in rest for s in a.split("\n")])
    return carry_out(path, commands or split_commands(sent_along(3).split("\n")))


def carry_out(path, commands):
    """The changes first, then the questions; without commands: show the map."""
    asks = [c for c in commands if c[0].split()[0].lower() in ("show", "find", "comments", "words", "check", "snapshot", "zoom", "focus", "point")
            or c[0].strip().lower() == "open"]
    commands, result = [c for c in commands if c not in asks], 0
    if commands or not asks:
        selected = selection(path) if any(says_this(line) for line, _ in commands) else None  # before the file is locked: the page may still be saving
        with only_one(path):
            result = work(path, commands, selected)
    for line, _ in asks:  # answered after the changes, with the file free again
        verb, _, about = line.strip().partition(" ")
        verb = verb.lower()
        result = main(["open", path] if verb == "open" else [path, verb] + (about.split() if verb == "show" else [about] if about else [])) or result
    return result


def tell(path, rest, selected=None):
    """Answer a question about the map: show, find, comments or words."""
    text = read_file(path)[0]
    m, what = parse(text), " ".join(rest[1:])
    m.selected = selected
    if rest[0] == "find":
        hits = [b for b in m.all() if norm(what) in norm(b.text) or any(norm(what) in norm(n) for n in b.notes + pictures_of(b))]
        for b in hits[:40]:
            spots = places(b.text, what) if len(plain(b.text)) > LONG else []
            print(" > ".join(called(p) for p in chain(b)) + framed(b) + (": " + " / ".join(around(b.text, *at) for at in spots[:3]) if spots else ""))
        if not hits:
            print(f'nothing with "{what}"')
    elif rest[0] == "words":
        parts = many(m, what) if what else [m.root]
        if len(parts) == 1 and parts[0].kids:
            print(f"{called(parts[0])}: {count(parts[0]):,} words" if parts[0].parent else f"{count(parts[0]):,} words in the whole map")
            parts = [] if len(parts[0].kids) == 1 and not parts[0].kids[0].kids else parts[0].kids
        for b in parts[:40]:
            print(("  " if len(parts) > 1 else "") + f"{brief(b.text) if b.kids or len(plain(b.text)) <= LONG else brief(b.text).rpartition(' (')[0]}: {count(b):,}" + ("" if len(parts) > 1 else " words"))
    elif rest[0] == "comments":
        print("\n".join(comments(m)) or "no comments")
    else:
        depth = int(rest.pop()) if len(rest) > 1 and rest[-1].isdigit() else 99
        name = " ".join(rest[1:])
        print(show(m, look_up(m, name) if name else None, depth))
    remember(path, "seen", text)
    return 0


def work(path, commands, selected=None):
    """Change one map in one go; without commands: show it."""
    text, crlf, bom = read_file(path)
    m, seen = parse(text), recall(path, "seen")
    m.selected, folder = selected, os.path.dirname(os.path.abspath(path))
    changed_by_user = news(parse(seen), m) if seen is not None and seen != text else []
    if not commands:  # just looking
        print(show(m))
        for line in comments(m):
            print(line)
        remember(path, "seen", text)
        return 0

    back = re.fullmatch(r"undo(?:\s+(\d+))?(?:\s+(?:calls?|steps?|times))?", commands[0][0].strip(), re.I)
    if back:
        undo(path, text, crlf, bom, max(1, int(back[1] or 1)))
        return work(path, commands[1:], selected) if commands[1:] else 0

    done, failed = [], []
    for line, block in commands:
        try:
            done.append(run_command(m, line, block))
        except Oops as e:
            failed.append(f"NOT DONE: {line.strip()}\n  {e}")
    for b in m.all():  # arrows in new lines may point at bubbles that were already there
        if any(isinstance(t, str) for t in b.to):
            find = finder(m)
            b.to = [find(t) or t if isinstance(t, str) else t for t in b.to]
        if b.dirty and "![" in b.text:
            b.text = neat(b.text, folder)
    result = write(m)
    if done:
        now = read_file(path)[0]
        if now != text:  # another program changed it in the last few milliseconds: do it again on that version
            return work(path, commands, selected)
        write_file(path, result, crlf, bom)
        keep_step(path, text, result, commands)
        remember(path, "seen", result)
    report(done + picture_problems(result, folder, text), failed, changed_by_user, m)
    return 1 if failed else 0


def report(done, failed, changed_by_user, m):
    for line in done + failed:
        print(line)
    if changed_by_user:
        print("Since your last call the user: " + "; ".join(changed_by_user[:12]) + (f"; and {len(changed_by_user) - 12} more changes" if len(changed_by_user) > 12 else ""))
    for line in comments(m):
        print(line)


def chain(b):
    out = [b]
    while out[0].parent:
        out.insert(0, out[0].parent)
    return out[1:] or out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main(sys.argv[1:]))
    except Oops as problem:
        print(problem)
        sys.exit(1)
