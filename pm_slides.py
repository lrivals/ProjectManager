"""Slides of the week's progress: every Sunday evening, an HTML slideshow in `slides/YYYY-Www.html`.

The figures are counted without AI (timeline, agents, steps). The AI (Sonnet) only writes the slides' text, from
these facts. Without AI, the slideshow comes out anyway, with the raw facts.
"""
import datetime as dt
import html
import time

import pm
import pm_tracking
from pm_i18n import LANGUAGES, lang, t

SLIDES = pm.HOME / "slides"
STATE = pm.STATE / "slides.json"

PROMPT = """You prepare the slides of {user}'s weekly progress (week {week}, from {start} to {end}).
{user} reads them on Sunday evening to see in five minutes what moved, what Claude did alone, and what is waiting.

Rules:
- Write in {language}, short sentences, no invention: only write what the facts below say.
- 6 to 10 slides. Order: overview; one slide per project that moved (the most important first, 6 at most; group the
  small ones on an "Also this week" slide); "What Claude did alone" (projects in full autonomy: decisions taken,
  commits, merges); "What is waiting for you" (decisions and actions left to {user}); "Next week".
- 2 to 5 bullets per slide, 20 words at most each. One bullet = one fact or one action, not a comment.
- If a project did nothing, do not invent it: it goes into "stalled" in the overview.
- `figure` (optional): a key number of the slide taken from the facts (e.g. "932 tests", "65 %"), with `caption`.

Answer only with this JSON (keep the keys in English):
{{"title": "...", "subtitle": "one sentence that sums up the week",
  "slides": [{{"title": "...", "project": "project id or null", "bullets": ["..."], "figure": "...", "caption": "..."}}]}}

FACTS
{facts}
"""


def autonomy_label(v):
    return {"full": t("full autonomy"), "collaborative": t("collaborative"), "manual": t("you keep control")}.get(
        v, t("not set"))


def week_of(now=None, wanted=None):
    """("2026-W51", monday, sunday) of the week of `now`, or of the named week (catch-up on Monday)."""
    if wanted:
        year, num = wanted.replace("-S", "-W").split("-W")
        monday = dt.date.fromisocalendar(int(year), int(num), 1)
        return wanted.replace("-S", "-W"), monday, monday + dt.timedelta(days=6)
    now = now or pm.now()
    monday = (now - dt.timedelta(days=now.weekday())).date()
    return now.strftime("%G-W%V"), monday, monday + dt.timedelta(days=6)


def path(week):
    return SLIDES / f"{week.replace('-S', '-W')}.html"


def facts(start, end):
    """What happened between start and end (dates), project by project, plus the agents. Returns (text, stats)."""
    d0, d1 = start.isoformat(), end.isoformat()
    blocks, stats = [], {"milestones": 0, "decisions": 0, "agents": 0, "cost": 0.0, "active": 0, "stalled": []}
    try:
        import pm_agents
        label = pm_agents.status_label
        runs = [r for r in pm_agents.all_runs()
                if d0 <= dt.date.fromtimestamp(float(r.get("created") or 0)).isoformat() <= d1]
    except Exception:
        label, runs = str, []
    for p in pm.ranked():
        if p.meta.get("status") == "done":
            continue
        ev = [e for e in p.timeline() if d0 <= e["date"] <= d1]
        rp = [r for r in runs if r.get("project") == p.id]
        if not ev and not rp:
            stats["stalled"].append(p.name)
            continue
        stats["active"] += 1
        stats["milestones"] += sum(e["type"] == "MILESTONE" for e in ev)
        stats["decisions"] += sum(e["type"] == "DECISION" for e in ev)
        for_you = [e["title"] for e in pm_tracking.steps(p) if not e["done"] and e["who"] == "me"]
        lines = [f"## {p.name} (id {p.id}) — {p.meta.get('status')}, {p.progress()} %, "
                 f"autonomy: {autonomy_label(p.meta.get('autonomy', ''))}"]
        lines += [f"- {e['date']} {e['type']} {e['text']}" for e in ev[-14:]]
        for r in rp[:6]:
            msg = " ".join(str(r.get("message") or "").split())[:220]
            lines.append(f"- agent ({label(r['status'])}): {r['mission'][:140]}" + (f" → {msg}" if msg else ""))
        state = p.sections.get("state", "").strip()
        if state:
            lines.append("Current state:\n" + state[:900])
        if for_you:
            lines.append("Left to the user: " + " ; ".join(for_you[:5])[:500])
        blocks.append("\n".join(lines))
    stats["agents"] = len(runs)
    stats["cost"] = round(sum(float(r.get("cost") or 0) for r in runs), 2)
    txt = "\n\n".join(blocks) or "(no activity recorded this week)"
    if stats["stalled"]:
        txt += "\n\nStalled this week: " + ", ".join(stats["stalled"])
    if pm.PRIORITIES.exists():
        txt += "\n\nCurrent priorities:\n" + pm.PRIORITIES.read_text(encoding="utf-8")[:1500]
    return txt, stats


def fallback(week, txt):
    """Slideshow without AI: the raw facts of the timeline, project by project."""
    slides = []
    for block in txt.split("\n\n"):
        if not block.startswith("## "):
            continue
        head, *rest = block[3:].splitlines()
        bullets = [x[2:] for x in rest if x.startswith("- ")][-5:]
        if bullets:
            slides.append({"title": head.split(" (id ")[0], "bullets": bullets})
    return {"title": t("Week {week}", week=week), "subtitle": t("AI unavailable: raw facts of the timeline"),
            "slides": slides}


def render(week, start, end, stats, d):
    def esc(s):
        return html.escape(str(s or ""), quote=True)
    kpis = ((t("active projects"), stats["active"]), (t("milestones"), stats["milestones"]),
            (t("decisions"), stats["decisions"]), (t("agents launched"), stats["agents"]),
            (t("agent cost (API eq.)"), f"{stats['cost']:.2f} $"))
    body = [f'<section class="s cover"><p class="over">{esc(t("Weekly progress"))} · {esc(week)}</p>'
            f'<h1>{esc(d.get("title"))}</h1><p class="sub">{esc(d.get("subtitle"))}</p><div class="kpis">'
            + "".join(f"<div><b>{esc(v)}</b><span>{esc(k)}</span></div>" for k, v in kpis)
            + f'</div><p class="date">{esc(t("from {a} to {b}", a=start.isoformat(), b=end.isoformat()))}</p></section>']
    for s in d.get("slides", [])[:14]:
        if not isinstance(s, dict):
            continue
        figure = (f'<div class="figure"><b>{esc(s["figure"])}</b><span>{esc(s.get("caption"))}</span></div>'
                  if s.get("figure") else "")
        body.append(f'<section class="s"><h2>{esc(s.get("title"))}</h2><div class="body"><ul>'
                    + "".join(f"<li>{esc(b)}</li>" for b in (s.get("bullets") or [])[:6])
                    + f"</ul>{figure}</div></section>")
    return (TEMPLATE.replace("{{LANG}}", lang()).replace("{{TITLE}}", esc(t("Week {week}", week=week)))
            .replace("{{PREV}}", esc(t("Previous slide"))).replace("{{NEXT}}", esc(t("Next slide")))
            .replace("{{SLIDES}}", "\n".join(body)))


def generate(auto=False, now=None, wanted_week=None):
    """Write the week's slideshow. `auto`: writes nothing if the AI fails (the scan will try again)."""
    week, start, end = week_of(now, wanted_week)
    txt, stats = facts(start, end)
    out, err, _ = pm.llm(PROMPT.format(user=pm.user(), language=LANGUAGES[lang()], week=week, start=start, end=end,
                                       facts=txt[:24000]), pm.cfg().get("model_weekly", "sonnet"))
    d = pm.parse_json(out)
    if not (isinstance(d, dict) and isinstance(d.get("slides"), list)):
        if auto:
            pm.emit("slides_failed", None, msg=(err or t("unreadable answer"))[:300])
            return None
        d = fallback(week, txt)
    SLIDES.mkdir(exist_ok=True)
    f = path(week)
    f.write_text(render(week, start, end, stats, d), encoding="utf-8")
    summary = [{"title": str(s.get("title", "")), "project": s.get("project"), "bullets": (s.get("bullets") or [])[:3]}
               for s in d["slides"] if isinstance(s, dict)]
    pm.jsave(STATE, {"week": week, "file": str(f), "end": time.time(), "title": str(d.get("title", "")),
                     "subtitle": str(d.get("subtitle", "")), "slides": summary})
    pm.emit("slides", None, week=week)
    return f


def read():
    return pm.jload(STATE, {})


def cli(a):
    if a and a[0] in ("--show", "--voir"):
        print(read().get("file") or t("No slideshow yet. `pm slides` makes one."))
        return
    print(generate())


TEMPLATE = """<!DOCTYPE html>
<html lang="{{LANG}}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{TITLE}}</title>
<style>
:root{--bg:#f6f4ef;--ink:#1d2321;--soft:#5d6662;--accent:#2f6f5e;--line:#dcd8cf;--card:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#161a19;--ink:#e8ebe9;--soft:#a3aca8;--accent:#7cc4ad;--line:#2c3331;--card:#1f2524}}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);
font:clamp(15px,1.6vw,22px)/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
.s{display:none;height:100vh;padding:7vh 8vw;flex-direction:column;justify-content:center;gap:3vh}
.s.on{display:flex}
h1{font-size:2.6em;line-height:1.1;margin:0;max-width:22ch}h2{font-size:1.9em;margin:0;color:var(--accent)}
.over{text-transform:uppercase;letter-spacing:.12em;font-size:.75em;color:var(--soft);margin:0}
.sub{font-size:1.2em;color:var(--soft);margin:0;max-width:50ch}.date{color:var(--soft);font-size:.8em;margin:0}
.kpis{display:flex;gap:1.2em;flex-wrap:wrap}.kpis div{background:var(--card);border:1px solid var(--line);
border-radius:12px;padding:.7em 1.1em;min-width:7.5em}.kpis b{display:block;font-size:1.8em;font-variant-numeric:tabular-nums}
.kpis span{color:var(--soft);font-size:.75em}
.body{display:flex;gap:5vw;align-items:center}ul{margin:0;padding-left:1.1em;flex:1}li{margin:.45em 0;max-width:46ch}
li::marker{color:var(--accent)}
.figure{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:1.2em 1.6em;text-align:center;min-width:9em}
.figure b{display:block;font-size:2.4em;color:var(--accent);font-variant-numeric:tabular-nums}.figure span{color:var(--soft);font-size:.8em}
nav{position:fixed;bottom:2vh;right:3vw;color:var(--soft);font-size:.75em;user-select:none}
nav button{background:none;border:1px solid var(--line);color:inherit;border-radius:8px;padding:.2em .7em;cursor:pointer;font:inherit}
@media print{.s{display:flex!important;page-break-after:always;height:100vh}nav{display:none}}
</style></head><body>
{{SLIDES}}
<nav><button id="p" aria-label="{{PREV}}">←</button> <span id="n"></span> <button id="x" aria-label="{{NEXT}}">→</button></nav>
<script>
const S=[...document.querySelectorAll('.s')];let i=Math.min(S.length-1,Math.max(0,(+location.hash.slice(1)||1)-1));
function go(k){i=Math.max(0,Math.min(S.length-1,k));S.forEach((s,j)=>s.classList.toggle('on',j===i));
document.getElementById('n').textContent=(i+1)+' / '+S.length;history.replaceState(null,'','#'+(i+1))}
addEventListener('keydown',e=>{if(['ArrowRight','PageDown',' '].includes(e.key))go(i+1);if(['ArrowLeft','PageUp'].includes(e.key))go(i-1)});
document.getElementById('p').onclick=()=>go(i-1);document.getElementById('x').onclick=()=>go(i+1);go(i);
</script></body></html>
"""
