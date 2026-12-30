""""Today": what is waiting for the user, what an agent can do, what is blocked. No AI call.

`today()` feeds the interface (GET /api/state) and `pm now`. Nothing in it depends on the time of day: the state is versioned.
"""
import json
import re

import pm
import pm_agents as ag
import pm_brief
import pm_explore
import pm_tracking
from pm_i18n import t

MAX_CHANGES = 25       # uncommitted files beyond which we warn


def pr_refs(text, names=()):
    """[(repository or None, number)] of the pull requests a text refers to: "PR 7 and 8", "PR alpha 3", "PR 9 of
    alpha", ".../alpha/pull/9". `names`: the repositories a text may name; any other word is not one."""
    known = {n.casefold(): n for n in names}
    out = [(known.get(r.casefold(), r), int(n)) for r, n in re.findall(r"github\.com/[\w.-]+/([\w.-]+)/pull/(\d+)", text)]
    repo = "|".join(sorted(map(re.escape, names), key=len, reverse=True)) or r"(?!)"
    one = rf"(?:(?:{repo})\s+)?#?\d+\b"
    joined = r"\s*(?:&|\b(?:and|et|then|puis)\b)\s*"
    # after a comma, a bare number is a pull request only if the list goes on: "PR 7, 3 files" names one
    several = rf"{one}(?:{joined}{one}|\s*,\s*(?:(?:{repo})\s+)?#\d+\b|\s*,\s*{one}(?=\s*,\s*{one}|{joined}{one}))*"
    for m in re.finditer(rf"\bPRs?\s*({several})(?:\s+(?:of|in|de|dans)\s+({repo})\b)?", text, re.I):
        for r, n in re.findall(rf"(?:({repo})\s+)?#?(\d+)\b", m.group(1), re.I):
            r = r or m.group(2)
            out.append((known[r.casefold()] if r else None, int(n)))
    return list(dict.fromkeys(out))


def merged_prs(text, repos):
    """The merged pull requests a step refers to, as shown: "6", or "alpha 3" when the project has several
    repositories. A number without a repository counts only if a single one can be meant."""
    out = []
    for name, n in pr_refs(text, {x for d in repos for x in (d["name"], d.get("remote")) if x}):
        here = [d for d in repos if name is None or name in (d["name"], d.get("remote"))]
        merged = [d for d in here if n in d.get("merged", [])]
        if len(merged) == 1 and not any(x["number"] == n for d in here for x in d.get("prs", [])):
            out.append(f"{merged[0]['name']} {n}" if len(repos) > 1 else str(n))
    return list(dict.fromkeys(out))


def today(projects=None, runs=None, live=None, jobs=None):
    import pm_compute
    projects = projects if projects is not None else pm.projects_data()
    jobs = jobs if jobs is not None else pm_compute.all_jobs()
    runs = runs if runs is not None else ag.all_runs()
    live = live if live is not None else pm.sessions()
    repos = pm.jload(pm.STATE / "repos.json", {})
    active = sorted((p for p in projects if p["status"] == "active"), key=lambda p: -p["score"])
    rank = {p["id"]: n for n, p in enumerate(active)}
    names = {p["id"]: p["name"] for p in projects}
    busy = {r["project"] for r in runs if r["status"] in ("running", "queued")}
    for_you, ready, waiting, running, check, plans = [], [], {}, [], [], {}

    for r in runs:
        who = {"project": r["project"], "name": names.get(r["project"], r["name"])}
        title = r["mission"] or " ; ".join(pm_tracking.parse(e)["title"] for e in r["steps"])
        if r["status"] in ("question", "blocked"):
            for_you.append({"key": f"q:{r['id']}:{r['turns']}", "kind": "question", "run": r["id"], **who,
                            "title": title[:160], "detail": r["message"], "status": r["status"]})
        elif r["status"] in ("running", "queued"):
            running.append({"kind": "run", "run": r["id"], **who, "title": title[:160], "start": r["start"],
                            "status": r["status"]})
        for i, a in enumerate(r.get("for_you") or []):
            if not a["done"]:
                for_you.append({"key": f"s:{r['id']}:{i}", "kind": "followup", "run": r["id"], "i": i, **who,
                                "title": a["text"]})
    for j in jobs:
        who = {"project": j["project"], "name": names.get(j["project"], j["name"])}
        if j["status"] == "approval":
            for_you.append({"key": f"j:{j['id']}", "kind": "job", "job": j["id"], **who, "title": j["cmd"][:160],
                            "detail": t("Asked by an agent: {res}.", res=pm_compute.resources(j)), "status": "approval"})
        elif j["status"] in ("running", "queued"):
            running.append({"kind": "job", "job": j["id"], **who, "title": j["cmd"][:160], "start": j["start"],
                            "status": j["status"], "why": j.get("why", "")})
    sids = {r["sid"] for r in runs}
    for pid, ses in live.items():
        running += [{"kind": "session", "project": pid, "name": names.get(pid, pid), "start": s["start"]}
                    for k, s in ses.items() if k not in sids]

    for p in active:
        pid, who = p["id"], {"project": p["id"], "name": p["name"]}
        raw = pm_explore.read(pid)
        items, summaries = raw.get("items", []), pm_brief.summaries(pid)
        kept = {pm_tracking.normal(i["title"]): i for i in items if i["kind"] == "step" and i["status"] == "accepted"}
        if raw.get("state") == "running":
            running.append({"kind": "explore", **who, "start": raw.get("start")})
        plans[pid] = {"summary": raw.get("summary", ""), "state": raw.get("state", ""), "end": raw.get("end"),
                      "absorbed": raw.get("absorbed", 0), "dropped": raw.get("dropped", []), "busy": pid in busy}
        if pm_brief.read(pid)["state"] == "running":
            running.append({"kind": "brief", **who, "start": pm_brief.read(pid).get("start")})
        to_decide = {pm_tracking.normal(i["question"]) for i in items if i["kind"] == "decision" and i["status"] == "proposed"}
        for e in p["steps"]:
            if e["done"]:
                continue
            for n in merged_prs(e["title"], repos.get(pid, [])):
                check.append({"key": f"f:{pid}:{n}", "kind": "tracking", **who,
                              "title": t("PR {n} is already merged", n=n),
                              "detail": t("Step to tick or rewrite: {s}", s=e["title"])})
            base = {"key": f"e:{pid}:{e['raw']}", **who, "raw": e["raw"], "title": e["title"]}
            extra = {"size": e["size"], "due": e["due"], "check": e.get("check", "")}
            if e["who"] == "ai":
                k = kept.get(pm_tracking.normal(e["title"]), {})
                ready.append({**base, **extra, "origin": "card", "detail": k.get("reason", ""), "source": k.get("source"),
                              "criterion": k.get("criterion", ""), "mission": k.get("mission", ""), "busy": pid in busy})
            elif e["who"] == "me" and pm_tracking.normal(e["title"]) in to_decide:
                continue                        # the decision, with its options, replaces it and will tick it
            elif e["who"] == "me":
                for_you.append({**base, **extra, "kind": "step", "detail": e.get("summary", "")})
            elif e["who"] == "wait" and pm.is_postponed(e["wait"]) and e["due"] and e["due"] <= pm.today():
                for_you.append({**base, **extra, "kind": "step",
                                "detail": t("You had postponed it to today. ") + e.get("summary", "")})
            elif e["who"] == "wait":
                waiting.setdefault(pm_tracking.normal(e["wait"]), {"cause": e["wait"], "items": []})["items"].append(base)
            else:
                check.append({**base, "kind": "triage"})
        for i in items:
            if i.get("status") != "proposed":
                continue
            base = {"key": f"p:{i['id']}", "id": i["id"], **who, "detail": i.get("reason", ""), "source": i.get("source"),
                    "notes": i.get("notes", [])}
            if i["kind"] == "decision":       # plain words first; the technical details apart
                base["detail"] = (i.get("summary") or summaries.get(pm_tracking.normal(i["question"]))
                                  or base["detail"])
                base["details"] = " ".join(x for x in (i.get("details", ""), i.get("reason", "")) if x)
                for_you.append({**base, "kind": "decision", "title": i["question"], "options": i["options"],
                                "recommendation": i.get("recommendation", "")})
            elif i["kind"] == "correction":
                check.append({**base, "kind": "correction", "title": t("The card contradicts {f}", f=i["source"]["file"]),
                              "old": i["old"], "new": i["new"]})
            elif i["who"] == "ai":
                ready.append({**base, "origin": "proposal", "title": i["title"], "size": i.get("size", ""), "due": "",
                              "criterion": i.get("criterion", ""), "mission": i.get("mission", ""), "busy": pid in busy})
            else:
                check.append({**base, "kind": "proposal", "title": i["title"], "who": i["who"],
                              "wait": i.get("wait", ""), "size": i.get("size", "")})
        m = p["measure"] or {}
        if m.get("error"):
            check.append({"key": f"m:{pid}", "kind": "tracking", **who, "title": t("Progress cannot be counted"),
                          "detail": m["error"]})
        elif m and pm_tracking.date_ok(p["last"][:10]) and m["updated"] < p["last"][:10] and (
                pm.dt.date.fromisoformat(p["last"][:10]) - pm.dt.date.fromisoformat(m["updated"])).days > 7:
            check.append({"key": f"m:{pid}:{m['updated']}", "kind": "tracking", **who,
                          "title": t("{src} is no longer up to date", src=m["source"]),
                          "detail": t("Changed on {d}, while the project moved on {last}.", d=m["updated"], last=p["last"][:10])})
        for d in repos.get(pid, []):
            for_you += [{"key": f"pr:{x['url']}", "kind": "pr", **who, "title": x["title"], "number": x["number"],
                         "url": x["url"], "ci": x["ci"], "repo": d["name"]} for x in d["prs"] if not x["draft"]]
            what = [t("{n} uncommitted files", n=d["changes"])] * (d["changes"] > MAX_CHANGES)
            what += [t("{n} unpushed commits", n=d["unpushed"])] * bool(d["unpushed"])
            if what:
                check.append({"key": f"d:{d['path']}", "kind": "repo", **who, "title": ", ".join(what),
                              "detail": t("{repo}, branch {branch}", repo=d["name"], branch=d["branch"]), "path": d["path"]})
        f = pm.jload(pm.PENDING / f"{pid}.json", {})
        if f.get("tries", 0) >= 2:
            check.append({"key": f"cr:{pid}", "kind": "report", **who, "title": t("Session report failing"),
                          "detail": f.get("error", "")})

    K = ("question", "job", "decision", "pr", "followup", "step")     # same priority: what is settled in one click first
    for_you.sort(key=lambda x: (x["kind"] != "question", x.get("due") or "9", rank.get(x["project"], 99), K.index(x["kind"])))
    ready.sort(key=lambda x: (x["busy"], x.get("due") or "9", rank.get(x["project"], 99), "SML".find(x["size"] or "M")))
    C = {"correction": 0, "report": 1, "proposal": 2, "tracking": 3, "repo": 4, "triage": 5}
    check.sort(key=lambda x: (C[x["kind"]], rank.get(x["project"], 99)))
    return {"for_you": for_you, "ready": ready, "waiting": sorted(waiting.values(), key=lambda g: -len(g["items"])),
            "running": running, "check": check, "plans": plans}


def show(n=6):
    j = today()
    size = {"S": t(" (under 1 h)"), "M": t(" (half a day)"), "L": t(" (longer)")}

    def block(title, xs, line):
        if xs:
            print(f"\n{title} ({len(xs)})" if len(xs) > n else f"\n{title}")
            for x in xs[:n]:
                print(f"  - {line(x)}")

    kind = {"question": t("answer the agent"), "decision": t("decide"), "followup": t("an agent's follow-up"),
            "pr": t("review the PR"), "job": t("approve the job (`pm job approve`)")}
    notes = {}
    for x in j["for_you"]:
        if x["kind"] == "followup":
            notes.setdefault(x["project"], []).append(x)
    j["for_you"] = [x for x in j["for_you"] if x["kind"] != "followup"] + [
        {**xs[0], "title": t("{n} note(s) left by agents, folded into the next plan (`pm explore {p}`)",
                             n=len(xs), p=p), "kind": "notes"} for p, xs in notes.items()]
    block(t("FOR YOU"), j["for_you"], lambda x: f"[{x['project']}] " + (f"{kind[x['kind']]}: " if x["kind"] in kind else "")
          + x["title"] + size.get(x.get("size"), "") + (t(" — before {d}", d=x["due"]) if x.get("due") else "")
          + (f" → {' / '.join(x['options'])}" if x.get("options") else "") + (f" [{x['id']}]" if x.get("id") else ""))
    block(t("AN AGENT CAN DO IT"), j["ready"], lambda x: f"[{x['project']}] {x['title']}{size.get(x['size'], '')}"
          + (t(" — proposal {id}", id=x["id"]) if x["origin"] == "proposal" else ""))
    block(t("RUNNING"), j["running"], lambda x: f"[{x['project']}] " + {
        "run": t("queued agent") if x.get("status") == "queued" else t("agent"), "session": t("open session"),
        "explore": t("exploration"), "brief": t("explaining the decisions"),
        "job": t("queued job") if x.get("status") == "queued" else t("job")}[x["kind"]]
        + (f": {x['title']}" if x.get("title") else ""))
    block(t("WAITING"), j["waiting"], lambda g: t("{cause}: {n} step(s), ", cause=g["cause"], n=len(g["items"]))
          + ", ".join(dict.fromkeys(i["project"] for i in g["items"])))
    block(t("TO CHECK"), j["check"], lambda x: f"[{x['project']}] " + (t("to sort: ") if x["kind"] == "triage" else "")
          + x["title"])
    if not any(j.values()):
        print(t("Nothing waiting. `pm explore --all` looks for what comes next."))


if __name__ == "__main__":
    print(json.dumps(today(), ensure_ascii=False, indent=1))
