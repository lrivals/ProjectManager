"""Explorer, with a fake `claude` that returns the stream chosen by the test: no token, no real data.

    python3 -B -m unittest discover tests
"""
import contextlib
import datetime as dt
import io
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import TMP, ag, pm, pm_ui  # noqa: E402
import pm_explore as x  # noqa: E402
import pm_today  # noqa: E402
import pm_tracking  # noqa: E402

FAKE, SCENARIO, CALLS = TMP / "claude-explore", TMP / "scenario.json", TMP / "calls-explore.jsonl"
FAKE.write_text(f"""#!{sys.executable}
import json, os, sys, time
s = json.load(open({str(SCENARIO)!r}))
m = sys.stdin.read()
open({str(CALLS)!r}, "a").write(json.dumps({{"args": sys.argv[1:], "prompt": m, "cwd": os.getcwd(),
                                             "internal": os.environ.get("PM_INTERNAL")}}) + "\\n")
for e in s["events"]: print(json.dumps(e), flush=True)
time.sleep(s.get("sleep", 0))
print(s.get("stderr", ""), file=sys.stderr)
sys.exit(s.get("code", 0))
""", encoding="utf-8")
FAKE.chmod(0o755)
_CONFIG = pm.CONFIG_PATH.read_text(encoding="utf-8")


def setUpModule():
    pm.CONFIG_PATH.write_text(json.dumps({**json.loads(_CONFIG), "llm_cmd": [str(FAKE), "-p"]}), encoding="utf-8")


def tearDownModule():
    pm.CONFIG_PATH.write_text(_CONFIG, encoding="utf-8")


TRACKING = """# Tracking
## To do
- Write the **test bench** of the `uart_rx` module
- [x] Something already finished
- Choose the licence of the public repository

## History
- Nothing to see here
"""
SRC = {"file": "TRACKING.md", "excerpt": "Write the test bench of the uart_rx module"}
LICENCE = {"file": "TRACKING.md", "excerpt": "Choose the licence of the public repository"}


def step(title="Write the test bench of the uart_rx module", **k):
    return {"title": title, "who": "ai", "wait": "", "size": "M", "reason": "Unblocks the synthesis.",
            "criterion": "The test passes.", "mission": "Read src/uart_rx.v then write the test.", "source": SRC, **k}


def decision(**k):
    return {"question": "Which licence for the repository?", "options": ["MIT", "Apache-2.0"], "recommendation": "MIT",
            "reason": "Blocks the publication.", "source": LICENCE, **k}


def answer(steps=(), decisions=(), corrections=(), summary="The module is written. Its test is missing."):
    return {"summary": summary, "steps": list(steps), "decisions": list(decisions), "corrections": list(corrections)}


def measure(weekly, age=0, reset=86400):
    now = time.time()
    return {"ts": now - age, "seven_day": {"utilization": weekly, "resetsAt": now + reset, "status": "allowed"}}


def scenario(r=None, quota=None, events=None, **k):
    ev = [{"type": "system", "subtype": "init"}]
    if quota is not None:
        ev.append({"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {"seven_day": measure(quota)["seven_day"]}}})
    ev += events if events is not None else [
        {"type": "result", "subtype": "success", "is_error": False, "result": "", "total_cost_usd": 0.31,
         "structured_output": r if r is not None else answer()}]
    SCENARIO.write_text(json.dumps({"events": ev, **k}), encoding="utf-8")


def calls():
    return [json.loads(line) for line in CALLS.read_text().splitlines()] if CALLS.exists() else []


class Base(unittest.TestCase):
    n = 0

    def setUp(self):
        Base.n += 1
        self.id, self.dir = f"expl-{Base.n}", TMP / f"expl-{Base.n}"
        (self.dir / "docs").mkdir(parents=True)
        (self.dir / "TRACKING.md").write_text(TRACKING, encoding="utf-8")
        self.p = self.project(self.id, self.dir)
        for f in (ag.QUOTA, x.AUTO, x.CHECKS, CALLS):
            f.unlink(missing_ok=True)

    def project(self, pid, *folders, activity=None):
        p = pm.Project(pid)
        p.meta = {"id": pid, "name": pid, "status": "active", "progress": "0", "paths": "; ".join(map(str, folders)),
                  "last_activity": activity or pm.today()}
        p.sections = {"goal": "Testing", "state": "- Module uart_rx not started\n- Second line",
                      "steps": "- [ ] Review the final report @me\n- [x] Install the toolchain",
                      "blockers": "- Board missing"}
        p.save()
        return p

    def explore(self, *a, **k):
        scenario(answer(*a, **k))
        return x.run(self.id)

    def opened(self):
        self.p.load()
        return [e["raw"] for e in pm_tracking.steps(self.p) if not e["done"]]


class Vetting(Base):
    def test_valid_ones_kept(self):
        e = self.explore([step()], [decision()], [
            {"section": "Current state", "old": "- Module uart_rx not started", "new": "- Module uart_rx written",
             "reason": "The tracking only asks for the test now.", "source": SRC}])
        self.assertEqual((e["state"], e["message"], e["cost"], e["discarded"]), ("done", "", 0.31, 0))
        self.assertEqual([i["kind"] for i in e["items"]], ["step", "decision", "correction"])
        self.assertTrue(all(i["status"] == "proposed" and len(i["id"]) == 8 for i in e["items"]))
        self.assertEqual(e["items"][0]["source"]["file"], "TRACKING.md")
        self.assertEqual(x.read(self.id)["summary"], "The module is written. Its test is missing.")
        self.assertEqual(self.opened(), ["Review the final report @me"])          # nothing enters the card alone

    def test_json_in_the_text(self):
        scenario(events=[{"type": "result", "subtype": "success", "is_error": False,
                          "result": "Here:\n```json\n" + json.dumps(answer([step()])) + "\n```"}])
        self.assertEqual(len(x.run(self.id)["items"]), 1)

    def test_false_quotes(self):
        outside = TMP / f"secret-{self.id}.md"
        outside.write_text(TRACKING, encoding="utf-8")
        (self.dir / "link.md").symlink_to(outside)
        (self.dir / "link").symlink_to(TMP)
        (self.dir / ".env").write_text(TRACKING, encoding="utf-8")
        bad = [{"file": "TRACKING.md", "excerpt": "This passage is entirely made up"},
               {"file": "TRACKING.md", "excerpt": "the"}, {"file": "TRACKING.md", "excerpt": ""},
               {"file": "TRACKING.md", "excerpt": "**__** `` **"},
               *({**SRC, "file": f} for f in (
                   "MISSING.md", "", ".", "\0", ".env", f"../{outside.name}", f"docs/../../{outside.name}", str(outside),
                   "link.md", f"link/{outside.name}")), None, "TRACKING.md", {"file": 3, "excerpt": []}]
        for s in bad:
            self.assertIsNone(x.check_source(self.p, s), s)
        e = self.explore([step(f"A completely different task {i}", source=s) for i, s in enumerate(bad)])
        self.assertEqual((e["state"], e["items"], e["discarded"]), ("done", [], len(bad)))

    def test_accepted_paths(self):
        (self.dir / "docs" / "plan.md").write_text(TRACKING, encoding="utf-8")
        for f, expected in (("docs/plan.md", "docs/plan.md"), ("./TRACKING.md", "TRACKING.md"), ("TRACKING.md:3", "TRACKING.md"),
                            (str(self.dir / "docs/plan.md"), "docs/plan.md")):
            self.assertEqual(x.check_source(self.p, {**SRC, "file": f})["file"], expected)

    def test_several_folders(self):
        other = self.dir / "repo-b"
        other.mkdir()
        (other / "TODO.md").write_text("## To do\n- Connect the second antenna\n", encoding="utf-8")
        p = self.project(self.id + "-bis", self.dir / "docs", other)
        s = {"file": "repo-b/TODO.md", "excerpt": "Connect the second antenna"}
        self.assertEqual(x.check_source(p, s)["file"], "repo-b/TODO.md")
        self.assertEqual(x.check_source(p, {**s, "file": "TODO.md"})["file"], "repo-b/TODO.md")
        self.assertIn("repo-b/TODO.md: - Connect the second antenna", x.digest(p))
        a = x.command(x.folders(p), "sonnet")
        self.assertEqual(a[a.index("--add-dir") + 1:a.index("--add-dir") + 3], [str(other), "--permission-mode"])

    def test_duplicates(self):
        e = self.explore([step("Review the final report"), step("Review the final reports !"),
                          step("install the toolchain"), step("Port work item L04 entirely"),
                          step("Port work item L05 entirely"), step("Port work item L04 entirely!")])
        self.assertEqual([i["title"] for i in e["items"]], ["Port work item L04 entirely", "Port work item L05 entirely"])
        self.assertEqual(e["discarded"], 4)

    def test_rejected_never_proposed_again(self):
        e = self.explore([step()], [decision()])
        for i in e["items"]:
            x.decide(self.id, i["id"], "reject")
        e = self.explore([step(), step("Other useful work")], [decision()])
        self.assertEqual([(i["status"], i.get("title")) for i in e["items"] if i["kind"] == "step"],
                         [("rejected", step()["title"]), ("proposed", "Other useful work")])
        self.assertEqual(e["discarded"], 2)
        self.assertIn(f"[rejected] {step()['title']}", calls()[-1]["prompt"])

    def test_keeps_unhandled_proposals(self):
        a = self.explore([step(), step("Other useful work")])
        b = self.explore([step()])                         # proposed again: not lost, not doubled
        self.assertEqual([i["title"] for i in b["items"]], ["Other useful work", step()["title"]])
        x.decide(self.id, a["items"][1]["id"], "accept")   # the other one was still waiting for an answer

    def test_cleaning(self):
        e = self.explore([
            step("- Write\nthe test (complete) @ai @size(M) @wait(board (rev B))", mission="a" * 3000),
            step("Measure on the board", who="wait", wait="board (rev B)"),
            step("Unknown value A", who="robot"), step("Unknown value B", size="XL"), step("@ai @me"),
            "anything"], [decision(options=["Only one"]), decision(options="MIT"), decision(recommendation="GPL")])
        a, b, d = e["items"]
        self.assertEqual((a["title"], len(a["mission"])), ("Write the test (complete)", 2500))
        self.assertEqual(d["recommendation"], "")
        x.decide(self.id, a["id"], "accept")
        x.decide(self.id, b["id"], "accept")
        self.assertEqual(self.opened()[1:], ["Write the test (complete) @ai @size(M)",
                                             "Measure on the board @wait(board rev B) @size(M)"])

    def test_ceilings(self):
        e = self.explore([step(f"Distinct work number {i}") for i in range(9)])
        self.assertEqual((len(e["items"]), e["discarded"]), (8, 1))


class Decisions(Base):
    def test_a_proposed_check_enters_the_card_when_kept(self):
        e = self.explore([step(check=f"{Path(sys.executable).name} -m unittest -q"),
                          step("Write the doc of the receiver module", check="no-such-program --run")])
        a, b = e["items"][0], e["items"][1]
        self.assertTrue(a["check"].endswith("-m unittest -q"))
        self.assertEqual(b["check"], "")                                   # its program does not exist
        x.decide(self.id, a["id"], "accept")
        self.assertIn(f"@check({a['check']})", self.opened()[-1])

    def test_accept_a_step(self):
        i = self.explore([step()])["items"][0]
        x.decide(self.id, i["id"], "accept")
        self.assertEqual(self.opened(), ["Review the final report @me", f"{i['title']} @ai @size(M)"])
        self.assertEqual(x.accepted_step(self.id, i["title"])["mission"], i["mission"])
        self.assertEqual(x.accepted_step(self.id, f"{i['title']} @ai @size(M)")["id"], i["id"])
        self.assertIsNone(x.accepted_step(self.id, "Other"))
        for iid, choice in ((i["id"], "accept"), (i["id"], "reject"), ("ffffffff", "accept"), (i["id"], "throw")):
            with self.assertRaises(ag.Refused):
                x.decide(self.id, iid, choice)
        self.assertEqual(len(self.opened()), 2)

    def correct(self, old, new, section="Next steps"):
        e = self.explore(corrections=[{"section": section, "old": old, "new": new, "reason": "r", "source": SRC}])
        return next((i for i in e["items"] if i["status"] == "proposed"), None)

    def test_corrections(self):
        i = self.correct("- Module uart_rx not started", "- Module uart_rx written", "Current state")
        x.decide(self.id, i["id"], "accept")
        x.decide(self.id, self.correct("Second line", "", "Current state")["id"], "accept")       # without the bullet
        self.p.load()
        self.assertEqual(self.p.sections["state"], "- Module uart_rx written")
        i = self.correct("- [ ] Review the final report @me", "Review the final report and the appendix")
        x.decide(self.id, i["id"], "accept")
        self.assertEqual(self.opened(), ["Review the final report and the appendix @me"])       # marker kept
        i = self.correct("- [ ] Review the final report and the appendix @me", "")
        x.decide(self.id, i["id"], "accept")
        self.assertIn("- [x] Review the final report and the appendix @me", pm.step_lines(pm.Project(self.id)))

    def test_correction_section_injection(self):
        i = self.correct("- Board missing", "## ## Goal\n- [ ] trap", "Blockers / open questions")
        x.decide(self.id, i["id"], "accept")
        self.p.load()
        self.assertEqual(self.p.sections["goal"], "Testing")
        self.assertTrue(self.p.sections["blockers"].startswith("- Goal"))

    def test_correction_line_changed(self):
        i = self.correct("- [ ] Review the final report @me", "")
        pm.set_step(self.p, "Review the final report @me", True)
        before = self.p.card.read_text(encoding="utf-8")
        with self.assertRaisesRegex(ag.Refused, "changed"):
            x.decide(self.id, i["id"], "accept")
        self.assertEqual(self.p.card.read_text(encoding="utf-8"), before)
        self.assertEqual(x.read(self.id)["items"][0]["status"], "proposed")        # can still be rejected

    def test_correction_line_missing_or_double(self):
        self.assertIsNone(self.correct("- Made-up line", "x", "Current state"))
        self.assertIsNone(self.correct("- [x] Install the toolchain", "x"))
        self.p.sections["state"] = "- Same\n- Same"
        self.p.save()
        self.assertIsNone(self.correct("- Same", "x", "Current state"))

    def test_answer(self):
        pm.add_step(self.p, "Which licence for the repository @me @size(S)")
        i = self.explore(decisions=[decision()])["items"][0]
        with self.assertRaises(ag.Refused):
            x.decide(self.id, i["id"], "accept")
        with self.assertRaises(ag.Refused):
            x.answer(self.id, i["id"], "  ")
        x.answer(self.id, i["id"], "Apache-2.0")
        ev = self.p.timeline()[-1]
        self.assertEqual((ev["type"], ev["text"]), ("DECISION", "Which licence for the repository? → Apache-2.0"))
        d = json.loads((pm.STATE / "decisions" / f"{self.id}.json").read_text(encoding="utf-8"))
        self.assertEqual([(y["question"], y["choice"]) for y in d], [("Which licence for the repository?", "Apache-2.0")])
        self.assertEqual(self.opened(), ["Review the final report @me"])          # the @me step is ticked
        i = x.read(self.id)["items"][0]
        self.assertEqual((i["status"], i["choice"]), ("decided", "Apache-2.0"))
        with self.assertRaises(ag.Refused):
            x.answer(self.id, i["id"], "MIT")
        self.assertIn("-> Apache-2.0", x.digest(self.p))

    def test_steps_never_lost(self):
        before = self.opened()
        e = self.explore([step()], [decision()])
        for i in e["items"]:
            x.decide(self.id, i["id"], "reject")
        self.explore([step("Yet another thing")])
        scenario(events=[], code=1)
        x.run(self.id)
        self.assertEqual(self.opened(), before)


class Call(Base):
    def test_command_line(self):
        self.explore()
        a = calls()[-1]
        args = a["args"]
        self.assertEqual((a["cwd"], a["internal"], args[0]), (str(self.dir), "1", "-p"))
        self.assertEqual(args[args.index("--tools") + 1], "Read,Grep,Glob")
        self.assertEqual(args[args.index("--allowedTools") + 1:][:4], ["Read", "Grep", "Glob", "--permission-mode"])
        self.assertEqual(json.loads(args[args.index("--json-schema") + 1]), x.schema())
        self.assertNotIn("uart_rx", " ".join(args))                                 # the folder stays invisible in `ps`
        self.assertIn("TRACKING.md: - Write the **test bench**", a["prompt"])
        self.assertNotIn("Nothing to see here", a["prompt"])
        self.assertNotIn("Something already finished", a["prompt"])

    def test_readable_failures(self):
        self.explore([step()])
        end = {"type": "result", "is_error": True, "total_cost_usd": 1.02}
        for k, expected in (
                ({"events": [{**end, "subtype": "success", "result": "API Error: EAI_AGAIN"}], "code": 1}, "network"),
                ({"events": [{**end, "subtype": "error_max_budget_usd"}], "code": 1}, "Ceiling of 1 $"),
                ({"events": [{**end, "is_error": False, "subtype": "success", "result": "{not json}"}]}, "Unreadable"),
                ({"events": [], "code": 1, "stderr": "boom"}, "boom")):
            scenario(**k)
            e = x.run(self.id)
            self.assertEqual(e["state"], "failed")
            self.assertIn(expected, e["message"])
            self.assertEqual([i["status"] for i in e["items"]], ["proposed"])        # a failure destroys nothing
        with mock.patch.object(pm, "online", return_value=False):
            n = len(calls())
            self.assertIn("network", x.run(self.id)["message"])
            self.assertEqual(len(calls()), n)

    def test_timeout(self):
        scenario(events=[], sleep=30)
        start = time.time()
        with mock.patch.object(x, "TIMEOUT", 1):
            self.assertIn("No answer", x.run(self.id)["message"])
        self.assertLess(time.time() - start, 10)

    def test_quota_measured(self):
        scenario(answer(), quota=0.42)
        x.run(self.id)
        self.assertEqual(json.loads(ag.QUOTA.read_text())["seven_day"]["utilization"], 0.42)

    def test_running(self):
        with mock.patch.object(subprocess, "Popen", return_value=mock.Mock(pid=2 ** 22 + 1)):
            x.launch(self.p)
        e = x.read(self.id)
        self.assertEqual((e["state"], "restart" in e["message"]), ("failed", True))      # dead process
        alive = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "pm.py"], cwd=str(TMP))
        try:
            time.sleep(0.3)
            with mock.patch.object(subprocess, "Popen", return_value=mock.Mock(pid=alive.pid)):
                x.launch(self.p)
                self.assertEqual(x.read(self.id)["state"], "running")
                with self.assertRaisesRegex(ag.Refused, "already running"):
                    x.launch(self.p)
        finally:
            alive.kill()
            alive.wait()
        with self.assertRaises(ag.Refused):
            x.launch(self.project(self.id + "-empty", TMP / "absent"))
        self.assertEqual(x.read("never-seen"), {"items": []})
        with self.assertRaises(ag.Refused):
            x.read("../config")

    def test_launch_for_real(self):
        scenario(answer([step()]))
        x.launch(self.p)
        limit = time.time() + 15
        while x.read(self.id)["state"] == "running" and time.time() < limit:
            time.sleep(0.05)
        e = x.read(self.id)
        self.assertEqual((e["state"], len(e["items"])), ("done", 1), e.get("message"))


class Pass(Base):
    """Automatic pass: four projects that moved, at three in the morning."""

    def setUp(self):
        super().setUp()
        self.ps = [self.p]
        for n in "bcd":
            d = self.dir / n
            d.mkdir()
            self.ps.append(self.project(f"{self.id}-{n}", d))
        self.ps[3].meta["priority"] = "1"
        self.ps[3].save()
        night = pm.now().replace(hour=3, minute=0)
        for name, val in (("all_projects", lambda: [pm.Project(p.id) for p in self.ps]), ("now", lambda: night)):
            m = mock.patch.object(pm, name, val)
            m.start()
            self.addCleanup(m.stop)

    def done_today(self):
        return pm.jload(x.AUTO, {}).get("explore") == pm.today()

    def test_three_at_most_highest_priority_first(self):
        pm.jsave(ag.QUOTA, measure(0.10))
        pm.jsave(x.AUTO, {"review": 12})
        scenario(quota=0.12)
        done = x.auto()
        self.assertEqual((len(done), done[0]), (3, f"{self.id}-d"))
        self.assertEqual(pm.jload(x.AUTO, {}), {"review": 12, "explore": pm.today()})
        self.assertEqual(x.auto(), [])                                              # once a day

    def test_quota_reached(self):
        pm.jsave(ag.QUOTA, measure(0.70))
        scenario()
        self.assertEqual((x.auto(), calls(), self.done_today()), ([], [], True))

    def test_old_but_reached_quota(self):
        pm.jsave(ag.QUOTA, measure(0.95, age=30 * 3600))
        self.assertEqual((x.quota_state(), x.auto()), ("full", []))

    def test_quota_reached_on_the_way(self):
        pm.jsave(ag.QUOTA, measure(0.10))
        scenario(quota=0.71)
        self.assertEqual(len(x.auto()), 1)

    def test_unknown_quota_a_single_project(self):
        for q in (None, measure(0.10, age=30 * 3600), measure(0.95, reset=-60)):
            for f in (x.AUTO, ag.QUOTA, *x.PROPOSALS.glob("*.json")):
                f.unlink(missing_ok=True)
            if q:
                pm.jsave(ag.QUOTA, q)
            scenario()                                                              # the measure stays unknown
            self.assertEqual((len(x.auto()), self.done_today()), (1, True), q)

    def test_unknown_quota_then_refreshed(self):
        scenario(quota=0.10)
        self.assertEqual(len(x.auto()), 3)

    def test_only_what_moved(self):
        yesterday, old = (dt.date.today() - dt.timedelta(days=n) for n in (1, 45))
        for p, day in zip(self.ps, (yesterday, yesterday, old, yesterday)):
            p.update(last_activity=day.isoformat())
        self.ps[3].update(status="paused")
        x.PROPOSALS.mkdir(parents=True, exist_ok=True)
        pm.jsave(x.PROPOSALS / f"{self.ps[0].id}.json", {"state": "done", "end": time.time(), "items": []})
        self.assertEqual([p.id for p in x.to_explore()], [self.ps[1].id])
        pm.jsave(x.PROPOSALS / f"{self.ps[0].id}.json", {
            "state": "failed", "message": x.OFFLINE, "end": time.time(), "items": []})
        self.assertEqual(len(x.to_explore()), 2)                                    # a network outage explores nothing

    def test_busy_offline_too_early(self):
        scenario()
        with mock.patch.object(pm, "sessions", return_value={p.id: {"s": {}} for p in self.ps}):
            self.assertEqual((x.auto(), self.done_today()), ([], False))
        with mock.patch.object(pm, "online", return_value=False):
            self.assertEqual((x.auto(), self.done_today()), ([], False))
        with mock.patch.object(pm, "now", return_value=pm.now().replace(hour=1)):
            self.assertEqual((x.auto(), self.done_today()), ([], False))
        with mock.patch.object(ag, "all_runs", return_value=[{"project": self.ps[3].id, "status": "running"}]):
            self.assertNotIn(self.ps[3].id, x.auto())

    def test_nothing_to_explore(self):
        with mock.patch.object(pm, "all_projects", return_value=[]):
            self.assertEqual((x.auto(), self.done_today()), ([], True))

    def test_check_runs_even_when_every_project_is_busy(self):
        pm.emit("summary_done", self.ps[0].id)
        scenario({"corrections": []})
        with mock.patch.object(pm, "sessions", return_value={p.id: {"s": {}} for p in self.ps}):
            self.assertEqual(x.auto(), [])                                          # nothing explored…
            self.assertEqual(len(calls()), 1)                                       # …but the changed card is checked
            self.assertIn(self.ps[0].id, pm.jload(x.CHECKS, {})["projects"])
            x.auto()
        self.assertEqual(len(calls()), 1)                                           # once a day


class Check(Base):
    """Check of a card: only the lines the files contradict, nothing written without the user."""
    STATUS = {"file": "docs/STATUS.md", "excerpt": "The uart_rx module is written and simulated"}

    def setUp(self):
        super().setUp()
        (self.dir / "docs" / "STATUS.md").write_text("# Status\nThe uart_rx module is written and simulated.\n",
                                                     encoding="utf-8")

    def correction(self, **k):
        return {"section": pm.word("section", "state"), "old": "- Module uart_rx not started",
                "new": "Module uart_rx written and simulated", "reason": "The status says so.", "source": self.STATUS, **k}

    def test_proposes_a_correction_and_nothing_else(self):
        scenario({"corrections": [self.correction(), self.correction(old="- A line that is not in the card")]})
        r = x.check(self.id)
        self.assertEqual((r["proposed"], r["message"]), (1, ""))
        e = x.read(self.id)
        self.assertEqual([(i["kind"], i["old"]) for i in e["items"]], [("correction", "- Module uart_rx not started")])
        self.assertNotIn("state", {k for k, v in e.items() if v})                   # the exploration's state is untouched
        self.p.load()
        self.assertIn("not started", self.p.sections["state"])                     # the card waits for the user
        c = calls()[-1]
        self.assertIn("Module uart_rx not started", c["prompt"])
        self.assertIn("Review the final report", c["prompt"])
        self.assertEqual(c["args"][c["args"].index("--max-budget-usd") + 1], "0.3")
        self.assertIn("contradictions", c["args"][c["args"].index("--system-prompt") + 1])
        x.check(self.id)
        self.assertEqual(len(x.read(self.id)["items"]), 1)                          # not proposed twice
        x.decide(self.id, e["items"][0]["id"], "accept")
        self.p.load()
        self.assertIn("written and simulated", self.p.sections["state"])

    def test_which_cards(self):
        self.assertNotIn(self.id, [p.id for p in x.to_check()])                    # the card did not change
        pm.emit("summary_done", self.id)
        pm.emit("report", self.id)
        self.assertIn(self.id, [p.id for p in x.to_check()])
        scenario({"corrections": []})
        x.check(self.id)
        self.assertNotIn(self.id, [p.id for p in x.to_check()])                    # checked since
        c = pm.jload(x.CHECKS, {})
        c["projects"][self.id]["ts"] -= 5                                           # events are dated to the second
        pm.jsave(x.CHECKS, c)
        pm.emit("report", self.id)
        self.assertIn(self.id, [p.id for p in x.to_check()])
        self.explore()
        self.assertNotIn(self.id, [p.id for p in x.to_check()])                    # explored since

    def test_offline_is_not_a_check(self):
        pm.emit("summary_done", self.id)
        with mock.patch.object(pm, "online", return_value=False):
            self.assertTrue(x.halted(x.check(self.id)["message"]))
        self.assertIn(self.id, [p.id for p in x.to_check()])


class Terminal(Base):
    def cli(self, *a):
        with contextlib.redirect_stdout(io.StringIO()) as s, mock.patch("signal.signal"):
            x.cli("explore", list(a))
        return s.getvalue()

    def test_commands(self):
        scenario(answer([step(), step("Other useful work")], [decision()]))
        out = self.cli(self.id)
        a, b, d = x.read(self.id)["items"]
        for s in (a["id"], a["title"], "* MIT", "source: TRACKING.md", "Its test is missing"):
            self.assertIn(s, out)
        n = len(calls())
        self.assertIn(b["id"], self.cli(self.id, "--show"))
        self.assertIn("accepted", self.cli(self.id, "--accept", a["id"]))
        self.assertIn("rejected", self.cli(self.id, "--reject", b["id"]))
        self.assertIn("-> MIT", self.cli(self.id, "--decide", d["id"], "MIT"))
        self.assertIn("No proposal", self.cli(self.id, "--voir"))                  # French option names still work
        self.assertEqual(len(calls()), n)
        for wrong in ((self.id, "--accept", "ffffffff"), ()):
            with self.assertRaises(SystemExit) as e:
                self.cli(*wrong)
            self.assertIn("⚠", str(e.exception.code))

    def test_all_respects_the_quota(self):
        pm.jsave(ag.QUOTA, measure(0.10))
        scenario(quota=0.80)
        two = [self.p, self.project(self.id + "-b", self.dir / "docs")]
        with mock.patch.object(pm, "all_projects", return_value=two):
            self.assertIn("1 project(s) explored out of 2. Stopped beyond 70%", self.cli("--all"))

class Plans(Base):
    """The exploration is the project's plan: it folds the agents' notes, then the user settles it in one gesture."""
    MERGE, TMPDIR, PROFILE = ("Relire puis fusionner la branche feat-x", "Supprimer le dossier tmp/figures à la main",
                              "Choisir le profil generic ou embedded pour les fiches")

    def run_with_notes(self, rid, end, *texts):
        (ag.RUNS / rid).mkdir(parents=True, exist_ok=True)
        ag.save_run({"id": rid, "project": self.id, "name": self.id, "status": "done", "mission": "m", "steps": [],
                     "created": end - 60, "start": end - 60, "end": end, "turns": 1, "cost": 0, "folder": str(self.dir),
                     "worktree": False, "sid": rid, "for_you": [{"text": s, "done": False} for s in texts]})

    def test_notes_folded_into_the_plan(self):
        now = time.time()
        self.run_with_notes(f"20261201-100000-{Base.n:04x}", now - 3600, self.MERGE, self.TMPDIR)
        self.run_with_notes(f"20261202-100000-{Base.n:04x}", now, self.PROFILE, self.MERGE)      # most recent: A1, A2
        given = x.notes(self.id)
        self.assertEqual([(n["label"], n["text"], len(n["at"])) for n in given],
                         [("A1", self.PROFILE, 1), ("A2", self.MERGE, 2), ("A3", self.TMPDIR, 1)])
        merge = step("Relire et fusionner la branche feat-x", who="me", notes=["A2"],
                     source={"file": "a2", "excerpt": "fusionner la branche feat-x"})
        choose = decision(question="Quel profil pour les fiches ?", options=["generic", "embedded"],
                          notes=["A1"], source={"file": "A1", "excerpt": "invented excerpt, not in the note"})
        scenario({**answer([merge], [decision(notes=["A1"]), choose]), "dropped_notes": [{"note": "A9", "reason": "?"}]})
        e = x.run(self.id)
        self.assertIn("\nA3: " + self.TMPDIR, calls()[-1]["prompt"])
        m, d = e["items"]                          # the decision quoting a false excerpt of a note is thrown away
        self.assertEqual((m["source"]["note"], m["notes"]), (True, [self.MERGE]))
        self.assertEqual((d["notes"], d["summary"], d["details"]), ([self.PROFILE], "", ""))
        self.assertEqual(e["absorbed"], 2)
        left = [(r["id"][:8], a["text"]) for r in ag.all_runs() if r["project"] == self.id
                for a in r["for_you"] if not a["done"]]
        self.assertEqual(left, [("20261201", self.TMPDIR)])                    # not covered: still shown
        scenario({**answer(), "dropped_notes": [{"note": "A1", "reason": "Already removed."}]})
        e = x.run(self.id)
        self.assertEqual((e["absorbed"], e["dropped"]), (1, [{"text": self.TMPDIR, "why": "Already removed."}]))
        self.assertEqual(x.notes(self.id), [])

    def test_plain_words_and_details(self):
        e = self.explore([], [decision(summary="Le dépôt devient public : il lui faut une licence.",
                                       details="MIT est la plus courte ; Apache-2.0 protège des brevets.")])
        j = pm_today.today()
        dec = next(i for i in j["for_you"] if i["kind"] == "decision" and i["project"] == self.id)
        self.assertEqual(dec["detail"], "Le dépôt devient public : il lui faut une licence.")
        self.assertEqual(dec["details"], "MIT est la plus courte ; Apache-2.0 protège des brevets. Blocks the publication.")
        self.assertEqual(j["plans"][self.id]["summary"], e["summary"])

    def test_approve_in_one_gesture(self):
        self.p.sections["steps"] += "\n- [ ] Clean the build folder @ai @size(S)"
        self.p.save()
        e = self.explore([step(), step("Measure on the board", who="me"),
                          step("Write a useless page", source={"file": "TRACKING.md", "excerpt": "Nothing to see here"})],
                         [decision()])
        a, me, useless, dec = e["items"]
        plan = {"project": self.id, "keep": ["Clean the build folder @ai @size(S)", a["id"], me["id"]]}
        with self.assertRaises(ag.Refused):                                    # every question gets an answer first
            pm_ui.do_plan(plan)
        with mock.patch.object(ag, "launch", return_value={"id": "r1", "status": "queued"}) as launch:
            out = pm_ui.do_plan({**plan, "answers": {dec["id"]: "MIT"}, "model": "sonnet"})
        self.assertEqual(out, {"decided": 1, "tasks": 2, "id": "r1", "queued": True})
        (p, mission, steps, model, *_), k = launch.call_args
        self.assertEqual(steps, ["Clean the build folder @ai @size(S)",
                                 "Write the test bench of the uart_rx module @ai @size(M)"])
        self.assertIn("- Which licence for the repository? → MIT", mission)
        self.assertEqual(model, "sonnet")
        self.assertIn("Read src/uart_rx.v then write the test.", k["details"])
        self.assertEqual({i["id"]: i["status"] for i in x.read(self.id)["items"]},
                         {a["id"]: "accepted", me["id"]: "accepted", useless["id"]: "rejected", dec["id"]: "decided"})
        self.assertIn("Measure on the board @me @size(M)", self.opened())

    def test_later_and_nothing_to_launch(self):
        e = self.explore([], [decision()])
        with mock.patch.object(ag, "launch") as launch:
            out = pm_ui.do_plan({"project": self.id, "answers": {e["items"][0]["id"]: ""}})
        launch.assert_not_called()
        self.assertEqual(out["tasks"], 0)
        self.assertTrue(any(s.startswith("Which licence for the repository? @wait") for s in self.opened()))


if __name__ == "__main__":
    unittest.main()
