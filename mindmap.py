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
import os
import re
import sys
import time
import zlib
from collections import Counter

SUFFIX = ".map.md"
COLORS = ("red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "grey")
FLAGS = ("star", "left", "right", "folded", "loose")
COMMENT = re.compile(r"<!--.*?-->", re.S)
NOTE = re.compile(r'^<!--\s*NOTE FOR AI(?:\s*\(about "[^"]*"\))?\s*:?\s*(.*?)\s*-->$', re.S)
BULLET = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])(?:\s+(.*))?$", re.S)
RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")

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
  move Monocytes > Innate immunity           hang a bubble (and all under it) under another one
  move Monocytes before Neutrophils          or: after, up, down, left, right (side of the middle; in columns one place along)
  loose Low counts                           detach it (connect it again with: move Low counts > T cells)
  rename Low counts > Lymphopenia
  del Low counts
  size Neutrophils 1.5                       or: bigger, smaller, normal
  width Neutrophils 300                      or: auto
  color Neutrophils red                      red orange yellow green teal blue purple pink grey, or auto
  star Neutrophils                           make it stand out (unstar)
  link Glutamine > Neutrophils               arrow between two bubbles (unlink)
  nudge Neutrophils 60,-40                   shift it right 60 and up 40 from where the app puts it
  at Neutrophils 400,-200                    pin it 400 right of and 200 above its parent (or: auto)
  fold T cells                               hide what is under it (unfold); fold all, unfold all
  done Neutrophils                           clear the user's comments on it (done all)
  undo                                       take back the last call
  EOF

  py mindmap.py [file] show [bubble] [depth]   print the map or one branch; without commands: an overview
  py mindmap.py [file] find lactate            where a word is used
  py mindmap.py [file] check                   size of the map on screen, what overlaps, what is placed by hand
  py mindmap.py [file] snapshot [out.png]      a picture of the whole map as the user sees it
  py mindmap.py new "Title" [file.map.md]      make a new map
  py mindmap.py open [file.map.md]             show it in MD Viewer

Several bubbles at once: Lactate | Glutamine, all, loose, level 2 (1: the main branches), X/* (right under X), X/** (everything
under X). A name may be shortened when it stays clear; when two bubbles have the same name, write Parent > Name; "title" is the
one in the middle. Options work in new lines too: {green star size=1.5 width=300 folded loose to="Other bubble"}."""


# ---------- the file format ----------
class Bubble:
    def __init__(self, text="", mark="- "):
        self.text, self.mark, self.indent = text, mark, ""
        self.kids, self.parent = [], None
        self.color, self.star, self.size, self.width = "", False, 1, 0
        self.at, self.shift, self.side, self.folded, self.loose = None, None, "", False, False
        self.columns = 0  # on the title: the columns layout; 1 is the usual width, 300 is 300 wide
        self.to, self.to_names, self.check, self.notes, self.extra = [], [], None, [], ""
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

    def all(self):
        return list(self.root.branch())


def plain(text):
    """A bubble's text without Markdown marks, on one line: its name."""
    return re.sub(r"\s+", " ", re.sub(r"[*_`\"]", "", re.sub(r"<br\s*/?>", " ", text, flags=re.I))).strip()


def norm(text):
    return plain(text).lower()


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
            elif key == "columns":
                out["columns"] = int(min(900, max(120, float(value)))) if value else 1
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


def compose(b, name):
    o = [f"columns={b.columns}" if b.columns > 1 else "columns"] if b.columns else []
    if b.color:
        o.append(b.color)
    if b.star:
        o.append("star")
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
    The same rules as in the map view: the emptiest side, the least used colour. Columns have no sides."""
    used = {c: sum(k.color == c for k in m.root.kids if not k.loose) for c in AUTO}
    for k in m.root.kids:
        if not k.color and not k.loose and k is not leaving:
            k.color, k.dirty = min(AUTO, key=lambda c: used[c]), True
            used[k.color] += 1
    mains = [k for k in m.root.kids if not k.at and not k.loose]
    left, right = (sum(k.side == s for k in mains) for s in ("left", "right"))
    for k in [] if m.root.columns else mains:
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


def path_of(b):
    return " > ".join(plain(p.text) for p in ([b.parent] if b.parent and b.parent.parent else []) + [b])


def look_up(m, name):
    """One bubble for a name as a person would say it. Raises Oops when it is not clear which."""
    name = name.strip().strip('"').strip()
    exact = finder(m)(name)
    everyone = m.all()
    if exact:
        same = [b for b in everyone if norm(b.text) == norm(name)]
        if len(same) > 1:
            raise Oops(f'{len(same)} bubbles are called "{name}": ' + "; ".join(path_of(b) for b in same[:6]))
        return exact
    if norm(name) in ("centre", "center", "middle", "root", "title"):
        return m.root
    pool, want = everyone, norm(name)
    if " > " in name:  # Parent > Name, both possibly shortened
        parent, want = name.rsplit(" > ", 1)
        top = look_up(m, parent)
        pool, want = [b for b in top.branch() if b is not top], norm(want)
    if not want:
        raise Oops("a bubble name is missing")
    words = want.split()
    for test in (lambda t: t == want, lambda t: t.startswith(want), lambda t: want in t, lambda t: all(w in t for w in words)):
        hits = [b for b in pool if test(norm(b.text))]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise Oops(f'"{name}" fits {len(hits)} bubbles: ' + "; ".join(path_of(b) for b in hits[:6]))
    scored = sorted(((alike(want, b.text), i) for i, b in enumerate(pool)), reverse=True)
    if scored and scored[0][0] >= 0.7 and (len(scored) < 2 or scored[0][0] - scored[1][0] > 0.12):
        return pool[scored[0][1]]
    close = "; ".join(path_of(pool[i]) for score, i in scored[:3] if score > 0.3)
    raise Oops(f'no bubble called "{name}"' + (f" (closest: {close})" if close else ""))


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


def group(m, name):
    """Bubbles named by where they are: all, loose, level 2, X/* (right under X), X/** (everything under X). None: not a group."""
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
    return None


def many(m, names):
    found = group(m, names)
    if found is not None:
        if not found:
            raise Oops(f'there is nothing in "{names.strip()}"')
        return found
    try:
        return [look_up(m, names)]
    except Oops:
        if "|" not in names:
            raise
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
    return " | ".join(plain(b.text) for b in bubbles[:6]) + (f" and {len(bubbles) - 6} more" if len(bubbles) > 6 else "")


# ---------- commands ----------
def outline(lines):
    """Indented lines, with or without '- ', to loose bubbles."""
    text = "\n".join(s if BULLET.match(s) else re.sub(r"^(\s*)", r"\1- ", s, count=1) for s in lines if s.strip())
    top = parse(text).root if text else Bubble()
    return top.kids


def add(m, parent, kids):
    for kid in kids:
        insert(parent, len(parent.kids), kid)
    if parent.folded:
        parent.folded, parent.dirty = False, True
    return f"+{sum(k.count() + 1 for k in kids)} under {plain(parent.text) or 'the middle'}"


def set_all(bubbles, **values):
    for b in bubbles:
        for key, value in values.items():
            setattr(b, key, value)
        b.dirty = True
    return names(bubbles)


def run_command(m, line, block):
    verb, _, rest = line.strip().partition(" ")
    verb, rest = verb.lower(), rest.strip()
    if verb == "add:":  # no parent named: main branches
        return add(m, m.root, outline([t.strip() for t in rest.split("|")] + block))
    if verb == "add" and re.match(r"loose(:|$)", rest, re.I) and not finder(m)("loose"):
        fresh = outline([t.strip() for t in rest[6:].split("|") if t.strip()] + block)
        for b in fresh:
            b.loose = True
        return add(m, m.root, fresh).replace("under " + plain(m.root.text), "loose")
    if verb == "add":
        if block:
            parent = look_up(m, rest.rstrip(":")) if rest else m.root
            return add(m, parent, outline(block))
        parts = rest.split(": ")
        for i in range(1, len(parts)):
            try:
                parent = look_up(m, ": ".join(parts[:i]))
            except Oops:
                if i == len(parts) - 1:
                    raise
                continue
            return add(m, parent, outline([t.strip() for t in ": ".join(parts[i:]).split("|")]))
        raise Oops("nothing to add: indent the new bubbles on the lines below, or write add Parent: one | two")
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
        if parent.folded:
            parent.folded, parent.dirty = False, True
        return f"{names(movers)} -> under {plain(parent.text)}"
    if verb == "loose":
        chosen = tops(many(m, rest))
        for b in chosen:
            check_move(b, Bubble())
            if b.parent is m.root and not b.loose:
                freeze_sides(m, b)
            take_out(b)
            b.at, b.shift, b.side, b.loose = None, None, "", True
            insert(m.root, len(m.root.kids), b)
        return names(chosen) + ": loose, parked below the " + ("columns" if m.root.columns else "map")
    if verb == "rename":
        (b, *_), text = split_name(m, rest, " > ")
        old, fresh = plain(b.text), read_line(Bubble(), text)
        b.text, b.dirty = fresh.text, True
        for key in ("color", "star", "size", "width"):
            if getattr(fresh, key) != getattr(Bubble(), key):
                setattr(b, key, getattr(fresh, key))
        return f'"{old}" is now "{plain(b.text)}"'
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
        return restyle(verb, many(m, rest[:-len(value)].strip()), value.lower(), m.root.columns)
    if verb in ("star", "unstar"):
        return ("starred " if verb == "star" else "no star: ") + set_all(many(m, rest), star=verb == "star")
    if verb in ("fold", "unfold"):
        chosen = [b for b in many(m, rest) if b.kids and b.parent]
        if not chosen:
            raise Oops(f'nothing is under "{rest}"')
        set_all(chosen, folded=verb == "fold")
        return f"{verb}ed {rest}"
    if verb in ("link", "unlink"):
        sources, target = split_name(m, rest, " > ")
        other = look_up(m, target)
        for b in sources:
            b.to = [t for t in b.to if t is not other] + ([other] if verb == "link" else [])
            b.to_names, b.dirty = [], True
        return f"{names(sources)} {'->' if verb == 'link' else 'no longer ->'} {plain(other.text)}"
    if verb == "done":
        chosen = [b for b in m.all() if b.notes] if rest.lower() in ("", "all") else many(m, rest)
        n = sum(len(b.notes) for b in chosen)
        set_all(chosen, notes=[])
        return f"cleared {n} comment{'' if n == 1 else 's'}"
    raise Oops(f'unknown command "{verb}" (py mindmap.py help lists them)')


def layout(m, how):
    """Which way the app places the bubbles. It does so afresh: places made by hand (at, nudge) are let go.
    The same as the Columns button in the map view."""
    way = re.fullmatch(r"(columns?|map)(?:\s+(\d+)|\s+(auto|normal))?", how.strip())
    if not way:
        raise Oops("write it as: layout columns, layout columns 300 (wide), or layout map")
    r, on = m.root, way[1] != "map"
    turn, let_go = on != bool(r.columns), []
    for b in m.all():
        if (b.at or b.shift) and (turn or not (b.loose and b.parent is r)):  # loose bubbles keep their place unless the layout changes
            let_go.append(b)
            b.at, b.shift, b.dirty = None, None, True
    joined = [b for b in r.kids if b.loose] if on and all(b.loose for b in r.kids) else []
    set_all(joined, loose=False)  # only loose bubbles: they are the columns
    if on:
        wide = int(way[2]) if way[2] else 1 if way[3] or turn else r.columns
        r.columns = 1 if wide == 1 else min(900, max(120, wide))
        if way[2] or way[3]:  # a width for all of them: also for a column that had its own
            set_all([b for b in r.kids if b.width and not b.loose], width=0)
    else:
        r.columns = 0
    r.dirty = True
    mains = sum(not b.loose for b in r.kids)
    return (f"columns: {mains} main branches side by side, everything under them from top to bottom" if on else "map: branches around the middle") + (
        f"; {len(joined)} loose bubbles are now columns" if joined else "") + (
        f"; let go of {len(let_go)} place{'s' if len(let_go) > 1 else ''} made by hand (undo brings them back)" if let_go else "")


def restyle(verb, bubbles, value, columns=False):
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
        if columns and width and not all(b.parent and len(chain(b)) == 1 for b in bubbles):
            raise Oops("a column has one width: write width <main branch> 300, or layout columns 300 for all of them")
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
        raise Oops(f'"{plain(target.text)}" is under "{plain(b.text)}" itself')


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


def move_step(m, movers, way):
    for b in reversed(movers) if way in ("down", "right") else movers:
        if b.parent is None:
            raise Oops("the middle bubble cannot be moved")
        row_of_mains = bool(m.root.columns) and b.parent is m.root and not b.loose
        if way in ("left", "right") and m.root.columns and not row_of_mains:
            raise Oops("in columns, left and right are for main branches; put it in another column with: move X > Y, or move X after Y")
        if way in ("left", "right") and (b.parent is not m.root or b.loose):
            raise Oops("left and right are for main branches; " + ("connect it first with move, or place it with at" if b.loose else "use nudge for other bubbles"))
        if b.parent is m.root and not b.loose:
            freeze_sides(m)
        if way in ("left", "right") and not row_of_mains:
            set_all([b], side=way, at=None, shift=None)
            continue
        later = way in ("down", "right")
        row = [k for k in b.parent.kids if not k.at and (k.side == b.side or row_of_mains) and k.loose == b.loose]
        i = next((n for n, k in enumerate(row) if k is b), 0) + (1 if later else -1)
        if 0 <= i < len(row):
            other, parent = row[i], b.parent
            take_out(b)
            insert(parent, parent.kids.index(other) + later, b)
    return f"{names(movers)} moved {way}"


# ---------- what to tell the AI ----------
def show(m, b=None, depth=99, limit=150):
    top = b or m.root
    out = [("# " if top is m.root else "") + describe(top)]

    def walk(x, level):
        for kid in x.kids:
            if len(out) >= limit:
                return
            more = kid.count() if kid.kids and level >= depth else 0
            out.append("  " * (level - 1) + "- " + describe(kid) + (f"  (+{more} under it)" if more else ""))
            if level < depth:
                walk(kid, level + 1)

    walk(top, 1)
    if len(out) >= limit:
        out.append(f"... {top.count()} bubbles in all; use: show <bubble> or show 2 for less")
    return "\n".join(out)


def describe(b):
    style = ["columns"] * bool(b.columns) + [b.color] * bool(b.color) + ["star"] * b.star + [f"size={b.size}"] * (b.size != 1) + ["folded"] * b.folded + ["loose"] * b.loose
    arrows = [f'to="{t if isinstance(t, str) else plain(t.text)}"' for t in b.to]
    notes = "".join(f"  [comment: {n}]" for n in b.notes)
    return plain(b.text) + (" {" + " ".join(style + arrows) + "}" if style or arrows else "") + notes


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


def news(old, new):
    """What changed between two versions, in a few short lines."""
    was = pair_up(old, new)
    now = {id(o): n for n in new.all() for o in [was.get(id(n))] if o}
    own = {id(b): (b.color, b.side) for b in old.root.kids}
    freeze_sides(old)  # moving a main branch makes the app write down all sides and colours: that is not the user's doing
    moved, renamed, added, looks, turned = [], [], [], {}, bool(old.root.columns) != bool(new.root.columns)
    is_loose = lambda b, m: b.loose and b.parent is m.root
    look = lambda say, b: looks.setdefault(say, []).append(b)
    for n in new.all():
        o, name = was.get(id(n)), plain(n.text)
        if o is None:
            if id(n.parent) in was:
                more = n.count()
                added.append(f'added "{name}" ' + ("as a loose bubble" if is_loose(n, new) else f"under {plain(n.parent.text)}") + (f" (+{more} under it)" if more else ""))
            continue
        same = [k for k in n.kids if id(k) in was and was[id(k)].parent is o and not is_loose(k, new) and not is_loose(was[id(k)], old)]
        spot = {id(k): i for i, k in enumerate(o.kids)}
        for i in out_of_order([spot[id(was[id(k)])] for k in same]):
            ahead = [k for k in n.kids[:place(same[i])] if not is_loose(k, new)]
            moved.append(f'moved "{plain(same[i].text)}" ' + (f'after "{plain(ahead[-1].text)}"' if ahead else "to the front"))
        if plain(o.text) != name:
            renamed.append(f'renamed "{plain(o.text)}" to "{name}"' if n.parent else f'renamed the middle to "{name}"')
        freed = n.parent and is_loose(n, new) != is_loose(o, old)
        if freed:
            look("made loose" if is_loose(n, new) else "connected to the middle" if n.parent is new.root else f"moved to {plain(n.parent.text)}", n)
        elif n.parent and o.parent is not was.get(id(n.parent)):
            moved.append(f'moved "{name}" to {plain(n.parent.text)}')
        color, side = own.get(id(o), (o.color, o.side))
        if n.color not in (color, o.color):
            look(f"coloured {n.color}" if n.color else "automatic colour", n)
        if n.side and n.side not in (side, o.side) and not new.root.columns:
            look(f"moved to the {n.side} side", n)
        if n.star != o.star:
            look("starred" if n.star else "star taken off", n)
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
        renamed += [f'drew an arrow from "{name}" to "{t}"' for t in ends if t not in old_ends]
        renamed += [f'took away the arrow from "{name}" to "{t}"' for t in old_ends if t and t not in ends]
    gone = [f'removed "{plain(o.text)}"' for o in old.all() if id(o) not in now and id(o.parent) in now]
    first = [] if old.root.columns == new.root.columns else [
        "switched to columns" if turned and new.root.columns else "switched from columns to the map layout" if turned else "changed the width of the columns"]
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
        'a colour, star, size=1.5, width=300, folded, loose (not connected), to="Other bubble" (arrow); on the title line: columns (main branches side by side). Change single lines, never rewrite the file: '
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


def look(path, picture=""):
    """How the map looks in MD Viewer: only the page itself knows how large its bubbles are."""
    import base64
    import http.client
    import json
    port, d, status = int(os.environ.get("MDVIEWER_PORT") or 47317), None, 0
    try:
        app = http.client.HTTPConnection("127.0.0.1", port, timeout=12)
        app.request("POST", "/__look", json.dumps({"path": os.path.abspath(path), "picture": bool(picture)}))
        answer = app.getresponse()
        status, body = answer.status, answer.read()
        d = json.loads(body) if status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        pass
    if status == 204:  # it does not know the question
        raise Oops("the MD Viewer that is open is an older version: the user has to close it and open it again")
    if not d:
        raise Oops("MD Viewer does not show this map now. Open it first (open), and try again a few seconds later")
    if picture:
        with open(picture, "wb") as f:
            f.write(base64.b64decode(d["picture"]))
        print("saved", os.path.abspath(picture))
    facts = ["columns" if d["columns"] else "map around the middle", f"{d['width']} x {d['height']}"]
    facts += [f"{d[key]} {say}" for key, say in (("placed", "placed by hand"), ("loose", "loose"), ("folded", "folded")) if d[key]]
    print(", ".join(facts))
    pairs = "; ".join(" / ".join(p) for p in d["pairs"])
    print(f"{d['overlaps']} overlaps: {pairs}" if d["overlaps"] else "nothing overlaps")
    return 0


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
        if out and (s[0] in " \t" or re.match(r"[-*+]\s", s)):
            out[-1][1].append(s)
        else:
            out.append((s, []))
    return out


def main(args):
    if args and args[0] in ("help", "--help", "-h"):
        print(HELP.replace("py mindmap.py", command()))
        return 0
    if args and args[0] == "new":
        title = args[1] if len(args) > 1 else "Mind map"
        path = map_path(args[2] if len(args) > 2 else re.sub(r'[\\/:*?"<>|]+', " ", title).strip())
        if os.path.exists(path):
            raise Oops(f"{path} already exists")
        remember(path, "seen", read_file(new_map(path, title))[0])
        print("made", path)
        return 0
    opening = bool(args) and args[0] == "open"
    path, rest = pick_file(args[1:] if opening else args)
    if not os.path.isfile(path):
        raise Oops(f"{path} does not exist")
    if opening:
        open_in_app(os.path.abspath(path))
        print("opened", path)
        return 0
    if rest and rest[0] == "check":
        return look(path)
    if rest and rest[0] == "snapshot":  # without a name: a temporary file, not in the user's folder
        name = " ".join(rest[1:]) or os.path.join(os.environ.get("TEMP") or os.path.expanduser("~"), file_key(path) + ".png")
        return look(path, name if name.lower().endswith(".png") else name + ".png")
    later = []
    with only_one(path):
        result = work(args, path, rest, later)
    for line in later:  # with the file free again: the page may be saving to it
        result = main([path] + line.split(None, 1)) or result
    return result


def work(args, path, rest, later):
    """Look at or change one map. Lines that only ask something go to `later`, to be answered after the changes."""
    text, crlf, bom = read_file(path)
    m, seen = parse(text), recall(path, "seen")
    if rest and rest[0] in ("show", "find", "comments"):
        what = " ".join(rest[1:])
        if rest[0] == "find":
            hits = [b for b in m.all() if norm(what) in norm(b.text) or any(norm(what) in norm(n) for n in b.notes)]
            print("\n".join(" > ".join(plain(p.text) for p in chain(b)) for b in hits[:40]) or f'nothing with "{what}"')
        elif rest[0] == "comments":
            print("\n".join(comments(m)) or "no comments")
        else:
            depth = int(rest.pop()) if len(rest) > 1 and rest[-1].isdigit() else 99
            name = " ".join(rest[1:])
            print(show(m, look_up(m, name) if name else None, depth))
        remember(path, "seen", text)
        return 0

    commands = split_commands([s for a in rest for s in a.split("\n")])
    if not commands and not sys.stdin.isatty():
        commands = split_commands(sys.stdin.buffer.read().decode("utf-8-sig", errors="replace").replace("\r\n", "\n").split("\n"))
    questions = [line for line, _ in commands if line.split()[0].lower() in ("show", "find", "comments", "check", "snapshot")]
    later += [line.strip() for line in questions]
    commands = [c for c in commands if c[0] not in questions]
    if questions and not commands:
        return 0
    changed_by_user = news(parse(seen), m) if seen is not None and seen != text else []
    if not commands:  # just looking
        print(show(m))
        for line in comments(m):
            print(line)
        remember(path, "seen", text)
        return 0

    if commands[0][0].strip().lower() == "undo":
        before, after = recall(path, "before"), recall(path, "after")
        if before is None or after is None:
            raise Oops("nothing to undo")
        if after != text:
            raise Oops("not undone: the map was changed after your last call, and that would be lost")
        write_file(path, before, crlf, bom)
        remember(path, "seen", before)
        os.remove(memory(path, "after"))
        print("undone")
        return again(path, commands[1:]) if commands[1:] else 0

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
    result = write(m)
    if done:
        now = read_file(path)[0]
        if now != text:  # another program changed it in the last few milliseconds: do it again on that version
            return main(args) if rest else again(path, commands)
        write_file(path, result, crlf, bom)
        remember(path, "before", text)
        remember(path, "after", result)
        remember(path, "seen", result)
    report(done, failed, changed_by_user, m)
    return 1 if failed else 0


def again(path, commands):
    return main([path] + ["\n".join([line] + block) for line, block in commands])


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
