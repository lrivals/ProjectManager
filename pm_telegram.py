"""Telegram: see, decide, launch and review from the phone.

    pm telegram             link a bot (token from @BotFather), then start it
    pm telegram --status    linked? running? which projects are hidden?
    pm telegram --stop      stop it until the next `pm telegram`
    pm telegram --forget    stop it and erase the token     --link   change bot or account

The computer polls Telegram: no port is opened, and nothing answers while it is off.
- Only one account is listened to, in a private chat, linked by a one-time code shown in the terminal.
- A bot's messages go through Telegram's servers in clear. A project whose card says `telegram: no` never appears
  there, neither by name nor by content, and cannot be launched from there.
- A launch always asks for a confirmation, which shows what goes to the agent.
"""
import argparse
import contextlib
import datetime as dt
import getpass
import hmac
import html
import json
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pm
import pm_agents as ag
import pm_brief
import pm_compute
import pm_article
import pm_audit
import pm_explore
import pm_today
import pm_tracking
import pm_ui
from pm_i18n import canon, t, word

CONF, STATE = pm.STATE / "telegram.json", pm.STATE / "telegram-state.json"
VALIDITY = 48 * 3600              # seconds: an old button no longer does anything
CHOICE = re.compile(r"\b(tranch|choisi|decid|fixer|arbitr|clarifi|choose|choice|pick|select|settle)")
ALIASES = {"/taches": "/jobs", "/calculs": "/jobs", "/jour": "/today", "/lancer": "/launch", "/projets": "/projects", "/verifier": "/check",
           "/attente": "/waiting", "/explorer": "/explore", "/auditer": "/audit", "/rediger": "/article", "/reglages": "/settings", "/aide": "/help"}


def size_label(s):
    return {"S": t(" (under 1 h)"), "M": t(" (half a day)"), "L": t(" (longer)")}.get(s, "")


def help_text():
    return t("""<b>ProjectManager</b>
/today: what is waiting for you, what an agent can do
/decisions: what you have to decide
/launch: hand one step, or several, to agents
/agents: follow, review, answer, stop
/projects: cards, steps, priorities, due dates
/check: cards to correct, proposals, steps to sort
/waiting: what is blocked, and by what
/explore: look for what comes next
/audit: score a project and plan the changes that multiply its progress
/article: write a LaTeX article (PDF) on a project, from its files
/mission project text: hand over a free mission
/journal: latest reports
/jobs: heavy jobs, the queue and when each one should start
/settings: model and ceiling of the agents

To answer an agent or a question: reply to the message concerned.""")


def commands():
    return [("today", t("What is waiting for you")), ("decisions", t("What you have to decide")),
            ("launch", t("Hand steps to agents")), ("agents", t("Follow, review, answer")),
            ("projects", t("Cards, steps, priorities")), ("check", t("Cards and proposals to validate")),
            ("waiting", t("What is blocked")), ("explore", t("Look for what comes next")), ("audit", t("Audit a project: the 10x lever")), ("article", t("A LaTeX article on a project")),
            ("journal", t("Latest reports")), ("jobs", t("Heavy jobs and their queue")), ("settings", t("Model and ceiling of the agents")),
            ("help", t("Every command"))]


class Outage(Exception):
    """Telegram refused or is unreachable. Never holds the called address, which carries the token."""

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def call_api(token, method, wait=15, document=None, **params):
    url, headers = f"https://api.telegram.org/bot{token}/{method}", {"Content-Type": "application/json"}
    body = json.dumps(params).encode()
    if document:
        sep, (name, content) = secrets.token_hex(16), document
        body = "".join(f'--{sep}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in params.items())
        body = (body + f'--{sep}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
                f"Content-Type: {'application/pdf' if name.endswith('.pdf') else 'text/plain; charset=utf-8'}\r\n\r\n").encode() + content + f"\r\n--{sep}--\r\n".encode()
        headers["Content-Type"] = f"multipart/form-data; boundary={sep}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=wait) as r:
            return json.load(r)["result"]
    except urllib.error.HTTPError as e:
        with contextlib.suppress(Exception):
            raise Outage(e.code, json.loads(e.read()).get("description", "")) from None
        raise Outage(e.code, f"error {e.code}") from None
    except (OSError, ValueError, KeyError) as e:
        raise Outage(0, f"Telegram unreachable ({type(e).__name__})") from None


def private(path, obj):
    """Write a state file readable by the user only."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    tmp.replace(path)


def visible(p):
    return canon("yes", str(p.meta.get("telegram", "yes")).lower()) not in ("no", "0")


def esc(s, limit=3000):
    s = str(s or "").strip()
    return html.escape(s if len(s) <= limit else s[:limit - 1].rstrip() + "…", quote=False)


def plain(md, limit=3000):
    """An agent's Markdown made readable in Telegram: bold and code, the rest as text."""
    s = esc(re.sub(r"^#+\s*(.+)$", r"**\1**", str(md or ""), flags=re.M), limit)
    s = re.sub(r"^\|[\s:|-]+\|$\n?", "", s, flags=re.M)
    s = re.sub(r"^\|(.+)\|$", lambda m: " · ".join(c.strip() for c in m.group(1).split("|")), s, flags=re.M)
    return re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", re.sub(r"`([^`\n]+)`", r"<code>\1</code>", s))


class Bot:
    def __init__(self, conf, api=None):
        self.conf, self.mutex = conf, threading.RLock()
        self.api = api or (lambda method, **k: call_api(conf["token"], method, **k))
        self.state = {"offset": 0, "actions": {}, "messages": {}, "runs": None, "explore": {}, "morning": "",
                      **pm.jload(STATE, {})}

    # ─────────── sending ───────────
    def save(self):
        with self.mutex:
            limit = time.time() - VALIDITY
            self.state["actions"] = {k: v for k, v in self.state["actions"].items() if v["ts"] > limit}
            self.state["messages"] = dict(list(self.state["messages"].items())[-300:])
            private(STATE, self.state)

    def button(self, text, what, /, **d):
        """Telegram limits a button to 64 bytes: it only carries a number, the action stays on the computer."""
        n = secrets.token_hex(8)
        with self.mutex:
            self.state["actions"][n] = {"what": what, "ts": time.time(), **d}
        return {"text": text[:60], "callback_data": n}

    def say(self, text, buttons=(), subject=None, ask=False, edit=None):
        """`subject`: what the message is about, so that a reply knows where to go. `edit`: message to replace."""
        k = {"chat_id": self.conf["chat"], "text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
        if buttons:
            k["reply_markup"] = {"inline_keyboard": [b if isinstance(b, list) else [b] for b in buttons if b]}
        elif ask:
            k["reply_markup"] = {"force_reply": True}
        if edit:
            with contextlib.suppress(Outage):   # too old or deleted: send a new message
                self.api("editMessageText", message_id=edit, **k)
                return self.save()
        try:
            m = self.api("sendMessage", **k)
        except Outage as x:
            if x.code != 400:
                raise
            k.pop("parse_mode")                  # formatting refused: the text goes through anyway
            m = self.api("sendMessage", **{**k, "text": html.unescape(re.sub(r"</?(b|i|code|pre)>", "", text))[:4000]})
        if subject:
            with self.mutex:
                self.state["messages"][str(m["message_id"])] = subject
        self.save()
        return m

    # ─────────── what is visible ───────────
    def shown(self):
        return {p.id: p for p in pm.ranked() if visible(p)}

    def project(self, txt):
        P, s = self.shown(), pm_tracking.normal(txt)
        p = P.get(str(txt)) or next((p for p in P.values() if s and s in pm_tracking.normal(p.id + " " + p.name)), None)
        if not p:
            raise ag.Refused(t("Unknown project, or hidden in Telegram."))
        return p

    def visible_run(self, rid):
        r = ag.load_run(str(rid))
        if r["project"] not in self.shown():
            raise ag.Refused(t("This project is hidden in Telegram: see it on the computer."))
        return r

    def elements(self, block):
        """Elements of a "Today" block without the hidden projects, and how many were hidden."""
        P, j = self.shown(), pm_today.today()
        xs = ([{**i, "kind": "waiting", "cause": g["cause"]} for g in j["waiting"] for i in g["items"]]
              if block == "waiting" else j[block])
        ok = [x for x in xs if x["project"] in P]
        return ok, len(xs) - len(ok)

    def element(self, key):
        for block in ("for_you", "ready", "check", "waiting"):
            for x in self.elements(block)[0]:
                if x.get("key") == key:
                    return x
        raise ag.Refused(t("It is already settled, or the card changed in the meantime."))

    # ─────────── lists ───────────
    def numbers(self, xs, what, start=0, more=None, **d):
        """Numbered buttons for `xs` (already cut), and a button for the next page."""
        b = [self.button(str(start + n), what, **{**d, **x}) for n, x in enumerate(xs, 1)]
        return [b[i:i + 4] for i in range(0, len(b), 4)] + ([[more]] if more else [])

    def blocks(self):
        return {"for_you": t("For you"), "ready": t("Ready to launch"), "waiting": t("Waiting"), "check": t("To check"),
                "decisions": t("To decide")}

    def kinds(self):
        return {"decision": t("decision"), "question": t("an agent's question"), "followup": t("left by an agent"),
                "pr": t("PR to review"), "correction": t("card to correct"), "proposal": t("proposed"),
                "triage": t("to sort"), "report": t("session report"), "repo": t("repository"), "tracking": t("progress"),
                "job": t("job to approve")}

    def block(self, name, start=0):
        xs, hidden = self.elements("for_you" if name == "decisions" else name)
        if name == "decisions":                  # what asks for a choice: questions, decisions, steps that talk about one
            xs = [x for x in xs if x["kind"] in ("decision", "question")
                  or (x["kind"] == "step" and CHOICE.search(pm_tracking.normal(x["title"])))]
        page = xs[start:start + 6]
        lines = [f"<b>{self.blocks()[name]}</b> ({len(xs)})"]
        for n, x in enumerate(page, start + 1):
            k = self.kinds().get(x.get("kind") or x.get("origin"), "")
            extra = t("waiting for: {c}", c=x["cause"]) if name == "waiting" else k
            lines.append(f"{n}. {esc(x['title'], 170)}{size_label(x.get('size'))}\n   <i>{esc(x['name'], 50)}"
                         f"{', ' + esc(extra, 80) if extra else ''}</i>")
        if not page:
            lines.append(t("Nothing here.") if name != "ready" else t("No step ready. /explore can propose some."))
        if hidden and name != "decisions":
            lines.append("\n" + t("{n} more on projects hidden here: see them on the computer.", n=hidden))
        elif hidden:
            lines.append("\n" + t("{n} element(s) “for you” are on projects hidden here. To handle them from Telegram, "
                                  "on the computer: <code>pm set &lt;project&gt; telegram yes</code>", n=hidden))
        more = self.button(t("More ▸"), "block", name=name, start=start + 6) if len(xs) > start + 6 else None
        b = self.numbers([{"key": x["key"]} for x in page], "see", start, more)
        if name == "ready" and len(xs) > 1:
            b.append([self.button(t("Launch several"), "batch")])
        self.say("\n".join(lines), b)

    def today(self):
        N, hidden = {}, 0
        for k in ("for_you", "ready", "waiting", "check", "running"):
            N[k], c = self.elements(k)
            hidden += c
        lines = [t("<b>Today</b>: {a} for you, {b} to launch, {c} running",
                   a=len(N["for_you"]), b=len(N["ready"]), c=len(N["running"]))]
        for k in ("for_you", "ready"):
            if N[k]:
                lines.append(f"\n<b>{self.blocks()[k]}</b>")
            lines += [f"• {esc(x['title'], 140)}\n   <i>{esc(x['name'], 50)}</i>" for x in N[k][:4]]
        if hidden:
            lines.append("\n" + t("{n} element(s) on projects hidden here: see them on the computer.", n=hidden))
        b = [self.button(f"{self.blocks()[k]} ({len(N[k])})", "block", name=k)
             for k in ("for_you", "ready", "waiting", "check") if N[k]]
        self.say("\n".join(lines), [b[i:i + 2] for i in range(0, len(b), 2)]
                 + [[self.button(t("To decide"), "block", name="decisions"), self.button(t("Projects"), "projects")]])

    # ─────────── one element ───────────
    def ui(self, text, name, ok, /, **d):
        """A button that does the same as the interface: same action, same checks."""
        return self.button(text, "ui", name=name, d=d, ok=ok)

    def see(self, key):
        x = self.element(key)
        k, pid = x.get("kind") or x["origin"], x["project"]
        head = f"<b>{esc(x['title'], 500)}</b>\n<i>{esc(x['name'], 60)}</i>{size_label(x.get('size'))}"
        detail, keep = esc(x.get("detail"), 900), []
        if x.get("id"):
            keep = [self.ui(t("Keep"), "proposal", t("Added to the card."), project=pid, id=x["id"], choice="accept"),
                    self.ui(t("Discard"), "proposal", t("Discarded, it will not be proposed again."), project=pid,
                            id=x["id"], choice="reject")]
        if k == "question":
            return self.run(x["run"])
        if k == "decision":
            return self.decision(pid, x["id"])
        if k in ("step", "triage", "waiting", "card"):
            return self.step(pid, x["raw"])
        if k == "proposal" and x.get("origin") or k == "proposal" and "criterion" in x:
            return self.confirm(self.project(pid), x["title"], t("{m}\n\nDone when: {c}", m=x["mission"], c=x["criterion"]),
                                keep, id=x["id"])
        if k == "proposal":
            who = t("waiting for: {w}", w=x["wait"]) if x["who"] == "wait" else t("to be done by you")
            return self.say(f"{head}\n\n{t('Proposed step, {who}.', who=esc(who))}\n{detail}\n\n"
                            f"<i>{t('Source:')} {self.source(x)}</i>", [keep])
        if k == "correction":
            return self.say(f"{head}\n\n<b>{t('Before')}</b>\n{esc(x['old'], 600)}\n\n<b>{t('After')}</b>\n"
                            f"{esc(x['new'], 600) or t('line removed, or step ticked')}\n\n{detail}\n"
                            f"<i>{t('Source:')} {self.source(x)}</i>",
                            [[self.ui(t("Correct the card"), "proposal", t("Card corrected."), project=pid, id=x["id"],
                                      choice="accept"),
                              self.ui(t("Leave it"), "proposal", t("Card left as is."), project=pid, id=x["id"],
                                      choice="reject")]])
        if k == "job":
            return self.job(x["job"])
        if k == "followup":
            return self.say(head, [[self.ui(t("Done"), "followup", t("Marked as done."), run=x["run"], i=x["i"], done=True),
                                    self.button(t("See the agent"), "run", run=x["run"])]], {"run": x["run"]})
        if k == "pr":
            ci = {"ok": t("CI green"), "failed": t("CI failing"), "running": t("CI running")}.get(x["ci"], t("no CI"))
            return self.say(f"{head}\n\n" + t("PR {n} of {repo}, {ci}.", n=x["number"], repo=esc(x["repo"], 60), ci=ci),
                            [{"text": t("Open the PR"), "url": x["url"]}] if x["url"].startswith("https://") else ())
        b = [self.ui(t("Retry the report"), "summarize", t("Report started again."), project=pid)] if k == "report" else []
        self.say(f"{head}\n\n{detail}", b + [self.button(t("Open the project"), "project", project=pid)])

    def source(self, x):
        s = x.get("source") or {}
        return f"{esc(s.get('file'), 120)}: “{esc(s.get('excerpt'), 220)}”"

    def explanation(self, p, title):
        """The start of a decision's message: what to understand before deciding."""
        f = pm_brief.brief(p, title)
        if not f:
            return "", None
        s = f"\n\n{esc(f['summary'], 900)}\n\n<b>{t('At stake')}</b>: {esc(f['stakes'], 500)}"
        n = len(f["questions"])
        return s + ("\n\n" + t("{n} questions to settle.", n=n) if n > 1 else ""), f

    def decision_buttons(self, f, **target):
        if f:
            return [[self.button(t("See the options and decide"), "q", n=0, choices=[], **target)],
                    [self.button(t("Postpone"), "postpone", **target)]]
        return [[self.button(t("Explain this decision"), "explain", **target), self.button(t("Postpone"), "postpone", **target)]]

    def postpone(self, target, days=None):
        if days is None:
            return self.say(t("Postpone until when?"), [[self.button(t("A week"), "postpone", days=7, **target),
                            self.button(t("A month"), "postpone", days=30, **target),
                            self.button(t("No date"), "postpone", days=0, **target)]])
        due = (pm.now().date() + dt.timedelta(days=days)).isoformat() if days else ""
        d = {"id": target["id"]} if target.get("id") else {"text": target["raw"]}
        self.do("postpone", t("Postponed: it will come back on {d}.", d=due) if due else
                t("Postponed without a date. It is in /waiting."), project=target["project"], due=due, **d)

    def question(self, target, n, choices):
        """One question at a time: context, options, consequences. At the last one, the decision is recorded."""
        p = self.project(target["project"])
        title = self.proposal(p.id, target["id"])["question"] if target.get("id") else pm_tracking.parse(target["raw"])["title"]
        f = pm_brief.brief(p, title)
        if not f:
            raise ag.Refused(t("The explanation changed. /decisions to start again."))
        Q = f["questions"]
        if n >= len(Q):
            return self.conclude(target, choices[0] if len(Q) == 1 else " ; ".join(f"{q['question']} {c}" for q, c in zip(Q, choices)))
        q, lines = Q[n], []
        for i, o in enumerate(q["options"], 1):
            lines.append(f"<b>{i}. {esc(o['choice'], 160)}</b>{t(' (recommended)') if o['choice'] == q['recommendation'] else ''}"
                         + "".join(f"\n   {s} {esc(o[k], 260)}" for s, k in (("+", "pro"), ("−", "con")) if o[k]))
        self.say((f"<i>{t('Question {a} of {b}', a=n + 1, b=len(Q))}</i>\n" if len(Q) > 1 else "")
                 + f"<b>{esc(q['question'], 300)}</b>\n\n{esc(q['context'], 600)}\n\n" + "\n\n".join(lines)
                 + f"\n\n<i>{t('Why this advice') if q['recommendation'] else t('No advice')}: {esc(q['reason'], 400)}\n"
                 f"{t('Source:')} {esc(q['source']['file'], 120)}</i>\n\n<i>{t('Or reply to this message with your own answer.')}</i>",
                 [self.button(f"{i}. {o['choice']}", "q", n=n + 1, choices=[*choices, o["choice"]], **target)
                  for i, o in enumerate(q["options"], 1)],
                 {"field": "q", "n": n + 1, "choices": choices, **target})

    def conclude(self, target, choice):
        pid = self.project(target["project"]).id
        if target.get("id"):
            q = pm_explore.answer(pid, target["id"], choice)["question"]
        else:
            q = pm_tracking.parse(target["raw"])["title"]
            self.do("decide-step", "", project=pid, text=target["raw"], choice=choice)
        self.say(t("Decision recorded: {q} → <b>{c}</b>", q=esc(q, 300), c=esc(choice, 900)),
                 [self.button(t("Launch an agent to apply it"), "apply", project=pid, question=q, answer=choice)])

    def apply(self, a):
        m = (f"Decision of {pm.user()} to apply\nQuestion: {a['question']}\nAnswer: {a['answer']}\n\nDo what this decision "
             "allows now, and only that. Update the project's tracking or decision documents that talk about it. If the "
             "answer is not enough to act, stop and ask the question.")
        self.confirm(self.project(a["project"]), m, mission=m)

    def explain(self, target):
        p = self.project(target["project"])
        pm_brief.launch(p, self.proposal(p.id, target["id"])["question"] if target.get("id") else target["raw"])
        self.say(t("An agent reads the project and prepares the explanation. I will send it in a minute or two."))

    def step(self, pid, raw):
        """A step of the card, with everything that can be done with it."""
        p = self.project(pid)
        x = next((x for x in pm_tracking.steps(p) if x["raw"] == raw and not x["done"]), None)
        if not x:
            raise ag.Refused(t("This step changed in the meantime."))
        who = {"ai": t("an agent can do it"), "me": t("to be done by you"), "wait": t("waiting for: {w}", w=x["wait"]),
               "": t("not sorted yet")}
        retype = lambda s, q: self.ui(s, "retype", t("Step updated."), project=pid, text=raw, who=q, wait="")      # noqa: E731
        k = {"project": pid, "raw": raw}
        b = [[self.ui(t("Done"), "step", t("Step ticked."), project=pid, text=raw, done=True),
              self.button(t("Decide"), "ask", field="decision", **k)],
             [retype(s, q) for s, q in ((t("For an agent"), "ai"), (t("For me"), "me")) if x["who"] != q]
             + [self.button(t("Waiting for…"), "ask", field="wait", **k)],
             [self.button(t("Due date"), "ask", field="due", **k)]
             + [self.ui(s, "retype", t("Size recorded."), project=pid, text=raw, size=v)
                for s, v in ((t("< 1 h"), "S"), (t("½ day"), "M"), (t("More"), "L")) if x["size"] != v]]
        expl, f = self.explanation(p, x["title"])
        if x["who"] == "ai":
            b.insert(0, [self.button(t("Launch an agent"), "prepare", **k)])
        elif x["who"] == "me":
            b = self.decision_buttons(f, **k) + b
        self.say(f"<b>{esc(x['title'], 600)}</b>\n<i>{esc(p.name, 60)}</i>{expl}\n\n{esc(who[x['who']], 120)}{size_label(x['size'])}"
                 + (t(", before {d}", d=x["due"]) if x["due"] else "")
                 + f"\n\n<i>{t('To decide, you can also reply to this message with your decision.')}</i>", b,
                 {"field": "decision", **k})

    def decision(self, pid, iid):
        i = self.proposal(pid, iid)
        expl, f = self.explanation(pm.Project(pid), i["question"])
        self.say(f"<b>{esc(i['question'], 400)}</b>\n<i>{esc(pm.Project(pid).name, 60)}</i>{expl}\n\n{esc('' if f else i['reason'], 600)}"
                 + ("\n\n" + t("Recommended: {r}", r=esc(i["recommendation"], 200)) if i.get("recommendation") else "")
                 + f"\n\n<i>{t('Source:')} {self.source(i)}</i>\n\n<i>{t('Choose, or reply to this message with your own decision.')}</i>",
                 self.decision_buttons(f, project=pid, id=iid)
                 + ([] if f else [self.button(o, "decide", project=pid, id=iid, choice=o) for o in i["options"]])
                 + [self.ui(t("Discard the question"), "proposal", t("Question discarded."), project=pid, id=iid, choice="reject")],
                 {"project": pid, "decision": iid})

    def proposal(self, pid, iid):
        i = next((i for i in pm_explore.read(self.project(pid).id)["items"] if i["id"] == iid and i["status"] == "proposed"), None)
        if not i:
            raise ag.Refused(t("This proposal has already been handled or replaced."))
        return i

    # ─────────── projects ───────────
    def projects(self, start=0):
        P = sorted(self.shown().values(), key=lambda p: p.meta.get("status") != "active")
        lines = [f"<b>{t('Projects')}</b>"]
        for n, p in enumerate(P[start:start + 8], start + 1):
            st = p.meta.get("status", "")
            lines.append(f"{n}. {esc(p.name, 60)}: {self.progress(p)}" + (f", {esc(word('status', st))}" if st != "active" else ""))
        more = self.button(t("More ▸"), "projects", start=start + 8) if len(P) > start + 8 else None
        self.say("\n".join(lines), self.numbers([{"project": p.id} for p in P[start:start + 8]], "project", start, more))

    def progress(self, p):
        m = pm_tracking.measure(p) or {}
        return f"{p.progress()} % ({m['done']}/{m['total']})" if "pct" in m else t("{n} % estimated", n=p.progress())

    def card(self, pid):
        p = self.project(pid)
        m, opened = p.meta, [x for x in pm_tracking.steps(p) if not x["done"]]
        lines = [f"<b>{esc(p.name, 80)}</b>", f"{esc(word('status', m.get('status', '')))}, {self.progress(p)}"
                 + (t(", priority {n}", n=esc(m["priority"])) if m.get("priority") else "")
                 + (t(", due {d}", d=esc(m["due"])) if m.get("due") else "")]
        if p.sections.get("state"):
            lines.append(f"<b>{esc(word('section', 'state'))}</b>\n" + plain(p.sections["state"], 1400))
        if p.sections.get("blockers"):
            lines.append(f"<b>{t('Blockers')}</b>\n" + plain(p.sections["blockers"], 700))
        reps = [t("{name} ({branch}): {n} uncommitted", name=d["name"], branch=d["branch"], n=d["changes"])
                + (t(", {n} unpushed", n=d["unpushed"]) if d["unpushed"] else "") + "".join(f", PR {x['number']}" for x in d["prs"])
                for d in pm.jload(pm.STATE / "repos.json", {}).get(pid, [])]
        lines += [f"<b>{t('Repositories')}</b>\n" + esc("\n".join(reps), 500)] if reps else []
        k = {"project": pid}
        fields = [(t("Priority"), "priority"), (t("Status"), "status"), (t("Due date"), "due")] \
            + [(t("Progress"), "progress")] * (not m.get("tracking"))
        self.say("\n\n".join(lines), [
            [self.button(t("Steps ({n})", n=len(opened)), "steps", **k), self.button(t("Explore"), "explore", **k), self.button(t("Audit"), "audit", **k)],
            [self.button(t("Technical report"), "article", kind="report", **k), self.button(t("Article draft"), "article", kind="paper", **k)],
            [self.button(t("Free mission"), "ask", field="mission", **k), self.button(t("Add a step"), "ask", field="step", **k)],
            [self.button(s, "set", field=c, **k) for s, c in fields],
            [self.button(t("Record an event"), "ask", field="event", **k), self.button(t("History"), "history", **k)]])

    def steps(self, pid, start=0):
        p = self.project(pid)
        xs = [x for x in pm_tracking.steps(p) if not x["done"]]
        mark = {"ai": t("agent"), "me": t("you"), "": t("to sort")}
        lines = [t("<b>Open steps</b>, {name}", name=esc(p.name, 60))] + [
            f"{n}. {esc(x['title'], 170)}\n   <i>{esc(mark.get(x['who']) or t('waiting for: {w}', w=x['wait']), 80)}</i>"
            for n, x in enumerate(xs[start:start + 8], start + 1)]
        more = self.button(t("More ▸"), "steps", project=pid, start=start + 8) if len(xs) > start + 8 else None
        self.say("\n".join(lines) if xs else t("No open step."),
                 self.numbers([{"project": pid, "raw": x["raw"]} for x in xs[start:start + 8]], "step", start, more))

    def set_field(self, pid, field):
        p = self.project(pid)
        if field in ("due", "progress"):
            return self.ask({"project": pid, "field": field})
        values = [(word("status", v), v) for v in pm_ui.STATUSES] if field == "status" else \
            [(f"{n}" + t(" (highest)") * (n == 1), str(n)) for n in range(1, 6)] + [(t("None"), "")]
        label = t("Status") if field == "status" else t("Priority")
        b = [self.ui(s, "card", f"{label}: {s}.", project=pid, field=field, value=v) for s, v in values]
        current = word("status", p.meta.get(field, "")) if field == "status" else p.meta.get(field)
        self.say(t("{label} of {name}? Currently: {v}.", label=label, name=esc(p.name, 60), v=esc(current) or t("none")),
                 [b[i:i + 2] for i in range(0, len(b), 2)])

    def history(self, pid):
        p = self.project(pid)
        self.say(t("<b>History</b>, {name}", name=esc(p.name, 60)) + "\n\n" + ("\n".join(
            f"{x['date']} <b>{word('event', x['type'])}</b> {esc(x['text'], 200)}" for x in p.timeline()[-14:]) or t("Nothing yet.")))

    def journal(self):
        """Latest reports. A file mixes every project: only the passages of visible projects go through."""
        names, lines = {p.name for p in self.shown().values()}, []
        for f in sorted(pm.REPORTS.glob("*.md"), reverse=True)[:5]:
            for title, body in reversed(re.findall(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", f.read_text(encoding="utf-8"), re.S | re.M)):
                hour, _, name = title.partition(" — ")
                if name.strip() in names and len(lines) < 5:
                    lines.append(f"<b>{f.stem} {esc(hour)}, {esc(name, 60)}</b>\n{esc(body, 550)}")
        self.say("\n\n".join(lines) or t("No recent report."))

    # ─────────── input ───────────
    def questions(self):
        return {"decision": t("Your decision?"), "wait": t("What is blocking? (a person, hardware…)"),
                "due": t("Due date, as 2027-01-15?"), "step": t("Which step to add?"),
                "mission": t("Which mission to hand to the agent?"), "event": t("What should be recorded in the timeline?"),
                "progress": t("Progress, from 0 to 100?")}

    def ask(self, subject):
        p = self.project(subject["project"])
        what = pm_tracking.parse(subject["raw"])["title"] if subject.get("raw") else p.name
        prompt = t("Due date, as 2027-01-15? (“none” to remove it)") if subject["field"] == "due" and not subject.get("raw") \
            else self.questions()[subject["field"]]
        self.say(f"<b>{prompt}</b>\n<i>{esc(what, 300)}</i>", subject=subject, ask=True)
        self.state["input"] = {**subject, "ts": time.time()}       # the next message answers it, even without "reply"
        self.save()

    def receive(self, s, text):
        p, field = self.project(s["project"]), s["field"]
        text = " ".join(text.split()) if field != "mission" else text
        k = {"project": p.id, "text": s.get("raw")}
        if field == "decision":
            self.conclude(s, text)
        elif field == "q":
            self.question({x: s[x] for x in ("project", "raw", "id") if x in s}, s["n"], [*s["choices"], text])
        elif field == "wait":
            self.do("retype", t("Now waiting: {w}", w=text), **k, who="wait", wait=text)
        elif field == "due" and s.get("raw"):
            self.do("retype", t("Due date: {d}", d=text), **k, due=text)
        elif field == "step":
            self.do("new-step", "", project=p.id, text=text)
            self.step(p.id, pm_tracking.steps(pm.Project(p.id))[-1]["raw"])
        elif field == "event":
            b = [self.ui(n, "event", t("Added to the timeline."), project=p.id, type=ty, text=text)
                 for n, ty in ((t("Decision"), "DECISION"), (t("Milestone"), "MILESTONE"), (t("Addition"), "ADDED"))]
            self.say(f"“{esc(text, 200)}”\n" + t("What is it?"), [b])
        elif field in ("due", "progress"):
            v = "" if pm_tracking.normal(text) in ("none", "no", "aucune", "aucun", "non") else text.rstrip(" %")
            label = t("Due date") if field == "due" else t("Progress")
            self.do("card", f"{label}: {v or t('none')}", project=p.id, field=field, value=v)
        else:
            self.confirm(p, text, mission=text, **({"after": s["after"]} if s.get("after") else {}))

    def do(self, name, ok, /, **d):
        """An interface action, never on a hidden project."""
        if "run" in d:
            self.visible_run(d["run"])
        if "project" in d:
            d["project"] = self.project(d["project"]).id
        pm_ui.ACTIONS[name](d)
        if ok:
            self.say(esc(ok, 600))

    # ─────────── agents ───────────
    def agents(self):
        P = self.shown()
        runs = [r for r in ag.all_runs() if r["project"] in P][:8]
        if not runs:
            return self.say(t("No agent yet. /launch proposes some."))
        self.say(f"<b>{t('Agents')}</b>\n" + "\n".join(f"{n}. {esc(r['name'], 50)}: {ag.status_label(r['status'])}\n"
                                                      f"   {esc(self.title(r), 120)}" for n, r in enumerate(runs, 1)),
                 self.numbers([{"run": r["id"]} for r in runs], "run"))

    # ─────────── heavy jobs ───────────
    def job_line(self, j, f=None):
        f, when = f or {}, ""
        if j["status"] == "running":
            when = t("since {h}", h=pm_compute.clock(j["start"])) + (t(", end {e}", e=pm_compute.clock(f["end"])) if f.get("end") else "")
        elif j["status"] == "queued":
            when = t("start {s}", s=pm_compute.clock(f["start"])) if f.get("start") else t("start unknown")
        return (f"<b>{esc(j['name'], 50)}</b>: {pm_compute.status_label(j['status'])}"
                + (f", {esc(when, 60)}" if when else "") + f"\n   <code>{esc(j['cmd'], 120)}</code>\n   "
                + esc(pm_compute.resources(j), 80))

    def jobs(self):
        P, v = self.shown(), pm_compute.view()
        m = v["machine"]
        live = [j for j in v["jobs"] if j["status"] in pm_compute.LIVE]
        mine = [j for j in live if j["project"] in P]
        lines = [t("<b>Machine</b>: processor {l}, memory {f} free. {why}: jobs may take {s}.", l=f"{m['load']:.0%}",
                   f=pm_compute.size(m["ram_free"]), why=esc(m["why"].capitalize(), 80), s=f"{m['share']:.0%}")]
        lines += [f"{n}. " + self.job_line(j, j.get("forecast")) for n, j in enumerate(mine[:8], 1)]
        if not live:
            lines.append(t("No job queued or running."))
        if len(live) > len(mine):
            lines.append(t("{n} more on projects hidden here: see them on the computer.", n=len(live) - len(mine)))
        self.say("\n\n".join(lines), self.numbers([{"job": j["id"]} for j in mine[:8]], "job"))

    def job(self, jid):
        j = pm_compute.load_job(jid)
        if j["project"] not in self.shown():
            raise ag.Refused(t("This project is hidden in Telegram: see it on the computer."))
        f = next((x.get("forecast") for x in pm_compute.view()["jobs"] if x["id"] == jid), None)
        b = []
        if j["status"] == "approval":
            b.append(self.ui(t("Approve"), "job-approve", t("Approved: the job leaves as soon as it fits."), job=jid))
        if j["status"] in pm_compute.LIVE:
            b.append(self.ui(t("Refuse") if j["status"] == "approval" else t("Stop") if j["status"] == "running"
                             else t("Remove from the queue"), "job-stop", t("Done."), job=jid))
        why = f"\n<i>{esc(j['why'], 200)}</i>" if j.get("why") and j["status"] == "queued" else ""
        msg = f"\n{esc(j['message'], 300)}" if j.get("message") else ""
        log = esc(pm_compute.tail(jid, 12), 1500) if j["kind"] == "local" and j["status"] not in ("approval", "queued") else ""
        self.say(self.job_line(j, f) + why + msg + (f"\n\n<pre>{log}</pre>" if log else "")
                 + (f"\n\n<i>{t('Asked by an agent.')}</i>" if j.get("by") else ""), [b] if b else ())

    def title(self, r):
        return r["mission"] or " ; ".join(pm_tracking.parse(x)["title"] for x in r["steps"])

    def run(self, rid):
        """An agent: its state, its final message, what it leaves to do."""
        r = self.visible_run(rid)
        alive = r["status"] in ("running", "queued")
        lines = [f"<b>{esc(r['name'], 60)}</b>: " + t("agent {s}", s=ag.status_label(r["status"])),
                 f"<i>{esc(self.title(r), 250)}</i>"]
        b = []
        if alive:
            with contextlib.suppress(Exception):
                s = ag.stream(rid)
                last = next((i for i in reversed(s.items) if i["k"] == "msg"), None)
                lines += [plain(last["text"], 900)] if last else []
                lines += ["\n".join(f"• {esc(a['title'], 80)}: {ag.status_label(a['state'])}"
                                    for a in list(s.agents.values())[-6:])] if s.agents else []
            a = ag.held(r) if r["status"] == "queued" else None
            if a and a["status"] in ("running", "queued"):
                lines.append(f"<i>{t('Will leave when the previous agent has finished.')}</i>")
            elif a:
                lines.append("<i>" + t("Held: the previous agent is {s}. It will leave when that one has finished.",
                                       s=ag.status_label(a["status"])) + "</i>")
                b.append([self.button(t("Launch anyway"), "go_anyway", run=rid), self.button(t("See the previous one"), "run", run=a["id"])])
            b.append([self.button(t("Queue an agent after it"), "ask", field="mission", project=r["project"], after=rid)])
            b.append([self.button(t("Refresh"), "run", run=rid),
                      self.button(t("Stop") if r["status"] == "running" else t("Remove from the queue"), "stop", run=rid)])
        else:
            lines.append(plain(r["message"], 2200))
            left = [(i, a) for i, a in enumerate(r.get("for_you") or []) if not a["done"]]
            lines += [f"<b>{t('For you')}</b>"] * bool(left) + [f"{n}. {esc(a['text'], 250)}" for n, (_, a) in enumerate(left, 1)]
            b += [[self.button(t("Done: {n}", n=n), "followup", run=rid, i=i) for n, (i, _) in enumerate(left, 1)]] * bool(left)
            for x in ag.followers(rid) if r["status"] != "done" else []:
                lines.append(f"<b>{t('Held after it')}</b>\n{esc(self.title(x), 200)}")
                b.append([self.button(t("Launch the follower anyway"), "go_anyway", run=x["id"])])
            b.append([self.button(t("See the changes"), "changes", run=rid), self.button(t("Continue"), "continue", run=rid)])
            lines.append(f"<i>{t('Reply to this message to write to the agent.')}</i>")
        self.say("\n\n".join(x for x in lines if x), b, {"run": rid})

    def changes(self, rid, full=False):
        r = self.visible_run(rid)
        d = r.get("cwd") if os.path.isdir(r.get("cwd") or "") else r["folder"]
        if not ag.is_git(d):
            return self.say(t("This folder is not a git repository: no list of changes."))
        if full:
            diff = pm.git(d, "diff", "HEAD", raw=True)
            if not diff:
                return self.say(t("No uncommitted change in tracked files."))
            return self.api("sendDocument", wait=60, document=(f"{r['project']}.diff", diff.encode()[:5_000_000]),
                            chat_id=self.conf["chat"])
        since = f"--since=@{int(r['created'])}"
        commits = pm.git(d, "log", since, "--pretty=format:%h %s")
        new = [x[3:] for x in pm.git(d, "status", "--porcelain").splitlines() if x.startswith("??")]
        stat = pm.git(d, "diff", "HEAD", "--stat=60", "--stat-count=25")
        lines = [f"<b>{t('Commits since the launch')}</b>\n" + esc(commits, 800)] if commits else [t("No commit.")]
        lines += [f"<b>{t('Uncommitted')}</b> {t('(your earlier changes included)')}\n<pre>" + esc(stat, 1800) + "</pre>"] if stat else []
        lines += [f"<b>{t('New files')}</b>\n" + esc("\n".join(new[:15]), 700)] if new else []
        self.say("\n\n".join(lines), [self.button(t("Get the full diff"), "diff", run=rid)] if stat else (), {"run": rid})

    # ─────────── launching ───────────
    def settings(self):
        c = pm.cfg()
        return {"model": c["agent_model"], "budget": c["agent_budget"], **self.state.get("settings", {})}

    def agent_settings(self):
        r = self.settings()
        tick = lambda v, w: "✓ " * (v == w)      # noqa: E731
        self.say(t("<b>Settings of the next agents</b>\nModel {m}, ceiling {b} $ per agent (API price).",
                   m=esc(r["model"]), b=r["budget"]),
                 [[self.button(tick(m, r["model"]) + m, "setting", field="model", value=m) for m in ag.MODELS],
                  [self.button(f"{tick(v, r['budget'])}{v} $", "setting", field="budget", value=v) for v in (2, 5, 10, 20)]])

    def confirm(self, p, title, details="", keep=(), **what):
        r = self.settings()
        b = [[self.button(t("Plan first, then autonomous"), "launch", project=p.id, mode="plan", **what)],
             [self.button(t("Launch, autonomous"), "launch", project=p.id, mode="auto", **what)],
             [self.button(t("Edit only"), "launch", project=p.id, mode="edit", **what),
              self.button(t("Analysis only"), "launch", project=p.id, mode="analysis", **what)]]
        d = next((x for x in p.paths() if x.is_dir()), None)
        if d and ag.is_git(d):
            b.append([self.button(t("Autonomous, in an isolated copy"), "launch", project=p.id, mode="auto", worktree=True, **what)])
        follow = what.get("after") or (d and ag.last_in(str(d), ag.all_runs()))
        self.say(f"<b>{t('Queue an agent after it?') if follow else t('Launch an agent?')}</b>\n{esc(p.name, 60)}\n\n{esc(title, 900)}"
                 + (f"\n\n<b>{t('Instructions written by the explorer')}</b>\n{esc(details, 2300)}" if details else "")
                 + "\n\n<i>" + t("{m}, at most {b} $ estimated at API price. /settings to change.", m=esc(r["model"]), b=r["budget"])
                 + (("\n" + t("An agent is already at work here: this one will leave when it has finished.")
                     + ("" if what.get("after") else t(" (except in an isolated copy)"))) if follow else "") + "</i>",
                 b + ([list(keep)] if keep else []) + [[self.button(t("Cancel"), "nothing")]])

    def prepare(self, pid, raw):
        p, x = self.project(pid), pm_tracking.parse(raw)
        k = pm_explore.accepted_step(p.id, x["title"]) or {}
        self.confirm(p, x["title"], t("{m}\n\nDone when: {c}", m=k["mission"], c=k["criterion"]) if k else "", raw=raw)

    def batch(self, keys=None, chosen=(), message=None):
        """Several steps at once: each press ticks or unticks, on the same message."""
        xs = [x for x in self.elements("ready")[0] if keys is None or x["key"] in keys][:8]
        keys, chosen = [x["key"] for x in xs], [c for c in chosen if any(x["key"] == c for x in xs)]
        lines = [t("<b>Launch several agents</b>\nOne agent per project. Press the numbers to choose.") + "\n"]
        lines += [f"{'☑' if x['key'] in chosen else '☐'} {n}. {esc(x['title'], 150)}\n   <i>{esc(x['name'], 50)}</i>"
                  for n, x in enumerate(xs, 1)]
        b = [self.button(("☑ " if c in chosen else "") + str(n), "batch", keys=keys,
                         chosen=[y for y in chosen if y != c] + [c] * (c not in chosen)) for n, c in enumerate(keys, 1)]
        b = [b[i:i + 4] for i in range(0, len(b), 4)]
        if chosen:
            b.append([self.button(t("Review and launch ({n})", n=len(chosen)), "batch_review", chosen=chosen)])
        self.say("\n".join(lines), b, edit=message)

    def batch_review(self, chosen):
        xs, r = [self.element(c) for c in chosen], self.settings()
        n = len({x["project"] for x in xs})
        lines = [t("<b>Launch {n} agent(s)?</b>", n=n)]
        for x in xs:
            lines.append(f"<b>{esc(x['title'], 200)}</b>\n<i>{esc(x['name'], 50)}</i>"
                         + ("\n" + t("Explorer's instructions: {m}", m=esc(x["mission"], max(200, 2400 // len(xs))))
                            if x.get("mission") else ""))
        lines.append("<i>" + t("{m}, at most {b} $ in all, estimated at API price. {k} at a time, the others wait for "
                               "their turn.", m=esc(r["model"]), b=f"{n * r['budget']:g}", k=pm.cfg()["agent_max"]) + "</i>")
        self.say("\n\n".join(lines), [[self.button(t("Plan first, then autonomous"), "batch_go", chosen=chosen, mode="plan")],
                                      [self.button(t("Launch, autonomous"), "batch_go", chosen=chosen, mode="auto"),
                                       self.button(t("Analysis only"), "batch_go", chosen=chosen, mode="analysis")],
                                      [self.button(t("Cancel"), "nothing")]])

    def batch_go(self, chosen, mode):
        items = [{"project": x["project"], "id": x.get("id"), "raw": x.get("raw")} for x in map(self.element, chosen)]
        res = pm_ui.do_launch_batch({"items": items, "mode": mode, **self.settings()})
        lines = [f"• {esc(pm.Project(x['project']).name, 60)}: {t('queued') if x['queued'] else t('launched')}"
                 for x in res["launched"]]
        lines += [f"• {esc(pm.Project(x['project']).name, 60)}: {t('refused')}, {esc(x['error'], 200)}" for x in res["refused"]]
        self.say("\n".join(lines) + "\n\n" + t("I will tell you when they are done."))

    def launch(self, a):
        p, r = self.project(a["project"]), self.settings()
        k = {"mode": a["mode"], "worktree": bool(a.get("worktree")), **r}
        if a.get("mission"):
            run = ag.launch(p, a["mission"], queue=True, after=a.get("after"), **k)
        else:                                    # same path as the interface's "Launch" button
            res = pm_ui.do_launch_batch({"items": [{"project": p.id, "id": a.get("id"), "raw": a.get("raw")}], **k})
            if res["refused"]:
                raise ag.Refused(res["refused"][0]["error"])
            run = ag.load_run(res["launched"][0]["id"])
        if run.get("after") and run["status"] == "queued":
            what = t("queued after the previous one, it will leave when that one has finished")
        elif run["status"] == "queued":
            what = t("queued, it will leave as soon as possible")
        else:
            what = t("launched")
        self.say(t("Agent {what}: {name}. I will tell you when it is done.", what=what, name=esc(p.name, 60)),
                 [self.button(t("Follow"), "run", run=run["id"])], {"run": run["id"]})

    # ─────────── receiving ───────────
    def allowed(self, sender, chat):
        return (sender or {}).get("id") == self.conf["user"] and (chat or {}).get("id") == self.conf["chat"] \
            and chat.get("type") == "private"

    def handle(self, u):
        m, q = u.get("message"), u.get("callback_query")
        if q and self.allowed(q.get("from"), (q.get("message") or {}).get("chat")):
            with contextlib.suppress(Outage):
                self.api("answerCallbackQuery", callback_query_id=q["id"])
            act = lambda: self.action(str(q.get("data")), q["message"].get("message_id"))      # noqa: E731
        elif m and self.allowed(m.get("from"), m.get("chat")):
            act = lambda: self.message(m)      # noqa: E731
        else:
            return                               # unknown: not even an answer
        try:
            act()
        except ValueError as x:                  # Refused included
            self.say(f"⚠ {esc(x, 500)}")
        except Outage:
            raise
        except Exception as x:
            pm.emit("error", None, where="telegram", msg=f"{type(x).__name__}: {x}"[:300])
            self.say(t("⚠ Internal error, recorded in the computer's log."))

    ONCE = ("launch", "go_anyway", "batch_go", "decide", "continue", "nothing", "ui", "all", "explain")  # a double press acts once

    def action(self, n, message=None):
        with self.mutex:
            a = self.state["actions"].get(n)
            if not a or a["ts"] < time.time() - VALIDITY:
                return self.say(t("This button is no longer valid. /today to start again."))
            if a["what"] in self.ONCE:
                del self.state["actions"][n]
            self.state.pop("input", None)        # another gesture cancels the pending question
            self.save()
        what, g, target = a["what"], a.get, {k: a[k] for k in ("project", "raw", "id") if k in a}
        screens = {
            "nothing": lambda: self.say(t("Cancelled, nothing was sent.")), "launch": lambda: self.launch(a),
            "block": lambda: self.block(a["name"], g("start", 0)), "see": lambda: self.see(a["key"]),
            "ui": lambda: self.do(a["name"], a["ok"], **a["d"]),
            "projects": lambda: self.projects(g("start", 0)), "project": lambda: self.card(a["project"]),
            "steps": lambda: self.steps(a["project"], g("start", 0)), "step": lambda: self.step(a["project"], a["raw"]),
            "set": lambda: self.set_field(a["project"], a["field"]), "history": lambda: self.history(a["project"]),
            "ask": lambda: self.ask({k: a[k] for k in ("project", "field", "raw", "after") if k in a}),
            "go_anyway": lambda: self.do("go", t("Off it goes, or as soon as a place frees up."), run=a["run"]),
            "prepare": lambda: self.prepare(a["project"], a["raw"]),
            "batch": lambda: self.batch(g("keys"), g("chosen", ()), message if g("keys") else None),
            "batch_review": lambda: self.batch_review(a["chosen"]), "batch_go": lambda: self.batch_go(a["chosen"], a["mode"]),
            "q": lambda: self.question(target, a["n"], a["choices"]), "explain": lambda: self.explain(target),
            "postpone": lambda: self.postpone(target, g("days")),
            "apply": lambda: self.apply(a),
            "setting": lambda: self.setting(a["field"], a["value"]),
            "decision": lambda: self.decision(a["project"], a["id"]), "explore": lambda: self.explore(a["project"]), "audit": lambda: self.audit(a["project"]),
            "article": lambda: self.article(a["project"], a.get("kind", "report")),
            "proposed": lambda: self.see(f"p:{a['id']}"), "all": self.explore_all,
            "decide": lambda: self.conclude({"project": a["project"], "id": a["id"]}, a["choice"]),
            "run": lambda: self.run(a["run"]), "job": lambda: self.job(a["job"]), "changes": lambda: self.changes(a["run"]),
            "diff": lambda: self.changes(a["run"], True),
            "stop": lambda: self.do("stop", t("Stop requested."), run=a["run"]),
            "followup": lambda: self.do("followup", t("Marked as done."), run=a["run"], i=a["i"], done=True),
            "continue": lambda: self.do("reply", t("The agent resumes."), run=a["run"], text="continue")}
        screens[what]()

    def setting(self, field, value):
        self.state["settings"] = {**self.state.get("settings", {}), field: value}
        self.agent_settings()

    def explore(self, pid):
        p = self.project(pid)
        pm_explore.launch(p)
        self.say(t("Exploration of {name} started. I will send you the result.", name=esc(p.name, 60)))

    def audit(self, pid):
        p = self.project(pid)
        pm_audit.launch(p)
        self.say(t("Audit of {name} started: a few minutes. I will send you the score, the 10x lever and the plan.",
                   name=esc(p.name, 60)))

    def choose_audit(self):
        P = [p for p in self.shown().values() if p.meta.get("status") == "active" and p.paths()]
        self.say(t("Which project to audit? An agent reads it without changing anything, scores it and plans the few "
                   "changes that would multiply its progress."), [self.button(p.name, "audit", project=p.id) for p in P[:12]])

    def audited(self, p, a):
        if a.get("message"):
            return self.say(t("The audit of {name} failed: {m}", name=esc(p.name, 60), m=esc(a["message"], 300)))
        items = [i for i in pm_audit.plan_items(p.id, a) if i["status"] == "proposed"]
        weak = sorted(a["scores"], key=lambda x: x["score"])[:3]
        self.say(t("<b>{name}</b> audited: {score}", name=esc(p.name, 60), score="{}/{}".format(*pm_audit.total(a)))
                 + esc(pm_audit.trend(p.id, a), 60) + f"\n{esc(a['summary'], 500)}"
                 + (f"\n\n⚡ <b>{t('10x lever')}</b> {esc(a['boost'], 400)}" if a.get("boost") else "")
                 + "\n\n" + "\n".join(f"• {esc(pm_audit.label(x['axis']), 30)} {x['score']}/5: {esc(x['why'], 160)}" for x in weak)
                 + ("\n\n<b>" + t("Plan") + "</b>\n" + "\n".join(f"{n}. {esc(i['title'], 160)}" for n, i in enumerate(items, 1))
                    if items else ""),
                 [self.button((t("Launch: {x}") if i["who"] == "ai" else t("See: {x}")).format(x=i["title"]), "proposed", id=i["id"])
                  for i in items])

    def article(self, pid, kind="report"):
        p = self.project(pid)
        pm_article.launch(p, kind)
        self.say(t("Writing the article on {name}: several minutes. I will send you the PDF.", name=esc(p.name, 60)))

    def choose_article(self):
        P = [p for p in self.shown().values() if p.meta.get("status") == "active" and p.paths()]
        self.say(t("Which project? An agent reads its files and writes a technical report in LaTeX, every section with "
                   "its sources. For a draft of a scientific article, open the project's card."),
                 [self.button(p.name, "article", project=p.id, kind="report") for p in P[:12]])

    def written(self, p, w):
        if w.get("message"):
            return self.say(t("The article on {name} failed: {m}", name=esc(p.name, 60), m=esc(w["message"], 300)))
        line = t("<b>{title}</b>\n{v}/{n} section(s) backed by a quote, {todo} point(s) to complete.",
                 title=esc(w["title"], 200), v=w["verified"], n=w["sections"], todo=w["todo"])
        if not w.get("pdf"):
            return self.say(line + "\n" + t("pdflatex failed: {e}", e=esc(w.get("latex_error"), 300)))
        import pm_slides
        if not pm_slides.on_drive(p):           # a card saying `drive: no` keeps its documents on the computer
            return self.say(line + "\n" + t("On the computer only: <code>{f}</code>", f=esc(w["pdf"], 300)))
        self.say(line)
        self.api("sendDocument", wait=120, document=(Path(w["pdf"]).name, Path(w["pdf"]).read_bytes()[:45_000_000]),
                 chat_id=self.conf["chat"])

    def explore_all(self):
        pm_ui.do_explore({"all": True})
        self.say(t("Exploration of the active projects started, one after the other. I will send you each result."))

    def choose_exploration(self):
        P = [p for p in self.shown().values() if p.meta.get("status") == "active"]
        n = sum(p.meta.get("status") == "active" for p in pm.all_projects())
        self.say(t("Which project to explore? An agent reads its files without changing anything, then proposes what comes next."),
                 [self.button(p.name, "explore", project=p.id) for p in P[:12]]
                 + [self.button(t("All active projects ({n})", n=n), "all")])

    def message(self, m):
        text = (m.get("text") or "").strip()
        subject = self.state["messages"].get(str((m.get("reply_to_message") or {}).get("message_id")))
        pending = self.state.pop("input", None)
        if not subject and pending and time.time() - pending["ts"] < 600 and not text.startswith("/"):
            subject = pending
        cmd, _, rest = text.partition(" ")
        cmd, rest = cmd.split("@")[0].lower(), rest.strip()
        cmd = ALIASES.get(cmd, cmd)
        cmds = {
            "/today": self.today, "/launch": lambda: self.block("ready"), "/agents": self.agents, "/journal": self.journal,
            "/decisions": lambda: self.block("decisions"), "/check": lambda: self.block("check"),
            "/waiting": lambda: self.block("waiting"), "/settings": self.agent_settings, "/jobs": self.jobs,
            "/projects": lambda: self.card(rest) if rest else self.projects(),
            "/explore": lambda: self.explore(rest) if rest else self.choose_exploration(),
            "/audit": lambda: self.audit(rest) if rest else self.choose_audit(),
            "/article": lambda: self.article(rest) if rest else self.choose_article(),
            **{x: lambda: self.say(help_text()) for x in ("/start", "/help")}}
        if not text:
            self.say(t("I only read text."))
        elif cmd in cmds:
            cmds[cmd]()
        elif cmd == "/mission":
            name, _, mission = rest.partition(" ")
            if not mission.strip():
                raise ag.Refused(t("Example: /mission my-project Check that the tests pass and fix what breaks"))
            self.confirm(self.project(name), mission.strip(), mission=mission.strip())
        elif cmd.startswith("/"):
            self.say(t("Unknown command.") + "\n\n" + help_text())
        elif subject and "field" in subject:
            self.receive(subject, text)
        elif subject and "decision" in subject:
            self.conclude({"project": subject["project"], "id": subject["decision"]}, text)
        elif subject:
            self.do("reply", t("Message passed on, the agent resumes."), run=subject["run"], text=text)
        else:
            self.say(t("To write to an agent, reply to one of its messages.") + "\n\n" + help_text())

    # ─────────── notifying ───────────
    def watch(self):
        """What changed since the last pass: stopped agents, finished explorations, morning summary."""
        ag.advance_queue()
        P, runs = self.shown(), ag.all_runs()
        key = {r["id"]: f"{r['status']}:{r['turns']}" for r in runs}
        if self.state["runs"] is None:           # first time: the history is not news
            self.state["runs"] = key
            self.state["explore"] = {p.id: pm_explore.read(p.id).get("end") for p in pm.all_projects()}
            self.state["briefs"] = {p.id: pm_brief.read(p.id).get("end") for p in pm.all_projects()}
            self.state["articles"] = {p.id: (pm_article.last(p.id, done=False) or {}).get("ts") for p in pm.all_projects()}
            self.state["audits"] = {p.id: (pm_audit.last(p.id, done=False) or {}).get("id") for p in pm.all_projects()}
            return self.save()
        changed = False
        for r in runs:
            if key[r["id"]] != self.state["runs"].get(r["id"]):
                if r["status"] in ("running", "queued", "stopped"):
                    pass
                elif r["project"] in P:
                    self.notify(self.run, r["id"])
                else:
                    self.notify(self.say, t("An agent of a hidden project is {s}. See it on the computer.",
                                            s=ag.status_label(r["status"])))
                self.state["runs"][r["id"]], changed = key[r["id"]], True        # after sending: an outage retries
        jobs, seen = pm_compute.all_jobs(), self.state.setdefault("jobs", None)
        if seen is None:                         # first time: the past jobs are not news
            self.state["jobs"] = {j["id"]: j["status"] for j in jobs}
            changed = True
        else:
            for j in jobs[:50]:
                if seen.get(j["id"]) == j["status"]:
                    continue
                if j["status"] in ("approval", "done", "failed", "interrupted"):
                    if j["project"] in P:
                        self.notify(self.job, j["id"])
                    else:
                        self.notify(self.say, t("A job of a hidden project is {s}. See it on the computer.",
                                                s=pm_compute.status_label(j["status"])))
                seen[j["id"]], changed = j["status"], True
        for p in P.values():
            x = pm_explore.read(p.id)
            if x.get("end") and x["end"] != self.state["explore"].get(p.id) and x.get("state") != "running":
                self.notify(self.result, p, x)
                self.state["explore"][p.id], changed = x["end"], True
        for p in P.values():
            x, seen = pm_brief.read(p.id), self.state.setdefault("briefs", {})
            if x.get("end") and x["end"] != seen.get(p.id) and x["state"] != "running":
                self.notify(self.explained, p, x)
                seen[p.id], changed = x["end"], True
        seen = self.state.setdefault("audits", {})
        for p in P.values():
            a = pm_audit.last(p.id, done=False)
            if a and a["id"] != seen.get(p.id) and not pm_audit.running(p.id):
                self.notify(self.audited, p, a)
                seen[p.id], changed = a["id"], True
        seen = self.state.setdefault("articles", {})
        for p in P.values():
            w = pm_article.last(p.id, done=False)
            if w and w["ts"] != seen.get(p.id) and not pm_article.running(p.id):
                self.notify(self.written, p, w)
                seen[p.id], changed = w["ts"], True
        import pm_slides
        h = pm_slides.read()
        if h.get("end") and h["end"] != self.state.get("slides"):
            if self.state.get("slides") is not None:      # first time: the old slideshow is not news
                self.notify(self.slides, h, P)
            self.state["slides"], changed = h["end"], True
        try:                                     # Drive space: once when room goes missing, from the last measure
            import pm_drive
            k, text = pm_drive.alert()
        except Exception as x:
            k, text = self.state.get("drive", ""), ""
            pm.emit("error", None, where="telegram drive", msg=str(x)[:300])
        if k != self.state.get("drive", ""):
            if k:
                self.notify(self.say, esc(text, 600))
            self.state["drive"], changed = k, True
        if 8 <= pm.now().hour < 12 and self.state["morning"] != pm.today():
            self.notify(self.today)
            self.state["morning"], changed = pm.today(), True
        if changed:
            self.save()

    def slides(self, h, P):
        """Announce the Friday decks: where they are, and one line per shown project. A hidden project is only counted,
        never named."""
        decks = [x for x in h.get("decks", []) if x.get("pdf")]
        shown = [x for x in decks if x.get("project") in P]
        hidden = len(decks) - len(shown)
        where = (t("on Google Drive: {u}", u=esc(h["url"], 300)) if h.get("url")
                 else t("on the computer: <code>{f}</code>", f=esc(h.get("folder"), 200)))
        lines = [t("<b>Decks of week {w}</b> ready {where}", w=esc(h.get("week"), 20), where=where)]
        lines += [f"• <b>{esc(x['name'], 80)}</b> — {esc(x.get('subtitle'), 160)}"
                  + ("" if x.get("drive") or not h.get("drive") else " " + t("(on the computer only)")) for x in shown]
        if hidden:
            lines.append(t("{n} deck(s) of projects hidden here: on the computer only.", n=hidden))
        self.say("\n".join(lines))

    def notify(self, f, *a):
        """Send; a network outage goes up (we will retry), any other error is recorded and skipped."""
        try:
            f(*a)
        except Outage as x:
            if x.code in (0, 429) or x.code >= 500:
                raise
            pm.emit("error", None, where="telegram", msg=str(x)[:300])
        except Exception as x:
            pm.emit("error", None, where="telegram", msg=f"{type(x).__name__}: {x}"[:300])

    def explained(self, p, x):
        if x["state"] == "failed":
            return self.say(t("Explaining the decisions of {name} failed: {m}", name=esc(p.name, 60), m=esc(x.get("message"), 300)))
        new = [c for c in x.get("new", []) if c in x["briefs"]]
        opened = {pm_tracking.normal(y["title"]): {"project": p.id, "raw": y["raw"]} for y in pm_tracking.steps(p) if not y["done"]}
        opened.update({pm_tracking.normal(i["question"]): {"project": p.id, "id": i["id"]} for i in pm_explore.read(p.id)["items"]
                       if i["kind"] == "decision" and i["status"] == "proposed"})
        F = [(x["briefs"][c], opened[c]) for c in new if c in opened]
        if F:
            self.say(t("<b>Decisions explained</b>, {name}", name=esc(p.name, 60)) + "\n\n" + "\n\n".join(
                f"<b>{n}. {esc(f['step'], 160)}</b>\n{esc(f['summary'], 3000 // len(F) - 180)}" for n, (f, _) in enumerate(F, 1)),
                [self.button(t("Decide {n}", n=n), "q", n=0, choices=[], **c) for n, (_, c) in enumerate(F, 1)])

    def result(self, p, x):
        if x["state"] == "failed":
            return self.say(t("The exploration of {name} failed: {m}", name=esc(p.name, 60), m=esc(x.get("message"), 300)))
        n = [i for i in x["items"] if i["status"] == "proposed"]
        b = [self.button(t("Decide: {q}", q=i["question"]), "decision", project=p.id, id=i["id"]) for i in n if i["kind"] == "decision"]
        b += [self.button((t("Launch: {x}") if i.get("who") == "ai" else t("See: {x}")).format(
            x=i.get("title") or t("card correction")), "proposed", id=i["id"]) for i in n if i["kind"] != "decision"]
        self.say(t("<b>{name}</b> explored", name=esc(p.name, 60)) + f"\n{esc(x.get('summary'), 600)}\n\n"
                 + ("\n".join(f"• {esc(i.get('title') or i.get('question') or t('Card to correct: ') + i.get('old', ''), 180)}"
                              for i in n) or t("Nothing new to propose.")), b)

    # ─────────── running ───────────
    def announce(self):
        self.api("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands()])

    def loop(self):
        with contextlib.suppress(Outage):
            self.announce()
        code = {f: f.stat().st_mtime_ns for f in pm.CODE.glob("pm*.py")}
        threading.Thread(target=self._watch, daemon=True).start()
        pause = 5
        while True:
            try:
                for u in self.api("getUpdates", wait=70, offset=self.state["offset"], timeout=50,
                                  allowed_updates=["message", "callback_query"]):
                    self.state["offset"] = u["update_id"] + 1      # recorded first: a message that crashes is not replayed
                    self.save()
                    self.handle(u)
                pause = 5
            except Outage as x:
                if x.code in (401, 404):
                    pm.emit("error", None, where="telegram", msg="Token refused: run `pm telegram` again.")
                    return
                time.sleep(pause)
                pause = min(300, pause * 2)
            if any(not f.exists() or f.stat().st_mtime_ns != s for f, s in code.items()):
                os.execv(sys.executable, [sys.executable, str(pm.CODE / "pm.py"), "telegram", "--serve"])    # update

    def _watch(self):
        while True:
            try:
                self.watch()
            except Outage:
                time.sleep(30)
            except Exception as x:
                pm.emit("error", None, where="telegram watch", msg=f"{type(x).__name__}: {x}"[:300])
                time.sleep(300)
            time.sleep(5)


# ───────────────────────────── installation ─────────────────────────────
def running():
    """The bot's process number, or None."""
    pid = pm.jload(pm.STATE / "telegram.pid", {}).get("pid")
    with contextlib.suppress(OSError):
        if pid and b"telegram" in open(f"/proc/{int(pid)}/cmdline", "rb").read():
            return pid
    return None


def start():
    """Start the bot if it is linked and not running. Also called by the scan, so after a restart of the computer."""
    conf = pm.jload(CONF, {})
    if conf.get("token") and not conf.get("stopped") and not running():
        pm.detach("telegram", "--serve")


def serve():
    with pm.lock("telegram", blocking=False) as ok:
        conf = pm.jload(CONF, {})
        if ok and conf.get("token") and conf.get("user"):
            os.environ.pop("PM_INTERNAL", None)
            pm.jsave(pm.STATE / "telegram.pid", {"pid": os.getpid()})
            Bot(conf).loop()


def stop():
    pid = running()
    if pid:
        os.kill(int(pid), signal.SIGTERM)
    return bool(pid)


def pair(token, api=call_api, delay=300, say=print):
    """Wait for the user to send the code to the bot. Returns the configuration."""
    me = api(token, "getMe")
    code, tries, offset, limit = f"{secrets.randbelow(10**8):08d}", 0, 0, time.time() + delay
    say(t("\nBot found: @{bot}\nIn Telegram, open https://t.me/{bot} and send:\n\n    /start {code}\n\nWaiting 5 minutes…",
          bot=me["username"], code=code))
    while time.time() < limit and tries < 5:
        for u in api(token, "getUpdates", wait=40, offset=offset, timeout=25, allowed_updates=["message"]):
            offset, m = u["update_id"] + 1, u.get("message") or {}
            if m.get("chat", {}).get("type") != "private" or not str(m.get("text", "")).startswith("/start "):
                continue
            if hmac.compare_digest(m["text"][7:].strip().encode(), code.encode()):
                api(token, "getUpdates", wait=15, offset=offset, timeout=0)      # this message will not come back
                return {"token": token, "bot": me["username"], "user": m["from"]["id"], "chat": m["chat"]["id"]}
            tries += 1
    raise ag.Refused(t("Code never received, nothing was saved. Run `pm telegram` again."))


def install():
    print(t("1. In Telegram, open @BotFather, send /newbot and answer the questions.\n"
            "2. Paste here the token it gives you. It is not shown and stays in state/telegram.json, readable by you only."))
    token = getpass.getpass(t("Token: ")).strip()
    if not re.fullmatch(r"\d+:[\w-]{30,}", token):
        raise ag.Refused(t("This is not a bot token (expected form: 123456:ABC…)."))
    stop()
    conf = pair(token)
    STATE.unlink(missing_ok=True)
    private(CONF, conf)
    bot = Bot(conf)
    bot.announce()
    bot.say(t("Linked. This account is the only one I listen to.") + "\n\n" + help_text())
    start()
    time.sleep(1.5)
    status()


def status():
    conf, P = pm.jload(CONF, {}), pm.all_projects()
    print(t("Telegram: {s}", s=t("linked to @{bot}", bot=conf["bot"]) if conf.get("bot") else t("not linked yet (pm telegram)"))
          + ((t(", running") if running() else t(", stopped")) if conf else ""))
    print(t("Hidden projects: ") + (", ".join(p.id for p in P if not visible(p)) or t("none")))
    print(t("Visible projects: ") + ", ".join(p.id for p in P if visible(p)))
    print(t("Hide or show: pm set <id> telegram no|yes"))


def cli(a):
    ap = argparse.ArgumentParser(prog="pm telegram")
    for names, dest, h in ((("--status", "--etat"), "status", "status"), (("--stop",), "stop", "stop the bot"),
                           (("--link", "--relier"), "link", "change bot or account"),
                           (("--forget", "--oublier"), "forget", "stop and erase the token"),
                           (("--serve",), "serve", argparse.SUPPRESS)):
        ap.add_argument(*names, dest=dest, action="store_true", help=h)
    o = ap.parse_args(a)
    try:
        if o.serve:
            serve()
        elif o.status:
            status()
        elif o.stop or o.forget:
            print(t("Bot stopped.") if stop() else t("The bot was not running."))
            if o.forget:
                for f in (CONF, STATE):
                    f.unlink(missing_ok=True)
                print(t("Token erased from this computer. To revoke it at Telegram as well: @BotFather, /revoke."))
            elif CONF.exists():
                private(CONF, {**pm.jload(CONF, {}), "stopped": True})
        elif pm.jload(CONF, {}).get("token") and not o.link:
            private(CONF, {k: v for k, v in pm.jload(CONF, {}).items() if k != "stopped"})
            start()
            time.sleep(1.5)
            status()
        else:
            install()
    except (ag.Refused, Outage) as x:
        sys.exit(f"⚠ {x}")
