"""Friday decks: one short deck per project that moved during the week.

For each project with activity in the 7 days that end on Friday, its "project manager" (the weekly model) writes the
deck's content from facts counted without AI (card, timeline, commits, agents). The code lays it out, twice from the
same content: a Beamer deck (`.tex`, compiled to `.pdf` with pdflatex) and an HTML slideshow. At most 10 pages:
cover, context, the week at a glance, what was done (bullets and diagrams), next steps.

The files go to `slides/<week>/`, then to Google Drive with rclone when config.json gives "slides_drive"
(e.g. "gdrive:ProjectManager-Slides"). A project whose card says `drive: no` stays on this computer.
Telegram and the desktop announce the decks once they are all there.

    pm slides                       this week's decks (every project that moved)
    pm slides <project>             only this project's deck
    pm slides --week 2026-W51       another week        --no-drive   do not upload        --show   the folder
"""
import concurrent.futures as cf
import contextlib
import datetime as dt
import html
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
import unicodedata

import pm
import pm_tracking
from pm_i18n import LANGUAGES, canon, lang, t

SLIDES = pm.HOME / "slides"
STATE = pm.STATE / "slides.json"
MAX_PAGES = 10
MAX_DONE = MAX_PAGES - 4           # cover, context, the week at a glance, next steps
FRIDAY_HOUR = 17                   # automatic decks: Friday from 5 pm, or at the first start after
ATTEMPTS = 3                       # automatic: after this many AI failures, the raw facts make the deck
WORKERS = 3
WHO = ("me", "ai", "wait")
DIAGRAMS = ("flow", "before_after", "hub", "bars", "numbers")

PROMPT = """You are the project manager of "{name}", one of {user}'s projects. Every Friday you present the week's \
progress to {user} in a short deck. Write every text in {language}. Answer with a JSON object.

The deck must be understood in one minute: few words, many diagrams. No sentence over 12 words, no paragraph.
Only what the facts below show: no invention, no figure that is not in the facts.

{{"title": "deck title, < 50 characters",
 "subtitle": "the week in one sentence, < 90 characters",
 "context": {{"bullets": ["2 to 4 bullets: what the project is for, where it stood before this week"], \
"diagram": <diagram or null>}},
 "done": [{{"title": "< 45 characters", "bullets": ["1 to 3 bullets, < 70 characters each"], "diagram": <diagram or null>}}],
 "next": [{{"text": "a major point for the project to move forward, < 80 characters", "who": "me|ai|wait"}}]}}

Rules
- "done": 1 to {max_done} slides, the most important first. One slide = one achievement or one theme; group the \
small things. At least half of these slides carry a diagram.
- "next": 3 to 5 points, those that matter most for the project to move forward, not every small task. \
who: "me" = {user} decides or acts, "ai" = an agent can do it alone, "wait" = hardware or a third party.
- A diagram is one of:
  {{"type": "flow", "steps": ["2 to 5 boxes, < 22 characters each"], "new": [indices of the boxes added this week]}}
     a pipeline, a process or an architecture, read left to right
  {{"type": "before_after", "before": ["1 to 3 lines, < 35 characters"], "after": ["1 to 3 lines, < 35 characters"]}}
     what changed
  {{"type": "hub", "center": "< 22 characters", "items": ["3 to 6 parts, < 22 characters each"]}}
     a system and its parts
  {{"type": "bars", "items": [{{"label": "< 30 characters", "value": <0-100>}}]}}
     2 to 5 percentages read in the facts
  {{"type": "numbers", "items": [{{"value": "932", "label": "< 25 characters"}}]}}
     1 to 4 key figures read in the facts

FACTS ({start} → {end})
{facts}
"""
_STRS, _DIAGRAM = {"type": "array", "items": {"type": "string"}}, {"type": ["object", "null"]}   # clean() checks each diagram
SCHEMA = pm.json_object(
    title={"type": "string"}, subtitle={"type": "string"}, context=pm.json_object(bullets=_STRS, diagram=_DIAGRAM),
    done={"type": "array", "items": pm.json_object(title={"type": "string"}, bullets=_STRS, diagram=_DIAGRAM)},
    next={"type": "array", "items": pm.json_object(text={"type": "string"}, who={"type": "string", "enum": list(WHO)})})


# ───────────────────────────── the week and its facts (zero tokens) ─────────────────────────────
def week_of(now=None, wanted=None):
    """("2026-W51", saturday, friday): the 7 days that end on the week's Friday, never after today."""
    now = now or pm.now()
    if wanted:
        year, num = (int(x) for x in wanted.replace("-S", "-W").split("-W"))
    else:
        year, num, _ = now.isocalendar()
    friday = dt.date.fromisocalendar(year, num, 5)
    return f"{year}-W{num:02d}", friday - dt.timedelta(days=6), min(friday, now.date())


def last_friday(now):
    """The most recent Friday at FRIDAY_HOUR, today included."""
    d = now - dt.timedelta(days=(now.weekday() - 4) % 7)
    return d.replace(hour=FRIDAY_HOUR, minute=0, second=0, microsecond=0)


def folder(week):
    return SLIDES / week


def done(week):
    return (folder(week) / "index.json").exists()


def on_drive(p):
    return canon("yes", str(p.meta.get("drive", "yes")).lower()) not in ("no", "0")


def commits(p, start, end):
    out = []
    since, until = f"{start.isoformat()} 00:00", f"{(end + dt.timedelta(days=1)).isoformat()} 00:00"
    for repo in pm.git_repos(p):
        log = pm.git(repo, "log", "--all", "--no-merges", f"--since={since}", f"--until={until}",
                     "--pretty=format:%h|%ad|%s", "--date=format:%Y-%m-%d")
        for line in log.splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3:
                out.append({"repo": repo.name, "date": parts[1], "msg": parts[2][:140]})
    return sorted(out, key=lambda c: c["date"])


def agent_runs(start, end):
    try:
        import pm_agents
        return [r for r in pm_agents.all_runs()
                if start.isoformat() <= dt.date.fromtimestamp(float(r.get("created") or 0)).isoformat() <= end.isoformat()]
    except Exception:
        return []


def activity(p, start, end, runs):
    """What the project did in the period: events, events before, commits, agents. None if nothing moved."""
    d0, d1 = start.isoformat(), end.isoformat()
    tl = p.timeline()
    ev = [e for e in tl if d0 <= e["date"][:10] <= d1]
    cm = commits(p, start, end)
    rp = [r for r in runs if r.get("project") == p.id]
    if not (ev or cm or rp) or (p.meta.get("status") == "paused" and not (cm or rp)):
        return None                         # a project put on hold without any work did not move
    return {"events": ev, "before": [e for e in tl if e["date"][:10] < d0][-5:], "commits": cm, "runs": rp}


def facts_text(p, a):
    steps = pm_tracking.steps(p)
    opened = [f"- {s['title']} (who: {s['who'] or '?'})" for s in steps if not s["done"]]
    finished = [f"- {s['title']}" for s in steps if s["done"]][-10:]
    lines = [f"## Project card: {p.name} — status {p.meta.get('status')}, progress {p.progress()} %",
             "Goal:\n" + (p.sections.get("goal", "").strip() or "-")[:800],
             "Current state:\n" + (p.sections.get("state", "").strip() or "-")[:1200],
             "Open steps:\n" + ("\n".join(opened)[:1500] or "-"),
             "Finished steps:\n" + ("\n".join(finished)[:800] or "-"),
             "Blockers:\n" + (p.sections.get("blockers", "").strip() or "-")[:600],
             "## Timeline before this week\n"
             + ("\n".join(f"- {e['date']} {e['type']} {e['text']}" for e in a["before"]) or "-"),
             "## Timeline of this week\n"
             + ("\n".join(f"- {e['date']} {e['type']} {e['text']}" for e in a["events"][-30:]) or "-"),
             f"## Commits of this week ({len(a['commits'])})\n"
             + ("\n".join(f"- {c['date']} [{c['repo']}] {c['msg']}" for c in a["commits"][-40:]) or "-")]
    if a["runs"]:
        lines.append("## Agents of this week\n" + "\n".join(
            f"- {r.get('status')}: {str(r.get('mission', ''))[:160]}"
            + (f" → {' '.join(str(r.get('message') or '').split())[:240]}" if r.get("message") else "")
            for r in a["runs"][:8]))
    return "\n\n".join(lines)[:14000]


def glance(p, a, start, end):
    """The week at a glance, counted: key figures and activity per day."""
    days = [start + dt.timedelta(days=i) for i in range(7)]
    per_day = {d.isoformat(): 0 for d in days}
    for x in a["events"] + a["commits"]:
        if x["date"][:10] in per_day:
            per_day[x["date"][:10]] += 1
    names = [t("Mon"), t("Tue"), t("Wed"), t("Thu"), t("Fri"), t("Sat"), t("Sun")]
    tiles = [(f"{p.progress()} %", t("progress")), (str(len(a["commits"])), t("commits")),
             (str(sum(e["type"] == "MILESTONE" for e in a["events"])), t("milestones")),
             (str(sum(e["type"] == "DECISION" for e in a["events"])), t("decisions"))]
    if a["runs"]:
        tiles.append((str(len(a["runs"])), t("agents")))
    return {"tiles": tiles, "days": [(f"{names[d.weekday()]} {d.day}", per_day[d.isoformat()]) for d in days]}


# ───────────────────────────── the AI's answer, checked ─────────────────────────────
def cut(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def texts(v, n, size):
    return [cut(x, size) for x in (v if isinstance(v, list) else []) if str(x or "").strip()][:n]


def diagram(d):
    """A diagram the layout knows, its texts shortened; None otherwise."""
    if not isinstance(d, dict) or d.get("type") not in DIAGRAMS:
        return None
    k = d["type"]
    if k == "flow":
        steps = texts(d.get("steps"), 5, 26)
        new = [i for i in (d.get("new") or []) if isinstance(i, int) and 0 <= i < len(steps)]
        return {"type": k, "steps": steps, "new": new} if len(steps) >= 2 else None
    if k == "before_after":
        b, a = texts(d.get("before"), 3, 40), texts(d.get("after"), 3, 40)
        return {"type": k, "before": b, "after": a} if b and a else None
    if k == "hub":
        items = texts(d.get("items"), 6, 26)
        return ({"type": k, "center": cut(d.get("center"), 26), "items": items}
                if len(items) >= 2 and str(d.get("center") or "").strip() else None)
    items = []
    for x in (d.get("items") or [])[:5 if k == "bars" else 4]:
        if not isinstance(x, dict) or not str(x.get("label") or "").strip():
            continue
        if k == "bars":
            try:
                items.append({"label": cut(x["label"], 34), "value": max(0, min(100, round(float(x.get("value")))))})
            except (TypeError, ValueError):
                continue
        elif str(x.get("value") or "").strip():
            items.append({"label": cut(x["label"], 28), "value": cut(x["value"], 9)})
    return {"type": k, "items": items} if items else None


def card_next(p):
    return [{"text": cut(s["title"], 90), "who": s["who"] if s["who"] in WHO else "me"}
            for s in pm_tracking.steps(p) if not s["done"]][:5]


def clean(d, p):
    """The deck's content from the AI's answer, every length bounded. None if it is not usable."""
    if not isinstance(d, dict) or not isinstance(d.get("done"), list):
        return None
    ctx = d.get("context") if isinstance(d.get("context"), dict) else {}
    slides = [{"title": cut(s.get("title"), 50), "bullets": texts(s.get("bullets"), 3, 80), "diagram": diagram(s.get("diagram"))}
              for s in d["done"] if isinstance(s, dict) and str(s.get("title") or "").strip()][:MAX_DONE]
    nxt = [{"text": cut(x.get("text"), 90), "who": x.get("who") if x.get("who") in WHO else "me"}
           for x in (d.get("next") or []) if isinstance(x, dict) and str(x.get("text") or "").strip()][:5]
    if not slides:
        return None
    return {"title": cut(d.get("title") or p.name, 60), "subtitle": cut(d.get("subtitle"), 110),
            "context": {"bullets": texts(ctx.get("bullets"), 4, 90), "diagram": diagram(ctx.get("diagram"))},
            "done": slides, "next": nxt or card_next(p), "ai": True}


def fallback(p, a):
    """Deck without AI: the card and the raw facts of the week."""
    state = [x.lstrip("-* ").strip() for x in p.sections.get("state", "").splitlines() if x.strip()]
    ev = [e["text"] for e in a["events"] if e["type"] != "REPORT"] or [e["text"] for e in a["events"]]
    cm = [c["msg"] for c in a["commits"]]
    slides = []
    if ev:
        slides.append({"title": t("This week's timeline"), "bullets": texts(ev[-3:], 3, 80), "diagram": None})
    if cm:
        slides.append({"title": t("Commits"), "bullets": texts(cm[-3:], 3, 80),
                       "diagram": {"type": "numbers", "items": [{"value": str(len(cm)), "label": t("commits")}]}})
    if not slides:
        slides.append({"title": t("Agents"), "bullets": texts([r.get("mission") for r in a["runs"]], 3, 80), "diagram": None})
    return {"title": cut(p.name, 60), "subtitle": t("AI unavailable: raw facts of the week"),
            "context": {"bullets": texts([p.sections.get("goal", "")] + state, 4, 90), "diagram": None},
            "done": slides, "next": card_next(p), "ai": False}


# ───────────────────────────── LaTeX ─────────────────────────────
TEX = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
       "~": r"\textasciitilde{}", "^": r"\textasciicircum{}", "<": r"\textless{}", ">": r"\textgreater{}",
       "→": r"$\rightarrow$", "←": r"$\leftarrow$", "↔": r"$\leftrightarrow$", "⇒": r"$\Rightarrow$", "↑": r"$\uparrow$",
       "↓": r"$\downarrow$", "≥": r"$\geq$", "≤": r"$\leq$", "×": r"$\times$", "≈": r"$\approx$", "≠": r"$\neq$",
       "±": r"$\pm$", "…": r"\ldots{}", "✓": r"\checkmark{}", "✔": r"\checkmark{}", "✅": r"\checkmark{}",
       "✗": r"$\times$", "❌": r"$\times$", "•": r"\textbullet{}", "·": r"\textperiodcentered{}", "\u00a0": "~",
       "\u202f": "~", "\u2009": " ", "’": "'", "‘": "`", "“": "``", "”": "''", "«": r"\guillemotleft{}",
       "»": r"\guillemotright{}", "–": "--", "—": "---", "−": "-", "€": r"\texteuro{}", "°": r"\textdegree{}",
       "µ": r"\textmu{}", "²": r"\textsuperscript{2}", "³": r"\textsuperscript{3}", "œ": r"\oe{}", "Œ": r"\OE{}"}


def tex(s):
    """Text made safe for pdflatex: special characters escaped, symbols translated, the rest of Unicode dropped."""
    out = []
    for ch in str(s or ""):
        if ch in TEX:
            out.append(TEX[ch])
        elif " " <= ch <= "~" or "\u00c0" <= ch <= "\u00ff":
            out.append(ch)
        elif ch in "\n\t":
            out.append(" ")
        else:
            out.append("".join(c for c in unicodedata.normalize("NFKD", ch) if " " <= c <= "~" and c not in TEX))
    return "".join(out)


COLORS = r"""\definecolor{accent}{HTML}{2F6F5E}
\definecolor{ink}{HTML}{1D2321}
\definecolor{soft}{HTML}{5D6662}
\definecolor{rule}{HTML}{DCD8CF}
\definecolor{paper}{HTML}{F6F4EF}
\definecolor{fresh}{HTML}{C9732E}
\definecolor{whome}{HTML}{2F6F5E}
\definecolor{whoai}{HTML}{3B5BA5}
\definecolor{whowait}{HTML}{8A6D1E}
"""
TIKZ = r"""\tikzset{box/.style={draw=accent,line width=0.8pt,rounded corners=3pt,fill=white,align=center,text width=2.5cm,
  minimum height=1.1cm,font=\small},
  freshbox/.style={box,draw=fresh,fill=fresh!8},
  panel/.style={draw=rule,line width=0.8pt,rounded corners=4pt,fill=white,align=left,text width=5.2cm,inner sep=8pt,
  minimum height=2.4cm},
  tile/.style={draw=rule,line width=0.8pt,rounded corners=4pt,fill=white,align=center,text width=2.4cm,minimum height=1.7cm},
  arrow/.style={-{Stealth[length=2.4mm]},line width=1pt,color=soft}}
"""                                 # shared with the articles (pm_article.py)
PREAMBLE = (r"""\documentclass[aspectratio=169,11pt]{beamer}
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{lmodern}
\usepackage{textcomp}
\usepackage{amssymb}
\usepackage{tikz}
\usepackage{adjustbox}
\usetikzlibrary{arrows.meta}
""" + COLORS + r"""\setbeamertemplate{navigation symbols}{}
\setbeamercolor{background canvas}{bg=paper}
\setbeamercolor{normal text}{fg=ink}
\setbeamercolor{frametitle}{fg=accent}
\setbeamerfont{frametitle}{series=\bfseries,size=\Large}
\setbeamercolor{itemize item}{fg=accent}
\setbeamertemplate{itemize items}[circle]
\setbeamertemplate{footline}{\leavevmode\hbox to\paperwidth{\hspace{1.2em}{\scriptsize\color{soft}<<NAME>>}\hfill%
{\scriptsize\color{soft}<<WEEK>>\quad\insertframenumber/\inserttotalframenumber}\hspace{1.2em}}\vspace{0.6em}}
""" + TIKZ + r"""\begin{document}
""")


def tile(i, value, label):
    return (rf"\node[tile] at ({i * 3.1:.2f},0) {{{{\color{{accent}}\huge\bfseries {tex(value)}}}\\[3pt]"
            rf"{{\footnotesize\color{{soft}}{tex(label)}}}}};")


def tikz_diagram(d):
    k, L = d["type"], []
    if k == "flow":
        for i, s in enumerate(d["steps"]):
            L.append(rf"\node[{'freshbox' if i in d['new'] else 'box'}] (n{i}) at ({i * 3.3:.2f},0) {{{tex(s)}}};")
            if i in d["new"]:
                L.append(rf"\node[font=\tiny\bfseries,text=fresh,above=1pt] at (n{i}.north) {{{tex(t('NEW'))}}};")
            if i:
                L.append(rf"\draw[arrow] (n{i - 1}) -- (n{i});")
    elif k == "before_after":
        for name, key, color, x in ((t("Before"), "before", "soft", 0), (t("After"), "after", "accent", 7.6)):
            body = r"\\[3pt]".join(r"\textbullet{} " + tex(s) for s in d[key])
            L.append(rf"\node[panel,draw={'rule' if key == 'before' else 'accent'}] ({key}) at ({x},0) "
                     rf"{{{{\color{{{color}}}\bfseries {tex(name)}}}\\[5pt]{body}}};")
        L.append(r"\draw[-{Stealth[length=4mm]},line width=2.5pt,color=accent] (before) -- (after);")
    elif k == "hub":
        L.append(rf"\node[box,fill=accent,text=white,font=\small\bfseries] (c) at (0,0) {{{tex(d['center'])}}};")
        n = len(d["items"])
        for i, s in enumerate(d["items"]):
            a = math.radians(90 + 180 / n - i * 360 / n)
            L.append(rf"\node[box] (i{i}) at ({4.6 * math.cos(a):.2f},{2.0 * math.sin(a):.2f}) {{{tex(s)}}};")
            L.append(rf"\draw[line width=0.8pt,color=soft] (c) -- (i{i});")
    elif k == "bars":
        for i, x in enumerate(d["items"]):
            y = -i * 0.8
            L.append(rf"\node[anchor=east,align=right,text width=4.4cm,font=\small] at (-0.2,{y:.2f}) {{{tex(x['label'])}}};")
            L.append(rf"\fill[rule,rounded corners=2pt] (0,{y - 0.22:.2f}) rectangle (8,{y + 0.22:.2f});")
            if x["value"]:
                L.append(rf"\fill[accent,rounded corners=2pt] (0,{y - 0.22:.2f}) rectangle "
                         rf"({8 * x['value'] / 100:.2f},{y + 0.22:.2f});")
            L.append(rf"\node[anchor=west,font=\small\bfseries] at (8.15,{y:.2f}) {{{x['value']}\,\%}};")
    elif k == "numbers":
        L += [tile(i, x["value"], x["label"]) for i, x in enumerate(d["items"])]
    return "\\begin{tikzpicture}\n" + "\n".join(L) + "\n\\end{tikzpicture}"


def fit(pic, height):
    return (rf"\begin{{center}}\begin{{adjustbox}}{{max width=\linewidth,max height={height}\textheight}}" + "\n"
            + pic + "\n" + r"\end{adjustbox}\end{center}")


def tex_frame(title, bullets, d, with_diagrams):
    d = d if with_diagrams else None
    out = [rf"\begin{{frame}}{{{tex(title)}}}"]
    if bullets:
        out.append(r"\begingroup" + ("" if d else r"\large") + r"\begin{itemize}\setlength{\itemsep}{0.6em}"
                   + "".join(rf"\item {tex(b)}" for b in bullets) + r"\end{itemize}\endgroup")
    if d:
        out.append(r"\vfill" + fit(tikz_diagram(d), 0.5 if bullets else 0.62) + r"\vfill")
    out.append(r"\end{frame}")
    return "\n".join(out)


def tex_glance(g):
    pic = [r"\begin{tikzpicture}"] + [tile(i, v, label) for i, (v, label) in enumerate(g["tiles"])]
    top = max(1, max(c for _, c in g["days"]))
    w, base = 3.1 * (len(g["tiles"]) - 1) / 6, -3.6
    for i, (label, c) in enumerate(g["days"]):
        x, h = i * w, 1.6 * c / top
        if c:
            pic.append(rf"\fill[accent,rounded corners=1.5pt] ({x - 0.3:.2f},{base}) rectangle ({x + 0.3:.2f},{base + h:.2f});")
            pic.append(rf"\node[font=\scriptsize\bfseries,above] at ({x:.2f},{base + h:.2f}) {{{c}}};")
        pic.append(rf"\node[font=\scriptsize,text=soft,below] at ({x:.2f},{base}) {{{tex(label)}}};")
    pic.append(rf"\draw[rule,line width=0.8pt] (-0.6,{base}) -- ({6 * w + 0.6:.2f},{base});")
    pic.append(rf"\node[font=\scriptsize,text=soft,anchor=west] at (-1.2,-1.15) "
               rf"{{{tex(t('Activity per day (commits and events)'))}}};")
    pic.append(r"\end{tikzpicture}")
    return (rf"\begin{{frame}}{{{tex(t('The week at a glance'))}}}" + "\n\\vfill" + fit("\n".join(pic), 0.78)
            + "\\vfill\n\\end{frame}")


def tex_next(items):
    if not items:
        return (rf"\begin{{frame}}{{{tex(t('Next steps'))}}}" + "\n"     # never a brace group here: beamer would take
                + rf"\begingroup\large {tex(t('No next step recorded.'))}\endgroup" + "\n\\end{frame}")  # it as a subtitle
    label = {"me": t("You"), "ai": t("AI"), "wait": t("Waiting")}
    pic = [r"\begin{tikzpicture}"]
    for i, x in enumerate(items):
        y = -i * 1.05
        pic.append(rf"\node[fill=who{x['who']},text=white,rounded corners=3pt,minimum width=1.9cm,minimum height=0.65cm,"
                   rf"font=\small\bfseries] at (0,{y:.2f}) {{{tex(label[x['who']])}}};")
        pic.append(rf"\node[anchor=west,text width=11cm,font=\large] at (1.2,{y:.2f}) "
                   rf"{{{{\color{{accent}}\bfseries {i + 1}.}}~{tex(x['text'])}}};")
    pic.append(r"\end{tikzpicture}")
    return (rf"\begin{{frame}}{{{tex(t('Next steps'))}}}" + "\n\\vfill" + fit("\n".join(pic), 0.75) + "\\vfill\n\\end{frame}")


def render_tex(deck, with_diagrams=True):
    head = PREAMBLE.replace("<<NAME>>", tex(cut(deck["name"], 70))).replace("<<WEEK>>", tex(deck["week"]))
    cover = (r"\begin{frame}[plain]" + "\n\\vfill\n"
             + rf"{{\scriptsize\color{{soft}}{tex(t('WEEKLY PROGRESS'))} \textperiodcentered{{}} {tex(deck['week'])} "
               rf"\textperiodcentered{{}} {tex(deck['period'])}}}\par\medskip" + "\n"
             + rf"{{\color{{accent}}\huge\bfseries {tex(deck['title'])}\par}}\bigskip" + "\n"
             + rf"{{\Large {tex(deck['subtitle'])}\par}}" + "\n\\vfill\n\\end{frame}")
    ctx = deck["context"]
    frames = [cover, tex_frame(t("Context"), ctx["bullets"], ctx["diagram"], with_diagrams), tex_glance(deck["glance"])]
    frames += [tex_frame(s["title"], s["bullets"], s["diagram"], with_diagrams) for s in deck["done"]]
    frames.append(tex_next(deck["next"]))
    return head + "\n\n".join(frames) + "\n\\end{document}\n"


def compile_pdf(tex_file):
    """pdflatex twice (page numbers), in a throw-away folder. Returns (pdf path or None, error)."""
    exe = shutil.which("pdflatex")
    if not exe:
        return None, t("pdflatex not found")
    with tempfile.TemporaryDirectory(prefix="pm-deck-") as tmp:
        for _ in range(2):
            try:
                r = subprocess.run([exe, "-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape",
                                    "-output-directory", tmp, str(tex_file)], cwd=tmp, capture_output=True, text=True,
                                   errors="replace", timeout=180)
            except (OSError, subprocess.TimeoutExpired) as e:
                return None, str(e)[:300]
            if r.returncode:
                err = [x for x in r.stdout.splitlines() if x.startswith("!")]
                return None, (" ".join(err) or r.stdout[-300:])[:300]
        pdf = tex_file.with_suffix(".pdf")
        shutil.move(os.path.join(tmp, tex_file.stem + ".pdf"), pdf)
        return pdf, ""


# ───────────────────────────── HTML ─────────────────────────────
def esc(s):
    return html.escape(str(s or ""), quote=True)


def html_diagram(d):
    k = d["type"]
    if k == "flow":
        parts = []
        for i, s in enumerate(d["steps"]):
            if i:
                parts.append('<span class="arrow">→</span>')
            fresh = i in d["new"]
            parts.append(f'<div class="box{" fresh" if fresh else ""}">'
                         + (f"<i>{esc(t('NEW'))}</i>" if fresh else "") + f"{esc(s)}</div>")
        return f'<div class="flow">{"".join(parts)}</div>'
    if k == "before_after":
        def col(name, key):
            return (f'<div class="panel {key}"><b>{esc(name)}</b><ul>'
                    + "".join(f"<li>{esc(x)}</li>" for x in d[key]) + "</ul></div>")
        return f'<div class="ba">{col(t("Before"), "before")}<span class="bigarrow">→</span>{col(t("After"), "after")}</div>'
    if k == "hub":
        n, W, H = len(d["items"]), 1000, 470
        angles = [math.radians(90 + 180 / n - i * 360 / n) for i in range(n)]
        pos = [(410 * math.cos(a), -175 * math.sin(a)) for a in angles]
        svg = [f'<svg class="hub" viewBox="{-W // 2} {-H // 2} {W} {H}" role="img" aria-label="{esc(d["center"])}">']
        svg += [f'<line x1="0" y1="0" x2="{x:.0f}" y2="{y:.0f}"/>' for x, y in pos]
        svg.append(f'<rect class="c" x="-115" y="-30" width="230" height="60" rx="8"/>'
                   f'<text class="c" y="7">{esc(d["center"])}</text>')
        for (x, y), s in zip(pos, d["items"]):
            svg.append(f'<rect x="{x - 115:.0f}" y="{y - 28:.0f}" width="230" height="56" rx="8"/>'
                       f'<text x="{x:.0f}" y="{y + 7:.0f}">{esc(s)}</text>')
        return "".join(svg) + "</svg>"
    if k == "bars":
        return '<div class="bars">' + "".join(
            f'<div class="bar"><span>{esc(x["label"])}</span><div><i style="width:{x["value"]}%"></i></div>'
            f'<b>{x["value"]} %</b></div>' for x in d["items"]) + "</div>"
    return '<div class="tiles">' + "".join(f'<div><b>{esc(x["value"])}</b><span>{esc(x["label"])}</span></div>'
                                           for x in d["items"]) + "</div>"


def html_frame(title, bullets, d):
    ul = (f'<ul class="{"" if d else "big"}">' + "".join(f"<li>{esc(b)}</li>" for b in bullets) + "</ul>") if bullets else ""
    return f'<section class="s"><h2>{esc(title)}</h2>{ul}{html_diagram(d) if d else ""}</section>'


def render_html(deck):
    g = deck["glance"]
    top = max(1, max(c for _, c in g["days"]))
    label = {"me": t("You"), "ai": t("AI"), "wait": t("Waiting")}
    body = [f'<section class="s cover"><p class="over">{esc(t("WEEKLY PROGRESS"))} · {esc(deck["week"])} · '
            f'{esc(deck["period"])}</p><h1>{esc(deck["title"])}</h1><p class="sub">{esc(deck["subtitle"])}</p></section>',
            html_frame(t("Context"), deck["context"]["bullets"], deck["context"]["diagram"]),
            f'<section class="s"><h2>{esc(t("The week at a glance"))}</h2><div class="tiles">'
            + "".join(f"<div><b>{esc(v)}</b><span>{esc(k)}</span></div>" for v, k in g["tiles"])
            + f'</div><p class="note">{esc(t("Activity per day (commits and events)"))}</p><div class="days">'
            + "".join(f'<div><b>{c or ""}</b><i style="height:{100 * c / top:.0f}%"></i><span>{esc(d)}</span></div>'
                      for d, c in g["days"]) + "</div></section>"]
    body += [html_frame(s["title"], s["bullets"], s["diagram"]) for s in deck["done"]]
    body.append(f'<section class="s"><h2>{esc(t("Next steps"))}</h2><ol class="next">'
                + ("".join(f'<li><span class="who {x["who"]}">{esc(label[x["who"]])}</span>{esc(x["text"])}</li>'
                           for x in deck["next"]) or f"<li>{esc(t('No next step recorded.'))}</li>") + "</ol></section>")
    return (HTML.replace("{{LANG}}", lang()).replace("{{TITLE}}", esc(f"{deck['name']} — {deck['week']}"))
            .replace("{{FOOT}}", esc(f"{cut(deck['name'], 70)} · {deck['week']}"))
            .replace("{{PREV}}", esc(t("Previous slide"))).replace("{{NEXT}}", esc(t("Next slide")))
            .replace("{{SLIDES}}", "\n".join(body)))


# ───────────────────────────── one deck, all decks ─────────────────────────────
def make_deck(p, a, week, start, end, attempt=ATTEMPTS):
    """Writes <id>.tex, <id>.pdf and <id>.html. Returns a summary; "error" without files if the AI failed and
    another attempt is left, "latex_error" if pdflatex refused even the deck without diagrams."""
    out, err, _ = pm.llm(PROMPT.format(name=p.name, user=pm.user(), language=LANGUAGES[lang()], max_done=MAX_DONE,
                                       start=start, end=end, facts=facts_text(p, a)),
                         pm.cfg().get("model_weekly", "sonnet"), SCHEMA)
    content = clean(pm.parse_json(out), p)
    if content is None:
        if attempt < ATTEMPTS:
            return {"project": p.id, "name": p.name, "error": err or t("unreadable answer")}
        content = fallback(p, a)
    deck = {**content, "name": p.name, "week": week, "period": f"{start:%d/%m} – {end:%d/%m}",
            "glance": glance(p, a, start, end)}
    d = folder(week)
    d.mkdir(parents=True, exist_ok=True)
    pm.write_atomic(d / f"{p.id}.html", render_html(deck))
    f = d / f"{p.id}.tex"
    pdf, perr = None, ""
    for diagrams in (True, False):          # a diagram that does not compile must not cost the whole deck
        pm.write_atomic(f, render_tex(deck, diagrams))
        pdf, perr = compile_pdf(f)
        if pdf:
            break
    return {"project": p.id, "name": p.name, "title": deck["title"], "subtitle": deck["subtitle"],
            "pages": 4 + len(deck["done"]), "drive": on_drive(p), "ai": content["ai"],
            "pdf": str(pdf) if pdf else None, **({"latex_error": perr} if not pdf else {})}


def upload(week, decks):
    """The decks of projects allowed on Drive go to `slides_drive`/<week>/. Returns (folder url or "", error)."""
    remote = str(pm.cfg().get("slides_drive") or "").rstrip("/")
    files = [f"{x['project']}.{ext}" for x in decks if x.get("drive") for ext in ("pdf", "tex", "html")
             if (folder(week) / f"{x['project']}.{ext}").exists()]
    if not remote or not files:
        return "", ""
    if not shutil.which("rclone"):
        return "", t("rclone not found")
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as lst:
        lst.write("\n".join(files) + "\n")
    try:
        r = subprocess.run(["rclone", "copy", str(folder(week)), f"{remote}/{week}", "--files-from-raw", lst.name],
                           capture_output=True, text=True, errors="replace", timeout=600)
        if r.returncode:
            return "", " ".join(r.stderr.split())[-300:]
        info = subprocess.run(["rclone", "lsjson", "--dirs-only", remote], capture_output=True, text=True,
                              errors="replace", timeout=120)          # the folder's ID shows in its parent's listing
        with contextlib.suppress(ValueError, AttributeError, TypeError):
            fid = next((x.get("ID") for x in json.loads(info.stdout) if x.get("Name") == week), None)
            if fid:
                return f"https://drive.google.com/drive/folders/{fid}", ""
        return f"{remote}/{week}", ""
    except (OSError, subprocess.TimeoutExpired) as e:
        return "", str(e)[:300]
    finally:
        os.unlink(lst.name)


def generate(auto=False, now=None, wanted_week=None, only=None, drive=True):
    """Every deck of the week. Automatic: a project whose AI failed is retried at the next pass (raw facts at the
    last attempt); the week is complete, and announced, once every deck exists and the upload went through.
    `only` (one project, by hand) makes its deck and uploads it without touching the week's state."""
    week, start, end = week_of(now, wanted_week)
    runs = agent_runs(start, end)
    todo = []
    for p in pm.ranked():
        if p.meta.get("status") == "done" or (only and p.id != only):
            continue
        a = activity(p, start, end, runs)
        if a:
            todo.append((p, a))
    prev = read() if read().get("week") == week and not only else {}
    attempt = int(prev.get("attempt", 0)) + 1 if auto else ATTEMPTS
    kept = {x["project"]: x for x in prev.get("decks", []) if x.get("pdf")} if auto else {}
    with cf.ThreadPoolExecutor(WORKERS) as ex:
        new = {x["project"]: x for x in ex.map(lambda pa: make_deck(*pa, week, start, end, attempt),
                                               [pa for pa in todo if pa[0].id not in kept])}
    decks = [kept.get(p.id) or new[p.id] for p, _ in todo]
    ok = [x for x in decks if x.get("pdf")]
    url, err = upload(week, ok) if drive else ("", "")
    complete = len(ok) == len(decks) and not err
    state = {"week": week, "start": start.isoformat(), "end_day": end.isoformat(), "folder": str(folder(week)),
             "decks": decks, "url": url, "upload_error": err, "attempt": attempt, "complete": complete,
             "drive": bool(drive and pm.cfg().get("slides_drive")), "end": prev.get("end")}
    if not complete:
        pm.emit("slides_failed", None, week=week, msg=(err or "; ".join(
            f"{x['name']}: {x.get('error') or x.get('latex_error')}" for x in decks if not x.get("pdf")))[:300])
    elif decks:
        notify_desktop(state)
    if only:
        return state
    if complete:
        state["end"] = time.time()
        folder(week).mkdir(parents=True, exist_ok=True)
        pm.jsave(folder(week) / "index.json", state)
        pm.emit("slides", None, week=week, decks=len(decks), url=url)
    pm.jsave(STATE, state)
    return state


def notify_desktop(state):
    if not (pm.cfg()["notifications"] and shutil.which("notify-send")):
        return
    where = t("on Google Drive") if state.get("url") else t("on this computer")
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(["notify-send", "-a", "ProjectManager", "--",
                        t("{n} deck(s) of week {w} {where}", n=len(state["decks"]), w=state["week"], where=where),
                        ", ".join(x["name"] for x in state["decks"])[:200]],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)


def read():
    return pm.jload(STATE, {})


def cli(a):
    if "--show" in a or "--voir" in a:
        print(read().get("folder") or t("No deck yet. `pm slides` makes them."))
        return
    wanted = a[a.index("--week") + 1] if "--week" in a and a.index("--week") + 1 < len(a) else None
    only = next((x for x in a if not x.startswith("--") and x != wanted), None)
    s = generate(wanted_week=wanted, only=pm.get_project(only).id if only else None, drive="--no-drive" not in a)
    if not s["decks"]:
        print(t("No project moved in week {w}.", w=s["week"]))
    for x in s["decks"]:
        print(f"{'✓' if x.get('pdf') else '✗'} {x['name']}: "
              + (x.get("pdf") or x.get("error") or x.get("latex_error") or "")
              + ("" if x.get("drive") or not s["drive"] else f"  ({t('stays on this computer')})"))
    if s.get("url"):
        print(t("On Drive: {u}", u=s["url"]))
    if s.get("upload_error"):
        print(t("Upload failed: {e}", e=s["upload_error"]))


HTML = """<!DOCTYPE html>
<html lang="{{LANG}}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{TITLE}}</title>
<style>
:root{--bg:#f6f4ef;--ink:#1d2321;--soft:#5d6662;--accent:#2f6f5e;--line:#dcd8cf;--card:#fff;--fresh:#c9732e;
--me:#2f6f5e;--ai:#3b5ba5;--wait:#8a6d1e}
@media (prefers-color-scheme:dark){:root{--bg:#161a19;--ink:#e8ebe9;--soft:#a3aca8;--accent:#7cc4ad;--line:#2c3331;
--card:#1f2524;--fresh:#e39a5c}}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);
font:clamp(14px,1.5vw,21px)/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
.s{display:none;height:100vh;padding:6vh 7vw 9vh;flex-direction:column;justify-content:center;gap:4vh}.s.on{display:flex}
h1{font-size:2.6em;line-height:1.1;margin:0;color:var(--accent);max-width:24ch}h2{font-size:1.8em;margin:0;color:var(--accent)}
.over{text-transform:uppercase;letter-spacing:.12em;font-size:.75em;color:var(--soft);margin:0}
.sub{font-size:1.3em;margin:0;max-width:50ch}.note{color:var(--soft);font-size:.75em;margin:0}
ul{margin:0;padding-left:1.2em}ul.big{font-size:1.25em}li{margin:.4em 0}li::marker{color:var(--accent)}
.flow{display:flex;align-items:center;justify-content:center;gap:.8em;flex-wrap:wrap}
.box{position:relative;background:var(--card);border:2px solid var(--accent);border-radius:8px;padding:.8em 1em;
min-width:8em;max-width:11em;text-align:center}
.box.fresh{border-color:var(--fresh)}.box i{position:absolute;top:-1.5em;left:0;right:0;font:700 .6em system-ui;color:var(--fresh)}
.arrow{font-size:1.8em;color:var(--soft)}.bigarrow{font-size:3em;color:var(--accent)}
.ba{display:flex;align-items:center;justify-content:center;gap:1.5em}
.panel{background:var(--card);border:2px solid var(--line);border-radius:10px;padding:1em 1.4em;min-width:14em;max-width:22em}
.panel.after{border-color:var(--accent)}.panel b{color:var(--soft)}.panel.after b{color:var(--accent)}
.hub{width:100%;max-height:55vh}.hub line{stroke:var(--soft);stroke-width:2}.hub rect{fill:var(--card);stroke:var(--accent);
stroke-width:2}.hub rect.c{fill:var(--accent)}.hub text{text-anchor:middle;font-size:22px;fill:var(--ink)}
.hub text.c{fill:#fff;font-weight:700}
.bars{display:grid;gap:.7em}.bar{display:grid;grid-template-columns:16em 1fr 4em;align-items:center;gap:1em}
.bar span{text-align:right}.bar div{height:1em;background:var(--line);border-radius:4px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--accent)}
.tiles{display:flex;gap:1em;flex-wrap:wrap;justify-content:center}.tiles div{background:var(--card);border:1px solid var(--line);
border-radius:12px;padding:.8em 1.2em;min-width:8em;text-align:center}.tiles b{display:block;font-size:2em;color:var(--accent);
font-variant-numeric:tabular-nums}.tiles span{color:var(--soft);font-size:.8em}
.days{display:flex;gap:1.5em;align-items:flex-end;justify-content:center;height:24vh;border-bottom:2px solid var(--line);
margin-bottom:2em}
.days div{display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;width:3em;position:relative}
.days i{display:block;width:100%;background:var(--accent);border-radius:3px 3px 0 0}.days b{font-size:.8em}
.days span{position:absolute;bottom:-1.6em;font-size:.7em;color:var(--soft);white-space:nowrap}
ol.next{list-style:none;padding:0;margin:0;display:grid;gap:.8em;font-size:1.2em}ol.next li{display:flex;gap:1em;align-items:center}
.who{color:#fff;border-radius:6px;padding:.15em .6em;font-size:.7em;font-weight:700;min-width:6em;text-align:center}
.who.me{background:var(--me)}.who.ai{background:var(--ai)}.who.wait{background:var(--wait)}
footer{position:fixed;bottom:2vh;left:3vw;right:3vw;display:flex;justify-content:space-between;color:var(--soft);
font-size:.7em;user-select:none}
footer button{background:none;border:1px solid var(--line);color:inherit;border-radius:8px;padding:.2em .7em;cursor:pointer;font:inherit}
@media print{.s{display:flex!important;page-break-after:always;height:100vh}footer{display:none}}
</style></head><body>
{{SLIDES}}
<footer><span>{{FOOT}}</span><span><button id="p" aria-label="{{PREV}}">←</button> <span id="n"></span>
<button id="x" aria-label="{{NEXT}}">→</button></span></footer>
<script>
const S=[...document.querySelectorAll('.s')];let i=Math.min(S.length-1,Math.max(0,(+location.hash.slice(1)||1)-1));
function go(k){i=Math.max(0,Math.min(S.length-1,k));S.forEach((s,j)=>s.classList.toggle('on',j===i));
document.getElementById('n').textContent=(i+1)+' / '+S.length;history.replaceState(null,'','#'+(i+1))}
addEventListener('keydown',e=>{if(['ArrowRight','PageDown',' '].includes(e.key))go(i+1);if(['ArrowLeft','PageUp'].includes(e.key))go(i-1)});
document.getElementById('p').onclick=()=>go(i-1);document.getElementById('x').onclick=()=>go(i+1);go(i);
</script></body></html>
"""
