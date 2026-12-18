"""Documents that help decide a step: find them and read them, without any AI call and without writing anything.

    find(p, text)         the project's documents, ranked, each with the reason and the passage about the step
    read(p, path)         content of a text document
    raw_file(p, path)     bytes of a PDF or an image, to open it in the browser

In this order: the source quoted by the explorer, the files, ADRs, docs and sprints named in the step, then the
passages that share its codes (L07, T8.8) and its rare words. A document is always inside the project's folder.
"""
import contextlib
import datetime as dt
import fnmatch
import math
import os
import posixpath
import re
import threading
import time
import unicodedata

import pm
import pm_explore
import pm_tracking
from pm_agents import Refused
from pm_i18n import t
from pm_tracking import normal

TEXT = (".md", ".txt", ".csv", ".tex", ".rst")
RAW = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
SOURCE = (".py", ".toml", ".yaml", ".yml", ".json", ".c", ".h", ".cpp", ".rs", ".ts", ".tsx", ".sh", ".v", ".sv", ".ipynb", ".bib")
MAX_SIZE, MAX_FILES, KEEP = 400_000, 4000, 60
NAMED = re.compile(r"[\w./-]*[\w-]+\.(?:md|txt|csv|tex|rst|pdf|png|jpe?g|py|toml|ya?ml|json|c|h|cpp|rs|tsx?|sh|s?v|ipynb|bib)\b", re.I)
CODES = re.compile(r"\b(?:[A-Z]{1,3}\d{1,4}(?:\.\d+)?|(?:arrêt|phase|point|lot|étape|jalon|annexe|vague|stop|item|step|"
                   r"milestone|appendix|wave|stage)\s+\d+)\b", re.I)
EMPTY = set(normal("""avec sans dans pour puis entre leur leurs cette sont mais donc ainsi plus moins tout tous toutes faire fait faits
    trancher choisir decider fixer relire mettre jour lancer terminer verifier valider projet etape etapes prochaine decision point points
    suite encore deja apres avant depuis chaque autre autres selon quel quelle quels quelles etre avoir comme aussi meme bien ouvrir the and
    for with from that this into over than then them they their there these those which while what when where will would should could
    have been being make made choose decide settle review update launch finish check validate project step steps next point
    points still already after before since each other others about also same open""").split())
_INDEX, _LOCK = {}, threading.Lock()


def _norm(s):
    """Like pm_tracking.normal, on a whole text at once and keeping the lines."""
    s = unicodedata.normalize("NFD", s.casefold())
    s = re.sub(r"[^a-z0-9\n]+", " ", re.sub(r"[\u0300-\u036f]+", "", s))
    return " " + s.replace("\n", " \n ") + " "


def _walk(p):
    """[(shown path, real path, date)] of the project's documents. Follows no link."""
    c, out = pm.cfg(), []
    ignored = {*c["ignore_dirs"], "ext", "node_modules", "_bmad", "data", "site-packages", "third_party"}
    roots = pm_explore.folders(p)
    for root in roots:
        stack, seen = [root], 0
        while stack and seen < 60000 and len(out) < MAX_FILES:
            with contextlib.suppress(OSError), os.scandir(stack.pop(0)) as it:
                for x in it:
                    seen += 1
                    if x.name.startswith(".") or x.is_symlink() or x.name == pm.DOC_NAME:
                        continue
                    rel = os.path.relpath(x.path, root)
                    if x.is_dir():
                        if not any(fnmatch.fnmatch(y, m) for y in (x.name, rel) for m in ignored):
                            stack.append(x.path)
                    elif x.name.lower().endswith((*TEXT, ".pdf")):
                        out.append((f"{root.name}/{rel}" if len(roots) > 1 else rel, x.path, x.stat().st_mtime))
    return out


def index(p):
    """The project's documents and texts, kept one minute: the page may ask for several in a row."""
    with _LOCK:
        if p.id not in _INDEX or time.time() - _INDEX[p.id][0] > KEEP:
            docs, known = [], {(d["path"], d["updated"]): d for d in (_INDEX.pop(p.id, None) or (0, []))[1]}
            for rel, f, mt in _walk(p):
                if (rel, mt) in known:           # unchanged since last time
                    docs.append(known[rel, mt])
                    continue
                text, limit = "", 60_000 if rel.lower().endswith((".csv", ".txt")) else MAX_SIZE      # no logs, no measures
                if not rel.lower().endswith(".pdf"):
                    with contextlib.suppress(OSError):
                        if os.path.getsize(f) < limit:
                            with open(f, encoding="utf-8", errors="replace") as h:
                                text = h.read()
                docs.append({"path": rel, "updated": mt, "lines": text.split("\n") if text else [], "norm": _norm(text),
                             "name": f" {normal(rel)} "})
            while len(_INDEX) > 3:
                _INDEX.pop(next(iter(_INDEX)))
            _INDEX[p.id] = (time.time(), docs)
        return _INDEX[p.id][1]


def _named(text, docs):
    """{path: reason} of the documents named in the step: files, ADRs, numbered docs, sprints."""
    out = {}

    def add(cands, reason, limit=2):
        for d in sorted(cands, key=lambda d: ("archive" in d["name"], d["path"].count("/"), -d["updated"]))[:limit]:
            out.setdefault(d["path"], reason)
    for name in NAMED.findall(text):
        n = name.lower().lstrip("./")
        add([d for d in docs if ("/" + d["path"].lower()).endswith("/" + n)], t("“{name}” is named in the step", name=name))
    num = lambda pattern: {int(n) for m in re.finditer(pattern, text, re.I) for n in _numbers(m.group(1))}      # noqa: E731
    span = r"(\d+(?:\s*(?:,|et|and|à|to|-|/)\s*\d+)*)"
    for n in sorted(num(r"\bADR\s+" + span)):
        add([d for d in docs if re.search(rf"(^|/)(decisions|adr)/(adr[-_])?0*{n}\D", d["path"], re.I)],
            t("ADR {n}, quoted in the step", n=f"{n:04d}"), 1)
    for n in sorted(num(r"\bdocs?\s+" + span)):
        add([d for d in docs if re.search(rf"(^|/)docs?/0*{n}[-_]", d["path"], re.I)],
            t("doc {n}, quoted in the step", n=f"{n:02d}"), 1)
    for n in sorted(num(r"\bsprints?\s*" + span)):
        add([d for d in docs if re.search(rf"sprint[-_]0*{n}\b", re.sub("_", "-", d["path"]), re.I) and d["lines"]],
            t("sprint {n}, quoted in the step", n=n), 2)
    return out


def _numbers(s):
    """"0004 to 0007, 12" -> 4, 5, 6, 7, 12."""
    out = []
    for block in re.split(r",|et|and|/", s):
        n = [int(x) for x in re.findall(r"\d+", block)]
        out += range(n[0], n[-1] + 1) if len(n) == 2 and 0 <= n[-1] - n[0] <= 12 else n
    return out


def _passage(d, weights):
    """(score, line) of the best passage: three consecutive lines, each term weighed once."""
    hits = [(i, [w for w in weights if f" {w}" in n]) for i, n in enumerate(d["norm"].split("\n"))]
    hits = [(i, set(w)) for i, w in hits if w]
    best, where = 0, 0
    for k, (i, w) in enumerate(hits):
        u = set(w)
        for j, v in hits[k + 1:k + 3]:
            u |= v if j - i <= 2 else set()
        s = sum(weights[x] for x in u) + 0.3 * sum(weights[x] for x in w)
        if s > best:
            best, where = s, i
    return best, where


def _clean(line, limit=260):
    s = " ".join(re.sub(r"^[\s>#|*-]+|[|*`]+", " ", line).split())
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def find(p, text, source=None, limit=8, free=False):
    """Documents useful for `text` (a step, a question or a search), the safest first.
    `free`: a search typed by hand, less demanding; the word "pdf" keeps only the PDFs."""
    e = pm_tracking.parse(text)
    title, docs, threshold = e["title"], index(p), 0.25 if free else 0.45
    if free and "pdf" in normal(title).split():
        title = re.sub(r"\bpdf\b", " ", title, flags=re.I)
        docs, limit = [d for d in docs if d["path"].lower().endswith(".pdf")], 20
    codes = {normal(c) for c in CODES.findall(title)}
    words = {w[:-1] if len(w) > 5 and w.endswith("s") else w for w in normal(title).split()
             if len(w) > 3 and w not in EMPTY and not w.isdigit()}
    n = max(1, len(docs))
    df = {w: sum(f" {w}" in d["name"] or f" {w}" in d["norm"] for d in docs) for w in words | codes}
    weights = {w: math.log(1 + n / df[w]) * (1.6 if w in codes else 1) for w in df if df[w]}
    total, named, out = sum(weights.values()) or 1, _named(title, docs), []
    if source and source.get("file"):
        named = {source["file"]: t("Quoted by the explorer"), **{k: v for k, v in named.items() if k != source["file"]}}
    recent = max((d["updated"] for d in docs), default=0)
    for d in docs:
        in_path = sum(v for w, v in weights.items() if f" {w}" in d["name"])
        if d["path"] not in named and sum(v for w, v in weights.items() if f" {w}" in d["norm"]) * 1.3 + in_path < 0.66 * threshold * total:
            continue                             # even together, its passages would not be enough
        s, i = _passage(d, weights)
        score = (s + (1 if free or not d["lines"] else 0.7) * in_path) / total
        score *= 0.4 if "archive" in d["name"] else 1
        score *= 1 + 0.15 * bool(pm_explore.TRACKING.search(d["name"])) + 0.15 * max(0, 1 - (recent - d["updated"]) / (60 * 86400))
        reason = named.get(d["path"])
        if not reason and score < threshold:
            continue
        excerpt, line = (d["lines"][i], i) if s > 0.3 * total else ("", None)      # a weak passage misleads more than it helps
        if source and d["path"] == source["file"]:
            excerpt, key = source.get("excerpt") or excerpt, normal(source.get("excerpt", ""))[:50]
            line = next((k for k, x in enumerate(d["norm"].split("\n")) if key and key in " ".join(x.split())), line)
        out.append(((list(named).index(d["path"]) - 100 if reason else 0), -score,
                    {"path": d["path"], "reason": reason or t("Talks about this step"), "excerpt": _clean(excerpt),
                     "line": line, "type": "pdf" if d["path"].lower().endswith(".pdf") else "text",
                     "updated": dt.date.fromtimestamp(d["updated"]).isoformat()}))
    out.sort(key=lambda x: x[:2])
    pdfs, listing = {d["path"] for d in docs if d["path"].lower().endswith(".pdf")}, {}
    for _, _, x in out:
        pdf = re.sub(r"\.tex$", ".pdf", x["path"])
        if pdf != x["path"] and pdf in pdfs:     # the PDF reads better than its LaTeX source
            x.update(path=pdf, type="pdf", line=None)
        listing.setdefault(x["path"], x)
    return list(listing.values())[:limit]


# ───────────────────────────── reading a document ─────────────────────────────
def resolve(p, path, origin=""):
    """(real path, shown path) of a project document; `origin`: the document that holds the link."""
    path = re.sub(r"[?#].*$", "", str(path or "").strip())
    tries = [posixpath.normpath(posixpath.join(posixpath.dirname(origin), path))] if origin and not path.startswith("/") else []
    for c in [*tries, path]:
        for f, rel in pm_explore.candidates(p, c):
            if f.suffix.lower() in (*TEXT, *SOURCE, *RAW):
                return f, rel
    raise Refused(t("This document is not in the project's folder, or its format cannot be read here."))


def read(p, path, origin="", excerpt=""):
    f, rel = resolve(p, path, origin)
    ext, s = f.suffix.lower(), f.stat()
    d = {"path": rel, "updated": dt.date.fromtimestamp(s.st_mtime).isoformat(), "truncated": s.st_size > MAX_SIZE,
         "type": "pdf" if ext == ".pdf" else "image" if ext in RAW else "md" if ext == ".md" else "code", "text": ""}
    if ext not in RAW:
        with open(f, encoding="utf-8-sig", errors="replace") as h:
            d["text"] = h.read(MAX_SIZE)
        key = normal(excerpt)[:50]
        d["line"] = next((i for i, x in enumerate(_norm(d["text"]).split("\n")) if key and key in " ".join(x.split())), None)
    return d


def raw_file(p, path):
    f, _ = resolve(p, path)
    if f.suffix.lower() not in RAW:
        raise Refused(t("Only PDFs and images open this way."))
    if f.stat().st_size > 80_000_000:
        raise Refused(t("File too large: open it from your editor."))
    return f.read_bytes(), RAW[f.suffix.lower()]
