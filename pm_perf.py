"""Speed: how long a project's commands take, and where the time goes. No AI, nothing spent.

    workloads   commands declared once per project (`pm perf <id> --add NAME -- command`), state/perf/<id>.json
    measure()   a few plain runs (median of the wall time), then one profiled with py-spy: flamegraph + hottest functions
    facts()     the last measures, as lines the audit ("10x boost") can quote

py-spy is optional and never a dependency: looked for in PATH, then in ~/.local/share/pm-perf/venv. Without it, or for a
command that is not Python, only the durations are kept. One measure at a time on the machine: two would slow each other.
"""
import argparse
import collections
import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pm
import pm_explore as ex
from pm_agents import Refused
from pm_i18n import t

PERF = pm.STATE / "perf"
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
RUNS, LIMIT, HISTORY, TOP = 3, 300, 12, 10
VENV = Path.home() / ".local/share/pm-perf/venv/bin/py-spy"


def _file(pid):
    ex._file(pid)                                  # refuses an invalid identifier
    return PERF / f"{pid}.json"


def read(pid):
    return pm.jload(_file(pid), {"workloads": {}})["workloads"]


@contextlib.contextmanager
def _edit(pid):
    """The workloads of a project, re-read under a lock and saved at the end."""
    with pm.lock(f"perf-{pid}"):
        loads = read(pid)
        yield loads
        PERF.mkdir(parents=True, exist_ok=True)
        pm.jsave(_file(pid), {"workloads": loads})


def profiler():
    return shutil.which("py-spy") or (str(VENV) if os.access(VENV, os.X_OK) else None)


def last(load):
    """(last measure, the one before) in the declared folder: a trial in a worktree does not describe the project."""
    own = [r for r in load["results"] if not r.get("elsewhere")]
    return (own[-1] if own else None), (own[-2] if len(own) > 1 else None)


# ───────────────────────────── measure ─────────────────────────────
def _run(cmd, folder, limit):
    """(wall seconds, processor seconds) of a command that succeeds; Refused otherwise. Its output is only kept to
    explain a failure. The whole process group is stopped at the limit."""
    with tempfile.TemporaryFile() as out:
        start = time.perf_counter()
        try:
            c = subprocess.Popen(cmd, cwd=str(folder), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                 start_new_session=True)
        except OSError as e:
            raise Refused(t("The command does not start: {e}", e=e))
        late = threading.Event()

        def stop():
            late.set()
            with contextlib.suppress(ProcessLookupError):
                os.killpg(c.pid, signal.SIGKILL)
        timer = threading.Timer(limit, stop)
        timer.start()
        try:
            _, status, usage = os.wait4(c.pid, 0)
        except BaseException:                      # Ctrl-C: nothing is left running
            stop()
            raise
        finally:
            timer.cancel()
        wall = time.perf_counter() - start
        c.returncode = os.waitstatus_to_exitcode(status)
        if late.is_set():
            raise Refused(t("Stopped after {n} s: shorten the command, or raise --limit.", n=limit))
        if c.returncode:
            out.seek(max(0, out.seek(0, os.SEEK_END) - 600))
            raise Refused(t("The command failed (code {c}): {out}", c=c.returncode,
                            out=ex.one_line(out.read().decode(errors="replace"), 400)))
        return wall, usage.ru_utime + usage.ru_stime


def hottest(raw):
    """[{function, self %, total %}] from py-spy's raw stacks ("a;b;c 12"), the most expensive in itself first."""
    own, total, samples = collections.Counter(), collections.Counter(), 0
    for line in raw.splitlines():
        stack, _, n = line.rpartition(" ")
        frames = [f for f in stack.split(";") if f and not f.startswith("process ")]
        if not frames or not n.isdigit():
            continue
        samples += int(n)
        own[frames[-1]] += int(n)
        for f in set(frames):                      # a recursive function counts once per sample
            total[f] += int(n)
    share = lambda x: round(100 * x / samples, 1)  # noqa: E731
    names = dict.fromkeys([f for f, _ in own.most_common(TOP)] + [f for f, _ in total.most_common(4 * TOP)])
    return [{"function": f, "self": share(own[f]), "total": share(total[f])} for f in names]


def _profile(tool, cmd, folder, limit, base):
    """Two profiled runs, as py-spy writes one format at a time: the stacks, then the flamegraph. "" or why not."""
    for kind, suffix in (("raw", ".txt"), ("flamegraph", ".svg")):
        target = Path(f"{base}{suffix}")
        target.unlink(missing_ok=True)
        try:
            _run([tool, "record", "--subprocesses", "--function", "--format", kind, "--output", str(target), "--", *cmd],
                 folder, 2 * limit)
        except Refused as e:
            return str(e)
        if not target.exists():
            return t("py-spy recorded nothing (too short, or not a Python command).")
    return ""


def measure(pid, name, runs=RUNS, folder=None, profile=True):
    """Measures one workload and records the result. `folder`: same command in another copy of the project."""
    load = read(pid).get(name)
    if not load:
        raise Refused(t("Unknown workload: {name}. `pm perf {id} --show` lists them.", name=name, id=pid))
    where = Path(folder).expanduser().resolve() if folder else Path(load["folder"])
    if not where.is_dir():
        raise Refused(t("No such folder: {folder}", folder=where))
    with pm.lock("perf-measure"):
        busy = os.getloadavg()[0]
        times = [_run(load["command"], where, load["limit"]) for _ in range(max(1, runs))]
        res = {"ts": time.time(), "date": pm.today(), "commit": pm.git(where, "rev-parse", "--short", "HEAD"),
               "seconds": round(statistics.median(w for w, _ in times), 3), "runs": [round(w, 3) for w, _ in times],
               "cpu": round(statistics.median(c for _, c in times), 3), "load": round(busy, 1), "top": []}
        if str(where) != load["folder"]:
            res["elsewhere"] = str(where)
        tool = profiler() if profile else None
        if tool:
            out = PERF / pid
            out.mkdir(parents=True, exist_ok=True)
            base = out / (name + ("-trial" if res.get("elsewhere") else ""))
            res["note"] = _profile(tool, load["command"], where, load["limit"], base)
            if not res["note"]:
                res["top"] = hottest(Path(f"{base}.txt").read_text(encoding="utf-8", errors="replace"))
                res["svg"] = f"{base}.svg"
        elif profile:
            res["note"] = t("py-spy not found: durations only. To install it: {cmd}",
                            cmd="python3 -m venv ~/.local/share/pm-perf/venv && "
                                "~/.local/share/pm-perf/venv/bin/pip install py-spy")
    with _edit(pid) as loads:
        if name in loads:
            loads[name]["results"] = (loads[name]["results"] + [res])[-HISTORY:]
    return res


# ───────────────────────────── for the audit ─────────────────────────────
def own_time(res, n=3):
    return sorted((x for x in res["top"] if x["self"]), key=lambda x: -x["self"])[:n]


def facts(pid):
    """One line per measured workload: duration, and the functions that take the most time themselves."""
    out = []
    for name, load in sorted(read(pid).items()):
        res, before = last(load)
        if res:
            hot = ", ".join(f"{x['function']} {x['self']:.0f}%" for x in own_time(res))
            out.append(f"measured speed, {name} (`{shlex.join(load['command'])[:120]}`): {res['seconds']:g} s on {res['date']}"
                       + (f", {before['seconds']:g} s before" if before else "") + (f"; own time: {hot}" if hot else ""))
    return out


# ───────────────────────────── command ─────────────────────────────
def describe(name, res, before):
    change = f" ({100 * (res['seconds'] / before['seconds'] - 1):+.0f} %)" if before and before["seconds"] else ""
    print(f"\n{name}: {res['seconds']:g} s{change}  [{', '.join(f'{x:g}' for x in res['runs'])}]  "
          + t("processor {c} s, load {l}", c=f"{res['cpu']:g}", l=res["load"]) + f"  {res['date']} {res['commit']}"
          + (f"  {res['elsewhere']}" if res.get("elsewhere") else ""))
    for x in own_time(res, TOP):
        print(f"  {x['self']:5.1f} %  {x['function']}  " + t("({n} % with what it calls)", n=x["total"]))
    if res.get("svg"):
        print("  " + t("Flamegraph: {file}", file=res["svg"]))
    if res.get("note"):
        print(f"  {res['note']}")


def cli(a):
    a, command = (a[:a.index("--")], a[a.index("--") + 1:]) if "--" in a else (a, [])
    ap = argparse.ArgumentParser(prog="pm perf")
    ap.add_argument("project", help="project id")
    ap.add_argument("name", nargs="?", help="workload to measure (default: all)")
    ap.add_argument("--add", metavar="NAME", help="declare a workload: pm perf <id> --add NAME -- command")
    ap.add_argument("--remove", metavar="NAME", help="forget a workload and its measures")
    ap.add_argument("--folder", help="where the command runs; with a measure: another copy of the project (a worktree)")
    ap.add_argument("--limit", type=int, default=LIMIT, help="with --add: seconds allowed per run (%(default)s)")
    ap.add_argument("--runs", type=int, default=RUNS, help="plain runs, the median is kept (%(default)s)")
    ap.add_argument("--no-profile", action="store_true", help="durations only")
    ap.add_argument("--show", action="store_true", help="last measures, run nothing")
    ap.add_argument("--json", action="store_true", help="workloads and measures as JSON")
    o = ap.parse_args(a)
    try:
        p = pm.get_project(o.project)
        if o.add:
            roots = ex.folders(p)
            if not NAME.fullmatch(o.add) or not command or not roots:
                raise Refused(t("Use: pm perf <id> --add NAME -- command (lowercase name, existing project folder)"))
            folder = (roots[0] / Path(o.folder or ".").expanduser()).resolve()
            if not folder.is_dir():
                raise Refused(t("No such folder: {folder}", folder=folder))
            with _edit(p.id) as loads:
                loads[o.add] = {"command": command, "folder": str(folder), "limit": o.limit, "results": []}
            print(t("Declared. Measure it with `pm perf {id} {name}`.", id=p.id, name=o.add))
            return
        if o.remove:
            with _edit(p.id) as loads:
                if not loads.pop(o.remove, None):
                    raise Refused(t("Unknown workload: {name}. `pm perf {id} --show` lists them.", name=o.remove, id=p.id))
            return
        loads, failed = read(p.id), False
        if not o.show and not o.json:
            for name in [o.name] if o.name else sorted(loads):
                before = last(loads[name])[0] if name in loads else None
                try:
                    describe(name, measure(p.id, name, o.runs, o.folder, not o.no_profile), before)
                except Refused as e:               # one broken workload does not hide the others
                    failed = True
                    print(f"\n{name}: ⚠ {e}")
        elif o.json:
            print(json.dumps(loads, ensure_ascii=False, indent=1))
        else:
            for name, load in sorted(loads.items()):
                res, before = last(load)
                describe(name, res, before) if res else print(f"\n{name}: " + t("never measured"))
        if not loads and not o.json:
            print(t("No workload declared for {name}: pm perf {id} --add NAME -- command", name=p.name, id=p.id))
        if failed:
            sys.exit(1)
    except Refused as e:
        sys.exit(f"⚠ {e}")
