"""Google Drive space: which datasets and runs each project keeps on the Drive, what waits to go up, what could go.

    pm drive                    the gauge, then per project: archives and runs on the Drive, their state and need
    pm drive --refresh          measure again with rclone (otherwise: the last measure, see drive_refresh_hours)
    pm drive plan               what to erase so that the uploads waiting fit (recoverable items only)
    pm drive need <project>/<item> now|soon|later|never [--redownload "command"]
    pm drive free <project>/<item>… [--yes]     erase from the Drive, for good
    pm drive push <project>/<dataset>           queue `tools/get_datasets.sh push <dataset>` in the job queue

Projects followed: those with a `tools/get_datasets.sh` whose DRIVE_REMOTE names <remote>:<Folder>/data (the layout
of the drive-data-archives skill). Items: one archive <Folder>/data/<dataset>.tar per dataset, and the run folders
<Folder>/runs/<a>/<b>/<c> (they mirror the repository's paths). Anything else of the Drive is counted, never touched.

An item is recoverable when it can come back without the Drive: its archive is still in data_archives/ with the same
size, its dataset is still ready on the computer (`push` rebuilds the archive), it was declared re-downloadable, or
every file of a run folder is in the repository with the same size (harvested). Only recoverable items can be erased,
and this is checked again on the Drive and on the computer right before erasing. Erasing skips the trash: Drive counts
the trash in the quota, and emptying it would touch personal files.

The need of each item (now, soon, later, never; later by default) lives in state/drive/needs.json. Plan: the datasets
ready on the computer, not on the Drive, needed now or soon, must fit with drive_margin_gb left; the recoverable items
are taken by need (never first), then by their project's score (lowest first), then the biggest first. Items needed
now are never proposed. Nothing is erased without your choice.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pm
import pm_agents as ag
from pm_i18n import t

DIR = pm.STATE / "drive"
CACHE = DIR / "inventory.json"
NEEDS = DIR / "needs.json"
JOURNAL = DIR / "journal.jsonl"
GIB = 1024 ** 3
LEVELS = ("now", "soon", "later", "never")
RANK = {"never": 0, "later": 1, "soon": 2, "now": 3}
SCRIPT = Path("tools") / "get_datasets.sh"
REMOTE_RE = re.compile(r'DRIVE_REMOTE="\$\{DRIVE_REMOTE:-([^}"]+)\}"')
CHECK_RE = re.compile(r"^([\w.-]+)\s*:\s*(prêt|ready|absent|missing)\b(?:\s*\(([^)\n]*)\))?", re.M)
UPLOAD_RATE = 8e6               # bytes per second assumed for the duration of a push
ID_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)/(.+)$")


def cfg(k):
    return pm.cfg().get(k, pm.DEFAULT_CONFIG.get(k))


def rclone_exe():
    return os.environ.get("PM_RCLONE") or shutil.which("rclone")


def rclone(*args, timeout=900):
    exe = rclone_exe()
    if not exe:
        raise ag.Refused(t("rclone is not installed: sudo apt install rclone, then rclone config."))
    try:
        return subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ag.Refused(t("rclone did not answer in time: {what}", what=" ".join(args[:2])))


def join(a, b):
    return a + b if a.endswith(":") else f"{a}/{b}"


def gb(b):
    return f"{(b or 0) / GIB:.1f}"


# ───────────────────────────── what is followed ─────────────────────────────
def followed():
    """The projects whose repository has tools/get_datasets.sh with a DRIVE_REMOTE."""
    out = []
    for p in pm.all_projects():
        for d in p.paths():
            s = d / SCRIPT
            if not s.is_file():
                continue
            m = REMOTE_RE.search(s.read_text(encoding="utf-8", errors="replace"))
            data = m.group(1).rstrip("/") if m else ""
            remote, _, path = data.partition(":")
            if remote and path.strip("/"):          # never the top of a Drive: it would list everything
                root = f"{remote}:{path.rsplit('/', 1)[0]}" if "/" in path else f"{remote}:"
                out.append({"project": p.id, "name": p.name, "repo": str(d), "data": data, "root": root,
                            "remote": remote + ":"})
            break
    return out


def local_state(repo):
    """{dataset: {"ready": bool, "marker": path}} from `tools/get_datasets.sh check` (it downloads nothing)."""
    try:
        r = subprocess.run([str(Path(repo) / SCRIPT), "check"], cwd=repo, capture_output=True, text=True, timeout=180,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return {m.group(1): {"ready": m.group(2) in ("prêt", "ready"), "marker": (m.group(3) or "").strip()}
            for m in CHECK_RE.finditer(r.stdout)}


def archive(repo, ds):
    return Path(repo) / "data_archives" / f"{ds}.tar"


def local_size(repo, ds, marker):
    """Size of what `push` would send: the archive if it is there, otherwise the dataset's folder (estimate)."""
    a = archive(repo, ds)
    if a.is_file():
        return a.stat().st_size
    if not marker:
        return None
    m = Path(marker)
    rel = m.parent if m.name.startswith(".") else Path(m.parts[0])    # .complete marks the dataset's own folder
    try:
        r = subprocess.run(["du", "-sbL", str(Path(repo) / "data" / rel)], capture_output=True, text=True, timeout=600)
        return int(r.stdout.split()[0]) if r.returncode == 0 else None
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def lsjson(path):
    r = rclone("lsjson", "-R", "--files-only", "--no-mimetype", path)
    if r.returncode:
        if "not found" in r.stderr.lower():
            return []
        raise ag.Refused(t("rclone could not list {p}: {e}", p=path, e=r.stderr.strip()[-300:]))
    return json.loads(r.stdout or "[]")


def about(remote):
    r = rclone("about", remote, "--json", timeout=180)
    if r.returncode:
        raise ag.Refused(t("rclone could not read the quota of {r}: {e}", r=remote, e=r.stderr.strip()[-300:]))
    return json.loads(r.stdout)


def run_groups(files):
    """[(path under runs/, size)] -> {folder: its files}. A file belongs to its first drive_runs_depth folders; a group
    under drive_runs_min_mb joins its parent folder's. Groups never share a file: erasing one deletes its files only.
    Files right under runs/ belong to no group (they are never erased)."""
    depth, small = int(cfg("drive_runs_depth")), float(cfg("drive_runs_min_mb")) * 1e6
    G = {}
    for rel, size in files:
        if "/" in rel:
            G.setdefault("/".join(rel.split("/")[:-1][:depth]), []).append((rel, size))
    while True:
        k = next((k for k in sorted(G, key=lambda k: -k.count("/")) if "/" in k and sum(z for _, z in G[k]) < small),
                 None)
        if k is None:
            return G
        G.setdefault(k.rsplit("/", 1)[0], []).extend(G.pop(k))


def harvested(repo, files):
    """Every file of the run folder is in the repository, at the same path, with the same size."""
    for rel, size in files:
        try:
            if (Path(repo) / rel).stat().st_size != size:
                return False
        except OSError:
            return False
    return True


def measure(f):
    """The items of one project: archives and runs on the Drive, datasets ready on the computer only."""
    loc, items = local_state(f["repo"]), []
    data_rel = f["data"].split(":", 1)[1][len(f["root"].split(":", 1)[1]):].strip("/")
    if f["root"].endswith(":"):        # the archives at the top of a Drive: never list the whole Drive
        files = [{**x, "Path": join(data_rel, x["Path"]) if data_rel else x["Path"]} for x in lsjson(f["data"])]
        files += [{**x, "Path": "runs/" + x["Path"]} for x in lsjson(join(f["root"], "runs"))]
    else:
        files = lsjson(f["root"])
    runs, other, on = [], 0, set()
    for x in files:
        path, size, date = x["Path"], max(0, int(x.get("Size") or 0)), (x.get("ModTime") or "")[:10]
        name = path[len(data_rel) + 1:] if data_rel and path.startswith(data_rel + "/") else path if not data_rel else ""
        if name and "/" not in name:
            tar = name.endswith(".tar")
            ds = name[:-4] if tar else name
            a, st = archive(f["repo"], ds), loc.get(ds, {})
            recover = ("tar" if tar and a.is_file() and a.stat().st_size == size else "data" if tar and st.get("ready")
                       else "")
            items.append({"kind": "archive" if tar else "file", "name": ds, "path": join(f["data"], name),
                          "size": size, "date": date, "on_drive": True, "recover": recover,
                          "ready": bool(st.get("ready"))})
            on.add(ds)
        elif path.startswith("runs/") and "/" in path[5:]:
            runs.append((path[5:], size, date))
        elif path.startswith("runs/"):
            other += size
        else:
            other += size
    for name, fs in sorted(run_groups([(r, z) for r, z, _ in runs]).items()):
        keep = {r for r, _ in fs}
        items.append({"kind": "runs", "name": f"runs/{name}", "path": join(join(f["root"], "runs"), name),
                      "size": sum(z for _, z in fs), "files": len(fs),
                      "date": max((d for r, _, d in runs if r in keep), default=""), "on_drive": True,
                      "recover": "harvested" if harvested(f["repo"], fs) else "", "ready": False})
    needs = read_needs()
    for ds, st in sorted(loc.items()):
        if st["ready"] and ds not in on:
            wanted = needs.get(f"{f['project']}/{ds}", {}).get("need") in ("now", "soon")
            items.append({"kind": "local", "name": ds, "path": "", "date": "", "on_drive": False, "recover": "",
                          "ready": True, "size": local_size(f["repo"], ds, st["marker"]) if wanted else None,
                          "marker": st["marker"]})
    return {**f, "items": items, "other": other, "total": sum(max(0, int(x.get("Size") or 0)) for x in files)}


def refresh():
    """Measure everything again (a few rclone listings, `check` in each repository). One at a time."""
    DIR.mkdir(parents=True, exist_ok=True)
    with pm.lock("drive", blocking=False) as ok:
        if not ok:
            return load()
        F = followed()
        inv = {"measured": time.time(), "quota": {}, "projects": [], "errors": []}
        for r in sorted({f["remote"] for f in F}):
            try:
                inv["quota"][r] = about(r)
            except ag.Refused as e:
                inv["errors"].append(str(e))
        for f in F:
            try:
                inv["projects"].append(measure(f))
            except ag.Refused as e:
                inv["errors"].append(f"{f['name']}: {e}")
        pm.jsave(CACHE, inv)
    return inv


def refreshing():
    with pm.lock("drive", blocking=False) as ok:
        return not ok


def load():
    return pm.jload(CACHE, {})


def due():
    """The scan measures again when the last measure is older than drive_refresh_hours."""
    if not cfg("drive_auto") or not rclone_exe():
        return False
    m = load().get("measured") or 0
    return time.time() - m > float(cfg("drive_refresh_hours")) * 3600 and bool(followed())


# ───────────────────────────── needs and plan ─────────────────────────────
def read_needs():
    return pm.jload(NEEDS, {})


def set_need(iid, level, redownload=None):
    if level not in LEVELS:
        raise ag.Refused(t("Unknown need: {v} (now, soon, later or never).", v=level))
    if not ID_RE.match(iid or ""):
        raise ag.Refused(t("Give the item as <project>/<name>, as `pm drive` shows it."))
    DIR.mkdir(parents=True, exist_ok=True)
    with pm.lock("drive-needs"):
        n = read_needs()
        e = {**n.get(iid, {}), "need": level}
        if redownload is not None:
            e["redownload"] = redownload.strip()
            if not e["redownload"]:
                e.pop("redownload")
        n[iid] = e
        pm.jsave(NEEDS, n)
    return {"id": iid, **e}


def view(inv=None):
    """The measure, with each item's need, whether it can be erased, and the plan per remote."""
    inv = inv if inv is not None else load()
    needs = read_needs()
    scores = {p.id: pm.score(p) for p in pm.all_projects()}
    margin = float(cfg("drive_margin_gb")) * GIB
    projects, by_remote = [], {}
    for P in inv.get("projects", []):
        items = []
        for i in P["items"]:
            iid = f"{P['project']}/{i['name']}"
            n = needs.get(iid, {})
            recover = i["recover"] or ("download" if n.get("redownload") and i["kind"] == "archive" else "")
            need, score = n.get("need", "later"), scores.get(P["project"], 0)
            x = {**i, "id": iid, "need": need, "recover": recover, "redownload": n.get("redownload", ""),
                 "score": score, "erasable": i["on_drive"] and bool(recover) and i["kind"] in ("archive", "runs"),
                 "keep": RANK[need] * 1000 + min(999, max(0, score))}
            items.append(x)
        projects.append({k: P[k] for k in ("project", "name", "repo", "root", "remote", "other", "total")}
                        | {"items": items})
        by_remote.setdefault(P["remote"], []).extend(items)
    plans = {}
    for r, q in inv.get("quota", {}).items():
        I = by_remote.get(r, [])
        waiting = [i for i in I if i["kind"] == "local" and i["need"] in ("now", "soon")]
        need_b, free_b = sum(i["size"] or 0 for i in waiting), int(q.get("free") or 0)
        deficit = max(0, int(need_b + margin - free_b))
        cands = sorted([i for i in I if i["erasable"] and i["need"] != "now"], key=lambda i: (i["keep"], -i["size"]))
        chosen, got = [], 0
        for i in cands:
            if got >= deficit:
                break
            chosen.append(i["id"])
            got += i["size"]
        managed = sum(P["total"] for P in inv.get("projects", []) if P["remote"] == r)
        plans[r] = {"total": int(q.get("total") or 0), "used": int(q.get("used") or 0), "free": free_b,
                    "other": int(q.get("other") or 0), "trashed": int(q.get("trashed") or 0), "projects": managed,
                    "personal": max(0, int(q.get("used") or 0) - managed), "waiting": [i["id"] for i in waiting],
                    "waiting_bytes": need_b, "unknown": [i["id"] for i in waiting if i["size"] is None],
                    "margin": int(margin), "deficit": deficit, "candidates": [i["id"] for i in cands],
                    "chosen": chosen, "freed": got, "short": max(0, deficit - got)}
    return {"measured": inv.get("measured"), "refreshing": refreshing(), "errors": inv.get("errors", []),
            "projects": projects, "plans": plans, "levels": list(LEVELS), "rclone": bool(rclone_exe())}


def alert():
    """(key, text) when an upload needed now or soon does not fit, from the last measure: no network. ("", "")
    otherwise."""
    v = view()
    short = [(r, p) for r, p in v["plans"].items() if p["deficit"] and p["waiting_bytes"]]
    if not short:
        return "", ""
    r, p = short[0]
    return f"deficit:{r}", t("Google Drive {r}: {g} GB missing for the uploads waiting ({w} GB). Plan ready in pm ui, "
                             "Agents › Drive (or `pm drive plan`).", r=r.rstrip(":"), g=gb(p["deficit"]), w=gb(p["waiting_bytes"]))


# ───────────────────────────── erase, push ─────────────────────────────
def _user_only():
    if os.environ.get("PM_AGENT_RUN"):
        raise ag.Refused(t("Only you can do this, not an orchestrator."))


def _find(v, iid):
    for P in v["projects"]:
        for i in P["items"]:
            if i["id"] == iid:
                return P, i
    raise ag.Refused(t("Unknown item: {i}. `pm drive` lists them.", i=iid))


def _check_again(P, i):
    """Right before erasing: what is on the Drive now, and is it still recoverable? Returns the size (an archive)
    or the files (a run folder), or refuses."""
    if i["kind"] == "archive":
        now = lsjson(i["path"])
        if len(now) != 1:
            raise ag.Refused(t("{i} is no longer on the Drive.", i=i["id"]))
        size = int(now[0].get("Size") or 0)
        a = archive(P["repo"], i["name"])
        if ((a.is_file() and a.stat().st_size == size) or local_state(P["repo"]).get(i["name"], {}).get("ready")
                or read_needs().get(i["id"], {}).get("redownload")):
            return size
        raise ag.Refused(t("{i}: no copy left on the computer (archive or dataset), and not declared "
                           "re-downloadable. Kept.", i=i["id"]))
    if i["kind"] == "runs":
        now = run_groups([(x["Path"], int(x.get("Size") or 0)) for x in lsjson(join(P["root"], "runs"))])
        files = now.get(i["name"][len("runs/"):])
        if not files:
            raise ag.Refused(t("{i} is no longer on the Drive.", i=i["id"]))
        if not harvested(P["repo"], files):
            raise ag.Refused(t("{i}: some files are not harvested to the computer (make harvest-all). Kept.",
                               i=i["id"]))
        return files
    raise ag.Refused(t("{i} cannot be erased from here.", i=i["id"]))


def how_back(i):
    return {"tar": t("tools/get_datasets.sh push {d} (archive in data_archives/)", d=i["name"]),
            "data": t("tools/get_datasets.sh push {d} (rebuilds the archive)", d=i["name"]),
            "download": i.get("redownload") or "",
            "harvested": t("copy back from the repository: {p}", p=i["name"][5:])}.get(i["recover"], "")


def free(ids):
    """Erase the chosen items from the Drive for good, each one checked again first. Returns done and refused."""
    _user_only()
    v, done, refused, freed, docs = view(), [], [], 0, set()
    for iid in dict.fromkeys(ids):
        try:
            P, i = _find(v, iid)
            if not i["erasable"]:
                raise ag.Refused(t("{i} is not recoverable without the Drive: it is never erased.", i=iid))
            got = _check_again(P, i)
            if i["kind"] == "archive":
                size = got
                r = rclone("deletefile", i["path"], "--drive-use-trash=false")
            else:
                size = sum(z for _, z in got)
                DIR.mkdir(parents=True, exist_ok=True)
                lst = DIR / f"erase-{os.getpid()}.txt"
                lst.write_text("".join(f"{rel}\n" for rel, _ in got), encoding="utf-8")
                try:
                    r = rclone("delete", join(P["root"], "runs"), "--files-from-raw", str(lst), "--drive-use-trash=false")
                finally:
                    lst.unlink(missing_ok=True)
            if r.returncode:
                raise ag.Refused(t("rclone refused to erase {i}: {e}", i=iid, e=r.stderr.strip()[-300:]))
            rec = {"ts": pm.now().isoformat(timespec="seconds"), "id": iid, "path": i["path"], "size": size,
                   "recover": i["recover"], "how": how_back(i)}
            DIR.mkdir(parents=True, exist_ok=True)
            with open(JOURNAL, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            pm.emit("drive_free", P["project"], item=i["name"], size=size)
            done.append(rec)
            freed += size
            if i["kind"] == "archive" and (Path(P["repo"]) / "docs" / "data-drive.md").exists():
                docs.add(str(Path(P["repo"]) / "docs" / "data-drive.md"))
        except ag.Refused as e:
            refused.append({"id": iid, "error": str(e)})
    if done:
        _forget([d["id"] for d in done], freed)
    return {"done": done, "refused": refused, "freed": freed, "docs": sorted(docs)}


def _forget(ids, freed):
    """Update the last measure without waiting for the next one: the items erased go, the free space grows."""
    with pm.lock("drive"):
        inv, gone, remotes = load(), set(ids), set()
        for P in inv.get("projects", []):
            kept = []
            for i in P["items"]:
                if f"{P['project']}/{i['name']}" not in gone:
                    kept.append(i)
                    continue
                P["total"] -= i["size"]
                remotes.add(P["remote"])
                if i["kind"] == "archive" and i.get("ready"):      # still on the computer: may go up again
                    kept.append({**i, "kind": "local", "path": "", "on_drive": False, "recover": "", "date": ""})
            P["items"] = kept
        for r in remotes & set(inv.get("quota", {})):
            q = inv["quota"][r]
            q["free"], q["used"] = int(q.get("free") or 0) + freed, max(0, int(q.get("used") or 0) - freed)
            break
        pm.jsave(CACHE, inv)


def push(iid):
    """Queue the upload of a dataset ready on the computer, if it fits on the Drive."""
    v = view()
    P, i = _find(v, iid)
    if not i["ready"]:
        raise ag.Refused(t("{i} is not ready on the computer: nothing to send.", i=iid))
    plan = v["plans"].get(P["remote"], {})
    size = i["size"] if i["size"] is not None else local_size(P["repo"], i["name"], i.get("marker", ""))
    room = plan.get("free", 0) - plan.get("margin", 0) + (i["size"] if i["on_drive"] else 0)
    if size and size > room:
        raise ag.Refused(t("{i} ({s} GB) does not fit: {f} GB free on the Drive, margin included. Free some room "
                           "first (pm drive plan).", i=iid, s=gb(size), f=gb(max(0, room))))
    import pm_compute
    hours = round(max(0.2, (size or 5 * GIB) / UPLOAD_RATE / 3600 * 1.5), 1)
    return pm_compute.add(pm.get_project(P["project"]), f"tools/get_datasets.sh push {shlex.quote(i['name'])}",
                          cpus=2, ram=2, hours=hours, folder=P["repo"])


# ───────────────────────────── terminal ─────────────────────────────
def state_word(i):
    if not i["on_drive"]:
        return t("to send")
    return {"tar": t("archive on the computer"), "data": t("dataset on the computer"), "download": t("re-downloadable"),
            "harvested": t("harvested")}.get(i["recover"]) or t("only on the Drive: protected")


def need_word(n):
    return {"now": t("now"), "soon": t("soon"), "later": t("later"), "never": t("never")}[n]


def show(v):
    if not v.get("measured"):
        return print(t("Not measured yet: pm drive --refresh"))
    print(t("Measured on {d}.", d=time.strftime("%Y-%m-%d %H:%M", time.localtime(v["measured"]))))
    for e in v["errors"]:
        print("⚠", e)
    for r, p in v["plans"].items():
        print(t("{r} {f} GB free of {t} GB. Projects {p} GB, outside the projects {o} GB (not managed), "
                "mail and photos {m} GB.", r=r.rstrip(":"), f=gb(p["free"]), t=gb(p["total"]), p=gb(p["projects"]),
                o=gb(p["personal"]), m=gb(p["other"])))
    for P in v["projects"]:
        print(f"\n{P['name']}  ({P['root']}, {gb(P['total'])} {t('GB')})")
        for i in sorted(P["items"], key=lambda i: (not i["on_drive"], -(i["size"] or 0))):
            size = gb(i["size"]) if i["size"] is not None else "?"
            print(f"  {i['name'][:44]:<44} {size:>6} {t('GB')}  {need_word(i['need']):<9} {state_word(i)}")
        if P["other"]:
            print(f"  {t('(other files)'):<44} {gb(P['other']):>6} {t('GB')}")


def show_plan(v):
    if not v.get("measured"):
        return print(t("Not measured yet: pm drive --refresh"))
    items = {i["id"]: i for P in v["projects"] for i in P["items"]}
    for r, p in v["plans"].items():
        print(t("{r} {f} GB free; waiting to go up (needed now or soon): {w} GB; margin {m} GB.", r=r.rstrip(":"),
                f=gb(p["free"]), w=gb(p["waiting_bytes"]), m=gb(p["margin"])))
        for iid in p["waiting"]:
            print("  ↑", iid, f"{gb(items[iid]['size']) if items[iid]['size'] is not None else '?'} {t('GB')}")
        if p["unknown"]:
            print(t("Size unknown for: {l}", l=", ".join(p["unknown"])))
        if not p["deficit"]:
            print(t("Everything fits: nothing to erase."))
            continue
        print(t("Missing: {g} GB. Proposed (recoverable, least needed first):", g=gb(p["deficit"])))
        for iid in p["chosen"]:
            i = items[iid]
            print(f"  ✗ {iid:<44} {gb(i['size']):>6} {t('GB')}  {need_word(i['need'])}, {state_word(i)}")
        if p["short"]:
            print(t("Still {g} GB short with every recoverable item: lower the needs, or harvest runs.",
                    g=gb(p["short"])))
        if p["chosen"]:
            print(t("To erase them: pm drive free {ids}", ids=" ".join(p["chosen"])))


def cli(a):
    ap = argparse.ArgumentParser(prog="pm drive")
    ap.add_argument("sub", nargs="?", default="show", choices=["show", "plan", "need", "free", "push"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--yes", "--oui", dest="yes", action="store_true")
    ap.add_argument("--redownload", "--retelecharger", dest="redownload")
    o = ap.parse_args(a)
    try:
        v = view(refresh()) if o.refresh else view()
        if o.quiet:
            return
        if o.sub == "show":
            return show(v)
        if o.sub == "plan":
            return show_plan(v)
        if o.sub == "need":
            if len(o.args) != 2:
                sys.exit(t("pm drive need <project>/<item> now|soon|later|never"))
            e = set_need(o.args[0], o.args[1], o.redownload)
            return print(f"{e['id']}: {need_word(e['need'])}" + (f"  ({e['redownload']})" if e.get("redownload") else ""))
        if o.sub == "push":
            if len(o.args) != 1:
                sys.exit(t("pm drive push <project>/<dataset>"))
            return print(t("Upload queued: job {id} (pm jobs).", id=push(o.args[0])["id"]))
        if not o.args:
            sys.exit(t("Which items? pm drive plan proposes some."))
        items = {i["id"]: i for P in v["projects"] for i in P["items"]}
        if not o.yes:
            print(t("Erase for good from the Drive ({g} GB):", g=gb(sum((items.get(x) or {}).get("size") or 0
                                                                      for x in o.args))))
            for x in o.args:
                print("  ✗", x)
            if input(t("Confirm (yes/no): ")).strip().lower() not in ("y", "yes", "o", "oui"):
                return print(t("Nothing erased."))
        r = free(o.args)
        for d in r["done"]:
            print(t("Erased: {i} ({g} GB). To get it back: {h}", i=d["id"], g=gb(d["size"]), h=d["how"]))
        for x in r["refused"]:
            print("⚠", x["error"])
        for d in r["docs"]:
            print(t("Update the column “On the Drive” of {d}.", d=d))
    except ag.Refused as e:
        sys.exit(f"⚠ {e}")
