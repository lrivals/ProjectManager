"""Pace of the autonomous agents: use the weekly quota without depriving the user.

Rule: at most `explore_quota` of the weekly quota until `pace_release` hours before the reset announced by the API,
then everything that is left (for instance 6 h: Friday 2 pm for a reset on Friday 8 pm).

At each scan (20 min), if a folder of a project in "full" autonomy has no agent, and if the quota allows it, an agent
resumes the work there. One launch per pass at most: the quota is measured again in between.
"""
import json
import os
import subprocess
import time
from pathlib import Path

import pm
import pm_agents as ag
import pm_tracking
from pm_i18n import t

STATE = pm.STATE / "pace.json"
FOCUS = pm.STATE / "focus"
NOTHING = ("NOTHING TO DO", "RIEN À FAIRE")
DEFAULTS = {"pace_auto": True, "explore_quota": 0.70, "pace_release": 6, "pace_5h": 0.85, "pace_push": False}

MISSION = """Autonomous work on this project: {user} gave you full autonomy (see CLAUDE.local.md). You decide alone. \
For this project, {user} allows commits and local merges{push} (never force-push, rewrite published history, delete an \
unmerged branch or data, or bypass hooks).

Resume where the work stopped: `git status`, `git log --all --oneline -20`, open PRs (`gh pr list`), the repository's \
tracking documents. First finish what is started (unmerged branch, red CI, PR to merge), then choose the most useful \
next step that can be done without {user}: no hardware, no sudo, no key or account to create. Carry it through with \
its tests, then commit{push_short}.

Heavy computations (training, benchmark: more than ~10 minutes or more than 4 threads) go through `pm job add` as CLAUDE.local.md explains, never run directly; do not wait for them.

If nothing useful can be done without {user}, do not invent work: write “{nothing}” and why in your final message.
{focus}
Open steps of the project card:
{steps}
"""


def cfg(k):
    return pm.cfg().get(k, DEFAULTS[k])


# ─────────────────────────── quota ───────────────────────────
def read_quota():
    return pm.jload(ag.QUOTA, {}) or {}


def measure(force=False):
    """Re-read the quota with a tiny Haiku call if the measure is older than 15 min. Returns it (may be {})."""
    q = read_quota()
    if not force and time.time() - q.get("ts", 0) < 15 * 60:
        return q
    cmd = [ag.claude_bin(), "-p", "--model", "haiku", "--output-format", "stream-json", "--verbose", "--safe-mode",
           "--strict-mcp-config", "--tools", "", "--no-session-persistence"]
    try:
        r = subprocess.run(cmd, input="Answer ok", capture_output=True, text=True, timeout=120,
                           env=dict(os.environ, PM_INTERNAL="1"), cwd=str(pm.HOME))
    except (OSError, subprocess.TimeoutExpired):
        return q
    for line in reversed(r.stdout.splitlines()):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("type") == "rate_limit_event":
            q = {"ts": time.time(), **((e.get("rate_limit_info") or {}).get("unifiedWindows") or {})}
            pm.jsave(ag.QUOTA, q)
            break
    return q


def ceiling(q=None, now_ts=None):
    """Share of the weekly quota allowed right now to automation."""
    now_ts = now_ts or time.time()
    reset = ((q if q is not None else read_quota()).get("seven_day") or {}).get("resetsAt", 0)
    if reset > now_ts and reset - now_ts <= cfg("pace_release") * 3600:
        return 1.0
    return cfg("explore_quota")          # the same ceiling for exploration, slides, review and agents


def margin(q=None, now_ts=None):
    """(True/False, reason). Without a valid measure: False, nothing is launched blind."""
    now_ts = now_ts or time.time()
    q = q if q is not None else read_quota()
    s, h = q.get("seven_day") or {}, q.get("five_hour") or {}
    if "utilization" not in s:
        return False, t("quota never measured")
    week = s["utilization"] if s.get("resetsAt", 0) > now_ts else 0.0
    five = h.get("utilization", 0) if h.get("resetsAt", 0) > now_ts else 0.0
    if week >= ceiling(q, now_ts):
        return False, t("weekly quota at {w} (ceiling {c})", w=f"{week:.0%}", c=f"{ceiling(q, now_ts):.0%}")
    if five >= cfg("pace_5h"):
        return False, t("5-hour window at {f}", f=f"{five:.0%}")
    return True, t("weekly {w} / {c}, 5 h {f}", w=f"{week:.0%}", c=f"{ceiling(q, now_ts):.0%}", f=f"{five:.0%}")


# ─────────────────────────── folders ───────────────────────────
def folders(p):
    """The project's git repositories where an agent may work (neither a worktrees folder nor archives)."""
    return [d for d in p.paths() if d.is_dir() and ag.is_git(d)
            and not any(x in d.name.lower() for x in ("worktrees", "archives"))]


def free_projects():
    return [p for p in pm.all_projects()
            if p.meta.get("autonomy") == "full" and p.meta.get("status") not in ("done", "paused")]


def free(folder, runs, state, now_ts):
    """Can the folder receive an agent? (True/False, reason)"""
    here = sorted((r for r in runs if r["folder"] == str(folder) and not r.get("worktree")), key=lambda r: r["created"])
    if any(r["status"] in ("running", "queued") for r in here):
        return False, t("agent running")
    if here and here[-1]["status"] in ("question", "blocked"):
        return False, t("the last agent is waiting for you")
    e = state.get(str(folder), {})
    if now_ts < e.get("paused_until", 0):
        return False, t("nothing to do recently")
    if here and here[-1]["status"] in ("failed", "interrupted") and now_ts - float(here[-1].get("end") or 0) < 3 * 3600:
        return False, t("recent failure")
    return True, ""


def review(runs, state, now_ts):
    """Pause for 24 h a folder whose last two autonomous agents had nothing to do."""
    for e in state.values():
        mine = sorted((r for r in runs if r["id"] in e.get("runs", []) and r["status"] not in ("running", "queued")),
                      key=lambda r: r["created"])
        if len(mine) >= 2 and all(any(x in str(r.get("message") or "").upper() for x in NOTHING) for r in mine[-2:]) \
                and e.get("seen_nothing") != mine[-1]["id"]:
            e["paused_until"], e["seen_nothing"] = now_ts + 24 * 3600, mine[-1]["id"]


def mission(p, folder):
    f = FOCUS / f"focus-{p.id}-{Path(folder).name}.md"
    focus = ("\nDirection set for this folder:\n" + f.read_text(encoding="utf-8").strip() + "\n") if f.exists() else ""
    opened = [e["raw"] for e in pm_tracking.steps(p) if not e["done"] and e["who"] != "wait"]
    push = cfg("pace_push")
    return MISSION.format(user=pm.user(), nothing=NOTHING[0], focus=focus,
                          push=", and pushing branches and the main branch" if push else "; do not push",
                          push_short=", push" if push else "",
                          steps="\n".join(f"- {x}" for x in opened[:15]) or "(none)")


# ─────────────────────────── loop ───────────────────────────
def step(now_ts=None, say=lambda m: None):
    """One pass: at most one agent launched. Returns the launched identifier, or None."""
    if not cfg("pace_auto"):
        return None
    now_ts = now_ts or time.time()
    with pm.lock("pace", blocking=False) as ok:
        if not ok:
            return None
        state, runs = pm.jload(STATE, {}), ag.all_runs()
        review(runs, state, now_ts)
        cands = [(p, d) for p in free_projects() for d in folders(p) if free(d, runs, state, now_ts)[0]]
        if not cands or sum(r["status"] == "running" for r in runs) >= pm.cfg()["agent_max"]:
            pm.jsave(STATE, state)
            return None
        ok_q, reason = margin(measure(), now_ts)
        if not ok_q:
            say(t("pace: nothing launched, {r}", r=reason))
            pm.jsave(STATE, state)
            return None
        p, d = min(cands, key=lambda c: state.get(str(c[1]), {}).get("last", 0))  # the least served first
        try:
            r = ag.launch(p, mission(p, d), folder=str(d))
        except ag.Refused as x:
            say(t("pace: {x}", x=x))
            pm.jsave(STATE, state)
            return None
        e = state.setdefault(str(d), {})
        e["last"], e["runs"] = now_ts, (e.get("runs", []) + [r["id"]])[-10:]
        pm.jsave(STATE, state)
        pm.emit("pace", p.id, run=r["id"], folder=str(d), quota=reason)
        say(t("pace: agent {id} launched in {d} ({r})", id=r["id"], d=d, r=reason))
        return r["id"]


def status_text():
    q = read_quota()
    ok, reason = margin(q)
    lines = [t("Quota: {r} — {s}", r=reason, s=t("launch possible") if ok else t("paused")),
             t("Current ceiling: {c} ({q} until {h} h before the weekly reset, then 100 %)",
               c=f"{ceiling(q):.0%}", q=f"{cfg('explore_quota'):.0%}", h=cfg("pace_release"))]
    runs, state, now_ts = ag.all_runs(), pm.jload(STATE, {}), time.time()
    for p in free_projects():
        for d in folders(p):
            avail, why = free(d, runs, state, now_ts)
            lines.append(f"  {p.id} · {d.name}: {t('free') if avail else why}")
    return "\n".join(lines)


def cli(a):
    if a and a[0] in ("--now", "--maintenant"):
        print(step(say=print) or t("Nothing launched."))
    else:
        print(status_text())
