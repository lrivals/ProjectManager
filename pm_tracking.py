"""Typed steps and measured progress. No AI call, never writes into projects.

Step: optional markers at the end of the line say who can do it (French spellings are accepted too).

    - [ ] Build the firmware for zone z2 @ai @size(M)
    - [ ] Merge PR 6 @me @size(S) @due(2026-12-20)
    - [ ] Measure on the board @wait(dev board)

Progress: the card's `tracking:` line names the project files to count.

    tracking: <file>[#<section>] [+ <file>…] | <reader> [| option=value…]

    table       one row = one work item.  column=<name or number>  ids=<pattern>  total=<n>  extra=<id,id>
    numbers     done=<column> total=<column>, or ratio=<column holding "3/6">
    checkboxes  "- [x]" and "### [x]"
    keys        CSV: column=<name> ; YAML: ids=<pattern of the keys>
    crops       an annotation queue (queue.json and labels/)
"""
import csv
import datetime as dt
import io
import json
import re
import unicodedata

from pm_i18n import canon, t, word

WHO = ("ai", "me", "wait")
SIZES = ("S", "M", "L")
BOX = re.compile(r"^\s*-\s*\[([ xX])\]\s*(.*)$")
MARKER = re.compile(r"(?:^|\s+)@(ai|ia|me|toi|wait|attente|size|taille|due|pour|check|verif|vérif)(?:\(([^()]*)\))?\s*$",
                    re.I)


def normal(s):
    """Text without accents, case, punctuation or formatting: to compare two titles."""
    s = unicodedata.normalize("NFD", str(s).casefold())
    return " ".join(re.sub(r"[^a-z0-9]+", " ", "".join(c for c in s if not unicodedata.combining(c))).split())


def words(s):
    """Significant words of a text: no short word unless it is a code (A6, L04, 4-b), no final s on a long one,
    no marker."""
    s = re.sub(r"\b(\d+) ([a-z])\b", r"\1\2", normal(parse(str(s))["title"]))
    return {w[:-1] if len(w) > 5 and w.endswith("s") else w for w in s.split() if len(w) > 3 or re.search(r"\d", w)}


def likeness(a, b):
    """Share of significant words in common, 0 to 1. Codes and numbers must match: "lot L04" is not "lot L05"."""
    wa, wb = words(a), words(b)
    if not wa or not wb or {w for w in wa if re.search(r"\d", w)} != {w for w in wb if re.search(r"\d", w)}:
        return 0.0
    return 2 * len(wa & wb) / (len(wa) + len(wb))


# ───────────────────────────── steps ─────────────────────────────
def parse(text):
    """{raw, title, who, size, wait, due, check}. `raw` identifies the step in actions, `title` is for display.
    `check`: the command `pm report --done` runs before ticking the step (exit code 0 = done)."""
    raw = text.strip()
    e, s = {"raw": raw, "title": raw, "who": "", "size": "", "wait": "", "due": "", "check": ""}, raw
    while True:
        m = MARKER.search(s)
        if not m:
            break
        k, v = canon("marker", m.group(1).lower()), (m.group(2) or "").strip()
        if k in WHO:
            e["who"] = k
            if k == "wait":
                e["wait"] = v or t("unspecified cause")
        elif k == "size" and v.upper() in SIZES:
            e["size"] = v.upper()
        elif k == "due" and date_ok(v):
            e["due"] = v
        elif k == "check" and v:
            e["check"] = v
        else:
            break                              # unknown or malformed marker: it stays visible
        s = s[:m.start()].rstrip()
    e["title"] = s or raw
    return e


def date_ok(v):
    try:
        return bool(re.fullmatch(r"\d{4}-\d\d-\d\d", v) and dt.date.fromisoformat(v))
    except ValueError:
        return False


def compose(title, who="", size="", wait="", due="", check=""):
    """Step text with its markers, written in the configured language."""
    s = " ".join(str(title).split())
    if who == "wait":
        s += f" @{word('marker', 'wait')}({' '.join(re.sub(r'[()]', ' ', wait).split()) or t('unspecified cause')})"
    elif who in WHO:
        s += f" @{word('marker', who)}"
    if size in SIZES:
        s += f" @{word('marker', 'size')}({size})"
    if due and date_ok(due):
        s += f" @{word('marker', 'due')}({due})"
    check = " ".join(re.sub(r"[()]", " ", str(check or "")).split())
    if check:
        s += f" @{word('marker', 'check')}({check})"
    return s


def steps(p):
    out = []
    for line in p.sections.get("steps", "").splitlines():
        m = BOX.match(line)
        if m and m.group(2).strip():
            out.append({**parse(m.group(2)), "done": m.group(1) != " "})
    return out


def without_markers(md):
    """A section's text without the markers, for plain displays."""
    return "\n".join(f"- [{m.group(1)}] {parse(m.group(2))['title']}" if (m := BOX.match(x)) else x
                     for x in md.splitlines())


# ───────────────────────────── reading the sources ─────────────────────────────
DONE = re.compile(r"^(✅|☑|✔|fait|faite|termine|terminee|clos|close|integre|livre|done|complete|completed|closed|merged|shipped"
                  r"|true|oui|yes)\b|^[✅☑✔]")
PARTIAL = re.compile(r"mais ouvert|\breste(nt)?\b|partiel|partial|a valider|\bsauf\b|\bbut\b|\bexcept\b|remaining|to review|⚠")


class Unreadable(ValueError):
    """The declared source could not be counted: the message is shown as is."""


def _plain(cell):
    s = unicodedata.normalize("NFD", cell.casefold())
    return re.sub(r"[*_~`]", "", "".join(c for c in s if not unicodedata.combining(c) and c != "️")).strip()


def verdict(cell):
    """1 done, 0.5 partial, 0 not done. Judged on the START of the cell: "Not done" is not "done"."""
    s = _plain(cell)
    return 0 if not DONE.match(s) else 0.5 if PARTIAL.search(s) else 1


def section(txt, name):
    """Content under the heading that starts with `name`, up to the next heading of the same or higher level."""
    if not name:
        return txt
    out, level, code = None, 0, False
    for line in txt.splitlines():
        code ^= line.lstrip().startswith("```")
        h = None if code else re.match(r"^(#+)\s+(.*)$", line)
        if h and out is not None and len(h.group(1)) <= level:
            break
        if h and out is None and normal(h.group(2)).startswith(normal(name)):
            out, level = [], len(h.group(1))
        elif out is not None:
            out.append(line)
    if out is None:
        raise Unreadable(t("section “{name}” not found", name=name))
    return "\n".join(out)


def tables(txt):
    """Markdown tables: [(headers, rows)]. Without a separator line, no header."""
    out, block = [], []
    for line in txt.splitlines() + [""]:
        if line.lstrip().startswith("|"):
            s = line.strip()
            block.append([c.strip() for c in re.split(r"(?<!\\)\|", s[1:-1] if s.endswith("|") else s[1:])])
        elif block:
            sep = next((i for i, b in enumerate(block[:2]) if all(re.fullmatch(r":?-+:?", c) for c in b)), None)
            out.append((block[0] if sep == 1 else [], block[2:] if sep == 1 else block))
            block = []
    return out


def _column(headers, name):
    if name.isdigit():
        return int(name) - 1
    return next((i for i, h in enumerate(headers) if normal(h) == normal(name)), None)


def read_table(texts, o):
    ids, seen, found = re.compile(o["ids"]) if o.get("ids") else None, {}, False
    for a, txt in enumerate(texts):
        for b, (headers, rows) in enumerate(tables(txt)):
            i = _column(headers, o.get("column", "Status"))
            if i is None and "column" not in o:
                i = _column(headers, "Statut")
            if i is None:
                continue
            found = True
            for n, row in enumerate(rows):
                if len(row) <= i:
                    continue
                names = list(dict.fromkeys(ids.findall(row[0]))) if ids else [(a, b, n)]
                for x in names:
                    seen[x] = (max(seen.get(x, (0,))[0], verdict(row[i])),
                               " ".join(re.sub(r"[*~`]", "", " ".join(row[:2])).split()) if not ids else row[0])
    if not found:
        raise Unreadable(t("no table with the expected column"))
    for x in filter(None, (y.strip() for y in o.get("extra", "").split(","))):
        seen[x] = (1, x)
    total = max(int(o.get("total") or 0), len(seen))
    return (sum(v == 1 for v, _ in seen.values()), total, sum(v == 0.5 for v, _ in seen.values()),
            [s for v, s in seen.values() if v < 1])


def read_numbers(texts, o):
    d = tot = 0
    left, found = [], False
    integer = lambda c: int(m.group()) if (m := re.match(r"\d+", _plain(c))) else None      # noqa: E731
    for txt in texts:
        for headers, rows in tables(txt):
            r, a, b = (_column(headers, o[k]) if k in o else None for k in ("ratio", "done", "total"))
            if r is None and (a is None or b is None):
                continue
            for row in rows:
                if r is not None:
                    m = re.match(r"(\d+)\s*/\s*(\d+)", _plain(row[r])) if len(row) > r else None
                    x, y = (int(m.group(1)), int(m.group(2))) if m else (None, None)
                else:
                    x, y = (integer(row[a]), integer(row[b])) if len(row) > max(a, b) else (None, None)
                if x is None or y is None or "total" in normal(row[0]).split():
                    continue
                found, d, tot = True, d + x, tot + y
                if x < y:
                    left.append(" ".join(row[:2 if r is not None else 1]).replace("*", "") + f" ({x}/{y})")
    if not found:
        raise Unreadable(t("no numbered row with the expected columns"))
    return d, tot, 0, left


def read_checkboxes(texts, o):
    texts = [re.sub(r"^\s*```.*?^\s*```", "", s, flags=re.S | re.M) for s in texts]
    c = [m for txt in texts for m in re.finditer(r"^\s*(?:[-*]|#+)\s*\[([ xX])\]\s*(.*)$", txt, re.M)]
    if not c:
        raise Unreadable(t("no checkbox"))
    return sum(m.group(1) != " " for m in c), len(c), 0, [m.group(2) for m in c if m.group(1) == " "]


def read_keys(texts, o):
    r = []
    for txt in texts:
        if o.get("column"):
            for row in csv.DictReader(io.StringIO(txt)):
                if row.get(o["column"]) is None:
                    raise Unreadable(t("column “{name}” missing", name=o["column"]))
                r.append((next(iter(row.values())), verdict(row[o["column"]]) == 1))
        else:
            r += [(m.group(1), verdict(m.group(2)) == 1)
                  for m in re.finditer(r"^\s+([\w-]+):\s*([\w-]+)", txt, re.M) if re.match(o.get("ids", ""), m.group(1))]
    if not r:
        raise Unreadable(t("no entry"))
    return sum(x for _, x in r), len(r), 0, [k for k, x in r if not x]


def read_crops(texts, o, files=()):
    crops, root = json.loads(texts[0])["crops"], files[0].parent
    d = sum(bool(c.get("base_done")) or (root / "labels" / str(c["source"]) / f"{c['y']}_{c['x']}.png").exists()
            for c in crops)
    return d, len(crops), 0, [t("{n} crops to annotate", n=len(crops) - d)] if d < len(crops) else []


READERS = {"table": read_table, "numbers": read_numbers, "checkboxes": read_checkboxes, "keys": read_keys,
           "crops": read_crops}
_CACHE = {}


def sources(p):
    """[(path, section)] declared by `tracking:`, then the reader and its options (canonical names)."""
    parts = [x.strip() for x in p.meta.get("tracking", "").split(" | ")]
    out = []
    for s in parts[0].split(" + "):
        f, _, sec = s.strip().partition("#")
        hits = [r / f for r in p.paths() if (r / f).is_file() and (r / f).resolve().is_relative_to(r.resolve())]
        if not hits:
            raise Unreadable(t("{file} not found", file=f))
        out.append((hits[0], sec))
    reader = canon("reader", parts[1]) if len(parts) > 1 else ""
    if reader not in READERS:
        raise Unreadable(t("unknown reader ({names})", names=", ".join(word("reader", r) for r in READERS)))
    opts = {}
    for x in parts[2:]:
        if "=" in x:
            k, v = x.split("=", 1)
            opts[canon("option", k.strip())] = v.strip()
    return out, reader, opts


def measure(p):
    """Progress counted in the project's files. None if the card declares no source."""
    spec = p.meta.get("tracking")
    if not spec:
        return None
    try:
        srcs, reader, o = sources(p)
        dates = [f.stat().st_mtime for f, _ in srcs]
        if reader == "crops":                   # annotating does not touch queue.json
            dates += [d.stat().st_mtime for d in (srcs[0][0].parent / "labels").glob("*") if d.is_dir()]
        key = (p.id, spec, tuple(dates))
        if _CACHE.get(p.id, (None,))[0] != key:
            texts = [section(f.read_text(encoding="utf-8-sig"), s) for f, s in srcs]
            extra = {"files": [f for f, _ in srcs]} if reader == "crops" else {}
            d, tot, part, left = READERS[reader](texts, o, **extra)
            if not tot:
                raise Unreadable(t("total is zero"))
            _CACHE[p.id] = (key, {"done": d, "total": tot, "partial": part, "pct": int(100 * d / tot),
                                  "source": " + ".join(str(s.name) for s, _ in srcs), "file": str(srcs[0][0]),
                                  "updated": dt.date.fromtimestamp(max(dates)).isoformat(),
                                  "left": [" ".join(r.split())[:200] for r in left[:40]]})
        return _CACHE[p.id][1]
    except Exception as e:                      # a malformed source must block neither the hooks nor the page
        return {"error": t("Tracking unreadable: {e}", e=e)}
