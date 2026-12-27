"""Factory: new projects started by agents when the others are done and the week's quota is being left unused.

`factory.md` in the data folder is the list to draw from, in order of priority; what precedes the first project is
passed on to every agent as rules:

    Rules for every project…

    ## my-project | Its readable name
    What it should answer, how to measure it, where data may come from.

At the end of a scan (see `pm_pace.step`), if no project in full autonomy can receive an agent and the weekly quota is
late by `factory_behind`, an agent creates `factory_dir`/my-project, builds a prototype there in at most MAX_PASSES
launches, and writes docs/dossier.md: results, datasets to fetch, trainings to run. Then it waits for the user, who
promotes the project (it gets its own card) or drops it (nothing is deleted). One project is built at a time, and no
new one starts while MAX_WAITING of them wait for a decision.
"""
import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

import pm
import pm_agents as ag
import pm_pace as pace
from pm_i18n import canon, t

STATE = pm.STATE / "factory.json"
LIST = pm.HOME / "factory.md"
CARD = "factory"
DOSSIER = "docs/dossier.md"
READY = "DOSSIER READY"
MAX_PASSES, MAX_WAITING = 6, 3
HEAD = re.compile(r"^##[ \t]+([a-z0-9][a-z0-9-]*)[ \t]*\|[ \t]*(.+?)[ \t]*$", re.M)
WEEK = 7 * 24 * 3600

MISSION = """Factory project “{title}” (`{slug}`), pass {n} of {max} at most. {user}'s other projects have nothing to \
do without them, so you build this one from an idea to a prototype and a dossier; {user} then decides whether it \
becomes a real project. You work alone, in this folder, which has its own local git repository.

The idea:
{idea}

How to proceed
- First pass: README.md and docs/plan.md (question, measure of success, simple baseline, what already exists, tasks), \
and what the rules below ask for.
- Next passes: read docs/plan.md, `git log` and the tests, then carry one task at a time through with its tests, on \
synthetic data or a small sample. Measure against the simple baseline, and report the figures as they are.
- Last step, as soon as the prototype can answer whether the idea is worth it, and at pass {max} at the latest: \
{dossier}, one page in plain words. Measured results; continue or stop, and why; datasets to fetch (link, licence, access, \
size, where they would fit); trainings to run (command, estimated duration, this computer or Colab); risks. \
Concluding that the idea is not worth it is a good result. Commit it, then write “{ready}” in your final message.

Limits
- Allowed: local commits in this folder. Forbidden: pushing, creating an online repository, publishing, sending \
anything, accounts, keys, purchases, sudo.
- At most 200 MB downloaded for the whole project, from official sources whose licence allows it. Larger datasets \
are proposed in the dossier, never fetched. No long training: propose it in the dossier.
- Ideas may come from other people's repositories, their code only if its licence allows it, with the credit.
- Leave the repository clean: tests green, everything verified committed.
{deadline}
Rules set by {user}:
{rules}
"""


# ─────────────────────────── the list and its state ───────────────────────────
def read_list():
    """(rules, [{slug, title, idea}]) of factory.md."""
    txt = LIST.read_text(encoding="utf-8") if LIST.exists() else ""
    heads = list(HEAD.finditer(txt))
    ends = [h.start() for h in heads[1:]] + [len(txt)]
    return (txt[:heads[0].start()] if heads else txt).strip(), \
        [{"slug": h[1], "title": h[2], "idea": txt[h.end():end].strip()} for h, end in zip(heads, ends)]


def root():
    d = str(pm.cfg().get("factory_dir") or "").strip()
    return Path(d).expanduser() if d else None


def runs_of(e, runs):
    return sorted((r for r in runs if r["id"] in e.get("runs", [])), key=lambda r: r["created"])


def in_state(state, *names):
    return [s for s, e in state.items() if e["status"] in names]


def question(slug, e):
    return t("Factory {slug}: promote or drop? ({title})", slug=slug, title=e["title"]) + f" @{pm.markers()['me']}"


def edit_card(add=None, remove=None, done=(), new=()):
    """The factory's card: the folders its agents may work in, and the decisions waiting for the user."""
    with pm.lock():
        p = pm.Project(CARD)
        if not p.card.exists():
            p = pm.new_project(CARD, "Factory", "")
            p.sections["goal"] = t("Prototypes started by agents when the other projects have nothing to do.")
        paths = [x.strip() for x in p.meta.get("paths", "").split(";") if x.strip() and x.strip() != remove]
        if add and add not in paths:
            paths.append(add)
        p.meta["paths"] = "; ".join(paths)
        pm.merge_steps(p, done, new)
        p.save()
    return p


# ─────────────────────────── following the projects ───────────────────────────
def settle(state, runs):
    """Hand over to the user the projects whose agent has finished, asks something, or used all its passes."""
    for slug, e in state.items():
        mine = runs_of(e, runs)
        if not mine or not (e["status"] == "building" or e["status"] == "review" and e.get("why") == "question"):
            continue
        last = mine[-1]
        if last["status"] in ("running", "queued"):
            now = "building", ""
        elif last["status"] in ("question", "blocked"):
            now = "review", "question"
        elif last["status"] == "done" and READY in str(last.get("message") or "").upper() \
                and (Path(e["folder"]) / DOSSIER).exists():
            now = "review", "dossier"
        elif len(e["runs"]) >= MAX_PASSES:
            now = "review", "passes"
        else:
            now = "building", ""
        before = e["status"]
        e["status"], e["why"] = now
        if before == "building" and now[0] == "review":
            edit_card(new=[question(slug, e)])
            pm.emit("factory_review", CARD, slug=slug, why=now[1])
        elif before == "review" and now[0] == "building":       # the user answered: no decision to take yet
            edit_card(done=[question(slug, e)])


def pick(state, items, name=None):
    """(slug, "") to work on now, or (None, reason)."""
    building = in_state(state, "building")
    if building:
        return (building[0], "") if name in (None, building[0]) else \
            (None, t("{slug} is being built: one at a time", slug=building[0]))
    if name and name not in {i["slug"] for i in items}:
        return None, t("{slug} is not in {file}", slug=name, file=LIST)
    if name and name in state:
        return None, t("{slug} was already started", slug=name)
    waiting = in_state(state, "review")
    if len(waiting) >= MAX_WAITING:
        return None, t("{n} projects wait for your decision", n=len(waiting))
    new = [i["slug"] for i in items if i["slug"] not in state and name in (None, i["slug"])]
    return (new[0], "") if new else (None, t("the list is used up"))


def behind(q, now_ts):
    """Is the weekly quota late enough to spend it on new projects? (True/False, reason)"""
    s = q.get("seven_day") or {}
    if "utilization" not in s:
        return False, t("quota never measured")
    if s.get("resetsAt", 0) <= now_ts:
        return False, t("the week has just started")
    gone, late = 1 - (s["resetsAt"] - now_ts) / WEEK, float(pm.cfg()["factory_behind"])
    return s["utilization"] <= gone - late + 1e-9, \
        t("quota used {u}, week gone {g}: starts under {m}", u=f"{s['utilization']:.0%}", g=f"{gone:.0%}",
          m=f"{max(gone - late, 0):.0%}")


def fresh(q, now_ts):
    return (q.get("seven_day") or {}).get("resetsAt", 0) > now_ts


# ─────────────────────────── launching ───────────────────────────
def prepare(item, state):
    """The project's folder, its git repository and its place on the factory's card."""
    d = root() / item["slug"]
    if item["slug"] not in state:
        if d.exists() and any(d.iterdir()):
            raise ag.Refused(t("{d} already exists and is not empty: rename it, or change the name in the list.", d=d))
        d.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["git", "init", "-q", "-b", "main", str(d)], capture_output=True, text=True)
        if r.returncode:
            raise ag.Refused(r.stderr.strip()[:300])
        state[item["slug"]] = {"status": "building", "title": item["title"], "idea": item["idea"], "folder": str(d),
                               "runs": [], "since": pm.today()}
        pm.jsave(STATE, state)                  # from here on the folder is ours, even if the launch is refused
    e = state[item["slug"]]
    p = edit_card(add=e["folder"])
    pm.write_docs([p])
    return p, e


def mission(slug, e, rules):
    end, _resume = pace.deadline()
    late = (f"- Deadline: finish and commit before {pace._hm(end)} (check the time with `date`); you will be stopped "
            "after it.\n") if end else ""
    return MISSION.format(title=e["title"], slug=slug, n=len(e["runs"]) + 1, max=MAX_PASSES, user=pm.user(),
                          idea=e["idea"] or e["title"], dossier=DOSSIER, ready=READY, deadline=late,
                          rules=rules or "(none)")


def step(now_ts, runs, say=lambda m: None, name=None, force=False):
    """One pass, called under the pace's lock: at most one agent. `force`: do not wait for the quota to be late."""
    if not root():
        return None
    state, (rules, items) = pm.jload(STATE, {}), read_list()
    settle(state, runs)
    pm.jsave(STATE, state)
    slug, why = pick(state, items, name)
    if slug in state:
        ok, why = pace.free(state[slug]["folder"], runs, {}, now_ts)
        slug = slug if ok else None
    if not slug:
        say(t("factory: nothing launched, {r}", r=why))
        return None
    q = pace.read_quota()
    ok, why = behind(q, now_ts)
    if force or ok or not fresh(q, now_ts):     # use only grows within a week: a refusal needs no new measure
        q = pace.measure()
        ok, why = behind(q, now_ts)
    if ok or force:
        ok, why = pace.margin(q, now_ts, sum(r["status"] == "running" for r in runs))
    if not ok:
        say(t("factory: nothing launched, {r}", r=why))
        return None
    try:
        p, e = prepare(next((i for i in items if i["slug"] == slug), {"slug": slug}), state)
        r = ag.launch(p, mission(slug, e, rules), mode="auto", folder=e["folder"])
    except (ag.Refused, OSError) as x:
        say(t("factory: {x}", x=x))
        return None
    e["runs"].append(r["id"])
    pm.jsave(STATE, state)
    pm.emit("factory", CARD, run=r["id"], slug=slug, quota=why)
    say(t("factory: agent {id} launched on {slug} ({r})", id=r["id"], slug=slug, r=why))
    return r["id"]


# ─────────────────────────── the user's decisions ───────────────────────────
def _leave(state, slug, status):
    """Take a project out of the factory. Its folder stays where it is."""
    e = state.get(slug)
    if not e or e["status"] not in ("building", "review"):
        raise ag.Refused(t("{slug} is not in the factory.", slug=slug))
    if any(r["status"] in ("running", "queued") for r in runs_of(e, ag.all_runs())):
        raise ag.Refused(t("An agent is working on {slug}: stop it first, or wait for it.", slug=slug))
    edit_card(remove=e["folder"], done=[question(slug, e)] if e["status"] == "review" else ())
    e["status"] = status
    pm.jsave(STATE, state)
    return e


def promote(slug, autonomy=""):
    with pm.lock("pace"):
        state = pm.jload(STATE, {})
        if pm.Project(slug).card.exists():
            raise ag.Refused(t("A project named {slug} already exists.", slug=slug))
        e = _leave(state, slug, "promoted")
        with pm.lock():
            p = pm.new_project(slug, e["title"], e["folder"])
            p.sections["goal"] = " ".join(e["idea"].split())
            p.sections["state"] = "- " + t("Prototype made by the factory in {n} passes, see {file}", n=len(e["runs"]),
                                           file=DOSSIER)
            if autonomy:
                p.meta["autonomy"] = autonomy
            pm.merge_steps(p, new=[t("Choose the datasets and trainings proposed in {file}", file=DOSSIER)
                                   + f" @{pm.markers()['me']}"])
            p.save()
    pm.write_docs([p])
    return p


def drop(slug):
    with pm.lock("pace"):
        return _leave(pm.jload(STATE, {}), slug, "dropped")


def status_text(now_ts=None):
    if not root():
        return t("The factory is off. Turn it on: pm config factory_dir <folder>, and a list in {file}", file=LIST)
    now_ts = now_ts or time.time()
    state, (_rules, items), runs = pm.jload(STATE, {}), read_list(), ag.all_runs()
    q = pace.read_quota()
    lines = [behind(q, now_ts)[1]]
    if not pace.cfg("pace_auto"):
        lines.append(t("Automatic launches are off (pace_auto): only `pm factory start` launches."))
    words = {"idea": t("idea"), "building": t("being built"), "review": t("waiting for you"),
             "promoted": t("promoted"), "dropped": t("dropped")}
    whys = {"question": t("its agent asks you something"), "dossier": t("dossier ready"),
            "passes": t("all its passes are used")}
    titles = {i["slug"]: i["title"] for i in items}
    for slug in dict.fromkeys([*state, *titles]):
        e = state.get(slug, {"status": "idea", "title": titles.get(slug)})
        line = f"  {slug} · {e['title']}: {words[e['status']]}"
        if e["status"] == "building":
            last = runs_of(e, runs)[-1:]
            line += f" ({len(e['runs'])}/{MAX_PASSES}" + (f", {ag.status_label(last[0]['status'])}" if last else "") + ")"
        if e["status"] == "review":
            line += f" ({whys[e['why']]}) {Path(e['folder']) / DOSSIER if e['why'] == 'dossier' else e['folder']}"
        lines.append(line)
    return "\n".join(lines)


def cli(a):
    ap = argparse.ArgumentParser(prog="pm factory")
    sub = ap.add_subparsers(dest="do")
    sub.add_parser("start").add_argument("slug", nargs="?")
    x = sub.add_parser("promote")
    x.add_argument("slug")
    x.add_argument("--autonomy", "--autonomie", default="")
    sub.add_parser("drop").add_argument("slug")
    o = ap.parse_args(a)
    try:
        if o.do == "start":
            why = pace.quiet()
            if not root() or why:
                sys.exit(why or status_text())
            with pm.lock("pace", blocking=False) as ok:
                if not ok:
                    sys.exit(t("The scan is launching agents right now: try again in a minute."))
                if not step(time.time(), ag.all_runs(), print, o.slug, force=True):
                    sys.exit(1)
        elif o.do == "promote":
            level = canon("autonomy", o.autonomy) if o.autonomy else ""
            if level and level not in ("full", "collaborative", "manual"):
                sys.exit(t("Unknown autonomy: {v}", v=o.autonomy))
            p = promote(o.slug, level)
            print(t("{name} is now a project: pm show {id}", name=p.name, id=p.id))
        elif o.do == "drop":
            print(t("{slug} dropped. Its folder is kept: {d}", slug=o.slug, d=drop(o.slug)["folder"]))
        else:
            print(status_text())
            return
    except ag.Refused as x:
        sys.exit(str(x))
    pm.render()
