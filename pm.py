#!/usr/bin/env python3
"""ProjectManager — automatic, token-frugal tracking of your projects with Claude Code.

Principle: COLLECTING is deterministic (zero tokens); the AI is called once per finished session
(short summary, small model) and once a week (review + priorities).

    Collector (hooks, git, scan)   ->  state/events.jsonl + state/pending/
    Writer    (claude -p, haiku)   ->  reports, timeline, project card
    Planner   (weekly)             ->  reviews/, PRIORITIES.md
    Render    (deterministic)      ->  dashboard.html
    Interface (pm_ui.py)           ->  browse, edit, launch agents
    Agents    (pm_agents.py)       ->  Claude orchestrators inside projects, state/runs/
    Read-only (pm_explore.py)      ->  next steps and card checks, state/proposals/
              (pm_audit.py)        ->  audit + 10x improvement plan, state/audits/
              (pm_article.py)      ->  LaTeX articles of a project, articles/<id>/
    Path      (pm_story.py)        ->  a few simple words per node of the timeline, state/story/

Quick use:
    pm init                       first run: language, projects folder, discover your projects
    pm now                        what is waiting for you, what an agent can do, what is blocked
    pm status [--brief]           every project, ranked
    pm show <id>                  a project's card
    pm explore <id>|--all         prepare the plan: questions, then tasks (--show, --accept, --reject, --decide)
    pm explore <id> --check       only look for lines of the card that the project's files contradict
    pm audit [id] [--show|--force|--json]   audit + improvement plan: scores, findings, the 10x lever
    pm perf <id> [name] [--show|--json]   how long the declared commands take, flamegraph, hottest functions (no AI)
    pm perf <id> --add NAME -- command    declare a command to measure (--folder, --limit; --remove NAME)
    pm article [id] [--kind report|paper] [--lang en|fr] [--force|--show|--open]   LaTeX article (.tex + .pdf)
    pm start <id> / pm end <id>   manual session (outside Claude Code)
    pm log <id> DECISION "text"   add an event to the timeline
    pm story [id] [--show]        name the nodes of the projects' paths in simple words (small model, cached)
    pm report <id> "summary" [--milestone|--decision|--added "..."] [--progress N]
              [--state "..."] [--stale "..."] [--done "step"] [--step "..."] [--blocker "..."] [--unblock "..."]
    pm docs                       (re)write the CLAUDE.local.md instructions in the projects
    pm brief <id> [--show]        explain the decisions to take: stakes, options, consequences
    pm set <id> priority 1        fields: priority, status, due, progress, tracking, name, telegram (no = never shown
                                  in Telegram), autonomy (full | collaborative | manual)
    pm undo <id>                  restore the previous version of the card
    pm new <id> "Name" <path>     declare a new project
    pm config [key [value]]       show or change config.json (language en|fr, user_name, models…)
    pm scan                       detect activity (cron, every 20 min)
    pm summarize [--all]          write pending reports
    pm weekly                     weekly review + priorities
    pm slides [project] [--show]  one deck per project that moved (Beamer PDF + HTML, on its own on Friday)
    pm pace [--now]               autonomous agents: quota, ceiling, free folders (or launch one)
    pm factory [start [name] | promote <name> [--autonomy full] | drop <name>]
                                  new projects built by agents when the quota is left unused: list, state, your decision
    pm render                     regenerate dashboard.html
    pm install                    Claude Code hooks + git + cron
    pm test-ai                    check that the `claude` CLI answers
    pm set-claude /path/to/claude when `claude` is not found by the hooks and the cron
    pm ui [--stop]                interactive interface in the browser
    pm telegram [--status|--stop|--link|--forget]   follow, decide and launch from Telegram
    pm agent <id> "mission" [--model M] [--mode auto|edit|analysis] [--budget N]
             [--worktree] [--folder D] [--after]   launch an orchestrator, or queue it
    pm agents                     launched orchestrators and their state
    pm agent-reply <run> "..."    answer an orchestrator (resumes its session)
    pm agent-stop <run>           stop an orchestrator
    pm machine                    what the machine does: load, memory, GPU, use per project, room for jobs
    pm job add [-p id] [--cpus N] [--ram GB] [--gpu] [--hours H] -- <command>
                                  queue a heavy job (training, benchmark): it starts when it fits, by priority
    pm job add --colab [-p id] --hours H "description"   follow a Colab run
    pm jobs                       the queue, and when each job should start and end
    pm job stop|approve|first|done|retry|log <job>
    pm drive [--refresh]          Google Drive space: datasets and runs per project, their need, what is recoverable
    pm drive plan                 what to erase so that the uploads needed fit (you choose: pm drive free …)
    pm drive need|free|push <project>/<item>   set a need (now|soon|later|never), erase for good, queue an upload
Standard library only, Python >= 3.9, Linux.
"""
import argparse
import contextlib
import datetime as dt
import difflib
import fcntl
import fnmatch
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pm_tracking
from pm_i18n import CODE, CONFIG_PATH, HOME, HOME_NEEDS_ENV, LANGUAGES, POINTER, canon, catalog, lang, t, template, word

PROJ = HOME / "projects"
STATE = HOME / "state"
PENDING = STATE / "pending"
EVENTS = STATE / "events.jsonl"
REPORTS = HOME / "reports"
REVIEWS = HOME / "reviews"
PRIORITIES = HOME / "PRIORITIES.md"

DEFAULT_CONFIG = {
    "language": "en",              # en | fr : interface, project files, AI output
    "user_name": "",               # how prompts call you (empty: "the user")
    "user_context": "",            # one or two sentences the weekly planner should know (job, working hours…)
    "docs_root": str(Path.home()),  # relative project paths start here
    "idle_minutes": 60,            # inactivity that closes an inferred session
    "model_session": "haiku",      # end-of-session report
    "story_model": "",             # words of the projects' paths ("" = model_session); story_auto: named during the scan
    "story_auto": True,
    "model_weekly": "sonnet",      # weekly review + priorities
    "llm_cmd": ["claude", "-p", "--model", "{model}"],
    "auto_summarize": True,
    "ignore_dirs": [".git", "venv", ".venv", "env", "node_modules", "__pycache__",
                    "target", ".next", "build", "dist", "ext", ".cache", "logs",
                    ".swc", "playwright-report", ".ipynb_checkpoints",
                    "archives", "site-packages", ".idea", ".vscode",
                    "data", "weights", "scratch-*"],
    "ignore_ext": [".pyc", ".o", ".so", ".log", ".tmp", ".swp", ".lock", ".zip",
                   ".pt", ".pth", ".onnx", ".bin", ".npy", ".npz", ".tsbuildinfo"],
    "max_walk_files": 30000,
    "ui_port": 8765,
    "agent_model": "opus",         # orchestrators: model, autonomy, cost ceiling, how many in parallel
    "agent_mode": "plan",          # launched by you: a read-only plan first, your answer starts the work…
    "agent_plan_then": "auto",     # …in this mode (auto or edit). The autonomous agents (pace) always run in auto
    "agent_loop_repeat": 5,        # a turn is stopped (blocked) after the same tool call this many times in a row…
    "agent_idle_minutes": 60,      # …or after this long without any activity (0: never)
    "step_check_minutes": 10,      # longest run of a step's @check(command) before `pm report --done` ticks it
    "agent_budget": 10,            # API-equivalent dollars, per turn
    "agent_max": 3,
    "explore_model": "sonnet",     # explorer: model, ceiling per project, projects per night, share of the weekly quota
    "explore_budget": 1,
    "explore_max": 3,
    "explore_quota": 0.70,         # weekly ceiling for automation, 100 % in the last hours before the reset
    "explore_auto": True,
    "check_max": 3,                # night check of the cards: how many, and ceiling per card (dollars)
    "check_budget": 0.3,
    "audit_model": "",             # audit: model ("" = explore_model) and ceiling in dollars, on demand only
    "audit_budget": 1.5,
    "article_model": "",           # articles: model ("" = explore_model) and ceiling in dollars, on demand only
    "article_budget": 2,
    "notifications": True,
    "check_network": True,
    "compute_active": 0.6,         # share of threads and memory jobs may take while you work…
    "compute_idle": 0.9,           # …and while you are away
    "compute_idle_minutes": 15,    # no keyboard or mouse for this long, no Claude Code session: you are away
    "compute_starve_hours": 6,     # after this wait, no smaller job passes ahead of a queued one
    "compute_ram_margin_gb": 4,    # memory always left free when a job starts
    "compute_agent_share": 0.75,   # ceiling of a job asked by an orchestrator (threads and memory)
    "factory_dir": "",             # folder of the projects agents start on their own from factory.md ("": none)
    "factory_behind": 0.20,        # …when the weekly quota used is this far below the share of the week gone
    "slides_drive": "",            # rclone destination of the Friday decks, e.g. "gdrive:ProjectManager-Slides"
    "drive_auto": True,            # Drive space (pm drive): measured by the scan every drive_refresh_hours
    "drive_refresh_hours": 3,
    "drive_margin_gb": 5,          # room always left free on the Drive by the plan
    "drive_runs_depth": 3,         # run folders grouped by their first folders under <Folder>/runs/…
    "drive_runs_min_mb": 100,      # …a smaller one joins its parent folder
}
EVENT_TYPES = ("MILESTONE", "DECISION", "ADDED", "REPORT")
HISTORY = 30             # versions kept per card
FIELDS = ("priority", "status", "due", "progress", "tracking", "name", "collaborators", "paths", "since", "links",
          "telegram", "autonomy", "drive")
SECTIONS = ("goal", "state", "steps", "blockers")
CARD_KEYS = ["id", "name", "status", "progress", "priority", "due", "collaborators", "paths", "since", "last_activity"]
VALUED = {"status": "status", "autonomy": "autonomy", "telegram": "yes", "drive": "yes"}     # fields whose values are words
POSTPONED_WORDS = ("postponed by you", "reportée par toi")


def postponed():
    return t("postponed by you")


def is_postponed(cause):
    return cause in POSTPONED_WORDS or cause == postponed()


# ───────────────────────────── utilities ─────────────────────────────
def cfg():
    c = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            c.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    for k in ("ignore_dirs", "ignore_ext"):     # an old config.json freezes an old list: keep the new defaults
        c[k] = list(dict.fromkeys([*c[k], *DEFAULT_CONFIG[k]]))
    return c


def user():
    """How AI prompts (written in English) refer to the user."""
    return cfg().get("user_name") or "the user"


def pm_cmd():
    """The shell command that runs pm, as hooks, cron and instructions must write it."""
    env = f"PM_HOME={shlex.quote(str(HOME))} " if HOME_NEEDS_ENV else ""
    return f"{env}python3 {shlex.quote(str(CODE / 'pm.py'))}"


def now():
    return dt.datetime.now().astimezone()


def today():
    return now().date().isoformat()


def ensure_dirs():
    for d in (PROJ, STATE, PENDING, REPORTS, REVIEWS):
        d.mkdir(parents=True, exist_ok=True)


_HELD = threading.local()      # per thread: the interface server has several


@contextlib.contextmanager
def lock(name="state", blocking=True):
    """Lock between processes (hooks, cron, parallel sessions). Reentrant.
    Yields False if the lock is taken and blocking=False. Never hold "state" during an AI call."""
    if getattr(_HELD, name, False):
        yield True
        return
    d = STATE / "locks"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / name, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        setattr(_HELD, name, True)
        try:
            yield True
        finally:
            setattr(_HELD, name, False)


def write_atomic(p, txt):
    p = Path(p)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    tmp.write_text(txt, encoding="utf-8")
    if p.exists():
        shutil.copymode(p, tmp)
    tmp.replace(p)


def jload(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def jsave(p, obj):
    write_atomic(p, json.dumps(obj, ensure_ascii=False, indent=1))


def emit(etype, project=None, **data):
    """Append-only event bus: this is how the components talk to each other."""
    ensure_dirs()
    rec = {"ts": now().isoformat(timespec="seconds"), "type": etype}
    if project:
        rec["project"] = project
    rec.update(data)
    with open(EVENTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def read_events(since=None):
    out = []
    if not EVENTS.exists():
        return out
    with open(EVENTS, encoding="utf-8") as f:
        for line in f:
            try:
                e = json.loads(line)
            except Exception:
                continue
            if since and e.get("ts", "") < since:
                continue
            out.append(e)
    return out


# ───────────────────────────── project cards ─────────────────────────────
class Project:
    """A card (PROJECT.md) and its timeline. In memory, keys, values and sections use canonical English names;
    on disk they are written in the configured language and read in any."""

    def __init__(self, pid):
        self.id = pid
        self.dir = PROJ / pid
        self.card = self.dir / "PROJECT.md"
        self.tl = self.dir / "timeline.md"
        self.meta, self.sections = {}, {}
        self.load()

    def load(self):
        self.meta, self.sections = {}, {}
        if not self.card.exists():
            return
        txt = self.card.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n?(.*)$", txt, re.S)
        body = txt
        if m:
            for line in m.group(1).splitlines():
                line = line.split("  #")[0]
                if ":" in line:
                    k, v = line.split(":", 1)
                    k, v = canon("key", k.strip()), v.strip()
                    self.meta[k] = canon(VALUED[k], v) if k in VALUED and v else v
            body = m.group(2)
        cur = None
        for line in body.splitlines():
            h = re.match(r"^##\s+(.*)$", line)
            if h:
                cur = canon("section", h.group(1).strip())
                self.sections[cur] = []
            elif cur:
                self.sections[cur].append(line)
        for k in self.sections:
            self.sections[k] = "\n".join(self.sections[k]).strip()

    def save(self):
        lines = ["---"]
        for k in CARD_KEYS + [k for k in self.meta if k not in CARD_KEYS]:
            if k in self.meta or k in ("id", "name", "status", "progress"):
                v = " ".join(str(self.meta.get(k, "")).split())          # one value, one line
                lines.append(f"{word('key', k)}: {word(VALUED[k], v) if k in VALUED and v else v}")
        lines.append("---\n")
        order = list(SECTIONS) + [s for s in self.sections if s not in SECTIONS]
        for s in order:
            if s in self.sections:
                lines.append(f"## {word('section', s)}\n{self.sections[s]}\n")
        self.dir.mkdir(parents=True, exist_ok=True)
        txt = "\n".join(lines)
        if self.card.exists() and self.card.read_text(encoding="utf-8") != txt:
            self.archive()
        write_atomic(self.card, txt)

    def archive(self):
        """Copy of the card before a change: `pm undo` goes back to it."""
        h = STATE / "history" / self.id
        h.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.card, h / f"{now():%Y%m%d-%H%M%S-%f}.md")
        for old in sorted(h.glob("*.md"))[:-HISTORY]:
            old.unlink()

    def undo(self):
        """Restore the previous version. Returns its timestamp, or None if there is none."""
        with lock():
            copies = sorted((STATE / "history" / self.id).glob("*.md"))
            if not copies:
                return None
            write_atomic(self.card, copies[-1].read_text(encoding="utf-8"))
            copies[-1].unlink()
            self.load()
            return copies[-1].stem

    def update(self, **meta):
        """Re-read the card before writing: does not lose what another session just changed."""
        with lock():
            self.load()
            self.meta.update(meta)
            self.save()

    @property
    def name(self):
        return self.meta.get("name", self.id)

    def paths(self):
        root = Path(cfg()["docs_root"]).expanduser()
        out = []
        for c in self.meta.get("paths", "").split(";"):
            c = re.sub(r"\(.*?\)", "", c).strip()
            if c:
                p = Path(os.path.expanduser(c))
                out.append(p if p.is_absolute() else root / p)
        return out

    def timeline(self):
        ev = []
        if self.tl.exists():
            for line in self.tl.read_text(encoding="utf-8").splitlines():
                m = re.match(r"^-\s*(\d{4}-\d{2}(?:-\d{2})?)\s*\|\s*([A-ZÉ]+)\s*\|\s*(.*)$", line)
                if m:
                    ev.append({"date": m.group(1), "type": canon("event", m.group(2)), "text": m.group(3).strip()})
        return ev

    def add_event(self, etype, text, date=None):
        etype = canon("event", etype.upper())
        if etype not in EVENT_TYPES:
            etype = "ADDED"
        text = " ".join(str(text).split())[:200]
        with lock():
            new = not self.tl.exists()
            with open(self.tl, "a", encoding="utf-8") as f:
                f.write((f"# {t('Timeline — {name}', name=self.name)}\n" if new else "")
                        + f"- {date or today()} | {word('event', etype):<9} | {text}\n")
        emit("timeline", self.id, kind=etype, text=text)

    def progress(self):
        m = pm_tracking.measure(self)           # counted in the project's files, when the card allows it
        if m and "pct" in m:
            return m["pct"]
        try:
            return int(float(self.meta.get("progress", "0").rstrip("%")))
        except ValueError:
            return 0

    def compact(self, n_events=4):
        """Very short summary injected into Claude's context (≈ 150-300 tokens)."""
        m = self.meta
        count = pm_tracking.measure(self) or {}
        detail = (t(" = {done}/{total} in {source}", **count) if "pct" in count else t(" estimated"))
        parts = [t("## Project: {name} [{status}, {pct}%{detail}]", name=self.name,
                   status=word("status", m.get("status", "?")), pct=self.progress(), detail=detail)]
        if m.get("collaborators"):
            parts.append(t("With: {who}", who=m["collaborators"]))
        goal = self.sections.get("goal", "")
        if goal:
            parts.append(t("Goal: {text}", text=" ".join(goal.split())[:400]))
        nxt = [e["raw"] for e in pm_tracking.steps(self) if not e["done"]]
        if nxt:
            parts.append(t("Open steps (@{ai}: an agent can do it; @{me}: {user} only; @{wait}: blocked):",
                           user=cfg().get("user_name") or t("the user"), **markers()) + "\n"
                         + "\n".join("- " + x[:220] for x in nxt[:8])
                         + (t("\n(+ {n} more: pm show {id})", n=len(nxt) - 8, id=self.id) if len(nxt) > 8 else ""))
        tl = self.timeline()[-n_events:]
        if tl:
            parts.append(t("Latest entries: ") + " · ".join(f"{e['date']} {word('event', e['type'])} {e['text'][:80]}"
                                                           for e in tl))
        return "\n".join(parts)


def markers():
    """{ai, me, wait, size, due} -> marker words of the configured language."""
    return {k: word("marker", k) for k in ("ai", "me", "wait", "size", "due")}


def all_projects():
    if not PROJ.exists():
        return []
    return [Project(d.name) for d in sorted(PROJ.iterdir()) if (d / "PROJECT.md").exists()]


def get_project(pid):
    p = Project(pid)
    if not p.card.exists():
        cands = [x for x in all_projects() if pid.lower() in (x.id + " " + x.name).lower()]
        if len(cands) == 1:
            return cands[0]
        sys.exit(t("Unknown project: {pid}. Known: {known}", pid=pid, known=", ".join(x.id for x in all_projects())))
    return p


def project_for_path(path):
    """Project one of whose paths contains `path` (the most specific wins)."""
    try:
        path = Path(path).resolve()
    except Exception:
        return None
    best, blen = None, -1
    for p in all_projects():
        for root in p.paths():
            try:
                r = root.resolve()
            except Exception:
                continue
            if path == r or r in path.parents:
                if len(str(r)) > blen:
                    best, blen = p, len(str(r))
    return best


# ───────────────────────────── collecting (zero tokens) ─────────────────────────────
def git_repos(p):
    repos = []
    for root in p.paths():
        if (root / ".git").exists():
            repos.append(root)
        elif root.is_dir():
            try:
                for sub in root.iterdir():
                    if sub.is_dir() and (sub / ".git").exists() and sub.name not in cfg()["ignore_dirs"]:
                        repos.append(sub)
            except OSError:
                pass
    out, seen = [], set()
    for r in sorted(repos, key=lambda r: (r / ".git").is_file()):   # main repositories first
        common = git(r, "rev-parse", "--path-format=absolute", "--git-common-dir") or str(r / ".git")
        if common not in seen:              # a worktree shares hooks and commits with its repository
            seen.add(common)
            out.append(r)
    return out


def git(repo, *args, raw=False):
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args], capture_output=True, text=True,
                           errors="replace", timeout=20)
        return "" if r.returncode else r.stdout if raw else r.stdout.strip()
    except Exception:
        return ""


def git_delta(p, since_ts):
    """Commits and diff since since_ts (epoch)."""
    commits, stats = [], []
    since = f"@{int(since_ts)}"
    for repo in git_repos(p):
        log = git(repo, "log", "--all", f"--since={since}", "--pretty=format:%h|%ad|%s", "--date=format:%Y-%m-%d %H:%M")
        for line in log.splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3:
                commits.append({"repo": repo.name, "hash": parts[0], "date": parts[1], "msg": parts[2][:140]})
        st = git(repo, "diff", "--shortstat")
        if st:
            stats.append(t("{repo}: uncommitted — {stat}", repo=repo.name, stat=st))
    return commits, stats


OUT_OF_GIT = ("data", "weights")


def git_files(repo, worktree):
    """Tracked or new files of a repository, without those git ignores (data, environments)."""
    if worktree:                               # checking out a branch touches every file: only changes count
        out = git(repo, "status", "--porcelain", "--no-renames", "--untracked-files=all", "-z", raw=True)
        return [x[3:] for x in out.split("\0") if x]
    return [x for x in git(repo, "ls-files", "-co", "--exclude-standard", "-z", raw=True).split("\0") if x]


def changed_files(p, since_ts, limit=40):
    """Files changed since since_ts: n, files, newest, oldest, truncated. Through git in a repository, else by walking."""
    c = cfg()
    names = {d for d in c["ignore_dirs"] if "*" not in d and "/" not in d}
    patterns = [d for d in c["ignore_dirs"] if "*" in d or "/" in d]
    ign_e, found, done, seen, truncated = tuple(c["ignore_ext"]), [], set(), 0, False
    tracked = names - set(OUT_OF_GIT)          # "data" tracked by git is work; elsewhere it is a dataset

    def look(path, root):
        name = os.path.basename(path)
        if name.endswith(ign_e) or name == DOC_NAME or path in done:
            return
        done.add(path)
        with contextlib.suppress(OSError):
            mt = os.stat(path, follow_symlinks=False).st_mtime
            if mt > since_ts and not os.path.isdir(path):
                found.append((mt, os.path.relpath(path, root.parent)))

    for root in p.paths():
        stack, seen = [str(root)] if root.is_dir() else [], 0
        while stack:
            d = stack.pop()
            g = os.path.join(d, ".git")
            if os.path.exists(g):
                for f in git_files(d, os.path.isfile(g)):
                    if not tracked.intersection(f.split("/")[:-1]):
                        full = os.path.join(d, f.rstrip("/"))
                        if os.path.isdir(full) and not os.path.islink(full):      # nested repository or submodule
                            if os.path.exists(os.path.join(full, ".git")) and os.path.basename(full) not in tracked:
                                stack.append(full)
                        else:
                            look(full, root)
                stack += [str(w) for w in Path(d, ".claude", "worktrees").glob("*") if (w / ".git").is_file()]
                continue
            if seen >= c["max_walk_files"]:
                truncated = True
                break
            with contextlib.suppress(OSError), os.scandir(d) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        rel = os.path.relpath(e.path, root)
                        if e.name not in names and not e.name.startswith(".") and not any(
                                fnmatch.fnmatch(e.name, m) or fnmatch.fnmatch(rel, m) for m in patterns):
                            stack.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        seen += 1
                        look(e.path, root)
    found.sort(reverse=True)
    return SimpleNamespace(n=len(found), files=[f for _, f in found[:limit]], newest=found[0][0] if found else None,
                           oldest=found[-1][0] if found else None, truncated=truncated)


def transcript_lines(path, since=0):
    """Transcript records since `since`: a resumed session also holds the previous ones."""
    with contextlib.suppress(OSError, TypeError), open(path, encoding="utf-8") as f:
        for line in f:
            with contextlib.suppress(ValueError):
                r = json.loads(line)
                if isinstance(r, dict) and (not since or (ts_of(r) or 0) >= since - 5):
                    yield r


def ts_of(r):
    with contextlib.suppress(ValueError, TypeError, KeyError, AttributeError):
        return dt.datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")).timestamp()
    return None


IDE_TAG = re.compile(r"<(ide_\w+|system-reminder|pasted_content)\b[^>]*>.*?</\1>", re.S)


def transcript_digest(path, since=0, max_chars=2500):
    """The user's requests + Claude's last message. Empty if the user asked nothing."""
    asks, last = [], ""
    for r in transcript_lines(path, since):
        msg = r.get("message") or {}
        role, content = msg.get("role") or r.get("type"), msg.get("content")
        if isinstance(content, list):
            content = " ".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
        if not isinstance(content, str) or r.get("isMeta") or r.get("isSidechain"):
            continue
        if role == "user":                      # VS Code puts the open file before the request
            content = IDE_TAG.sub(" ", content).strip()
            if content and not content.startswith("<"):
                asks.append(" ".join(content.split())[:220])
        elif role == "assistant" and content.strip():
            last = " ".join(content.split())
    if not asks or asks[0].startswith("Below is a conversation log"):      # a plugin's automatic summary
        return ""
    return ("Requests: " + " || ".join(asks[-12:])
            + (f"\nAssistant's last answer: {last[-700:]}" if last else ""))[:max_chars]


def transcript_start(path):
    return next((s for r in transcript_lines(path) if (s := ts_of(r))), None)


def transcript_edits(path, since=0):
    """Files written by Claude and its subagents during the session (Edit and Write tools)."""
    if not path:
        return []
    out = {}
    for f in [Path(path), *sorted((Path(path).with_suffix("") / "subagents").glob("**/*.jsonl"))]:
        for r in transcript_lines(f, since):
            content = (r.get("message") or {}).get("content")
            for c in content if isinstance(content, list) else []:
                if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
                    i = c.get("input") or {}
                    out[str(i.get("file_path") or i.get("notebook_path") or "")] = 1
    return [x for x in out if x.startswith("/")]


def add_pending(p, **delta):
    """Accumulate an activity delta to summarize later (deduplicated)."""
    with lock():
        _add_pending(p, delta)


def _add_pending(p, delta):
    f = PENDING / f"{p.id}.json"
    cur = jload(f, {"project": p.id, "since": now().isoformat(timespec="minutes"),
                    "commits": [], "files": [], "notes": [], "n_files": 0, "sessions": 0})
    seen = {c["hash"] for c in cur["commits"]}
    cur["commits"] += [c for c in delta.get("commits", []) if c["hash"] not in seen]
    cur["files"] = list(dict.fromkeys(delta.get("files", []) + cur["files"]))[:40]
    cur["n_files"] = max(cur["n_files"], delta.get("n_files", 0))
    for k in ("stats", "transcript", "note"):
        if delta.get(k):
            cur["notes"].append(delta[k] if isinstance(delta[k], str) else "; ".join(delta[k]))
    cur["notes"] = cur["notes"][-6:]
    cur["sessions"] += delta.get("session", 0)
    cur["until"] = now().isoformat(timespec="minutes")
    jsave(f, cur)


def consume_pending(f, done):
    """Remove what was just summarized; keep what arrived during the AI call."""
    with lock():
        cur = jload(f, None)
        if not cur:
            return
        if cur == done:
            f.unlink()
            return
        seen = {c["hash"] for c in done["commits"]}
        cur["commits"] = [c for c in cur["commits"] if c["hash"] not in seen]
        cur["files"] = [x for x in cur["files"] if x not in done["files"]]
        cur["notes"] = [x for x in cur["notes"] if x not in done["notes"]]
        cur["sessions"] = max(0, cur["sessions"] - done["sessions"])
        cur["n_files"], cur["since"] = len(cur["files"]), done["until"]
        for k in ("tries", "error", "retry_at"):
            cur.pop(k, None)
        if cur["commits"] or cur["files"] or cur["notes"]:
            jsave(f, cur)
        else:
            f.unlink()


# ───────────────────────────── sessions ─────────────────────────────
REPORT_MARGIN = 300     # seconds: touch-ups right after a `pm report` do not call for another report
SESSION_MAX_H = 24      # beyond that, a session never closed (crash) is forgotten


def sessions():
    """{project: {session_id: {start, source}}}: several sessions per project are possible."""
    s = jload(STATE / "sessions.json", {})
    return {pid: ({v.get("sid") or "manual": {"start": v["start"], "source": v.get("source")}}
                  if "start" in v else v) for pid, v in s.items() if v}


def session_start(p, source="manual", sid=None):
    """Returns the number of OTHER sessions open on the project."""
    ensure_dirs()
    sid = sid or "manual"
    with lock():
        s = sessions()
        mine = s.setdefault(p.id, {})
        known = sid in mine               # resume or compaction: keep the start time
        if not known:
            mine[sid] = {"start": time.time(), "source": source}
            jsave(STATE / "sessions.json", s)
            p.update(last_activity=today())
    if not known:
        emit("session_start", p.id, source=source)
    render()
    return len(mine) - 1


def last_report(pid, since, sid=None):
    """Time of the last `pm report` made by this session since `since`, or None. The report of another
    session open at the same time does not tell this one."""
    ts = [e["ts"] for e in read_events() if e.get("type") == "report" and e.get("project") == pid
          and (not e.get("sid") or not sid or e["sid"] == sid)]
    ts = dt.datetime.fromisoformat(ts[-1]).timestamp() if ts else 0
    return ts if ts >= int(since) else None


def settle(p):
    """Activity the scan saw before this session is still waiting for its report: it is not lost."""
    with lock():
        if jload(PENDING / f"{p.id}.json", {}).get("sessions") == 0:
            add_pending(p, session=1)


def note_end(pid):
    """The scan starts again from here: it does not count again an activity already summarized."""
    with lock():
        jsave(STATE / "ends.json", {**jload(STATE / "ends.json", {}), pid: time.time()})


def session_end(p, transcript=None, note=None, background=True, sid=None, start=None, files=None):
    with lock():
        s = sessions()
        mine = s.get(p.id, {})
        info = mine.pop(sid or "manual", None)
        if not mine:
            s.pop(p.id, None)
        jsave(STATE / "sessions.json", s)
    start = start or (info["start"] if info else time.time() - 3 * 3600)
    commits, stats = git_delta(p, start)

    def files_since(ts):
        if files is None:
            ch = changed_files(p, ts)
            return ch.n, ch.files
        recent = [f for f in files if os.path.exists(f) and os.stat(f).st_mtime > ts]
        return len(recent), [os.path.relpath(f, cfg()["docs_root"]) for f in recent[:40]]

    n, changed = files_since(start - 5)
    dur = int((time.time() - start) / 60)
    emit("session_end", p.id, minutes=dur, commits=len(commits), files=n,
         source=(info or {}).get("source", "manual"))
    rep = None if note else last_report(p.id, start, sid)
    covered = rep and not git_delta(p, rep + REPORT_MARGIN)[0] and not files_since(rep + REPORT_MARGIN)[0]
    if covered or not (commits or n or note or (transcript and transcript.count(" || "))):
        if covered:                             # `pm report` already told the whole session
            emit("report_covered", p.id)
            p.update(last_activity=today())
        settle(p)                               # (otherwise: a single question, nothing written, so no report)
        note_end(p.id)
        render()
        return False
    add_pending(p, commits=commits, files=changed, n_files=n, stats=stats,
                transcript=transcript, note=note, session=1)
    note_end(p.id)
    p.update(last_activity=today())
    render()
    if cfg()["auto_summarize"]:
        spawn_summarize(p.id) if background else summarize(p.id)
    return True


def expire_sessions():
    """Forget sessions never closed, otherwise the scan would ignore the project forever.
    Returns {project: start} so that the scan catches up on their activity."""
    out, limit = {}, time.time() - SESSION_MAX_H * 3600
    with lock():
        s = sessions()
        for pid in list(s):
            for sid in [k for k, v in s[pid].items() if v["start"] < limit]:
                start = s[pid].pop(sid)["start"]
                out[pid] = min(start, out.get(pid, start))
                emit("session_expired", pid, sid=sid)
            if not s[pid]:
                del s[pid]
        if out:
            jsave(STATE / "sessions.json", s)
    return {pid: t0 for pid, t0 in out.items() if pid not in s}


def spawn_summarize(pid):
    """Start the writer in the background, detached: never blocks the end of a session."""
    try:
        subprocess.Popen([sys.executable, str(CODE / "pm.py"), "summarize", pid],
                         cwd=str(HOME), env=dict(os.environ, PM_INTERNAL="1", PM_HOME=str(HOME)),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=open(STATE / "summarize.err", "a"), start_new_session=True)
    except Exception as e:
        emit("error", pid, where="spawn", msg=str(e))


# ───────────────────────────── AI (writer / planner) ─────────────────────────────
def find_claude():
    """Find the claude CLI even when it only lives in an alias or an nvm/npm install."""
    if shutil.which("claude"):
        return shutil.which("claude")
    h = Path.home()
    cands = [h / ".claude/local/claude", h / ".local/bin/claude", h / ".npm-global/bin/claude",
             h / "bin/claude", Path("/usr/local/bin/claude")]
    cands += sorted(h.glob(".nvm/versions/node/*/bin/claude"), reverse=True)
    for c in cands:
        if c.exists() and os.access(c, os.X_OK):
            return str(c)
    try:  # last resort: the user's interactive shell (alias)
        r = subprocess.run(["bash", "-ic", "type -P claude || alias claude"], capture_output=True, text=True, timeout=10)
        m = re.search(r"(/\S+claude)", r.stdout)
        if m and os.access(os.path.expanduser(m.group(1).strip("'\"")), os.X_OK):
            return os.path.expanduser(m.group(1).strip("'\""))
    except Exception:
        pass
    return None


# Without these options every call reloads all plugins, skills and MCP servers: 50,000 tokens instead of 3,000.
LLM_LIGHT = ["--safe-mode", "--strict-mcp-config", "--effort", "low", "--output-format", "json", "--no-session-persistence",
             "--system-prompt", "You write project reports, factual and brief.", "--tools", ""]
NETWORK = re.compile(r"EAI_AGAIN|ENOTFOUND|ECONN|ETIMEDOUT|network|reach the API|offline|hors ligne", re.I)


def online():
    """Is the API reachable? Saves `claude` three minutes of waiting when the network is down."""
    if not cfg()["check_network"] or any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "ANTHROPIC_BASE_URL")):
        return True
    try:
        socket.create_connection(("api.anthropic.com", 443), timeout=4).close()
        return True
    except OSError:
        return False


def json_object(**fields):
    """JSON schema of an object whose fields are all required and the only ones allowed (Claude's structured output)."""
    return {"type": "object", "additionalProperties": False, "required": list(fields), "properties": fields}


def llm(prompt, model, schema=None):
    """Returns (text, error, tokens); text is None on failure. `schema`: with Claude's CLI, the answer is forced to
    follow it (structured output) and the text is that JSON; another program only gets the prompt."""
    c = cfg()
    cmd = [a.replace("{model}", model) for a in c["llm_cmd"]]
    if not (shutil.which(cmd[0]) or os.access(cmd[0], os.X_OK)):
        found = find_claude() if cmd[0] == "claude" else None
        if not found:
            return None, t("program not found: {cmd}", cmd=cmd[0]), 0
        cmd[0] = found
    if Path(cmd[0]).name == "claude":
        if not online():
            return None, t("offline"), 0
        cmd += LLM_LIGHT + (["--json-schema", json.dumps(schema, ensure_ascii=False)] if schema else [])
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=300,
                           cwd=str(HOME), env=dict(os.environ, PM_INTERNAL="1"))
    except subprocess.TimeoutExpired:
        return None, t("no answer within 5 minutes"), 0
    except OSError as e:
        return None, str(e), 0
    txt, tokens, bad = r.stdout, 0, r.returncode != 0
    with contextlib.suppress(ValueError, TypeError, AttributeError, IndexError):
        d = json.loads(txt.strip().splitlines()[-1])
        if d.get("type") == "result":
            u = d.get("usage") or {}
            tokens = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                      "cache_read_input_tokens", "output_tokens"))
            out = d.get("structured_output")
            txt = json.dumps(out, ensure_ascii=False) if isinstance(out, dict) else str(d.get("result") or "")
            bad = bad or bool(d.get("is_error"))
    if bad:
        return None, " ".join((txt.strip() or r.stderr.strip() or f"code {r.returncode}").split())[-300:], tokens
    return txt, "", tokens


def parse_json(txt):
    if not txt:
        return None
    a, b = txt.find("{"), txt.rfind("}")
    if a < 0 or b < a:
        return None
    try:
        return json.loads(txt[a:b + 1])
    except Exception:
        return None


SUMMARY_PROMPT = """You are the writer of {user}'s ProjectManager. Answer with a JSON object. Write every text value \
in {language}.

CURRENT PROJECT CARD:
{card}

ACTIVITY TO SUMMARIZE ({since} → {until}, {sessions} session(s)):
Commits:
{commits}
Changed files ({n_files} in all, excerpt):
{files}
Notes / transcript:
{notes}
ALREADY RECORDED during this period (do not repeat it as an event):
{already}

Produce:
{{"report": "factual report of 2 to 4 sentences: what was achieved, what is left",
 "events": [{{"type": "DECISION|ADDED|MILESTONE", "text": "< 120 characters"}}],
 "progress": <integer 0-100, or null if unchanged>,
 "state": ["3 to 6 bullets"] or null if unchanged,
 "done": ["exact text of an open step that the activity shows finished"],
 "new": ["a step that appeared, one concrete action, ending with @{ai}, @{me} or @{wait}(cause)"],
 "unblocked": ["exact text of a blocker that the activity shows lifted"]}}
Rules
- Only what the activity shows, no invention. Empty lists if nothing.
- 0 to 3 events: a real decision or a real addition, not every commit.
- 0 to 3 new steps, and none if an open step already says the same. @{ai}: an agent can do it and check it alone on \
this computer; @{me}: a decision, review, sending or meeting for {user}; @{wait}(cause): hardware or a third party.
- "done" and "unblocked" copy word for word a line of the card. "new" never repeats, in other words, a step of the \
card, open or ticked.
- Files under .claude/worktrees/ are subagents' branches not merged yet: the session that launched them merges or \
discards them. Mention them in the report if useful, never as a step.{autonomy}
- "state" replaces the whole section: keep what is still true, remove what the activity contradicts.
- Progress only moves if the activity justifies it."""
FULL_AUTONOMY = """
- {user} gave this project full autonomy: reviewing, testing, merging or pushing work is @{ai}. @{me} only for what \
is irreversible, needs the hardware, costs money or is sent to someone."""
SUMMARY_CARD, TICKED_SHOWN = 9000, 6
_STR, _STRS = {"type": "string"}, {"type": "array", "items": {"type": "string"}}
_EVENT = {"type": "string", "enum": ["DECISION", "ADDED", "MILESTONE"]}
SUMMARY_SCHEMA = json_object(
    report=_STR, events={"type": "array", "items": json_object(type=_EVENT, text=_STR)},
    progress={"type": ["integer", "null"]}, state={"type": ["array", "null"], "items": {"type": "string"}},
    done=_STRS, new=_STRS, unblocked=_STRS)


def summary_card(p):
    """The card for the report writer: every open step, only the last ticked ones, which make the bulk of a long card."""
    lines, sec, ticked = p.card.read_text(encoding="utf-8").splitlines(), None, []
    for i, line in enumerate(lines):
        if h := re.match(r"^##\s+(.*)$", line):
            sec = canon("section", h.group(1).strip())
        elif sec == "steps" and (m := pm_tracking.BOX.match(line)) and m.group(1) != " ":
            ticked.append(i)
    hidden = set(ticked[:-TICKED_SHOWN])
    out = [x for i, x in enumerate(lines) if i not in hidden]
    if hidden:
        out.insert(ticked[-TICKED_SHOWN] - len(hidden), t("({n} older ticked steps not shown)", n=len(hidden)))
    txt = "\n".join(out)
    return txt if len(txt) <= SUMMARY_CARD else txt[:SUMMARY_CARD] + "\n(…)"


def summarize(pid=None):
    ensure_dirs()
    pids = [pid] if pid else [f.stem for f in sorted(PENDING.glob("*.json"))]
    done = 0
    for x in pids:
        with lock(f"cr-{x}"):              # one writer per project at a time
            done += _summarize(x)
    if done:
        render()
    return done


def _summarize(pid):
    f = PENDING / f"{pid}.json"
    with lock():
        d = jload(f, None)
        if not d:
            return 0
        p = Project(d["project"])
        if not p.card.exists():
            f.unlink()
            return 0
    before = dict(p.sections)
    already = [f"- {e.get('kind')} {e.get('text')}" for e in read_events(d.get("since"))
               if e.get("type") == "timeline" and e.get("project") == p.id]
    autonomy = FULL_AUTONOMY.format(user=user(), **markers()) if p.meta.get("autonomy") == "full" else ""
    prompt = SUMMARY_PROMPT.format(
        user=user(), language=LANGUAGES[lang()], card=summary_card(p), autonomy=autonomy, since=d.get("since"), until=d.get("until"),
        sessions=d.get("sessions", 0),
        commits="\n".join(f"- {c['date']} [{c['repo']}] {c['msg']}" for c in d["commits"][:30]) or "(none)",
        n_files=d.get("n_files", 0), files="\n".join(d["files"][:25]) or "(none)",
        notes="\n".join(d.get("notes", []))[-3000:] or "(none)",
        already="\n".join(already[-12:]) or "(nothing)", **markers())
    txt, err, tokens = llm(prompt, cfg()["model_session"], SUMMARY_SCHEMA)
    res = parse_json(txt)
    if not res:
        err = err or t("unreadable answer")
        network = bool(NETWORK.search(err))
        emit("summary_failed", p.id, msg=err, network=network)
        with lock():
            cur = jload(f, None)
            if cur:                             # a network outage is not the report's fault: it does not count
                cur["tries"] = cur.get("tries", 0) + (not network)
                cur["error"] = err
                cur["retry_at"] = time.time() + (0 if network else min(24, 2 ** cur["tries"] / 3) * 3600)
                jsave(f, cur)
        return 0
    with lock():
        missed = apply_summary(p, res, before, tokens)
        consume_pending(f, d)
    if any(missed.values()):                    # outside the card's lock: a correction takes the proposals' lock first
        import pm_explore
        pm_explore.from_report(p, **missed)
    return 1


def write_report(p, text):
    p.add_event("REPORT", text)
    day = REPORTS / f"{today()}.md"
    with lock():
        new = not day.exists()
        with open(day, "a", encoding="utf-8") as f:
            f.write((f"# {t('Reports of {date}', date=today())}\n\n" if new else "")
                    + f"## {now():%H:%M} — {p.name}\n{text}\n\n")


def open_step(lines, text):
    """Index of the single open step designated by `text` (exact title, else excerpt), or None."""
    s = pm_tracking.normal(pm_tracking.parse(text)["title"])
    opened = {i: pm_tracking.normal(pm_tracking.parse(m.group(2))["title"]) for i, line in enumerate(lines)
              if (m := pm_tracking.BOX.match(line)) and m.group(1) == " "}
    for test in (lambda x: x == s, lambda x: s in x):
        hits = [i for i, x in opened.items() if s and test(x)]
        if len(hits) == 1:
            return hits[0]
    return None


def already_there(lines, text):
    """Does a step, open or ticked, already say the same thing?"""
    s = pm_tracking.normal(pm_tracking.parse(text)["title"])
    return any(difflib.SequenceMatcher(None, s, pm_tracking.normal(pm_tracking.parse(m.group(2))["title"])).ratio() > 0.85
               for line in lines if (m := pm_tracking.BOX.match(line)))


def merge_steps(p, done=(), new=(), run=False):
    """Ticks and adds, never deletes. Returns the texts of `done` that designated nothing.
    A step with a check is ticked only when `run`: its command passed (`pm report` ran it); never by the summary."""
    lines, missed = step_lines(p), []
    for txt in done:
        i = open_step(lines, str(txt))
        if i is None or (not run and pm_tracking.parse(pm_tracking.BOX.match(lines[i]).group(2))["check"]):
            missed.append(txt)
        else:
            lines[i] = lines[i].replace("[ ]", "[x]", 1)
    for txt in new:
        txt = re.sub(r"^\s*-?\s*(\[[ xX]\])?\s*", "", " ".join(str(txt).split()))
        if txt and not already_there(lines, txt):
            lines.append(f"- [ ] {txt}")
    p.sections["steps"] = "\n".join(lines)
    return missed


# A check is written by you or by an agent, and pm runs it outside Claude Code's safety check: a short list of
# refusals. It is a guard, not a sandbox.
CHECK_REFUSED = re.compile(r"\bsudo\b|\brm\s+-\w*(rf|fr)|\bgit\s+push\b|\b(curl|wget)\b[^|]*\|\s*\w*sh\b|\bssh\b|\bscp\b"
                           r"|\bdd\s+if=|\bmkfs|\bshutdown\b|\breboot\b", re.I)


def run_check(p, cmd):
    """Run a step's check: (passed, message). In the current folder if it belongs to the project (a worktree
    included), otherwise in the project's first folder; at most `step_check_minutes`."""
    if CHECK_REFUSED.search(cmd):
        return False, t("⚠ Check refused, tick the step by hand if it is done: {c}", c=cmd)
    dirs, here = [d.resolve() for d in p.paths() if d.is_dir()], Path.cwd().resolve()
    where = here if any(here == d or d in here.parents for d in dirs) else (dirs[0] if dirs else None)
    if where is None:
        return False, t("⚠ No folder of the project to run the check in.")
    limit = float(cfg().get("step_check_minutes", 10)) * 60
    c = subprocess.Popen(["nice", "-n", "10", "bash", "-c", cmd], cwd=where, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "PM_STEP_CHECK": "1"},
                         start_new_session=True)
    try:
        out, code = c.communicate(timeout=limit)[0], c.returncode
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(c.pid, 9)
        out, code = c.communicate()[0], "timeout"
    emit("step_check", p.id, cmd=cmd[:200], code=code)
    if code == 0:
        return True, t("✓ Check passed: {c}", c=cmd)
    tail = "\n".join(out.decode("utf-8", "replace").rstrip().splitlines()[-15:])
    return False, t("⚠ Check failed ({code}): {c} — the step stays open.", code=code, c=cmd) + ("\n" + tail if tail else "")


def checked(p, done):
    """(steps of `done` that may be ticked: no check, or a check that passes; commands that passed).
    Runs before the card's lock."""
    p.load()
    lines, keep, passed = step_lines(p), [], []
    for txt in done:
        i = open_step(lines, str(txt))
        cmd = pm_tracking.parse(pm_tracking.BOX.match(lines[i]).group(2))["check"] if i is not None else ""
        if not cmd:
            keep.append(txt)
            continue
        ok, msg = run_check(p, cmd)
        print(msg)
        if ok:
            keep.append(txt)
            passed.append(cmd)
    return keep, passed


def remove_bullet(p, sec, text):
    """Remove the single bullet of `sec` that contains `text`. False if none or several."""
    lines, s = p.sections.get(sec, "").splitlines(), pm_tracking.normal(text)
    hits = [i for i, line in enumerate(lines) if s and s in pm_tracking.normal(line)]
    if len(hits) == 1:
        del lines[hits[0]]
        p.sections[sec] = "\n".join(lines)
    return len(hits) == 1


def strings(v, n):
    return [x for x in v if isinstance(x, str) and x.strip()][:n] if isinstance(v, list) else []


def apply_summary(p, res, before, tokens=0):
    """`before`: sections read before the AI call. "Current state" changed in the meantime (by hand or by
    `pm report`) is newer than the summary: it is kept. Steps are always merged.
    Returns {"done": [...], "unblocked": [...]}: what the summary says but designates no single line of the card."""
    p.load()
    text = " ".join(str(res.get("report", "")).split())
    if text:
        write_report(p, text)
    for e in (res.get("events") or [])[:3]:
        if isinstance(e, dict) and e.get("text"):
            p.add_event(e.get("type", "ADDED"), e["text"])
    if isinstance(res.get("progress"), (int, float)) and not p.meta.get("tracking"):
        p.meta["progress"] = str(max(0, min(100, int(res["progress"]))))
    state = strings(res.get("state"), 8)
    if state and p.sections.get("state") != before.get("state"):
        emit("conflict", p.id, section="state", kept="card")
    elif state:
        p.sections["state"] = "\n".join("- " + x.lstrip("- ") for x in state)
    missed = {"done": merge_steps(p, strings(res.get("done"), 10), strings(res.get("new"), 3)),
              "unblocked": [x for x in strings(res.get("unblocked"), 5) if not remove_bullet(p, "blockers", x)]}
    p.meta["last_activity"] = today()
    if p.meta.get("status") in ("paused", "idea"):
        p.meta["status"] = "active"
    p.save()
    emit("summary_done", p.id, report=text[:200], tokens=tokens)
    return missed


NONE_FOUND = ("none identified", "aucun identifié")


def report(p, a):
    """Major progress, during a session. Only adds: two sessions do not erase each other.
    French option names are accepted too (--jalon, --fait, --etape…)."""
    ap = argparse.ArgumentParser(prog="pm report <id>")
    ap.add_argument("text")
    for names, dest in ((("--milestone", "--jalon"), "milestone"), (("--decision",), "decision"),
                        (("--added", "--ajout"), "added"), (("--state", "--etat"), "state"),
                        (("--stale", "--perime"), "stale"), (("--done", "--fait"), "done"),
                        (("--step", "--etape"), "step"), (("--blocker", "--blocage"), "blocker"),
                        (("--unblock", "--debloque"), "unblock")):
        ap.add_argument(*names, dest=dest, action="append", default=[])
    ap.add_argument("--progress", "--avancement", type=int)
    o = ap.parse_args(a)
    done, passed = checked(p, o.done)           # the checks run before the lock: they may take minutes
    with lock():
        p.load()
        write_report(p, " ".join(o.text.split()))
        for k, etype in (("milestone", "MILESTONE"), ("decision", "DECISION"), ("added", "ADDED")):
            for txt in getattr(o, k):
                p.add_event(etype, txt)
        for cmd in passed:
            p.add_event("ADDED", t("check passed: {c}", c=cmd))
        for txt in merge_steps(p, done, o.step, run=True):
            print(t("⚠ --done {txt!r}: does not designate a single open step, nothing ticked.", txt=txt))
        for sec, texts in (("state", o.stale), ("blockers", o.unblock)):
            for txt in texts:
                if not remove_bullet(p, sec, txt):
                    print(t("⚠ {txt!r}: does not designate a single line of “{sec}”, nothing removed.",
                            txt=txt, sec=word("section", sec)))
        if o.blocker:
            p.sections["blockers"] = "\n".join([line for line in p.sections.get("blockers", "").splitlines()
                                                if not any(x in line for x in NONE_FOUND)]
                                               + [f"- {' '.join(x.split())}" for x in o.blocker])
        state = p.sections.get("state", "")
        p.sections["state"] = "\n".join([state] * bool(state) + [f"- {today()} : {' '.join(x.split())}" for x in o.state])
        if o.progress is not None and p.meta.get("tracking"):
            print(t("ℹ This project's progress is counted in its files: --progress is ignored."))
        elif o.progress is not None:
            p.meta["progress"] = str(max(0, min(100, o.progress)))
        p.meta["last_activity"] = today()
        p.save()
        emit("report", p.id, sid=os.environ.get("CLAUDE_CODE_SESSION_ID"))
    render()
    print(t("Report saved: {name} [{pct}%]", name=p.name, pct=p.progress()))


def step_lines(p):
    return p.sections.get("steps", "").splitlines()


def replace_step(p, raw, new):
    """Replace the line of the step whose text is exactly `raw`. False if it is gone."""
    with lock():
        p.load()
        steps = step_lines(p)
        for i, line in enumerate(steps):
            m = pm_tracking.BOX.match(line)
            if m and m.group(2).strip() == raw.strip():
                steps[i] = new(m.group(1) != " ", m.group(2).strip())
                p.sections["steps"] = "\n".join(steps)
                p.save()
                return True
    return False


def set_step(p, text, done):
    """Tick or untick the step whose text is exactly `text`. False if it no longer exists."""
    return replace_step(p, text, lambda _, s: f"- [{'x' if done else ' '}] {s}")


def retype(p, raw, **marks):
    """Change a step's markers (who, size, wait, due), without touching its text."""
    e = pm_tracking.parse(raw)
    fields = {k: marks[k] if marks.get(k) is not None else e[k] for k in ("who", "size", "wait", "due")}
    txt = pm_tracking.compose(e["title"], **fields)
    return replace_step(p, raw, lambda done, _: f"- [{'x' if done else ' '}] {txt}")


def add_step(p, text):
    with lock():
        p.load()
        p.sections["steps"] = "\n".join(step_lines(p) + [f"- [ ] {' '.join(text.split())}"])
        p.save()


# ───────────────────────────── priorities ─────────────────────────────
def score(p):
    """Deterministic score: the manual priority dominates, then due date, status, freshness."""
    s = 0.0
    s += {"active": 30, "paused": 8, "idea": 3, "done": -100}.get(p.meta.get("status", ""), 10)
    try:
        s += (6 - int(p.meta.get("priority") or 6)) * 25      # priority 1 = +125
    except ValueError:
        pass
    due = p.meta.get("due", "")
    if re.match(r"\d{4}-\d{2}-\d{2}", due):
        days = (dt.date.fromisoformat(due[:10]) - now().date()).days
        s += 60 if days < 0 else max(0, 50 - days)             # urgency
    last = p.meta.get("last_activity", "")
    if re.match(r"\d{4}-\d{2}-\d{2}", last):
        idle = (now().date() - dt.date.fromisoformat(last[:10])).days
        s += max(0, 15 - idle / 2)                              # momentum
    prog = p.progress()
    if 60 <= prog < 100:
        s += 8                                                  # finish what is nearly finished
    return round(s, 1)


def ranked():
    return sorted(all_projects(), key=score, reverse=True)


WEEKLY_PROMPT = """You are {user}'s personal project manager.{context}
Today: {date}. Write the weekly review in {language}, in Markdown. Be concrete and brief.

PROJECTS (computed priority score, summarized card; step markers: @{ai} = an agent can do it, @{me} = {user} only,
@{wait}(cause) = blocked):
{projects}

ACTIVITY OF THE LAST 7 DAYS (timelines):
{activity}

Produce exactly these sections, with these headings:
# {h_title}
## {h_moved}            (per project active this week, 1-3 bullets)
## {h_stalled}          (one line each: resume / pause / drop?)
## {h_priorities}       (numbered list, 5 at most, each line: project — why — next concrete action, never a @{wait} step)
## {h_plan}             (Monday→Friday, 1-2 blocks a day, respecting what you know of {user}'s schedule)
## {h_questions}        (0-3 decisions {user} must take)"""


def weekly(auto=False):
    """The week's review. `auto`: writes nothing if the AI fails, the scan will try again."""
    ensure_dirs()
    since = (now() - dt.timedelta(days=7)).date().isoformat()
    projs = ranked()
    lines, act = [], []
    for p in projs:
        if p.meta.get("status") == "done":
            continue
        lines.append(f"- [{score(p)}] {p.name} ({p.id}) — {p.meta.get('status')} {p.progress()}% — "
                     f"due {p.meta.get('due') or '—'} — last activity {p.meta.get('last_activity') or '?'}\n"
                     "  Open steps: " + " ; ".join(e["raw"] for e in pm_tracking.steps(p) if not e["done"])[:700])
        recent = [e for e in p.timeline() if e["date"] >= since]
        if recent:
            act.append(f"{p.name}:\n" + "\n".join(f"  {e['date']} {e['type']} {e['text']}" for e in recent[-8:]))
    week = now().strftime("%G-W%V")
    h_prio = t("Priorities")
    ctx = cfg().get("user_context", "").strip()
    out, err, _ = llm(WEEKLY_PROMPT.format(
        user=user(), context=f"\nAbout {user()}: {ctx}" if ctx else "", date=today(), language=LANGUAGES[lang()],
        projects="\n".join(lines), activity="\n".join(act) or "(no recorded activity)",
        h_title=t("Week {week} review", week=week), h_moved=t("What moved"), h_stalled=t("Stalled projects"),
        h_priorities=h_prio, h_plan=t("Plan for the week"),
        h_questions=t("Questions for {user}", user=cfg().get("user_name") or t("you")), **markers()),
        cfg()["model_weekly"])
    if not out and auto:
        emit("weekly_failed", None, msg=err)
        return
    if not out:  # deterministic fallback
        out = (f"# {t('Week {week} review', week=week)}\n\n{t('(AI unavailable, {err}: computed ranking)', err=err)}"
               f"\n\n## {h_prio}\n" + "\n".join(
                   f"{i}. **{p.name}** — score {score(p)} — " + (step_lines(p) or ["?"])[0]
                   for i, p in enumerate([x for x in projs if x.meta.get("status") != "done"][:5], 1)))
    (REVIEWS / f"{week}.md").write_text(out.strip() + "\n", encoding="utf-8")
    m = re.search(rf"## {re.escape(h_prio)}.*?(?=\n## |\Z)", out, re.S)
    PRIORITIES.write_text(f"# {t('Priorities — week {week}', week=week)}\n_{t('Updated on {date}', date=today())}_\n\n"
                          + (m.group(0).split("\n", 1)[1].strip() if m else out) + "\n", encoding="utf-8")
    emit("weekly", None, week=week)
    render()
    print(out)


# ───────────────────────────── scan (inferred sessions) ─────────────────────────────
def scan(quiet=False):
    with lock("scan", blocking=False) as ok:
        if ok:                             # otherwise a previous scan is still running
            _scan(quiet)


def _scan(quiet):
    """Detect activity outside Claude Code (file edits, commits).
    Activity after a silence => session start; silence > idle_minutes => end + report."""
    ensure_dirs()
    st = jload(STATE / "scan.json", {})
    idle = cfg()["idle_minutes"] * 60
    expired = expire_sessions()
    open_cc, ends = sessions(), jload(STATE / "ends.json", {})
    now_ts = time.time()
    for p in all_projects():
        if p.meta.get("status") == "done":
            continue
        s = st.get(p.id, {"last_scan": now_ts, "open": False, "last_act": 0})
        s["last_scan"] = min(max(s["last_scan"], ends.get(p.id, 0)), expired.get(p.id, now_ts))
        ch = changed_files(p, s["last_scan"])
        n, files, newest = ch.n, ch.files, ch.newest
        commits, _ = git_delta(p, s["last_scan"])
        if ch.truncated and not s.get("truncated"):
            emit("walk_truncated", p.id, max=cfg()["max_walk_files"])
        s["truncated"] = ch.truncated
        if p.id in open_cc:            # Claude Code takes care of it
            s["last_scan"], s["open"] = now_ts, False
            st[p.id] = s
            continue
        if n or commits:
            if not s["open"]:
                s["open"], s["opened"] = True, ch.oldest or now_ts
                emit("session_start", p.id, source="scan")
                if not quiet:
                    print(t("▶ activity detected: {name}", name=p.name))
            s["last_act"] = max(s.get("last_act", 0), newest or now_ts)
            add_pending(p, commits=commits, files=files, n_files=n)
        elif s["open"] and now_ts - s.get("last_act", now_ts) > idle:
            s["open"] = False
            emit("session_end", p.id, source="scan",
                 minutes=max(0, int((s["last_act"] - s.get("opened", s["last_act"])) / 60)))
            p.update(last_activity=dt.date.fromtimestamp(s["last_act"]).isoformat())
            add_pending(p, session=1)
            if not quiet:
                print(t("■ inferred end of session: {name}", name=p.name))
        s["last_scan"] = now_ts
        st[p.id] = s
    jsave(STATE / "scan.json", st)
    if cfg()["auto_summarize"]:            # one try per report and per pass, more and more spaced after a failure
        ready = [f.stem for f in sorted(PENDING.glob("*.json")) if (d := jload(f, {})).get("sessions")
                 and d.get("retry_at", 0) <= time.time()]
        if ready and online():
            for x in ready:
                summarize(x)
    with contextlib.suppress(Exception):
        survey_repos()
    render()
    catch_up()


def catch_up():
    """Review and exploration start at the first opportunity: the computer is often off at the planned time."""
    n, auto = now(), jload(STATE / "auto.json", {})
    monday = (n - dt.timedelta(days=n.weekday())).replace(hour=8, minute=45, second=0, microsecond=0)
    if (cfg()["auto_summarize"] and n >= monday and not (REVIEWS / f"{n:%G-W%V}.md").exists()
            and time.time() - auto.get("review", 0) > 2 * 3600 and quota_ok() and online()):
        with lock():
            jsave(STATE / "auto.json", {**jload(STATE / "auto.json", {}), "review": time.time()})
        with contextlib.redirect_stdout(None):
            weekly(auto=True)
    import pm_slides                            # decks: Friday from 5 pm, or at the first start after
    friday = pm_slides.last_friday(n)
    week = friday.strftime("%G-W%V")
    if (cfg()["auto_summarize"] and n >= friday and not pm_slides.done(week)
            and time.time() - auto.get("slides", 0) > 2 * 3600 and quota_ok() and online()):
        with lock():
            jsave(STATE / "auto.json", {**jload(STATE / "auto.json", {}), "slides": time.time()})
        detach("slides-auto", week)
    night = (auto.get("explore"), jload(STATE / "checks.json", {}).get("day"))      # exploration, check of the cards
    if cfg()["explore_auto"] and n.hour >= 2 and any(day != today() for day in night):
        detach("explore-auto")
    import pm_story                             # words of the paths: only when the timelines got new nodes
    if cfg().get("story_auto", True) and cfg()["auto_summarize"] and pm_story.due() and quota_ok() and online():
        detach("story", "--auto")
    import pm_agents                            # the queue moves on even if a watcher crashed
    pm_agents.advance_queue()
    with contextlib.suppress(Exception):        # heavy jobs: start what fits, even if every watcher died
        import pm_compute
        pm_compute.tick()
    with contextlib.suppress(Exception):        # Drive space: measured again every drive_refresh_hours
        import pm_drive
        if pm_drive.due() and not pm_drive.refreshing():
            detach("drive", "--refresh", "--quiet")
    import pm_pace                              # autonomous agents: resume work if the quota allows it
    if pm_pace.cfg("pace_auto") and (pm_pace.free_projects() or cfg()["factory_dir"]):
        detach("pace", "--now")
    import pm_telegram
    pm_telegram.start()


def quota_ok():
    """False if the last measure, still valid, exceeds the weekly share allowed to automation."""
    import pm_pace
    q = jload(STATE / "quota.json", {}) or {}
    w = q.get("seven_day") or {}
    return not (w.get("utilization", 0) >= pm_pace.ceiling(q) and w.get("resetsAt", 0) > time.time())


def detach(*args):
    subprocess.Popen([sys.executable, str(CODE / "pm.py"), *args], cwd=str(HOME),
                     env=dict(os.environ, PM_INTERNAL="1", PM_HOME=str(HOME)),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


PR_DELAY = 3600          # seconds between two requests to GitHub for the same repository


def read_prs(repo):
    """(open PRs, numbers of merged PRs) of the user, read through `gh`. None if unknown."""
    if not shutil.which("gh") or "github.com" not in git(repo, "remote", "-v"):
        return [], []
    r = subprocess.run(["gh", "pr", "list", "--author", "@me", "--state", "all", "--limit", "100", "--json",
                        "number,title,url,isDraft,state,statusCheckRollup"], cwd=str(repo), capture_output=True, text=True, timeout=30)
    if r.returncode:
        return None
    out, every = [], json.loads(r.stdout)
    for x in (x for x in every if x["state"] == "OPEN"):
        states = {(c.get("conclusion") or c.get("state") or c.get("status") or "").upper() for c in x.get("statusCheckRollup") or []}
        ci = ("" if not states else "failed" if states & {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED"}
              else "ok" if states <= {"SUCCESS", "NEUTRAL", "SKIPPED"} else "running")
        out.append({"number": x["number"], "title": x["title"], "url": x["url"], "draft": x["isDraft"], "ci": ci})
    return out, [x["number"] for x in every if x["state"] == "MERGED"]


def survey_repos(projects=None, force=False):
    """Git and PR state of each project in state/repos.json: the interface only has to read it."""
    old, fresh, net = jload(STATE / "repos.json", {}), {}, None
    for p in projects or all_projects():
        before, out = {d["path"]: d for d in old.get(p.id, [])}, []
        for r in git_repos(p) if p.meta.get("status") != "done" else []:
            a = before.get(str(r), {})
            ahead = git(r, "rev-list", "--count", "@{u}..HEAD")
            remote = re.split(r"[/:]", git(r, "remote", "get-url", "origin"))[-1].removesuffix(".git")
            d = {"name": r.name, "path": str(r), "remote": remote,        # the name on GitHub may differ from the folder's
                 "branch": git(r, "branch", "--show-current") or t("(detached)"),
                 "changes": len(git(r, "status", "--porcelain").splitlines()),
                 "unpushed": int(ahead) if ahead.isdigit() else None,
                 "prs": a.get("prs", []), "merged": a.get("merged", []), "checked": a.get("checked", 0)}
            if force or time.time() - d["checked"] > PR_DELAY:
                net = online() if net is None else net
                with contextlib.suppress(Exception):
                    prs = read_prs(r) if net else None
                    if prs is not None:
                        d.update(prs=prs[0], merged=prs[1], checked=int(time.time()))
            out.append(d)
        fresh[p.id] = out
    with lock():
        jsave(STATE / "repos.json", {**jload(STATE / "repos.json", {}), **fresh})


# ───────────────────────────── hooks ─────────────────────────────
def hook_input():
    try:
        return json.loads(sys.stdin.read() or "{}")
    except Exception:
        return {}


def headless():
    """A `claude -p` session that is not an orchestrator: a skill test, a plugin's summary. Nothing to track."""
    if os.environ.get("PM_AGENT_RUN"):
        return False
    pid = os.getppid()
    with contextlib.suppress(OSError, ValueError, StopIteration):
        while pid > 1:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            if os.path.basename(args[0]).startswith(b"claude"):
                return b"-p" in args or b"--print" in args
            pid = int(next(line for line in Path(f"/proc/{pid}/status").read_text().splitlines()
                           if line.startswith("PPid")).split()[1])
    return False


def recent_decisions(pid, days=7):
    limit = time.time() - days * 86400
    return [d for d in jload(STATE / "decisions" / f"{pid}.json", []) if d.get("ts", 0) > limit][-5:]


def record_decision(p, question, choice):
    """Keep one of the user's choices: timeline, and reminder to the project's sessions and agents for 7 days."""
    question, choice = (" ".join(str(x).split()) for x in (question, choice))
    with lock():
        (STATE / "decisions").mkdir(parents=True, exist_ok=True)
        f = STATE / "decisions" / f"{p.id}.json"
        jsave(f, (jload(f, []) + [{"ts": time.time(), "question": question, "choice": choice}])[-50:])
        room = max(60, 195 - len(choice))        # the timeline cuts at 200 characters: shorten the question, not the choice
        p.add_event("DECISION", f"{question if len(question) <= room else question[:room - 1] + '…'} → {choice}")


def hook_start():
    if os.environ.get("PM_INTERNAL") or headless():
        return
    d = hook_input()
    p = project_for_path(d.get("cwd") or os.getcwd())
    if not p:
        return                                  # outside any project: zero tokens
    others = session_start(p, source="claude-code", sid=d.get("session_id"))
    print(p.compact())
    dec = recent_decisions(p.id)
    if dec:
        print(t("Decisions taken in the last 7 days, to apply:") + "\n"
              + "\n".join(f"- {x['question']} → {x.get('choice', x.get('choix', ''))}" for x in dec))
    print("\n" + t("(ProjectManager) Session start and end are automatic. At each major step forward, run: "
                   "`{pm} report {id} \"short report\" --milestone|--decision|--added \"...\" "
                   "[--done \"step\"] [--step \"... @{ai}|@{me}|@{wait}(cause)\"]`. Full instructions: the project's "
                   "CLAUDE.local.md.", pm=pm_cmd(), id=p.id, **markers()))
    if others:
        print(t("⚠ {n} other session(s) open on this project: re-read a file just before changing it, and do not "
                "take over work in progress elsewhere.", n=others))
    for repo in git_repos(p):
        bad = git(repo, "diff", "--name-only", "--diff-filter=U").splitlines()
        if bad:
            print(t("⚠ Unresolved git conflicts in {repo}: {files}. Report them to the user first.",
                    repo=repo.name, files=", ".join(bad[:8])))


def hook_end():
    if os.environ.get("PM_INTERNAL") or headless():
        return
    d = hook_input()
    p = project_for_path(d.get("cwd") or os.getcwd())
    if not p:
        return
    finish_session(p, d.get("transcript_path"), d.get("session_id"))


ENDING = re.compile(r"^(?:(?:ok|bon|bien|allez|alors|merci|thanks|thank you|c est|that s)\s+)*"
                    r"(?:fin de (?:la )?session|end (?:of )?(?:the )?session|session (?:finie|terminee|close|over|done)"
                    r"|on (?:clot|ferme|termine) la session)(?:\s+\S+){0,4}$")
IDE_TAG = re.compile(r"<(ide_\w+|system-reminder)>.*?</\1>", re.S)
CLOSING = STATE / "closing.json"


def asks_end(text):
    """A short message that closes the session, such as “fin de session” or “end of session, thanks”."""
    return bool(ENDING.match(pm_tracking.normal(IDE_TAG.sub(" ", str(text)))))


def hook_prompt():
    """Each message of the user. A session closed by “end of session” opens again if the talk goes on; the end
    itself waits for the answer (Stop hook), so that the agent can first write its last report."""
    if os.environ.get("PM_INTERNAL") or headless():
        return
    d = hook_input()
    p = project_for_path(d.get("cwd") or os.getcwd())
    if not p:
        return
    sid = d.get("session_id") or "manual"
    if sid not in sessions().get(p.id, {}):
        session_start(p, source="claude-code", sid=sid)
    if not asks_end(d.get("prompt", "")):
        return
    with lock():
        jsave(CLOSING, {**jload(CLOSING, {}), sid: {"project": p.id, "ts": time.time()}})
    print(t("(ProjectManager) {user} ends the session. If something is not reported yet, run a last `{pm} report {id} "
            "\"...\"` with --done \"step\" for each finished step and --step \"...\" for what is left; otherwise do not "
            "report again. Then answer in two lines at most. The session closes in ProjectManager right after your "
            "answer, and the card is updated.", user=user(), pm=pm_cmd(), id=p.id))


def hook_stop():
    """End of an answer: closes the session if the user asked for it."""
    if os.environ.get("PM_INTERNAL") or not CLOSING.exists():
        return
    d = hook_input()
    sid = d.get("session_id") or "manual"
    with lock():
        c = jload(CLOSING, {})
        job = c.pop(sid, None)
        if job:
            jsave(CLOSING, {k: v for k, v in c.items() if v.get("ts", 0) > time.time() - 86400})
    if job and Project(job["project"]).card.exists():
        finish_session(Project(job["project"]), d.get("transcript_path"), sid)


def finish_session(p, tr, sid):
    """End of a Claude Code session: the activity goes to the project whose files were written,
    which is not always the one of the starting folder."""
    info = sessions().get(p.id, {}).get(sid or "manual")
    start = info["start"] if info else transcript_start(tr) or time.time() - 3 * 3600
    elsewhere = {}
    for f in transcript_edits(tr, start):
        q = project_for_path(f)
        if q and q.id != p.id:
            elsewhere.setdefault(q.id, []).append(f)
    for pid, files in elsewhere.items():
        # no transcript: what the user writes in one project (sometimes confidential) does not go to another
        session_end(Project(pid), sid=sid, start=start, files=files)
    # the starting project keeps its report as soon as it changed; otherwise everything happened elsewhere
    nothing = elsewhere and not changed_files(p, start - 5).n and not git_delta(p, start)[0]
    session_end(p, transcript=None if nothing else transcript_digest(tr, start), sid=sid, start=start)


def hook_commit(repo_path):
    if os.environ.get("PM_INTERNAL"):
        return
    p = project_for_path(repo_path)
    if not p:
        return
    msg = git(repo_path, "log", "-1", "--pretty=format:%h|%s")
    h, _, s = msg.partition("|")
    emit("commit", p.id, hash=h, msg=s[:140])
    if p.id not in sessions():                  # commit outside a Claude session: the scan will take it
        add_pending(p, commits=[{"repo": Path(repo_path).name, "hash": h,
                                 "date": now().strftime("%Y-%m-%d %H:%M"), "msg": s[:140]}])


# ───────────────────────────── instructions inside the projects ─────────────────────────────
DOC_NAME = "CLAUDE.local.md"
DOC_BEGIN, DOC_END = "<!-- pm:begin (generated by `pm docs`, do not edit here) -->", "<!-- pm:end -->"
DOC_BEGIN_RE, DOC_END_RE = re.compile(r"<!-- pm:(?:begin|debut)\b[^>]*-->"), re.compile(r"<!-- pm:(?:end|fin) -->")


def git_exclude(root, pattern):
    """Exclude `pattern` from git locally (.git/info/exclude), without touching the tracked .gitignore."""
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common:
        ex = Path(common) / "info" / "exclude"
        txt = ex.read_text(encoding="utf-8") if ex.exists() else ""
        if pattern not in txt.splitlines():
            ex.parent.mkdir(exist_ok=True)
            write_atomic(ex, txt + ("\n" if txt and not txt.endswith("\n") else "") + pattern + "\n")


def write_docs(projects=None):
    """Reporting instructions in CLAUDE.local.md: read by Claude Code, never committed."""
    rep = []
    for p in projects or all_projects():
        body = template("claude_local.md").format(id=p.id, pm=pm_cmd(), state=word("section", "state"),
                 user=cfg().get("user_name") or t("the user"), **markers())
        block = f"{DOC_BEGIN}\n{body}{DOC_END}"
        for root in p.paths():
            if not root.is_dir() or "archives" in str(root):
                rep.append(t("{id}: {root} skipped ({why})", id=p.id, root=root,
                             why=t("archive") if root.is_dir() else t("folder missing")))
                continue
            f = root / DOC_NAME
            if git(root, "ls-files", DOC_NAME):
                rep.append(t("{id}: ⚠ {file} is tracked by git, left as is", id=p.id, file=f))
                continue
            old = f.read_text(encoding="utf-8") if f.exists() else ""
            begins, ends = DOC_BEGIN_RE.findall(old), DOC_END_RE.findall(old)
            if len(begins) != len(ends) or len(begins) > 1:
                rep.append(t("{id}: ⚠ damaged markers in {file}, left as is", id=p.id, file=f))
                continue
            if begins:                      # only the block changes, the rest of the file belongs to the user
                a, b = DOC_BEGIN_RE.search(old).start(), DOC_END_RE.search(old).end()
                new = old[:a] + block + old[b:]
            else:
                new = (old.rstrip("\n") + "\n\n" if old.strip() else "") + block + "\n"
            git_exclude(root, DOC_NAME)
            if new != old:
                write_atomic(f, new)
            rep.append(t("{id}: {file} {what}", id=p.id, file=f, what=t("up to date") if new == old else t("written")))
    return rep


# ───────────────────────────── first run: discover the projects ─────────────────────────────
def slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", pm_tracking.normal(name)).strip("-")
    return s or "project"


def discover(root, depth=3):
    """Git repositories under `root` (not inside one another), most recently committed first: [(path, date)]."""
    ign, out = set(cfg()["ignore_dirs"]), []

    def walk(d, level):
        if (d / ".git").exists():
            out.append((d, git(d, "log", "-1", "--format=%cs") or ""))
            return
        if level >= depth:
            return
        with contextlib.suppress(OSError):
            for sub in sorted(d.iterdir()):
                if sub.is_dir() and not sub.is_symlink() and not sub.name.startswith(".") and sub.name not in ign \
                        and sub.resolve() != HOME.resolve() and sub.resolve() != CODE:
                    walk(sub, level + 1)

    walk(root, 0)
    return sorted(out, key=lambda x: x[1], reverse=True)


def new_project(pid, name, path, status="active"):
    p = Project(pid)
    p.meta.update({"id": pid, "name": name, "status": status, "progress": "0", "priority": "",
                   "collaborators": "solo", "paths": path, "since": today(), "last_activity": today()})
    p.sections = {s: "" for s in SECTIONS}
    p.sections["blockers"] = "- " + t("none identified")
    p.save()
    p.add_event("MILESTONE", t("Project added to ProjectManager"))
    return p


DRAFT_PROMPT = """You set up a project card for {user}'s ProjectManager. Answer with a JSON object. Write every \
text value in {language}. Use only what the material below shows; never invent people, dates or results.

PROJECT FOLDER: {path}
README (excerpt):
{readme}
GIT LOG (most recent first):
{log}
TOP-LEVEL FILES:
{files}

Produce:
{{"name": "readable project name",
 "goal": "2-4 sentences: what the project does and why",
 "state": ["3 to 6 factual bullets on where it stands"],
 "progress": <integer 0-100, a rough estimate>,
 "steps": ["3 to 6 concrete next actions, each ending with @{ai} (an agent can do and check it alone on this computer), \
@{me} (decision, review, sending, meeting: {user} only) or @{wait}(cause) (hardware or a third party)"],
 "blockers": ["open questions or blockers seen in the material, or an empty list"],
 "events": [{{"date": "YYYY-MM-DD", "type": "MILESTONE|DECISION|ADDED", "text": "< 120 characters"}}]}}
5 to 15 events, the most significant ones from the git log, oldest first; not a dump of commits."""
DRAFT_SCHEMA = json_object(name=_STR, goal=_STR, state=_STRS, progress={"type": "integer"}, steps=_STRS, blockers=_STRS,
                           events={"type": "array", "items": json_object(date=_STR, type=_EVENT, text=_STR)})


def draft_card(p):
    """Fill a new card from the project's README and git history (read-only, one AI call). False on failure."""
    root = next((r for r in p.paths() if r.is_dir()), None)
    if not root:
        return False
    readme = next((f for f in sorted(root.glob("README*")) if f.is_file()), None)
    log = git(root, "log", "--date=short", "--pretty=format:%ad %s", "-n", "80")
    files = "\n".join(sorted(x.name + ("/" if x.is_dir() else "") for x in root.iterdir() if not x.name.startswith("."))[:60])
    res = parse_json(llm(DRAFT_PROMPT.format(
        user=user(), language=LANGUAGES[lang()], path=root,
        readme=readme.read_text(encoding="utf-8", errors="replace")[:4000] if readme else "(none)",
        log=log[:6000] or "(no commit)", files=files or "(empty)", **markers()), cfg()["model_weekly"], DRAFT_SCHEMA)[0])
    if not res:
        return False
    with lock():
        p.load()
        if isinstance(res.get("name"), str) and res["name"].strip():
            p.meta["name"] = " ".join(res["name"].split())[:80]
        if isinstance(res.get("progress"), (int, float)):
            p.meta["progress"] = str(max(0, min(100, int(res["progress"]))))
        p.sections["goal"] = " ".join(str(res.get("goal", "")).split())
        p.sections["state"] = "\n".join("- " + x for x in strings(res.get("state"), 8))
        p.sections["steps"] = "\n".join("- [ ] " + x for x in strings(res.get("steps"), 8))
        p.sections["blockers"] = "\n".join("- " + x for x in strings(res.get("blockers"), 6)) or "- " + t("none identified")
        p.save()
    for e in (res.get("events") or [])[:20]:
        if isinstance(e, dict) and e.get("text") and re.fullmatch(r"\d{4}-\d\d(-\d\d)?", str(e.get("date", ""))):
            p.add_event(str(e.get("type", "ADDED")), e["text"], date=e["date"])
    return True


def init(a):
    """First run: config (language, projects folder, name), then the projects found under the folder."""
    ap = argparse.ArgumentParser(prog="pm init")
    ap.add_argument("--language", "--lang", choices=sorted(LANGUAGES))
    ap.add_argument("--root", help="folder that holds your projects")
    ap.add_argument("--name", help="your first name, used in AI prompts")
    ap.add_argument("--yes", action="store_true", help="add every repository found, without asking")
    ap.add_argument("--ai", action="store_true", help="draft each new card with the AI (one call per project)")
    ap.add_argument("--depth", type=int, default=3)
    ap.add_argument("--home", help="remember this data folder (~/.config/projectmanager/home); restart pm afterwards")
    o = ap.parse_args(a)
    if o.home:
        POINTER.parent.mkdir(parents=True, exist_ok=True)
        POINTER.write_text(str(Path(o.home).expanduser().resolve()) + "\n", encoding="utf-8")
        print(t("Data folder remembered: {home}. Run `pm init` again to go on.", home=POINTER.read_text().strip()))
        return
    ask = sys.stdin.isatty() and not o.yes
    ensure_dirs()
    conf = jload(CONFIG_PATH, {}) if CONFIG_PATH.exists() else {}

    def question(q, default):
        if not ask:
            return default
        r = input(f"{q} [{default}] ").strip()
        return r or default

    language = o.language or conf.get("language") or question("Language / langue (en, fr)", "en")
    conf["language"] = language if language in LANGUAGES else "en"
    jsave(CONFIG_PATH, {**DEFAULT_CONFIG, **conf})          # from here on, t() speaks the chosen language
    root = o.root or (conf.get("docs_root") if "docs_root" in conf else question(t("Folder that holds your projects"),
                                                                                  str(Path.home())))
    conf["docs_root"] = str(Path(root).expanduser().resolve())
    if o.name is not None or "user_name" not in conf:
        conf["user_name"] = o.name if o.name is not None else question(t("Your first name (for the AI, optional)"), "")
    jsave(CONFIG_PATH, {**DEFAULT_CONFIG, **jload(CONFIG_PATH, {}), **conf})
    print(t("Data folder: {home}", home=HOME))
    known = [r.resolve() for p in all_projects() for r in p.paths()]
    found = [(d, date) for d, date in discover(Path(conf["docs_root"]), o.depth)
             if not any(d.resolve() == k or k in d.resolve().parents for k in known)]
    if not found:
        print(t("No new git repository under {root}.", root=conf["docs_root"]))
    added, ids = [], {p.id for p in all_projects()}
    for d, date in found:
        if ask:
            r = input(t("Add {path} (last commit {date})? [y/N/q] ", path=d, date=date or "—")).strip().lower()
            if r in ("q", "quit"):
                break
            if r not in ("y", "yes", "o", "oui"):
                continue
        pid, n = slug(d.name), 2
        while pid in ids:
            pid, n = f"{slug(d.name)}-{n}", n + 1
        ids.add(pid)
        rel = os.path.relpath(d, conf["docs_root"])
        recent = date and (dt.date.today() - dt.date.fromisoformat(date)).days <= 60
        p = new_project(pid, d.name, rel if not rel.startswith("..") else str(d), "active" if recent else "paused")
        if o.ai:
            print(t("  drafting the card of {id}…", id=pid), flush=True)
            if not draft_card(p):
                print(t("  ⚠ AI draft failed, the card stays empty: fill it by hand or with `pm explore {id}`.", id=pid))
        added.append(p)
    if added:
        print("\n".join("• " + x for x in write_docs(added)))
    render()
    print(t("{n} project(s) added. Next: `pm install` (hooks, git, cron), then `pm ui`.", n=len(added)))


# ───────────────────────────── installation ─────────────────────────────
def install():
    ensure_dirs()
    if not CONFIG_PATH.exists():
        jsave(CONFIG_PATH, DEFAULT_CONFIG)
    me = pm_cmd()
    rep = []
    # 1) Claude Code: hooks + /pm command
    cc = Path.home() / ".claude"
    cc.mkdir(exist_ok=True)
    sp = cc / "settings.json"
    settings = jload(sp, {})
    if sp.exists():
        shutil.copy(sp, sp.with_suffix(".json.bak-pm"))
    hooks = settings.setdefault("hooks", {})
    for ev, sub in (("SessionStart", "hook-start"), ("SessionEnd", "hook-end"), ("UserPromptSubmit", "hook-prompt"),
                    ("Stop", "hook-stop")):
        lst = hooks.setdefault(ev, [])
        lst[:] = [h for h in lst if "pm.py" not in json.dumps(h)]
        lst.append({"hooks": [{"type": "command", "command": f"{me} {sub}", "timeout": 30}]})
    jsave(sp, settings)
    (cc / "commands").mkdir(exist_ok=True)
    for name, tpl in (("pm.md", "slash_command.md"), ("pm-boost.md", "slash_boost.md")):
        (cc / "commands" / name).write_text(template(tpl).format(PM=me, user=cfg().get("user_name") or t("the user"),
                                                                 language=LANGUAGES[lang()]), encoding="utf-8")
    rep.append(t("Claude Code: session hooks (start, end, “end of session” message) + /pm and /pm-boost commands "
                 "({file})", file=sp))
    # 2) git post-commit (except repositories with a custom hooksPath, e.g. husky)
    line = f'{me} hook-commit "$(git rev-parse --show-toplevel)" >/dev/null 2>&1 &'
    for p in all_projects():
        for repo in git_repos(p):
            if git(repo, "config", "core.hooksPath"):
                rep.append(t("git: {repo} skipped (custom core.hooksPath), covered by the scan", repo=repo.name))
                continue
            hk = repo / ".git" / "hooks" / "post-commit"
            try:
                txt = hk.read_text() if hk.exists() else "#!/bin/sh\n"
                if "pm.py" not in txt:
                    hk.write_text(txt.rstrip("\n") + "\n" + line + "\n")
                    hk.chmod(0o755)
                rep.append(t("git: post-commit hook in {repo}", repo=repo))
            except OSError as e:
                rep.append(t("git: failed for {repo} ({e})", repo=repo, e=e))
    # 3) cron: the scan every 20 min also starts the review and the night exploration, as soon as the computer is on
    if shutil.which("crontab"):
        cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
        keep = [x for x in cur.splitlines() if "pm.py" not in x]
        path_env = f"PATH={os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
        keep += [f"*/20 * * * * {path_env} {me} scan --quiet >/dev/null 2>&1"]
        subprocess.run(["crontab", "-"], input="\n".join(keep) + "\n", text=True)
        rep.append(t("cron: scan every 20 min (and, at the first opportunity, Monday's review and the night exploration)"))
    else:
        rep.append(t("no cron: run `pm scan` and `pm weekly` by hand or through systemd"))
    rep += write_docs()
    # start the scan from now (do not summarize the whole history)
    st = jload(STATE / "scan.json", {})
    for p in all_projects():
        st.setdefault(p.id, {"last_scan": time.time(), "open": False, "last_act": 0})
    jsave(STATE / "scan.json", st)
    conf = jload(CONFIG_PATH, dict(DEFAULT_CONFIG))
    found = find_claude()
    if found:
        conf["llm_cmd"] = [found, "-p", "--model", "{model}"]
        jsave(CONFIG_PATH, conf)
        rep.append(t("AI: claude CLI found → {path}", path=found))
    else:
        rep.append(t("⚠ `claude` CLI not found. Find its path (`type claude` in your terminal), then: "
                     "{me} set-claude /path/to/claude", me=me))
    render()
    print("\n".join("• " + r for r in rep))
    print("\n" + t("Suggested alias:") + f"  echo \"alias pm='{me}'\" >> ~/.bashrc")




# ───────────────────────────── HTML render ─────────────────────────────
def render():
    with lock():
        _render()


def projects_data():
    import pm_brief
    import pm_story
    data, live = [], sessions()
    for p in all_projects():
        summaries = pm_brief.summaries(p.id)
        tl = p.timeline()
        data.append({
            "id": p.id, "name": p.name, "status": p.meta.get("status", ""), "progress": p.progress(),
            "priority": p.meta.get("priority", ""), "due": p.meta.get("due", ""),
            "collab": p.meta.get("collaborators", ""), "last": p.meta.get("last_activity", ""),
            "since": p.meta.get("since", ""), "score": score(p), "sections": p.sections,
            "steps": [{**e, "summary": summaries.get(pm_tracking.normal(e["title"]), "")} for e in pm_tracking.steps(p)],
            "measure": pm_tracking.measure(p), "timeline": tl, "live": p.id in live, "story": pm_story.labels(p, tl),
        })
    return data


def i18n_payload():
    """What the pages need to speak the configured language."""
    return {"lang": lang(), "strings": catalog() if lang() != "en" else {},
            "sections": {k: word("section", k) for k in SECTIONS}, "markers": markers()}


def _render():
    data = projects_data()
    for d in data:                              # the static page does not know the markers
        d["sections"] = {k: pm_tracking.without_markers(v) for k, v in d["sections"].items()}
    reports = [{"date": f.stem, "md": f.read_text(encoding="utf-8")}
               for f in sorted(REPORTS.glob("*.md"), reverse=True)[:10]]
    prio = PRIORITIES.read_text(encoding="utf-8") if PRIORITIES.exists() else ""
    payload = json.dumps({"projects": data, "reports": reports, "prio": prio, "generated": now().strftime("%Y-%m-%d %H:%M"),
                          "i18n": i18n_payload()}, ensure_ascii=False).replace("</", "<\\/")
    tpl = (CODE / "dashboard.template.html").read_text(encoding="utf-8")
    write_atomic(HOME / "dashboard.html", tpl.replace("/*__DATA__*/null", payload))


# ───────────────────────────── CLI ─────────────────────────────
def status(brief=False):
    rows = ranked()
    if not rows:
        print(t("No project. Use `pm init` or `pm new`."))
        return
    live = sessions()
    for p in rows:
        bar = "█" * (p.progress() // 10) + "·" * (10 - p.progress() // 10)
        counted = "pct" in (pm_tracking.measure(p) or {})
        flag = " ●" if p.id in live else ""
        print(f"{score(p):6.1f}  {bar} {'' if counted else '~':>1s}{p.progress():3d}%  "
              f"{word('status', p.meta.get('status', '')):9s} {p.name}{flag}"
              + (f"  ⏰ {p.meta['due']}" if p.meta.get("due") else ""))
        if brief and p.meta.get("status") != "done":
            for e in [e for e in pm_tracking.steps(p) if not e["done"]][:2]:
                print("          - " + e["raw"])
    pend = list(PENDING.glob("*.json")) if PENDING.exists() else []
    if pend:
        print("\n" + t("{n} report(s) pending: {ids} (pm summarize)", n=len(pend), ids=", ".join(f.stem for f in pend)))


def set_field(p, field, value):
    """`pm set`: any spelling of the field, any language for status and autonomy values."""
    field = canon("key", field)
    if field not in FIELDS:
        sys.exit(t("Unknown field: {f}. Fields: {all}.", f=field, all=", ".join(word("key", x) for x in FIELDS)))
    if field == "progress" and p.meta.get("tracking"):
        sys.exit(t("This progress is counted in the project's files. To estimate it by hand: remove `tracking`."))
    if field in VALUED:
        value = canon(VALUED[field], value)
    p.update(**{field: value})
    if field in ("status", "due"):
        p.add_event("DECISION", f"{word('key', field)} → {word(VALUED[field], value) if field in VALUED else value}")
    render()


def config_cmd(a):
    conf = jload(CONFIG_PATH, {})
    if not a:
        print(json.dumps({**DEFAULT_CONFIG, **conf}, ensure_ascii=False, indent=1))
        print(t("(file: {path})", path=CONFIG_PATH))
        return
    if len(a) == 1:
        print(json.dumps(cfg().get(a[0]), ensure_ascii=False))
        return
    raw = " ".join(a[1:])
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw
    if a[0] == "language" and value not in LANGUAGES:
        sys.exit(t("Languages: {all}", all=", ".join(LANGUAGES)))
    jsave(CONFIG_PATH, {**conf, a[0]: value})
    print(f"{a[0]} = {json.dumps(value, ensure_ascii=False)}")
    if a[0] == "language":
        render()
        print(t("Run `pm docs` and `pm install` to rewrite the instructions in the new language."))


ALIASES = {"hebdo": "slides", "hebdo-auto": "slides-auto", "rythme": "pace", "test-ia": "test-ai"}


def main(argv):
    ensure_dirs()
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmd, a = ALIASES.get(argv[0], argv[0]), argv[1:]
    if cmd == "status":
        status(brief="--brief" in a)
    elif cmd == "init":
        init(a)
    elif cmd == "config":
        config_cmd(a)
    elif cmd == "start":
        p = get_project(a[0]) if a else project_for_path(os.getcwd())
        if not p:
            sys.exit(t("No project for this folder."))
        session_start(p)
        print(p.compact())
    elif cmd == "end":
        p = get_project(a[0]) if a and not a[0].startswith("-") else project_for_path(os.getcwd())
        if not p:
            sys.exit(t("No project for this folder."))
        note = a[a.index("-m") + 1] if "-m" in a else None
        ok = session_end(p, note=note, background=False)
        print(t("Report written.") if ok else t("No activity detected."))
    elif cmd == "log":
        p = get_project(a[0])
        p.add_event(a[1], " ".join(a[2:]))
        p.update(last_activity=today())
        render()
    elif cmd == "report":
        report(get_project(a[0]), a[1:])
    elif cmd == "docs":
        print("\n".join("• " + x for x in write_docs([get_project(a[0])] if a else None)))
    elif cmd == "set":
        set_field(get_project(a[0]), a[1], " ".join(a[2:]))
    elif cmd == "new":
        pid, name, path = a[0], a[1], a[2]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", pid):
            sys.exit(t("Identifier: letters without accents, digits, dashes, dots."))
        p = new_project(pid, name, path)
        render()
        print("\n".join("• " + x for x in write_docs([p])))
    elif cmd == "undo":
        p = get_project(a[0])
        v = p.undo()
        print(t("Card of {name} restored to its version of {v}.", name=p.name, v=v) if v else t("No previous version."))
        render()
    elif cmd == "now":
        import pm_today
        pm_today.show()
    elif cmd == "brief":
        import pm_brief
        pm_brief.cli(a)
    elif cmd == "story":
        import pm_story
        pm_story.cli(a)
    elif cmd == "telegram":
        import pm_telegram
        pm_telegram.cli(a)
    elif cmd in ("explore", "explore-run", "explore-auto"):
        import pm_explore
        pm_explore.cli(cmd, a)
    elif cmd == "article":
        import pm_article
        pm_article.cli(a)
    elif cmd == "perf":
        import pm_perf
        pm_perf.cli(a)
    elif cmd == "audit":
        import pm_audit
        pm_audit.cli(a)
    elif cmd == "show":
        p = get_project(a[0])
        print(p.card.read_text(encoding="utf-8"))
        print("\n".join(f"{e['date']} {word('event', e['type']):9s} {e['text']}" for e in p.timeline()[-15:]))
    elif cmd == "scan":
        scan(quiet="--quiet" in a)
    elif cmd == "summarize":
        n = summarize(None if (not a or a[0] == "--all") else a[0])
        print(t("{n} report(s) written.", n=n))
    elif cmd == "weekly":
        weekly()
    elif cmd == "slides":
        import pm_slides
        pm_slides.cli(a)
    elif cmd == "pace":
        import pm_pace
        pm_pace.cli(a)
    elif cmd == "factory":
        import pm_factory
        pm_factory.cli(a)
    elif cmd == "slides-auto":
        import pm_slides
        pm_slides.generate(auto=True, wanted_week=a[0] if a else None)
    elif cmd == "render":
        render()
        print(HOME / "dashboard.html")
    elif cmd == "install":
        install()
    elif cmd == "set-claude":
        conf = jload(CONFIG_PATH, dict(DEFAULT_CONFIG))
        exe = os.path.expanduser(a[0])
        if not (shutil.which(exe) and os.path.isfile(shutil.which(exe))):
            sys.exit(t("{exe} is not an executable program. Find the real path with: type claude", exe=exe))
        conf["llm_cmd"] = [exe, "-p", "--model", "{model}"]
        jsave(CONFIG_PATH, conf)
        print("OK:", conf["llm_cmd"][0])
    elif cmd == "test-ai":
        out, err, tokens = llm('Answer only {"ok": true}', cfg()["model_session"])
        print(t("AI OK ({n} tokens)", n=tokens) if parse_json(out) else t("AI unreachable: {err}", err=err or repr(out)))
    elif cmd == "ui":
        import pm_ui
        pm_ui.cli(a)
    elif cmd in ("agent", "agents", "agent-reply", "agent-stop", "agent-run"):
        import pm_agents
        pm_agents.cli(cmd, a)
    elif cmd in ("machine", "job", "jobs", "job-run"):
        import pm_compute
        pm_compute.cli(cmd, a)
    elif cmd == "drive":
        import pm_drive
        pm_drive.cli(a)
    elif cmd == "hook-start":
        hook_start()
    elif cmd == "hook-end":
        hook_end()
    elif cmd == "hook-prompt":
        hook_prompt()
    elif cmd == "hook-stop":
        hook_stop()
    elif cmd == "hook-commit":
        hook_commit(a[0] if a else os.getcwd())
    else:
        sys.exit(t("Unknown command: {cmd}. `pm help`.", cmd=cmd))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as e:  # a hook must never break the working session
        if len(sys.argv) > 1 and sys.argv[1].startswith("hook-"):
            emit("error", None, where=sys.argv[1], msg=str(e)[:300])
        else:
            raise
