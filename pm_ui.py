"""Interactive interface: a small local server (127.0.0.1) on top of pm.py and pm_agents.py.

    pm ui              start the server if it is not running, then open the browser
    pm ui --stop       stop it (running orchestrators carry on)
    pm ui --port N     another port (default: ui_port in config.json)

The interface can launch agents: it is therefore closed to anything that is not you.
- A key (state/ui.key, readable by you only) is required, the machine's other accounts do not get in.
- The Host header must be local, and every write needs the X-PM header: a website open in the same
  browser therefore cannot trigger anything.
"""
import argparse
import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pm
import pm_agents as ag
import pm_brief
import pm_compute
import pm_docs
import pm_drive
import pm_article
import pm_audit
import pm_explore
import pm_today
import pm_tracking
from pm_i18n import t, word

KEY = pm.STATE / "ui.key"
INFO = pm.STATE / "ui.json"
OPENER = pm.STATE / "ui-open.html"
COOKIE = "pm_key"
STATUSES = ("active", "paused", "idea", "done")


def private_write(path, txt):
    """Write a file readable by the user only."""
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(txt)


def key():
    if not KEY.exists():
        private_write(KEY, secrets.token_urlsafe(32))
    return KEY.read_text(encoding="utf-8").strip()


# ───────────────────────────── data ─────────────────────────────
def state():
    c, live, repos = pm.cfg(), pm.sessions(), pm.jload(pm.STATE / "repos.json", {})
    ag.advance_queue()                          # an agent killed outright could not call the next one
    projects, every = pm.projects_data(), ag.all_runs()
    for d in projects:
        p = pm.Project(d["id"])
        d["folders"] = [{"path": str(x), "git": (x / ".git").exists()} for x in p.paths() if x.is_dir()]
        d["sessions"] = [{"start": s["start"], "source": s.get("source"), "sid": sid}
                         for sid, s in live.get(p.id, {}).items()]
        d["report_pending"] = (pm.PENDING / f"{p.id}.json").exists()
        d["repos"] = repos.get(p.id, [])
        b = pm_brief.read(p.id)
        d["brief"] = {"state": b["state"], "message": b.get("message", ""), "end": b.get("end"),
                      "left": sum(pm_tracking.normal(x) not in b["briefs"] for x in pm_brief.decisions(p))}
        e = pm_explore.read(p.id)
        d["explore"] = {k: e.get(k) for k in ("state", "end", "message", "summary", "cost")} if e.get("state") else None
        w = pm_article.last(p.id, done=False)
        d["article"] = {"running": pm_article.running(p.id), **({
            k: w.get(k) for k in ("ts", "title", "kind", "message", "pdf", "verified", "sections", "todo", "latex_error")}
            if w else {})}
        a = pm_audit.last(p.id, done=False)
        d["audit"] = {"running": pm_audit.running(p.id), **({
            "ts": a["ts"], "message": a.get("message", ""), "summary": a.get("summary", ""), "boost": a.get("boost", ""),
            "cost": a.get("cost", 0), "score": pm_audit.total(a), "trend": pm_audit.trend(p.id, a).strip(" ()"),
            "scores": [{"label": pm_audit.label(x["axis"]), "score": x["score"], "why": x["why"]}
                       for x in a.get("scores", [])]} if a else {})}
    runs = [{k: v for k, v in r.items() if k not in ("pid", "cwd")} for r in every[:200]]
    with contextlib.suppress(Exception):        # a job whose watcher died, a place that freed up
        pm_compute.tick()
    jobs = pm_compute.all_jobs()
    return {"projects": projects, "runs": runs, "today": pm_today.today(projects, every, live, jobs),
            "jobs": [pm_compute.light(j) for j in jobs[:100]],
            "quota": pm.jload(ag.QUOTA, None), "date": pm.today(),
            "defaults": {"model": c["agent_model"], "mode": ag.MODE_ALIASES.get(c["agent_mode"], c["agent_mode"]),
                         "budget": c["agent_budget"], "max": c["agent_max"], "models": ag.MODELS,
                         "templates": {k: pm.template(f"mission_{k}.md").strip() for k in ("review", "best_of")}}}


def journal():
    return {"reports": [{"date": f.stem, "md": f.read_text(encoding="utf-8")}
                        for f in sorted(pm.REPORTS.glob("*.md"), reverse=True)],
            "reviews": [{"week": f.stem, "md": f.read_text(encoding="utf-8")}
                        for f in sorted(pm.REVIEWS.glob("*.md"), reverse=True)],
            "priorities": pm.PRIORITIES.read_text(encoding="utf-8") if pm.PRIORITIES.exists() else ""}


def repos(p):
    out = []
    for r in pm.git_repos(p):
        log = pm.git(r, "log", "-8", "--pretty=format:%h%x1f%ad%x1f%s", "--date=format:%Y-%m-%d")
        out.append({"name": r.name, "branch": pm.git(r, "branch", "--show-current") or t("(detached)"),
                    "changes": len(pm.git(r, "status", "--porcelain").splitlines()),
                    "commits": [dict(zip(("hash", "date", "msg"), x.split("\x1f", 2))) for x in log.splitlines()]})
    return out


def run_detail(rid, since):
    s = ag.stream(rid)
    with s.mutex:
        return {"run": ag.load_run(rid), "items": s.items[max(0, since):], "total": len(s.items),
                "agents": list(s.agents.values())}


def documents(q):
    """Documents useful for a step (text) or a proposal (id), or the answer to a search."""
    p, text = project(q), line(q.get("text"), 1000)
    x = next((i for i in pm_explore.read(p.id)["items"] if q.get("id") and i["id"] == q["id"]), None) \
        or pm_explore.accepted_step(p.id, text) or {}
    return {"documents": pm_docs.find(p, text or x.get("title") or x.get("question") or "", x.get("source"),
                                      free=bool(q.get("free")))}


def brief(q):
    """The decision brief of a step, and where its writing stands."""
    p = project(q)
    e, text = pm_brief.read(p.id), line(q.get("text"), 1000)
    title = pm_tracking.normal(pm_tracking.parse(text)["title"])
    return {"brief": pm_brief.brief(p, text, e), "decision": any(pm_tracking.normal(x) == title for x in pm_brief.decisions(p)),
            "state": e["state"], "message": e.get("message", "")}


# ───────────────────────────── actions ─────────────────────────────
def project(d):
    pid = str(d.get("project") or "")
    p = next((x for x in pm.all_projects() if x.id == pid), None)
    if not p:
        raise ag.Refused(t("Unknown project: {pid}", pid=pid))
    return p


def line(v, limit=300):
    return " ".join(str(v if v is not None else "").split())[:limit]


def CHANGED():
    return ag.Refused(t("This step changed in the meantime. The page has just been updated."))


def marks(d):
    """A step's markers, checked: who, size, wait, due."""
    v = {k: line(d.get(k), 80) for k in ("who", "size", "wait", "due")}
    if v["who"] not in ("", *pm_tracking.WHO) or v["size"] not in ("", *pm_tracking.SIZES):
        raise ag.Refused(t("Unknown step marker."))
    if v["due"] and not pm_tracking.date_ok(v["due"]):
        raise ag.Refused(t("Date refused: {d!r}", d=v["due"]))
    return v


def do_retype(d):
    v = {k: x for k, x in marks(d).items() if k in d}
    if not pm.retype(project(d), str(d.get("text", "")), **v):
        raise CHANGED()
    pm.render()


def do_explore(d):
    targets = ([p for p in pm.ranked() if p.meta.get("status") == "active"] if d.get("all") else [project(d)])
    if d.get("all"):
        pm.detach("explore", "--all")           # one after the other, and stop at the quota ceiling
        return {"launched": len(targets), "refused": []}
    pm_explore.launch(targets[0])
    return {"launched": 1, "refused": []}


def do_launch_batch(d):
    """Steps ticked on "Today": one agent per project. A launched proposal enters the card."""
    items = d.get("items")
    if not isinstance(items, list) or not items or len(items) > 60:
        raise ag.Refused(t("Choose at least one step."))
    by_project = {}
    for i in items:
        p = project(i)
        steps, details = by_project.setdefault(p.id, (p, [], []))[1:]
        raw, detail = _to_launch(p, i)
        steps.append(raw)
        details += [detail] * bool(detail)
    pm.render()
    return ag.launch_batch(list(by_project.values()), model=d.get("model"), mode=d.get("mode"), budget=d.get("budget"),
                           worktree=bool(d.get("worktree")))


def _to_launch(p, i):
    """A step to hand to an agent: (line of the card, details for the agent or ""). A proposal enters the card."""
    if i.get("id"):
        x = next((x for x in pm_explore.read(p.id)["items"] if x["id"] == i["id"] and x["kind"] == "step"
                  and x["status"] == "proposed" and x["who"] == "ai"), None)
        if not x:
            raise ag.Refused(t("A proposal changed in the meantime. The page has just been updated."))
        pm_explore.decide(p.id, x["id"], "accept")
        title = x["title"]
        raw = next((e["raw"] for e in pm_tracking.steps(pm.Project(p.id)) if e["title"] == title), title)
    else:
        e = next((e for e in pm_tracking.steps(pm.Project(p.id)) if e["raw"] == i.get("raw") and not e["done"]), None)
        if not e:
            raise CHANGED()
        raw, title = e["raw"], e["title"]
    x = pm_explore.accepted_step(p.id, title)
    return raw, f"Details for “{title}”:\n{x.get('mission', '')}\nDone when: {x.get('criterion', '')}" if x else ""


def do_plan(d):
    """A project's plan settled in one gesture: an answer to each question ("" = later), the elements kept (proposals
    by id, steps of the card by line, in the order to follow), then one agent for all the agent's tasks.
    What is proposed and not kept is discarded."""
    p, answers, keep = project(d), d.get("answers") or {}, d.get("keep") or []
    if not isinstance(answers, dict) or not isinstance(keep, list) or len(keep) > 60:
        raise ag.Refused(t("Unreadable plan."))
    keep = [str(k) for k in keep]
    items = [i for i in pm_explore.read(p.id)["items"] if i["status"] == "proposed"]
    unanswered = [i for i in items if i["kind"] == "decision" and i["id"] not in answers]
    if unanswered:
        raise ag.Refused(t("Answer each question first, or choose “Later”: {q}", q=unanswered[0]["question"]))
    taken = []
    for i in (i for i in items if i["kind"] == "decision"):
        text = line(answers[i["id"]], 1500)
        if text:
            pm_explore.answer(p.id, i["id"], text)
            taken.append(f"- {i['question']} → {text}")
        else:
            do_postpone({"project": p.id, "id": i["id"]})
    agent = lambda i: i["kind"] == "step" and i["who"] == "ai"      # noqa: E731
    proposed, steps, details = {i["id"]: i for i in items if i["kind"] != "decision"}, [], []
    for i in proposed.values():
        if i["id"] not in keep:
            pm_explore.decide(p.id, i["id"], "reject")
        elif not agent(i):
            pm_explore.decide(p.id, i["id"], "accept")
    for k in keep:
        if k not in proposed or agent(proposed[k]):
            raw, detail = _to_launch(p, {"id": k} if k in proposed else {"raw": k})
            steps.append(raw)
            details += [detail] * bool(detail)
    pm.render()
    out = {"decided": len(taken), "tasks": len(steps), "id": None, "queued": False}
    if steps and d.get("launch", True):
        mission = (f"Choices {pm.user()} made for this plan (follow them, do not ask them again):\n" + "\n".join(taken)
                   if taken else "")
        mode = ag.plan_then() if ag.MODE_ALIASES.get(d.get("mode"), d.get("mode")) in (None, "", "plan") else d.get("mode")
        r = ag.launch(pm.Project(p.id), mission, steps, d.get("model"), mode, d.get("budget"),      # the plan is approved
                      worktree=bool(d.get("worktree")), queue=True, details="\n\n".join(details))
        out.update(id=r["id"], queued=r["status"] == "queued")
    return out


def do_decide_step(d):
    """A "me" step that asks for a choice: the choice is recorded, the step ticked."""
    p, choice = project(d), line(d.get("choice"), 1500)
    if not choice:
        raise ag.Refused(t("The choice is empty."))
    raw = str(d.get("text", ""))
    if not any(e["raw"] == raw.strip() and not e["done"] for e in pm_tracking.steps(p)) or not pm.set_step(p, raw, True):
        raise CHANGED()
    pm.record_decision(p, pm_tracking.parse(raw)["title"], choice)
    pm.render()


def do_postpone(d):
    """Not now: the step waits, without being ticked, and comes back to "For you" on the given date."""
    p, due = project(d), marks({"due": d.get("due")})["due"]
    if d.get("id"):                              # a question of the explorer becomes a waiting step
        i = next((i for i in pm_explore.read(p.id)["items"] if i["id"] == d["id"] and i["kind"] == "decision"), None)
        if not i:
            raise ag.Refused(t("This question has already been handled."))
        pm_explore.decide(p.id, i["id"], "reject")
        p.load()
        e = next((e for e in pm_tracking.steps(p) if not e["done"]
                  and pm_tracking.normal(e["title"]) == pm_tracking.normal(i["question"])), None)
        if not e:
            pm.add_step(p, pm_tracking.compose(i["question"], "wait", "", pm.postponed(), due))
            return pm.render()
        d = {**d, "text": e["raw"]}
    if not pm.retype(p, str(d.get("text", "")), who="wait", wait=pm.postponed(), due=due):
        raise CHANGED()
    pm.render()


def do_summarize(d):
    p = project(d)
    if not (pm.PENDING / f"{p.id}.json").exists():
        raise ag.Refused(t("No pending report for this project."))
    pm.spawn_summarize(p.id)


def do_step(d):
    if not pm.set_step(project(d), str(d.get("text", "")), bool(d.get("done"))):
        raise CHANGED()
    pm.render()


def do_new_step(d):
    text = line(d.get("text"))
    if not text:
        raise ag.Refused(t("The step is empty."))
    pm.add_step(project(d), pm_tracking.compose(text, **marks(d)))
    pm.render()


def do_card(d):
    p, field, v = project(d), d.get("field"), line(d.get("value"), 40)
    if field == "status":
        ok = v in STATUSES
    elif field == "priority":
        ok = v in ("", "1", "2", "3", "4", "5")
    elif field == "progress":
        if p.meta.get("tracking"):
            raise ag.Refused(t("This progress is counted in the project's files."))
        ok = v.isdigit() and int(v) <= 100
    elif field == "due":
        ok = not v or pm_tracking.date_ok(v)
    else:
        raise ag.Refused(t("Field that cannot be changed: {f}", f=field))
    if not ok:
        raise ag.Refused(t("Value refused for {f}: {v!r}", f=field, v=v))
    if p.meta.get(field, "") == v:
        return
    p.update(**{field: v})
    if field in ("status", "due"):
        p.add_event("DECISION", f"{word('key', field)} → {(word('status', v) if field == 'status' else v) or t('none')}")
    pm.render()


def do_event(d):
    p, text = project(d), line(d.get("text"), 200)
    if not text or d.get("type") not in ("MILESTONE", "DECISION", "ADDED"):
        raise ag.Refused(t("A text and a type are needed."))
    p.add_event(d["type"], text)
    p.update(last_activity=pm.today())
    pm.render()


def do_launch(d):
    steps = d.get("steps") or []
    if not isinstance(steps, list):
        raise ag.Refused(t("Unreadable steps."))
    r = ag.launch(project(d), str(d.get("mission") or ""), steps, d.get("model"), d.get("mode"),
                  d.get("budget"), d.get("folder"), bool(d.get("worktree")), queue=True, after=d.get("after"))
    return {"id": r["id"], "queued": r["status"] == "queued"}


def do_editor(d):
    exe = shutil.which(pm.cfg().get("editor", "code") or "code")
    if not exe:
        raise ag.Refused(t("The editor command `{cmd}` cannot be found (\"editor\" in config.json).",
                           cmd=pm.cfg().get("editor", "code")))
    p = project(d)
    folder = next((x for x in [*p.paths(), *pm.git_repos(p)] if x.is_dir() and str(x) == d.get("folder")), None)
    if d.get("file"):
        folder = pm_docs.resolve(p, d["file"])[0]
    if not folder:
        raise ag.Refused(t("Folder not found."))
    subprocess.Popen([exe, str(folder)], env=ag.clean_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def do_drive_refresh(d):
    if not pm_drive.refreshing():
        pm.detach("drive", "--refresh", "--quiet")
    return {"refreshing": True}


def do_drive_free(d):
    ids = d.get("items")
    if not isinstance(ids, list) or not ids or len(ids) > 200 or not all(isinstance(x, str) for x in ids):
        raise ag.Refused(t("Tick the items to erase."))
    return pm_drive.free(ids)


ACTIONS = {
    "step": do_step, "new-step": do_new_step, "card": do_card, "event": do_event,
    "launch": do_launch, "launch-batch": do_launch_batch, "plan": do_plan, "editor": do_editor, "retype": do_retype, "explore": do_explore,
    "audit": lambda d: pm_audit.launch(project(d), bool(d.get("force"))),
    "article": lambda d: pm_article.launch(project(d), "paper" if d.get("kind") == "paper" else "report"),
    "article-open": lambda d: pm_article.open_pdf(project(d).id),
    "summarize": do_summarize, "decide-step": do_decide_step, "postpone": do_postpone,
    "explain": lambda d: pm_brief.launch(project(d), line(d.get("text"), 1000) or None),
    "proposal": lambda d: pm_explore.decide(project(d).id, str(d.get("id")), str(d.get("choice"))),
    "answer": lambda d: pm_explore.answer(project(d).id, str(d.get("id")), line(d.get("text"), 1500)),
    "followup": lambda d: ag.tick_followup(str(d.get("run")), int(d.get("i", -1)), bool(d.get("done", True))),
    "reply": lambda d: {"id": ag.reply(str(d.get("run")), str(d.get("text") or ""))["id"]},
    "stop": lambda d: {"id": ag.stop(str(d.get("run")))["id"]},
    "go": lambda d: {"queued": ag.go_anyway(str(d.get("run")))["status"] == "queued"},
    "terminal": lambda d: ag.open_terminal(str(d.get("run"))),
    "drive-refresh": do_drive_refresh, "drive-free": do_drive_free,
    "drive-need": lambda d: pm_drive.set_need(line(d.get("item"), 300), str(d.get("need") or ""),
                                              None if d.get("redownload") is None else line(d.get("redownload"), 500)),
    "drive-push": lambda d: {"id": pm_drive.push(line(d.get("item"), 300))["id"]},
    **{f"job-{k}": (lambda f: lambda d: {"id": f(pm_compute.find_job(str(d.get("job") or "")))["id"]})(f)
       for k, f in (("approve", pm_compute.approve), ("stop", pm_compute.stop), ("first", pm_compute.first),
                    ("done", pm_compute.done), ("retry", pm_compute.retry))},
}


# ───────────────────────────── server ─────────────────────────────
def locked_page():
    return f"""<!doctype html><html lang="{pm.lang()}"><meta charset="utf-8"><title>ProjectManager</title>
<body style="font:16px/1.6 system-ui;max-width:34em;margin:18vh auto;padding:0 20px">
<h1 style="font-size:22px">{t("Interface locked")}</h1><p>{t("Open it from a terminal, once per browser:")}</p>
<pre style="padding:12px 14px;background:#8882;border-radius:8px">{pm.pm_cmd()} ui</pre>"""


def allowed_scripts():
    """Hashes of ui.html's scripts: the browser runs nothing else, even if a text were badly escaped."""
    f = pm.CODE / "ui.html"
    k = f.stat().st_mtime_ns
    if _SCRIPTS.get("key") != k:
        blocks = re.findall(r"<script>(.*?)</script>", f.read_bytes().decode("utf-8"), re.S)
        _SCRIPTS.update(key=k, csp=" ".join(
            f"'sha256-{base64.b64encode(hashlib.sha256(b.encode()).digest()).decode()}'" for b in blocks))
    return _SCRIPTS["csp"]


_SCRIPTS = {}


def page():
    """ui.html with the language data block (JSON, never executed: the scripts' hashes stay valid)."""
    data = json.dumps(pm.i18n_payload(), ensure_ascii=False).replace("</", "<\\/")
    html = (pm.CODE / "ui.html").read_text(encoding="utf-8")
    return html.replace("<!--I18N-->", f'<script type="application/json" id="i18n">{data}</script>', 1).replace(
        '<html lang="en">', f'<html lang="{pm.lang()}">', 1)


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, protocol_version = "pm", "", "HTTP/1.1"
    timeout = 30

    def log_message(self, *_):
        pass

    def send(self, code, body, ctype="application/json", **headers):
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body, ensure_ascii=False)
        body = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        for k, v in {"Content-Type": f"{ctype}; charset=utf-8", "Content-Length": str(len(body)),
                     "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                     "Referrer-Policy": "no-referrer",
                     "Content-Security-Policy": f"default-src 'none'; style-src 'unsafe-inline'; script-src "
                     f"{allowed_scripts()}; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; "
                     "frame-ancestors 'none'",
                     **{k.replace("_", "-"): v for k, v in headers.items()}}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        port = self.server.server_port
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def key_ok(self, v):
        return hmac.compare_digest((v or "").encode(), self.server.key.encode())

    def known(self):
        try:
            c = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except Exception:
            return False
        return bool(c) and self.key_ok(c.value)

    def do_GET(self):
        if not self.local():
            return self.send(403, "Host refused", "text/plain")
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/" and self.key_ok(q.get("k")):
            return self.send(303, "", "text/plain", Location="/", Set_Cookie=f"{COOKIE}={self.server.key}; Path=/; "
                             "HttpOnly; SameSite=Lax; Max-Age=31536000")
        if not self.known():
            return self.send(403, locked_page(), "text/html")
        try:
            if u.path == "/":
                return self.send(200, page(), "text/html")
            if u.path == "/api/state":
                s = state()
                v = hashlib.sha1(json.dumps(s, sort_keys=True).encode()).hexdigest()
                return self.send(200, {"v": v} if v == q.get("v") else {"v": v, **s})
            if u.path == "/api/machine":
                return self.send(200, pm_compute.view())
            if u.path == "/api/drive":
                return self.send(200, pm_drive.view())
            if u.path == "/api/job-log":
                return self.send(200, {"log": pm_compute.tail(pm_compute.find_job(q.get("job", "")), 200)})
            if u.path == "/api/journal":
                return self.send(200, journal())
            if u.path == "/api/repos":
                return self.send(200, repos(project(q)))
            if u.path == "/api/documents":
                return self.send(200, documents(q))
            if u.path == "/api/brief":
                return self.send(200, brief(q))
            if u.path == "/api/document":
                return self.send(200, pm_docs.read(project(q), q.get("path"), q.get("origin", ""), q.get("excerpt", "")))
            if u.path == "/api/file":            # PDFs and images only: nothing that could run a script
                body, kind = pm_docs.raw_file(project(q), q.get("path"))
                return self.send(200, body, kind, Content_Security_Policy="default-src 'none'; object-src 'self'; "
                                 "style-src 'unsafe-inline'; img-src 'self'; frame-ancestors 'none'")
            m = re.match(r"^/api/runs/([\w-]+)$", u.path)
            if m:
                return self.send(200, run_detail(m.group(1), int(q.get("since") or 0)))
            self.send(404, {"error": t("Unknown page")})
        except ValueError as e:                  # Refused included
            self.send(400, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            pm.emit("error", None, where=f"ui {u.path}", msg=str(e)[:300])
            self.send(500, {"error": t("Internal error: {e}", e=e)})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        origin = self.headers.get("Origin")
        if (not self.local() or not self.known() or self.headers.get("X-PM") != "1" or not 0 <= n <= 200_000
                or (origin and origin != f"http://{self.headers.get('Host')}")):
            self.close_connection = True
            return self.send(403, {"error": t("Request refused. Run `pm ui` again.")})
        body, f = self.rfile.read(n), ACTIONS.get(self.path.rsplit("/api/", 1)[-1])
        try:
            d = json.loads(body or b"{}")
            if not f or not isinstance(d, dict):
                return self.send(404, {"error": t("Unknown action")})
            r = f(d)
            self.send(200, r if isinstance(r, dict) and r else {"ok": True})
        except ValueError as e:
            self.send(400, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            pm.emit("error", None, where=f"ui {self.path}", msg=str(e)[:300])
            self.send(500, {"error": t("Internal error: {e}", e=e)})


def serve(port):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    srv.key = key()
    pm.jsave(INFO, {"pid": os.getpid(), "port": port})
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        srv.serve_forever()
    finally:
        srv.server_close()


# ───────────────────────────── start-up ─────────────────────────────
def answers(port):
    """Is our server running on this port?"""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/state?v=x", headers={"Cookie": f"{COOKIE}={key()}"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
            return r.headers.get("Server", "").strip() == "pm"
    except OSError:
        return False


def stop_server():
    i = pm.jload(INFO, {})
    with contextlib.suppress(OSError, KeyError, TypeError):
        if b"--serve" in Path(f"/proc/{i['pid']}/cmdline").read_bytes():
            os.kill(i["pid"], signal.SIGTERM)
            for _ in range(30):
                if not answers(i["port"]):
                    break
                time.sleep(0.1)
            return True
    return False


def cli(a):
    ap = argparse.ArgumentParser(prog="pm ui")
    ap.add_argument("--port", type=int)
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--no-browser", "--sans-navigateur", dest="no_browser", action="store_true")
    ap.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    o = ap.parse_args(a)
    port = o.port or int(pm.cfg()["ui_port"])
    if o.serve:
        return serve(port)
    if o.stop:
        print(t("Interface stopped.") if stop_server() else t("The interface was not running."))
        return
    if not answers(port):
        err = pm.STATE / "ui.err"
        with open(err, "w") as log:
            subprocess.Popen([sys.executable, str(pm.CODE / "pm.py"), "ui", "--serve", "--port", str(port)],
                             cwd=str(pm.HOME), env=ag.clean_env(), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=log, start_new_session=True)
        for _ in range(50):
            time.sleep(0.1)
            if answers(port):
                break
        else:
            sys.exit(t("The server did not start on port {port}. Try `pm ui --port 8770`.", port=port) + "\n"
                     + err.read_text(encoding="utf-8")[-600:])
    print(t("Interface: {url}", url=f"http://127.0.0.1:{port}/"))
    if not o.no_browser:
        # The key goes through a private file, not the command line, which other accounts can see.
        private_write(OPENER, f'<!doctype html><meta charset="utf-8"><title>ProjectManager</title>'
                              f'<script>location.replace("http://127.0.0.1:{port}/?k={key()}")</script>')
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", str(OPENER)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            print(t("Open this file in your browser: {f}", f=OPENER))
