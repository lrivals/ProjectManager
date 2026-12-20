"""Compute: what the machine does, which project uses it, and a queue of heavy jobs.

    pm machine                         load, memory, GPU, disk, use per project, room left for jobs
    pm job add [-p project] [--cpus N] [--ram GB] [--gpu] [--hours H] [--folder D] -- command
    pm job add --colab [-p project] --hours H "description"     a Colab run, followed but not launched
    pm jobs                            the queue and when each job should start and end
    pm job stop|approve|first|done|retry|log <id>

One job = one folder state/jobs/<id>/ holding job.json and log. A queued job starts as soon as it fits in the share of
the machine left to jobs: compute_active of the threads and memory while you work (a recent keyboard or mouse event, or
an open Claude Code session), compute_idle when you are away. Jobs leave in the order of their projects' priority
scores; a smaller one may pass a big one that does not fit yet, unless the big one has waited compute_starve_hours.

A job runs in a systemd user scope (pm-job-<id>.scope) with CPUQuota and MemoryMax: it cannot take more than it
declared. When you come back, the CPU quotas of running jobs shrink to the active share, and grow again when you leave.
Memory is never taken back from a running job. Without systemd, a job only runs under `nice`.

A job added by an orchestrator waits for your approval, unless its project's card says `autonomy: full`.
"""
import argparse
import contextlib
import json
import math
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pm
import pm_agents as ag
from pm_i18n import t

JOBS = pm.STATE / "jobs"
JOB_ID = ag.RUN_ID
LIVE = ("approval", "queued", "running")
NIGHT = (23, 8)                 # forecast: hours during which you are assumed away
CHECK = 60                      # seconds between two passes of a running job's watcher
GB = 1024 ** 3


def status_label(s):
    return {"approval": t("waiting for your approval"), "queued": t("queued"), "running": t("running"),
            "done": t("finished"), "failed": t("failed"), "stopped": t("stopped"),
            "interrupted": t("interrupted")}.get(s, s)


def cfg(k):
    return pm.cfg()[k]


# ───────────────────────────── measuring the machine ─────────────────────────────
def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def meminfo():
    """{key: bytes} from /proc/meminfo."""
    out = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        with contextlib.suppress(ValueError, IndexError):
            out[k] = int(v.split()[0]) * 1024
    return out


def cpu_times():
    """(busy, total) jiffies of the whole machine."""
    f = _read("/proc/stat").split("\n", 1)[0].split()[1:]
    v = [int(x) for x in f[:8]] if f else [0] * 8
    idle = v[3] + v[4]
    return sum(v) - idle, sum(v)


def _proc_stat(pid):
    """(utime+stime jiffies, rss bytes, comm) of a process, or None."""
    s = _read(f"/proc/{pid}/stat")
    if not s:
        return None
    end = s.rfind(")")
    comm, rest = s[s.find("(") + 1:end], s[end + 2:].split()
    try:
        return int(rest[11]) + int(rest[12]), int(rest[21]) * os.sysconf("SC_PAGE_SIZE"), comm
    except (IndexError, ValueError):
        return None


def processes():
    """{pid: (jiffies, rss, comm, places)} for the processes of this user. `places`: its folder, then the absolute
    paths of its command line (a script run from /tmp with a project's virtualenv still belongs to that project)."""
    me, out = os.getuid(), {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            if os.stat(f"/proc/{d}").st_uid != me:
                continue
            places = [os.readlink(f"/proc/{d}/cwd")]
        except OSError:
            continue
        args = Path(f"/proc/{d}/cmdline").read_bytes().split(b"\0")[:6] if os.path.exists(f"/proc/{d}/cmdline") else []
        places += [a.decode("utf-8", "replace") for a in args if a.startswith(b"/")]
        s = _proc_stat(d)
        if s:
            out[int(d)] = (*s, places)
    return out


_SAMPLE = {"ts": 0.0, "cpu": None, "procs": {}}
_SAMPLE_LOCK = threading.Lock()


def sample(wait=0.4):
    """Two readings of the CPU counters: the previous one if it is recent (the interface), else one taken now."""
    with _SAMPLE_LOCK:
        a = dict(_SAMPLE)
        if not a["cpu"] or time.time() - a["ts"] > 60:
            a = {"ts": time.time(), "cpu": cpu_times(), "procs": processes()}
            time.sleep(wait)
        b = {"ts": time.time(), "cpu": cpu_times(), "procs": processes()}
        if b["ts"] - a["ts"] < 0.2:             # too close to measure anything: keep the previous base
            return a, b
        _SAMPLE.update(b)
        return a, b


def roots():
    """[(resolved folder, project id)], the longest first: the most specific folder wins."""
    out = []
    for p in pm.all_projects():
        for r in p.paths():
            with contextlib.suppress(OSError):
                out.append((str(r.resolve()), p.id))
    return sorted(out, key=lambda x: -len(x[0]))


def owner(places, R):
    """The project of the first place that belongs to one."""
    for c in places:
        for r, pid in R:
            if c == r or c.startswith(r + "/"):
                return pid
    return None


def by_project(a, b):
    """{project or "": {"cpu": threads used, "rss": bytes, "top": [(comm, threads)]}} between two samples."""
    hz, R, span = os.sysconf("SC_CLK_TCK"), roots(), max(0.05, b["ts"] - a["ts"])
    out = {}
    for pid, (jif, rss, comm, places) in b["procs"].items():
        before = a["procs"].get(pid)
        used = max(0, jif - before[0]) / hz / span if before and before[2] == comm else 0.0
        e = out.setdefault(owner(places, R) or "", {"cpu": 0.0, "rss": 0, "top": {}})
        e["cpu"] += used
        e["rss"] += rss
        e["top"][comm] = e["top"].get(comm, 0.0) + used
    for e in out.values():
        e["cpu"] = round(e["cpu"], 2)
        e["top"] = [(c, round(v, 2)) for c, v in sorted(e["top"].items(), key=lambda x: -x[1])[:3] if v >= 0.05]
    return out


_GPU = {"ts": 0.0, "v": None}


def gpu():
    """The NVIDIA GPU: {"name", "usable", "driver", "mem_total", "mem_used", "load"} or None. Cached 10 s."""
    if time.time() - _GPU["ts"] < 10:
        return _GPU["v"]
    v = None
    if shutil.which("nvidia-smi"):
        with contextlib.suppress(OSError, subprocess.SubprocessError, ValueError, IndexError):
            r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,utilization.gpu",
                                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                n, tot, used, load = [x.strip() for x in r.stdout.splitlines()[0].split(",")]
                v = {"name": n, "usable": True, "driver": "nvidia", "mem_total": int(tot) * 1024 ** 2,
                     "mem_used": int(used) * 1024 ** 2, "load": int(load) / 100}
    if v is None:
        for d in sorted(Path("/sys/bus/pci/devices").glob("*")):
            if _read(d / "vendor").strip() != "0x10de" or not _read(d / "class").startswith("0x03"):
                continue
            drv = os.path.basename(os.readlink(d / "driver")) if (d / "driver").exists() else ""
            name = "NVIDIA"
            if shutil.which("lspci"):
                with contextlib.suppress(OSError, subprocess.SubprocessError, IndexError, ValueError):
                    f = shlex.split(subprocess.run(["lspci", "-mm", "-s", d.name], capture_output=True, text=True,
                                                   timeout=5).stdout)
                    name = f[3] if len(f) > 3 else name
            v = {"name": name, "usable": False, "driver": drv or t("none"), "mem_total": 0, "mem_used": 0, "load": None}
            break
    _GPU.update(ts=time.time(), v=v)
    return v


def user_bus_env():
    """The session's environment variables that cron lacks, to reach the user's systemd and D-Bus."""
    run_dir = f"/run/user/{os.getuid()}"
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", run_dir)
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={run_dir}/bus")
    return env


def idle_seconds():
    """Seconds since the last keyboard or mouse event, or None if unknown (GNOME, then logind)."""
    if os.environ.get("PM_IDLE_SECONDS"):           # tests
        return float(os.environ["PM_IDLE_SECONDS"])
    with contextlib.suppress(OSError, subprocess.SubprocessError, ValueError):
        r = subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Mutter.IdleMonitor", "--object-path",
                            "/org/gnome/Mutter/IdleMonitor/Core", "--method",
                            "org.gnome.Mutter.IdleMonitor.GetIdletime"],
                           capture_output=True, text=True, timeout=3, env=user_bus_env())
        m = re.search(r"uint64\s+(\d+)", r.stdout)
        if r.returncode == 0 and m:
            return int(m.group(1)) / 1000
    with contextlib.suppress(OSError, subprocess.SubprocessError, ValueError):
        r = subprocess.run(["loginctl", "list-sessions", "--no-legend"], capture_output=True, text=True, timeout=3)
        for line in r.stdout.splitlines():
            f = line.split()
            if len(f) < 2 or f[1] != str(os.getuid()):
                continue
            s = subprocess.run(["loginctl", "show-session", f[0], "-p", "Type", "-p", "IdleHint", "-p",
                                "IdleSinceHintMonotonic"], capture_output=True, text=True, timeout=3).stdout
            v = dict(x.split("=", 1) for x in s.splitlines() if "=" in x)
            if v.get("Type") in ("x11", "wayland"):
                if v.get("IdleHint") != "yes":
                    return 0.0
                return max(0.0, time.monotonic() - int(v.get("IdleSinceHintMonotonic") or 0) / 1e6)
    return None


_ACTIVE = {"ts": 0.0, "v": None}


def activity():
    """(active, reason): are you at the computer? Cached 20 s. Unknown counts as active: we keep your margin."""
    if time.time() - _ACTIVE["ts"] < 20 and _ACTIVE["v"]:
        return _ACTIVE["v"]
    sids = {r["sid"] for r in ag.all_runs()}
    live = [pid for pid, ses in pm.sessions().items() if any(k not in sids for k in ses)]
    idle, limit = idle_seconds(), cfg("compute_idle_minutes") * 60
    if live:
        v = (True, t("Claude Code session open"))       # no project named: Telegram shows this reason
    elif idle is None:
        v = (True, t("activity unknown, counted as present"))
    elif idle < limit:
        v = (True, t("keyboard or mouse used {n} min ago", n=int(idle // 60)))
    else:
        v = (False, t("away for {n} min", n=int(idle // 60)))
    _ACTIVE.update(ts=time.time(), v=v)
    return v


def share(active):
    return cfg("compute_active") if active else cfg("compute_idle")


def capacity(active=None, mem=None):
    """What jobs may take right now, as admit() expects it."""
    active = activity()[0] if active is None else active
    mem = mem or meminfo()
    g = gpu()
    return {"threads": os.cpu_count() or 1, "ram": mem.get("MemTotal", 0) / GB, "free": mem.get("MemAvailable", 0) / GB,
            "gpu": bool(g and g["usable"]), "share": share(active), "margin": cfg("compute_ram_margin_gb")}


def machine():
    """Everything the Machine page shows, in one dictionary."""
    a, b = sample()
    busy = (b["cpu"][0] - a["cpu"][0]) / max(1, b["cpu"][1] - a["cpu"][1])
    mem, active = meminfo(), activity()
    root = Path(pm.cfg()["docs_root"])
    du = shutil.disk_usage(root if root.exists() else pm.HOME)
    use = by_project(a, b)
    names = {p.id: p.name for p in pm.all_projects()}
    cap = capacity(active[0], mem)
    run_ = [j for j in all_jobs() if j["status"] == "running" and j["kind"] == "local"]
    return {"ts": time.time(), "threads": cap["threads"], "load": round(busy, 3),
            "loadavg": [float(x) for x in _read("/proc/loadavg").split()[:3]] or [0, 0, 0],
            "ram_total": mem.get("MemTotal", 0), "ram_free": mem.get("MemAvailable", 0),
            "swap_used": mem.get("SwapTotal", 0) - mem.get("SwapFree", 0),
            "disk_total": du.total, "disk_free": du.free, "gpu": gpu(),
            "active": active[0], "why": active[1], "share": cap["share"],
            "jobs_cpus": sum(j["cpus"] for j in run_), "jobs_ram": sum(j["ram"] for j in run_),
            "limits": systemd_ok(),
            "projects": sorted(({"project": k, "name": names.get(k, t("other")) if k else t("other"), **v}
                                for k, v in use.items() if v["cpu"] >= 0.05 or v["rss"] >= 200 * 1024 ** 2),
                               key=lambda x: (not x["project"], -x["cpu"], -x["rss"]))}


# ───────────────────────────── jobs: state ─────────────────────────────
def job_dir(jid):
    if not JOB_ID.match(str(jid)):
        raise ag.Refused(t("Invalid job identifier."))
    return JOBS / jid


def load_job(jid):
    try:
        return json.loads((job_dir(jid) / "job.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ag.Refused(t("Unknown job: {id}", id=jid)) from None


def save_job(j):
    pm.jsave(job_dir(j["id"]) / "job.json", j)
    return j


def all_jobs():
    out = []
    if JOBS.exists():
        for d in sorted(JOBS.iterdir(), reverse=True):
            with contextlib.suppress(OSError, ValueError):
                out.append(json.loads((d / "job.json").read_text(encoding="utf-8")))
    return out


def find_job(txt):
    """A job from its full identifier or its end (the 4 hexadecimal characters are enough)."""
    js = [j for j in all_jobs() if txt and (j["id"] == txt or j["id"].endswith(txt))]
    if len(js) != 1:
        raise ag.Refused(t("Unknown job: {id}", id=txt) if not js else t("Several jobs match {id}.", id=txt))
    return js[0]["id"]


def resources(j):
    """“8 threads, 12 GB, GPU, ~3 h” or “Colab, ~4 h”."""
    r = ["Colab"] if j["kind"] == "colab" else [t("{n} threads", n=j["cpus"]), f"{j['ram']:g} " + t("GB")] + ["GPU"] * j["gpu"]
    return ", ".join(r + ([f"~{j['hours']:g} h"] if j.get("hours") else []))


def light(j):
    """What the interface needs (no process number)."""
    return {k: v for k, v in j.items() if k not in ("pid", "child")}


# ───────────────────────────── admission ─────────────────────────────
def order(queue, scores_):
    """The queue in the order jobs leave: put first by you, then project score, then age."""
    return sorted(queue, key=lambda j: (not j.get("first"), -scores_.get(j["project"], 0), j["created"]))


def starving(j, now_ts):
    return j.get("first") or now_ts - j["created"] > cfg("compute_starve_hours") * 3600


def fits(j, running, cap):
    """(True, "") or (False, reason): does the job fit next to the running ones?"""
    cpus = sum(r["cpus"] for r in running)
    ram = sum(r["ram"] for r in running)
    room = cap["share"] * cap["threads"]
    if j["gpu"] and not cap["gpu"]:
        return False, t("GPU unusable (no NVIDIA driver)")
    if j["gpu"] and any(r["gpu"] for r in running):
        return False, t("the GPU is taken")
    if cpus + j["cpus"] > room + 1e-9:
        return False, t("{n} threads free out of {m} allowed", n=max(0, math.floor(room - cpus)), m=math.floor(room))
    if ram + j["ram"] > cap["share"] * cap["ram"] + 1e-9:
        return False, t("{n} GB of memory free out of {m} allowed", n=max(0, round(cap["share"] * cap["ram"] - ram)),
                        m=round(cap["share"] * cap["ram"]))
    if cap.get("free") is not None and cap["free"] < j["ram"] + cap["margin"]:
        return False, t("only {n} GB of memory available right now", n=round(cap["free"], 1))
    return True, ""


def admit(queue, running, cap, now_ts, scores_):
    """Which queued jobs start now: ([jobs to start], {id: reason for the others}). Pure: no file touched.
    A job may pass one that does not fit yet, unless that one is put first or has waited too long."""
    running, start, why, free = list(running), [], {}, cap.get("free")
    ordered = order(queue, scores_)
    for n, j in enumerate(ordered):
        ok, reason = fits(j, running, {**cap, "free": free})
        if ok:
            start.append(j)
            running.append(j)
            free = None if free is None else free - j["ram"]
            continue
        why[j["id"]] = reason
        if starving(j, now_ts):
            for k in ordered[n + 1:]:
                why[k["id"]] = t("waits behind a job that has waited long enough")
            break
    return start, why


def scores():
    return {p.id: pm.score(p) for p in pm.all_projects()}


def quota_for(j, running, cap):
    """CPUQuota (percent) of a running job: what it declared, shrunk if the running ones exceed the share."""
    total = sum(r["cpus"] for r in running)
    room = cap["share"] * cap["threads"]
    return max(10, int(j["cpus"] * 100 * min(1.0, room / total if total else 1.0)))


# ───────────────────────────── forecast ─────────────────────────────
def night(ts):
    h = pm.dt.datetime.fromtimestamp(ts).astimezone().hour
    return h >= NIGHT[0] or h < NIGHT[1]


def next_switch(ts):
    """The next time the assumed presence changes (start or end of the night)."""
    d = pm.dt.datetime.fromtimestamp(ts).astimezone()
    for day in (0, 1):
        for h in sorted(NIGHT):
            c = (d + pm.dt.timedelta(days=day)).replace(hour=h, minute=0, second=0, microsecond=0)
            if c.timestamp() > ts:
                return c.timestamp()
    return ts + 86400


def forecast(jobs, cap, now_ts, scores_, active_now):
    """{id: {"start", "end"}}: when each job should start and end, if every estimate holds.
    Assumes you are away at night (23 h to 8 h) and present otherwise; None where it cannot be known."""
    out, running = {}, []
    for j in jobs:
        if j["status"] != "running":
            continue
        end = j["start"] + j["hours"] * 3600 if j.get("hours") else None
        if j["kind"] == "local":
            end = max(end, now_ts + 60) if end else None
            running.append({**j, "_end": end or math.inf})
        out[j["id"]] = {"start": j["start"], "end": end}
    queue = [j for j in jobs if j["status"] == "queued"]
    ts = now_ts
    for _ in range(400):
        if not queue:
            break
        now = ts == now_ts
        c = {**cap, "share": share(active_now if now else not night(ts)), "free": cap.get("free") if now else None}
        start, _why = admit(queue, running, c, now_ts, scores_)
        for j in start:
            end = ts + j["hours"] * 3600 if j.get("hours") else math.inf
            out[j["id"]] = {"start": ts, "end": None if end == math.inf else end}
            running.append({**j, "_end": end})
            queue.remove(j)
        if not queue:
            break
        ends = [r["_end"] for r in running if ts < r["_end"] < math.inf]
        nxt = min(ends + [next_switch(ts)])
        if nxt - now_ts > 14 * 86400:
            break
        running = [r for r in running if r["_end"] > nxt]
        ts = nxt
    for j in queue:
        out[j["id"]] = {"start": None, "end": None}
    return out


# ───────────────────────────── adding, deciding ─────────────────────────────
def _num(v, name, lo, hi):
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ag.Refused(t("{name} must be a number.", name=name)) from None
    if not lo <= v <= hi:
        raise ag.Refused(t("{name} must be between {lo} and {hi}.", name=name, lo=lo, hi=round(hi, 1)))
    return v


def add(p, cmd="", cpus=None, ram=None, gpu_=False, hours=None, folder=None, colab=False, by=None):
    """Queue a job of project p. `by`: the orchestrator that asks (None: read PM_AGENT_RUN; "": you)."""
    by = os.environ.get("PM_AGENT_RUN", "") if by is None else by
    cmd = str(cmd or "").strip()
    if not cmd:
        raise ag.Refused(t("Give the command to run (or a description for a Colab run)."))
    threads, total = os.cpu_count() or 1, meminfo().get("MemTotal", 0) / GB
    top = cfg("compute_agent_share") if by else cfg("compute_idle")
    hours = None if hours in (None, "") else _num(hours, t("The duration"), 0.01, 24 * 14)
    if by:
        r = ag.load_run(by) if ag.RUN_ID.match(by) and (ag.RUNS / by / "run.json").exists() else None
        if not r or r["project"] != p.id:
            raise ag.Refused(t("An orchestrator can only queue jobs of its own project."))
    if colab:
        if hours is None:
            raise ag.Refused(t("Give the expected duration of the Colab run (--hours)."))
        j = {"cpus": 0, "ram": 0.0, "gpu": False, "folder": "", "kind": "colab"}
    else:
        cpus = int(_num(4 if cpus in (None, "") else cpus, t("The number of threads"), 1,
                        max(1, math.floor(top * threads))))
        ram = _num(4 if ram in (None, "") else ram, t("The memory"), 0.1,
                   max(0.1, top * total - cfg("compute_ram_margin_gb")))
        dirs = [d for d in p.paths() if d.is_dir()]
        if not dirs:
            raise ag.Refused(t("No existing folder for {name}. Fix `paths` in its card.", name=p.name))
        f = Path(folder).expanduser().absolute() if folder else None
        if f and not any(f == d or d in f.parents for d in dirs):
            raise ag.Refused(t("This folder does not belong to the project."))
        g = gpu()
        if gpu_ and not (g or {}).get("usable"):
            raise ag.Refused(t("No usable GPU: {why}. Install the NVIDIA driver, or run it without --gpu.",
                               why=t("{name} with the driver {d}", name=g["name"], d=g["driver"]) if g
                               else t("no NVIDIA card found")))
        j = {"cpus": cpus, "ram": round(ram, 1), "gpu": bool(gpu_), "folder": str(f or dirs[0]), "kind": "local"}
    jid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    status = "approval" if by and p.meta.get("autonomy") != "full" else "running" if colab else "queued"
    j.update(id=jid, project=p.id, name=p.name, cmd=cmd[:4000], hours=hours, by=by, created=time.time(), status=status,
             start=time.time() if status == "running" else None, end=None, exit=None, unit="", why="", first=False,
             message="")
    with pm.lock("jobs"):
        job_dir(jid).mkdir(parents=True, mode=0o700)
        save_job(j)
    pm.emit("job_add", p.id, job=jid, by=by or "user", status=status)
    tick()
    return load_job(jid)


def _user_only():
    if os.environ.get("PM_AGENT_RUN"):
        raise ag.Refused(t("Only you can do this, not an orchestrator."))


def approve(jid):
    _user_only()
    with pm.lock("jobs"):
        j = load_job(jid)
        if j["status"] != "approval":
            raise ag.Refused(t("This job is not waiting for your approval."))
        colab = j["kind"] == "colab"
        save_job({**j, "status": "running" if colab else "queued", "created": time.time(),
                  "start": time.time() if colab else None})
    pm.emit("job_approve", j["project"], job=jid)
    tick()
    return load_job(jid)


def first(jid):
    _user_only()
    with pm.lock("jobs"):
        j = load_job(jid)
        if j["status"] != "queued":
            raise ag.Refused(t("Only a queued job can be put first."))
        for k in all_jobs():
            if k.get("first") and k["id"] != jid:
                save_job({**k, "first": False})
        save_job({**j, "first": True})
    tick()
    return load_job(jid)


def done(jid):
    """A Colab run is over (pm does not see it end)."""
    with pm.lock("jobs"):
        j = load_job(jid)
        if j["kind"] != "colab" or j["status"] != "running":
            raise ag.Refused(t("Only a running Colab run is marked as finished by hand."))
        save_job({**j, "status": "done", "end": time.time()})
    pm.emit("job_end", j["project"], job=jid, status="done")
    return load_job(jid)


def stop(jid):
    """Remove from the queue, or stop a running job (its whole scope)."""
    with pm.lock("jobs"):
        j = load_job(jid)
        if j["status"] in ("approval", "queued") or (j["kind"] == "colab" and j["status"] == "running"):
            save_job({**j, "status": "stopped", "end": time.time(), "message": t("Stopped at your request.")})
            pm.emit("job_end", j["project"], job=jid, status="stopped")
            return load_job(jid)
        if j["status"] != "running":
            raise ag.Refused(t("This job no longer runs."))
        save_job({**j, "stop": True})
    if watcher_alive(j):
        os.kill(j["pid"], signal.SIGTERM)
    else:
        kill_job(j)
        tick()
    return load_job(jid)


def retry(jid):
    """The same job again, queued as a new one."""
    j = load_job(jid)
    if j["status"] in LIVE:
        raise ag.Refused(t("This job is still in the queue or running."))
    p = pm.Project(j["project"])
    if not p.card.exists():
        raise ag.Refused(t("Unknown project: {pid}", pid=j["project"]))
    return add(p, j["cmd"], j["cpus"] or None, j["ram"] or None, j["gpu"], j["hours"], j["folder"] or None,
               j["kind"] == "colab")


# ───────────────────────────── running ─────────────────────────────
_SYSTEMD = {"v": None}


def systemd_ok():
    """Can jobs run in a systemd user scope (limits really applied)?"""
    if os.environ.get("PM_NO_SYSTEMD"):
        return False
    if _SYSTEMD["v"] is None:
        ok = False
        if shutil.which("systemd-run") and shutil.which("systemctl"):
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                r = subprocess.run(["systemctl", "--user", "is-system-running"], capture_output=True, text=True,
                                   timeout=5, env=user_bus_env())
                ok = r.stdout.strip() in ("running", "degraded")
        _SYSTEMD["v"] = ok
    return _SYSTEMD["v"]


def unit(j):
    return f"pm-job-{j['id']}"


def command(j, quota):
    """The command line, and whether its limits are enforced."""
    inner = ["nice", "-n", "10", "bash", "-lc", j["cmd"]]
    if not systemd_ok():
        return inner, False
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit(j)}",
            "-p", f"CPUQuota={quota}%", "-p", f"MemoryMax={int(j['ram'] * GB)}", "-p", "MemorySwapMax=0", *inner], True


def watcher_alive(j):
    try:
        return f"job-run\0{j['id']}".encode() in Path(f"/proc/{j['pid']}/cmdline").read_bytes()
    except (OSError, KeyError, TypeError):
        return False


def kill_job(j):
    if j.get("unit"):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["systemctl", "--user", "stop", j["unit"] + ".scope"], capture_output=True, timeout=20,
                           env=user_bus_env())
    if j.get("child"):
        with contextlib.suppress(OSError):
            os.killpg(j["child"], signal.SIGTERM)


def set_quota(j, q):
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        r = subprocess.run(["systemctl", "--user", "set-property", "--runtime", j["unit"] + ".scope", f"CPUQuota={q}%"],
                           capture_output=True, timeout=10, env=user_bus_env())
        return r.returncode == 0
    return False


def _spawn(j, quota):
    env = ag.clean_env(PM_JOB_RUN=j["id"])
    env.pop("PM_AGENT_RUN", None)
    with open(job_dir(j["id"]) / "log", "ab") as log:
        p = subprocess.Popen([sys.executable, str(pm.CODE / "pm.py"), "job-run", j["id"]], cwd=str(pm.HOME), env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log, start_new_session=True)
    threading.Thread(target=p.wait, daemon=True).start()
    j.update(status="running", pid=p.pid, start=time.time(), quota=quota, why="", first=False)
    save_job(j)
    pm.emit("job_start", j["project"], job=j["id"], cpus=j["cpus"], ram=j["ram"], gpu=j["gpu"])


def tick(now_ts=None):
    """One pass: forget dead watchers, adjust the CPU quotas of running jobs, start what fits. Returns started ids."""
    if not JOBS.exists():
        return []
    now_ts = now_ts or time.time()
    with pm.lock("jobs", blocking=False) as ok:
        if not ok:
            return []
        jobs = all_jobs()
        for j in jobs:
            if j["status"] == "running" and j["kind"] == "local" and not watcher_alive(j) and now_ts - j["start"] > 5:
                kill_job(j)
                j.update(status="interrupted", end=now_ts, message=t("Its watcher stopped (computer restarted?)."))
                save_job(j)
                pm.emit("job_end", j["project"], job=j["id"], status="interrupted")
        running = [j for j in jobs if j["status"] == "running" and j["kind"] == "local"]
        queue = [j for j in jobs if j["status"] == "queued"]
        if not running and not queue:
            return []
        cap = capacity()
        for j in running:
            q = quota_for(j, running, cap)
            if j.get("unit") and q != j.get("quota") and set_quota(j, q):
                save_job({**load_job(j["id"]), "quota": q})
        import pm_pace                     # a deadline set for the night: no job that would end after it
        late = [j for j in queue if not pm_pace.job_fits(j, now_ts)]
        start, why = admit([j for j in queue if j not in late], running, cap, now_ts, scores())
        why.update({j["id"]: t("would end after the deadline") for j in late})
        for j in queue:
            if j in start:
                _spawn(j, quota_for(j, running + start, cap))
            elif why.get(j["id"], "") != j.get("why"):
                save_job({**j, "why": why.get(j["id"], "")})
        return [j["id"] for j in start]


def run(jid):
    """The watcher of a job: runs it, passes on the queue every minute, writes the result."""
    d = job_dir(jid)
    j = load_job(jid)
    state = {"stop": False, "child": None}

    def halt(*_):
        state["stop"] = True
        kill_job({**load_job(jid), "child": state["child"].pid if state["child"] else None})
    signal.signal(signal.SIGTERM, halt)
    cmd, limited = command(j, j.get("quota") or j["cpus"] * 100)
    folder = j["folder"] if Path(j["folder"]).is_dir() else str(pm.HOME)
    code = None
    env = user_bus_env()
    env.pop("PM_JOB_RUN", None)
    with open(d / "log", "ab") as log:
        log.write(f"=== {pm.now():%Y-%m-%d %H:%M:%S} {j['cmd']}\n".encode())
        log.flush()
        try:
            c = state["child"] = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                                  start_new_session=True, env=env)
        except OSError as e:
            log.write(f"{e}\n".encode())
            c = None
        if c:
            with pm.lock("jobs"):
                save_job({**load_job(jid), "child": c.pid, "unit": unit(j) if limited else "", "limited": limited})
            if state["stop"]:
                halt()
            while True:
                try:
                    code = c.wait(timeout=CHECK)
                    break
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(Exception):
                        tick()
    with pm.lock("jobs"):
        j = load_job(jid)
        status = "stopped" if state["stop"] or j.get("stop") else "done" if code == 0 else "failed"
        message = {"stopped": t("Stopped at your request."), "done": "",
                   "failed": t("Exit code {c}.", c=code) if code is not None else t("The command could not start.")}[status]
        if status == "failed" and code in (137, -9) and j.get("limited"):
            message += " " + t("Probably killed for going over its memory ({n} GB).", n=j["ram"])
        j.update(status=status, end=time.time(), exit=code, message=message)
        save_job(j)
    pm.emit("job_end", j["project"], job=jid, status=status, exit=code)
    with contextlib.suppress(Exception):
        tick()
    if pm.cfg()["notifications"] and shutil.which("notify-send") and not os.environ.get("PM_NO_NOTIFY"):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["notify-send", "-a", "ProjectManager", "--",
                            t("Job {status}: {name}", status=status_label(status), name=j["name"][:60]),
                            (message or j["cmd"])[:200]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=10)


def tail(jid, n=40):
    f = job_dir(jid) / "log"
    if not f.exists():
        return ""
    with open(f, "rb") as h:
        h.seek(max(0, f.stat().st_size - 64 * 1024))
        return "\n".join(h.read().decode("utf-8", "replace").splitlines()[-n:])


# ───────────────────────────── for the interface ─────────────────────────────
def view():
    """The Machine page: measures, queue, forecast."""
    tick()
    m = machine()
    jobs, sc = all_jobs(), scores()
    f = forecast(jobs, capacity(m["active"]), time.time(), sc, m["active"])
    rank = {j["id"]: n for n, j in enumerate(order([j for j in jobs if j["status"] == "queued"], sc))}
    group = {"approval": 0, "running": 1, "queued": 2}       # the order of the page: your move, running, then leaving order
    jobs = sorted(jobs, key=lambda j: (group.get(j["status"], 3), rank.get(j["id"], 0),
                                       -(j.get("start") or 0) if j["status"] == "running" else 0))
    return {"machine": m, "jobs": [{**light(j), "forecast": f.get(j["id"])} for j in jobs[:80]]}


# ───────────────────────────── CLI ─────────────────────────────
def size(b):
    return f"{b / GB:.1f} GB"


def clock(ts):
    if not ts:
        return "?"
    d = pm.dt.datetime.fromtimestamp(ts).astimezone()
    return d.strftime("%H:%M") if d.date() == pm.now().date() else d.strftime("%d/%m %H:%M")


def show_machine():
    m = machine()
    print(t("Processor: {n} threads, {l} in use (load {a})", n=m["threads"], l=f"{m['load']:.0%}",
            a=" ".join(f"{x:.1f}" for x in m["loadavg"])))
    print(t("Memory: {f} free out of {t}", f=size(m["ram_free"]), t=size(m["ram_total"]))
          + (t(", swap used: {s}", s=size(m["swap_used"])) if m["swap_used"] > 256 * 1024 ** 2 else ""))
    g = m["gpu"]
    if g and g["usable"]:
        print(t("GPU: {name}, {u} / {t} memory, {l} in use", name=g["name"], u=size(g["mem_used"]), t=size(g["mem_total"]),
                l=f"{g['load']:.0%}"))
    elif g:
        print(t("GPU: {name}, unusable (driver: {d})", name=g["name"], d=g["driver"]))
    print(t("Disk: {f} free out of {t}", f=size(m["disk_free"]), t=size(m["disk_total"])))
    print(t("You: {why}. Jobs may take {s} of the machine ({n} threads, {r} of memory).", why=m["why"],
            s=f"{m['share']:.0%}", n=math.floor(m["share"] * m["threads"]), r=size(m["share"] * m["ram_total"])))
    if m["jobs_cpus"]:
        print(t("Jobs running: {n} threads and {r} GB reserved.", n=m["jobs_cpus"], r=round(m["jobs_ram"], 1)))
    if not m["limits"]:
        print(t("⚠ No systemd user session: jobs run under nice only, their limits are not enforced."))
    print("\n" + t("Use per project:"))
    for x in m["projects"][:15]:
        print(f"  {x['name'][:28]:28s} {x['cpu']:5.1f} " + t("threads") + f"  {size(x['rss']):>9s}  "
              + ", ".join(c for c, _ in x["top"]))


def show_jobs():
    v = view()
    live = [j for j in v["jobs"] if j["status"] in LIVE]
    if not live:
        print(t("No job queued or running. `pm job add -- <command>` queues one."))
    for j in live:
        f = j.get("forecast") or {}
        when = (t("since {h}", h=clock(j["start"])) if j["status"] == "running"
                else t("start {s}", s=clock(f.get("start"))) if f.get("start") else t("start unknown"))
        end = t(", end {e}", e=clock(f.get("end"))) if f.get("end") else ""
        res = "Colab" if j["kind"] == "colab" else f"{j['cpus']} " + t("threads") + f", {j['ram']} GB" + (", GPU" if j["gpu"] else "")
        print(f"{j['id'][-4:]}  {status_label(j['status']):26s} {j['project'][:22]:22s} {res:24s} {when}{end}")
        print(f"      {' '.join(j['cmd'].split())[:100]}" + (f"\n      → {j['why']}" if j.get("why") and j["status"] == "queued" else ""))
    ended = [j for j in v["jobs"] if j["status"] not in LIVE][:5]
    if ended:
        print("\n" + t("Latest finished:"))
        for j in ended:
            print(f"{j['id'][-4:]}  {status_label(j['status']):26s} {j['project'][:22]:22s} {clock(j.get('end'))}  "
                  f"{' '.join(j['cmd'].split())[:60]}" + (f"  ({j['message']})" if j.get("message") else ""))


def cli(cmd, a):
    try:
        if cmd == "job-run":
            return run(a[0])
        if cmd == "machine":
            return show_machine()
        if cmd == "jobs" or not a:
            return show_jobs()
        sub, rest = a[0], a[1:]
        if sub in ("stop", "approve", "first", "done", "retry", "log"):
            if not rest:
                sys.exit(t("Which job? `pm jobs` lists them."))
            jid = find_job(rest[0])
            if sub == "log":
                return print(tail(jid, 80))
            j = {"stop": stop, "approve": approve, "first": first, "done": done, "retry": retry}[sub](jid)
            if sub == "stop" and j["status"] == "running":
                return print(t("Stop requested:"), j["id"])
            return print(f"{j['id']}  {status_label(j['status'])}")
        if sub != "add":
            sys.exit(t("Unknown command: {cmd}. `pm help`.", cmd=f"job {sub}"))
        cmdline = []
        if "--" in rest:
            i = rest.index("--")
            rest, cmdline = rest[:i], rest[i + 1:]
        ap = argparse.ArgumentParser(prog="pm job add")
        ap.add_argument("-p", "--project")
        ap.add_argument("--cpus", "--threads", dest="cpus", type=float)
        ap.add_argument("--ram", type=float, help="GB")
        ap.add_argument("--gpu", action="store_true")
        ap.add_argument("--hours", "--heures", dest="hours", type=float)
        ap.add_argument("--folder", "--dossier", dest="folder")
        ap.add_argument("--colab", action="store_true")
        ap.add_argument("text", nargs="*")
        o = ap.parse_args(rest)
        text = " ".join(cmdline) if len(cmdline) == 1 else shlex.join(cmdline) if cmdline else " ".join(o.text)
        p = pm.get_project(o.project) if o.project else pm.project_for_path(o.folder or os.getcwd())
        if not p:
            sys.exit(t("No project for this folder: give it with -p."))
        here = pm.project_for_path(os.getcwd())
        folder = o.folder or (os.getcwd() if not o.colab and here and here.id == p.id else None)
        j = add(p, text, o.cpus, o.ram, o.gpu, o.hours, folder, o.colab)
        said = {"approval": t("Job {id} waits for {user}'s approval.", id=j["id"], user=pm.user()),
                "queued": t("Job {id} queued.", id=j["id"]),
                "running": t("Job {id} launched.", id=j["id"]) if j["kind"] == "local" else t("Colab run {id} followed.", id=j["id"])}
        print(said[j["status"]] + (f" ({j['why']})" if j.get("why") else ""))
        if j["kind"] == "local":
            print(t("Follow it: `pm jobs`, `pm job log {id}`.", id=j["id"][-4:]))
    except ag.Refused as e:
        sys.exit(f"⚠ {e}")
