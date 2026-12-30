"""Tracking: typed steps, measures, reports, scan, queue, "Today". No real AI call.

    python3 -m unittest discover tests
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import TMP, ag, finished, pm, pm_ui  # noqa: E402

import pm_today  # noqa: E402
import pm_tracking  # noqa: E402

N = iter(range(1000))


def quiet(f, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()) as s:
        f(*a, **k)
    return s.getvalue()


def project(steps=(), **meta):
    pid = f"p{next(N)}"
    (TMP / pid).mkdir()
    quiet(pm.main, ["new", pid, f"Project {pid}", pid])
    p = pm.Project(pid)
    p.meta.update(meta)
    p.sections["steps"] = "\n".join(f"- [ ] {e}" for e in steps)
    p.save()
    return p


def events(typ, pid):
    return [e for e in pm.read_events() if e["type"] == typ and e.get("project") == pid]


def write_transcript(*messages):
    f = TMP / f"transcript{next(N)}.jsonl"
    f.write_text("\n".join(json.dumps(m) for m in messages), encoding="utf-8")
    return str(f)


def ask(s, ts=None):
    return {"type": "user", "timestamp": ts or pm.now().isoformat(), "message": {"role": "user", "content": s}}


def writes(path):
    return {"type": "assistant", "timestamp": pm.now().isoformat(), "message": {"role": "assistant", "content": [
        {"type": "tool_use", "name": "Write", "input": {"file_path": str(path)}}]}}


class Steps(unittest.TestCase):
    def test_markers(self):
        e = pm_tracking.parse("Measure (board) @wait(dev board) @size(m) @due(2027-01-15)")
        self.assertEqual((e["title"], e["who"], e["wait"], e["size"], e["due"]),
                         ("Measure (board)", "wait", "dev board", "M", "2027-01-15"))
        for s in ("write to a@ai", "done @due(tomorrow)", "see @other"):
            self.assertEqual(pm_tracking.parse(s)["title"], s)
        self.assertEqual(pm_tracking.parse(pm_tracking.compose("X", "wait", "S", "a (b) c"))["wait"], "a b c")

    def test_french_markers_are_read(self):
        e = pm_tracking.parse("Mesurer @attente(carte) @taille(S) @pour(2027-01-15)")
        self.assertEqual((e["title"], e["who"], e["wait"], e["size"], e["due"]), ("Mesurer", "wait", "carte", "S", "2027-01-15"))
        self.assertEqual(pm_tracking.parse("Relire @toi")["who"], "me")
        self.assertEqual(pm_tracking.parse("Compiler @ia")["who"], "ai")

    def test_retype_keeps_the_text_and_the_tick(self):
        p = project(["Review the plan"])
        self.assertTrue(pm.retype(p, "Review the plan", who="me", size="S"))
        self.assertTrue(pm.set_step(p, "Review the plan @me @size(S)", True))
        self.assertTrue(pm.retype(p, "Review the plan @me @size(S)", who=""))
        self.assertEqual(pm.step_lines(p), ["- [x] Review the plan @size(S)"])

    def test_report_ticks_blockers_and_duplicates(self):
        p = project(["Item A @ai", "Item B"])
        quiet(pm.main, ["report", p.id, "Item A done", "--done", "item a", "--step", "Item B", "--step", "Item C @me",
                        "--blocker", "board missing", "--state", "A is done"])
        p.load()
        self.assertEqual(pm.step_lines(p), ["- [x] Item A @ai", "- [ ] Item B", "- [ ] Item C @me"])
        self.assertIn("board missing", p.sections["blockers"])
        quiet(pm.main, ["report", p.id, "Board received", "--unblock", "board", "--stale", "A is done"])
        p.load()
        self.assertNotIn("board", p.sections["blockers"])
        self.assertNotIn("A is done", p.sections["state"])

    def test_report_accepts_french_options(self):
        p = project(["Lot A"])
        quiet(pm.main, ["report", p.id, "fait", "--fait", "lot a", "--jalon", "v1"])
        self.assertEqual(pm.step_lines(pm.Project(p.id)), ["- [x] Lot A"])
        self.assertEqual(p.timeline()[-1]["type"], "MILESTONE")

    def test_undo(self):
        p = project(["One step"])
        pm.add_step(p, "Another")
        self.assertTrue(p.undo())
        self.assertEqual(pm.step_lines(p), ["- [ ] One step"])


class Measures(unittest.TestCase):
    def measure(self, txt, spec, name="TRACKING.md"):
        p = project()
        (TMP / p.id / name).write_text(txt, encoding="utf-8")
        p.meta["tracking"] = f"{name}{spec}"
        return pm_tracking.measure(p)

    def test_table(self):
        m = self.measure("# T\n| Item | Status |\n|---|---|\n| L01 | **done**: ok |\n| L02, L03 | closed |\n| L04 | ⏳ **Not done** |\n"
                         "| L05 | done for A, but B remaining |\n| L06 | 🟡 Running — S1 ✅ |\n",
                         r" | table | column=Status | ids=L\d\d | total=10 | extra=L09")
        self.assertEqual((m["done"], m["total"], m["partial"], m["pct"]), (4, 10, 1, 40))
        self.assertIn("L04", " ".join(m["left"]))

    def test_french_table_spec(self):
        m = self.measure("| Lot | État |\n|---|---|\n| L01 | **terminé** |\n| L02 | ⏳ Non fait |\n",
                         r" | tableau | colonne=État | ids=L\d\d | plus=L09")
        self.assertEqual((m["done"], m["total"]), (2, 3))

    def test_numbers_checkboxes_keys(self):
        m = self.measure("## P\n| J | N | D |\n|---|---|---|\n| M0 | 6 | 6 |\n| M4 | 7 | 5 (of which 1) |\n| Total | 13 | 11 |\n## Q\n",
                         "#P | numbers | done=D | total=N")
        self.assertEqual((m["done"], m["total"]), (11, 13))
        m = self.measure("| S | P |\n|---|---|\n| 1 | 3/6 delivered |\n| 2 | 4/4 |\n", " | numbers | ratio=P")
        self.assertEqual((m["done"], m["total"]), (7, 10))
        m = self.measure("## A\n- [x] one\n- [ ] two\n## B\n- [x] three\n", "#A | checkboxes")
        self.assertEqual((m["done"], m["total"], m["left"]), (1, 2, ["two"]))
        m = self.measure("\ufeffT,Done\nRIB,TRUE\nCPAM,FALSE\n", " | keys | column=Done", "c.csv")
        self.assertEqual((m["done"], m["total"]), (1, 2))
        m = self.measure("s:\n  epic-1: done\n  1-1-a: done # ok\n  1-2-b: backlog\n", r" | keys | ids=\d+-\d+-", "s.yaml")
        self.assertEqual((m["done"], m["total"]), (1, 2))

    def test_numbered_tables_and_partial(self):
        t = "| # | Status |\n|---|---|\n| 1 | {} |\n| 2 | {} |\n\n"
        m = self.measure(t.format("done", "✅") + t.format("to do", "Closed for X, remaining Y"), " | table")
        self.assertEqual((m["done"], m["total"], m["partial"]), (2, 4, 1))
        m = self.measure("- [x] a\n- [ ] b\n```\n- [ ] example\n```\n", " | checkboxes")
        self.assertEqual((m["done"], m["total"]), (1, 2))

    def test_source_outside_the_project(self):
        (TMP / "secret.md").write_text("- [ ] secret\n")
        p = project(tracking="../secret.md | checkboxes")
        self.assertIn("not found", pm_tracking.measure(p)["error"])

    def test_missing_or_unreadable_source(self):
        p = project(progress="42", tracking="MISSING.md | checkboxes")
        self.assertIn("not found", pm_tracking.measure(p)["error"])
        self.assertEqual(p.progress(), 42)
        self.assertIn("error", self.measure("nothing", " | table"))

    def test_measured_progress_cannot_be_changed(self):
        p = project()
        (TMP / p.id / "S.md").write_text("- [x] a\n- [ ] b\n", encoding="utf-8")
        p.update(tracking="S.md | checkboxes")
        self.assertEqual(p.progress(), 50)
        pm.apply_summary(p, {"report": "x", "progress": 99}, dict(p.sections))
        self.assertEqual(pm.Project(p.id).progress(), 50)
        with self.assertRaises(SystemExit):
            pm.main(["set", p.id, "progress", "90"])
        with self.assertRaises(ag.Refused):
            pm_ui.do_card({"project": p.id, "field": "progress", "value": "90"})


class Reports(unittest.TestCase):
    def summarize(self, p, answer, error="", **pending):
        pm.add_pending(p, commits=[{"repo": "r", "hash": f"h{next(N)}", "date": "d", "msg": "m"}], session=1, **pending)
        with mock.patch.object(pm, "llm", return_value=(answer and json.dumps(answer), error, 1200)) as m:
            pm._summarize(p.id)
        return m

    def test_no_open_step_lost(self):
        steps = [f"Step number {i} to finish @ai" for i in range(8)]
        p = project(steps)
        self.summarize(p, {"report": "done", "done": ["Step number 3 to finish"], "new": ["Settle the contract @me"],
                           "next_steps": ["- [ ] alone"]})
        e = pm_tracking.steps(pm.Project(p.id))
        self.assertEqual([x["raw"] for x in e[:8]], steps)
        self.assertEqual([x["done"] for x in e], [i == 3 for i in range(8)] + [False])
        self.assertEqual(e[8]["who"], "me")

    def test_long_card_keeps_every_open_step(self):
        p = project([f"Old work item number {i} with a rather long description of what was done" for i in range(60)])
        p.sections["steps"] = p.sections["steps"].replace("[ ]", "[x]") + "\n- [ ] Very last open step @ai"
        p.save()
        prompt = self.summarize(p, {"report": "x"}).call_args.args[0]
        self.assertIn("Very last open step", prompt)
        self.assertIn("54 older ticked steps not shown", prompt)
        self.assertIn("number 59", prompt)
        self.assertNotIn("number 53 ", prompt)
        self.assertNotIn("full autonomy", prompt)
        p.update(autonomy="full")
        self.assertIn("full autonomy", self.summarize(p, {"report": "x"}).call_args.args[0])

    def test_unquoted_step_becomes_a_correction(self):
        import pm_explore
        p = project(["Merge the branch lot/4-b of the database @me", "Merge the branch lot/4-a of the database @me",
                     "Write the conclusion chapter @me"])
        p.sections["blockers"] = "- Waiting for the GPU driver"
        p.save()
        self.summarize(p, {"report": "x", "done": ["lot 4-b merged into the database branch", "Unrelated thing"],
                           "unblocked": ["The GPU driver is installed"]})
        self.assertFalse(any(e["done"] for e in pm_tracking.steps(pm.Project(p.id))))     # nothing changed alone
        items = pm_explore._state(p.id)["items"]
        self.assertEqual([(i["section"], i["old"]) for i in items],
                         [("steps", "- [ ] Merge the branch lot/4-b of the database @me"),
                          ("blockers", "- Waiting for the GPU driver")])
        self.assertEqual(events("summary_unmatched", p.id)[-1]["done"], ["Unrelated thing"])
        self.assertEqual(len(pm_explore.still_valid(pm.Project(p.id), items, [])), 2)      # no file to check: kept
        self.summarize(p, {"report": "x", "done": ["lot 4-b merged into the database branch"]})
        self.assertEqual(len(pm_explore._state(p.id)["items"]), 2)                         # not proposed twice
        pm_explore.decide(p.id, items[0]["id"], "accept")
        pm_explore.decide(p.id, items[1]["id"], "accept")
        q = pm.Project(p.id)
        self.assertEqual([e["title"] for e in pm_tracking.steps(q) if e["done"]], ["Merge the branch lot/4-b of the database"])
        self.assertNotIn("GPU", q.sections.get("blockers", ""))

    def test_likeness(self):
        self.assertEqual(pm_tracking.likeness("Merge lot 4-a", "Merge lot 4-b"), 0)
        self.assertEqual(pm_tracking.likeness("Run sprint 3 tests", "Run sprint 4 tests"), 0)
        self.assertGreaterEqual(pm_tracking.likeness("Relire et fusionner la branche A6 @toi", "branche A6 relue et fusionnée"), 0.5)

    def test_odd_answers(self):
        p = project(["A"])
        self.summarize(p, {"report": "ok", "done": "A", "new": [None, 3, {"x": 1}], "state": "text", "unblocked": None})
        self.assertEqual(pm.step_lines(pm.Project(p.id)), ["- [ ] A"])

    def test_network_outage_does_not_count(self):
        p = project()
        f = pm.PENDING / f"{p.id}.json"
        for _ in range(6):
            self.summarize(p, None, "API Error: Can't reach the API server (EAI_AGAIN)")
        d = pm.jload(f, {})
        self.assertEqual(d["tries"], 0)
        self.assertLessEqual(d["retry_at"], time.time())
        self.assertTrue(events("summary_failed", p.id)[-1]["network"])
        self.summarize(p, None, "boom")
        d = pm.jload(f, {})
        self.assertEqual((d["tries"], d["error"]), (1, "boom"))
        self.assertGreater(d["retry_at"], time.time())
        self.summarize(p, {"report": "at last"})
        self.assertFalse(f.exists())

    def test_llm_options_and_error(self):
        with mock.patch.object(pm.subprocess, "run", return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                {"type": "result", "result": "hello", "usage": {"input_tokens": 5, "output_tokens": 2}}))) as m:
            self.assertEqual(pm.llm("x", "haiku"), ("hello", "", 7))
        self.assertIn("--safe-mode", m.call_args.args[0])
        out = {"type": "result", "result": "{}", "structured_output": {"ok": True}, "usage": {}}
        with mock.patch.object(pm.subprocess, "run", return_value=SimpleNamespace(returncode=0, stderr="",
                                                                                  stdout=json.dumps(out))) as m:
            self.assertEqual(pm.llm("x", "haiku", pm.json_object(ok={"type": "boolean"}))[0], '{"ok": true}')
        cmd = m.call_args.args[0]
        self.assertEqual(json.loads(cmd[cmd.index("--json-schema") + 1])["required"], ["ok"])
        with mock.patch.object(pm.subprocess, "run", return_value=SimpleNamespace(returncode=1, stderr="outage", stdout="")):
            self.assertEqual(pm.llm("x", "haiku")[:2], (None, "outage"))


class Sessions(unittest.TestCase):
    def file(self, p, name="a.py"):
        f = TMP / p.id / name
        f.write_text(str(time.time()))
        return f

    def test_report_covers_the_session(self):
        p = project()
        pm.session_start(p, sid="s")
        self.file(p)
        quiet(pm.main, ["report", p.id, "All is said"])
        self.assertFalse(pm.session_end(p, transcript="Requests: a || b", sid="s"))
        self.assertFalse((pm.PENDING / f"{p.id}.json").exists())
        self.assertTrue(events("report_covered", p.id))

    def test_work_after_the_report(self):
        p = project()
        pm.session_start(p, sid="s")
        quiet(pm.main, ["report", p.id, "First half"])
        f = self.file(p)
        os.utime(f, (time.time() + 600,) * 2)
        self.assertTrue(pm.session_end(p, sid="s"))

    def test_empty_session(self):
        p = project()
        for tr in (None, "", "Requests: a single question"):
            pm.session_start(p, sid="s")
            self.assertFalse(pm.session_end(p, transcript=tr, sid="s"))

    def test_no_ghost_session(self):
        p = project()
        quiet(pm.scan)
        pm.session_start(p, sid="s")
        self.file(p)
        pm.session_end(p, sid="s")
        n = len(events("session_start", p.id))
        quiet(pm.scan)
        self.assertEqual(len(events("session_start", p.id)), n)
        self.assertFalse(pm.jload(pm.STATE / "scan.json", {})[p.id]["open"])

    def test_scan_duration_never_negative(self):
        p = project()
        quiet(pm.scan)
        st = pm.jload(pm.STATE / "scan.json", {})
        st[p.id]["last_scan"] = time.time() - 9000
        pm.jsave(pm.STATE / "scan.json", st)
        os.utime(self.file(p), (time.time() - 8000,) * 2)
        os.utime(self.file(p, "b.py"), (time.time() - 5000,) * 2)
        quiet(pm.scan)
        quiet(pm.scan)
        self.assertEqual(events("session_end", p.id)[-1]["minutes"], 50)

    def test_activity_goes_to_the_right_project(self):
        here, there = project(), project()
        pm.session_start(here, sid="s")
        tr = write_transcript(ask("do this"), ask("then that"), writes(self.file(there)))
        pm.finish_session(here, tr, "s")
        self.assertFalse((pm.PENDING / f"{here.id}.json").exists())
        d = pm.jload(pm.PENDING / f"{there.id}.json", {})
        self.assertEqual((d["sessions"], len(d["files"])), (1, 1))
        self.assertEqual(d["notes"], [])        # requests made in one project do not go to another
        self.assertNotIn(here.id, pm.sessions())

    def test_work_outside_tools_keeps_its_report(self):
        here, there = project(), project()
        pm.session_start(here, sid="s")
        self.file(here, "result.csv")           # written by a command: invisible in the transcript
        pm.finish_session(here, write_transcript(ask("compute"), writes(self.file(there))), "s")
        self.assertTrue((pm.PENDING / f"{here.id}.json").exists())
        self.assertTrue((pm.PENDING / f"{there.id}.json").exists())

    def test_report_only_covers_its_session(self):
        p = project()
        for s in "ab":
            pm.session_start(p, sid=s)
        self.file(p)
        with mock.patch.dict(os.environ, CLAUDE_CODE_SESSION_ID="a"):
            quiet(pm.main, ["report", p.id, "What A did"])
        self.assertFalse(pm.session_end(p, sid="a"))
        self.assertTrue(pm.session_end(p, sid="b"))

    def test_report_keeps_pending_reports(self):
        p = project()
        pm.add_pending(p, files=["yesterday.py"], n_files=1, session=1)
        pm.session_start(p, sid="s")
        quiet(pm.main, ["report", p.id, "Today"])
        self.assertFalse(pm.session_end(p, sid="s"))
        self.assertEqual(pm.jload(pm.PENDING / f"{p.id}.json", {})["files"], ["yesterday.py"])

    def test_end_of_session_phrase(self):
        for x in ("fin de session", "Fin de session !", "ok fin de session merci", "End of session, thanks",
                  "<ide_opened_file>The user opened a.pdf</ide_opened_file>fin de la session"):
            self.assertTrue(pm.asks_end(x), x)
        for x in ("", "quand je dis fin de session l'agent doit se mettre en terminé et la fiche être mise à jour",
                  "explique la fin de session", "session"):
            self.assertFalse(pm.asks_end(x), x)

    def hook(self, f, **d):
        with mock.patch.object(pm, "hook_input", return_value=d), mock.patch.object(pm, "headless", return_value=False):
            return quiet(f)

    def test_end_of_session_closes_after_the_answer(self):
        p = project()
        cwd = str(TMP / p.id)
        self.hook(pm.hook_prompt, cwd=cwd, session_id="s", prompt="do the work")
        self.assertIn("s", pm.sessions()[p.id])              # opened even without SessionStart (resumed chat)
        self.file(p)
        said = self.hook(pm.hook_prompt, cwd=cwd, session_id="s", prompt="fin de session")
        self.assertIn(f"report {p.id}", said)
        self.assertIn("s", pm.sessions()[p.id])              # the agent answers first
        self.hook(pm.hook_stop, cwd=cwd, session_id="other", transcript_path=write_transcript(ask("hi")))
        self.assertIn("s", pm.sessions()[p.id])              # another session's answer closes nothing
        self.hook(pm.hook_stop, cwd=cwd, session_id="s", transcript_path=write_transcript(ask("fin de session")))
        self.assertNotIn(p.id, pm.sessions())
        self.assertTrue((pm.PENDING / f"{p.id}.json").exists())
        self.hook(pm.hook_stop, cwd=cwd, session_id="s", transcript_path=write_transcript(ask("fin de session")))
        self.assertEqual(len(events("session_end", p.id)), 1)  # once
        self.hook(pm.hook_prompt, cwd=cwd, session_id="s", prompt="one more thing")
        self.assertIn("s", pm.sessions()[p.id])              # the talk goes on: open again

    def test_resumed_session(self):
        p = project()
        pm.session_start(p, sid="s")
        old = [ask(f"question {i}", "2026-01-01T10:00:00Z") for i in range(4)]
        pm.finish_session(p, write_transcript(*old, ask("thanks")), "s")
        self.assertFalse((pm.PENDING / f"{p.id}.json").exists())

    def test_transcript(self):
        ide = "<ide_opened_file>The user opened x</ide_opened_file>fix the test"
        self.assertIn("fix the test", pm.transcript_digest(write_transcript(ask(ide))))
        self.assertEqual(pm.transcript_digest(write_transcript(ask("Below is a conversation log between"))), "")
        self.assertEqual(pm.transcript_digest(None), "")


class Files(unittest.TestCase):
    def test_git_and_ignored_folders(self):
        p = project()
        r = TMP / p.id
        for d in ("repo/data", "data", "scratch-1", "src"):
            (r / d).mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(r / "repo")], check=True)
        (r / "repo/.gitignore").write_text("data/\n")
        for f in ("repo/data/big.csv", "repo/code.py", "data/x.csv", "scratch-1/x.py", "src/y.py"):
            (r / f).write_text("x")
        ch = pm.changed_files(p, 0)
        self.assertEqual({f.split("/", 1)[1] for f in ch.files}, {"repo/.gitignore", "repo/code.py", "src/y.py"})
        self.assertFalse(ch.truncated)

    def test_nested_repository_and_worktree(self):
        p = project()
        r, g = TMP / p.id, lambda d, *a: subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                                        check=True, capture_output=True)
        (r / "inside").mkdir()
        for d in (r, r / "inside"):
            subprocess.run(["git", "init", "-q", str(d)], check=True)
        (r / "a.py").write_text("x")
        g(r, "add", "a.py")
        g(r, "commit", "-qm", "one")
        g(r, "worktree", "add", "-q", ".claude/worktrees/pm-1")
        (r / "inside/b.py").write_text("x")
        (r / ".claude/worktrees/pm-1/new.py").write_text("x")
        (r / "logs").mkdir()
        (r / "logs/x.json").write_text("x")
        self.assertEqual({f.split("/", 1)[1] for f in pm.changed_files(p, 0).files},
                         {"a.py", "inside/b.py", ".claude/worktrees/pm-1/new.py"})


class Queue(unittest.TestCase):
    def test_queue_then_start(self):
        ps = [project(["LONG work @ai"]) for _ in range(3)]
        r = ag.launch_batch([(p, ["LONG work @ai"], []) for p in ps], budget=1)
        self.assertEqual([x["queued"] for x in r["launched"]], [False, False, True])
        j = pm_today.today()
        self.assertEqual([x["status"] for x in j["running"] if x["project"] == ps[2].id], ["queued"])
        time.sleep(1)                           # time for the watcher to be in place
        ag.stop(r["launched"][0]["id"])
        finished(r["launched"][0]["id"])
        limit = time.time() + 10
        while ag.load_run(r["launched"][2]["id"])["status"] == "queued" and time.time() < limit:
            time.sleep(0.1)
        self.assertEqual(ag.load_run(r["launched"][2]["id"])["status"], "running")
        for x in r["launched"][1:]:
            ag.stop(x["id"])
            finished(x["id"])

    def test_one_agent_per_folder(self):
        p = project(["LONG a", "b"])
        a, b = (ag.launch(p, "", [e], queue=True) for e in ("LONG a", "b"))
        self.assertEqual(b["status"], "queued")
        self.assertEqual(ag.stop(b["id"])["status"], "stopped")
        ag.stop(a["id"])
        finished(a["id"])

    def test_for_you(self):
        for title in ("FOR YOU:", "**FOR YOU:**", "## For you", "À TOI :"):
            m, a = ag.split_for_you(f"All is ready.\n\n{title}\n- Review PR 6\n- Plug in the board\n")
            self.assertEqual((m, a), ("All is ready.", ["Review PR 6", "Plug in the board"]))
        self.assertEqual(ag.split_for_you("FOR YOU:\n- nothing")[1], [])
        self.assertEqual(ag.split_for_you("It is for you to see.\n- one")[1], [])

    def test_status_line_in_both_languages(self):
        res = lambda s: [{"type": "result", "result": s, "total_cost_usd": 0}]      # noqa: E731
        self.assertEqual(ag.outcome(res("x\nSTATUS: QUESTION"), 0)[0], "question")
        self.assertEqual(ag.outcome(res("x\nSTATUT: BLOQUÉ"), 0)[0], "blocked")
        self.assertEqual(ag.outcome(res("x\nSTATUS: DONE"), 0)[:2], ("done", "x"))


class Today(unittest.TestCase):
    def test_sorting_the_steps(self):
        p = project(["A @ai", "B @me", "C @wait(board)", "D"])
        j = pm_today.today()
        here = lambda k: [x["title"] for x in j[k] if x["project"] == p.id]      # noqa: E731
        self.assertEqual((here("ready"), here("for_you"), here("check")), (["A"], ["B"], ["D"]))
        self.assertEqual([i["title"] for g in j["waiting"] if g["cause"] == "board" for i in g["items"]], ["C"])
        json.dumps(j)
        self.assertIn("AN AGENT CAN DO IT", quiet(pm.main, ["now"]))

    def test_pr_already_merged(self):
        p = project(["Review and merge PR 6 @me"])
        pm.jsave(pm.STATE / "repos.json", {p.id: [{"name": "r", "path": "/r", "branch": "main", "changes": 40,
                                                  "unpushed": 2, "prs": [], "merged": [5, 6], "checked": 1}]})
        v = [x["title"] for x in pm_today.today()["check"] if x["project"] == p.id]
        self.assertEqual(v, ["PR 6 is already merged", "40 uncommitted files, 2 unpushed commits"])

    def test_pr_references(self):
        names = {"alpha", "beta-2"}
        for text, refs in {
            "Review PR 6": [(None, 6)],
            "Merge PRs 7 and 8 of alpha": [("alpha", 7), ("alpha", 8)],
            "Fusionner les PR 7 puis 8": [(None, 7), (None, 8)],
            "PR #7, #8": [(None, 7), (None, 8)],
            "PR 7, 8 and 9": [(None, 7), (None, 8), (None, 9)],
            "PR 7, 3 files left": [(None, 7)],
            "Merge PR alpha 3 et Beta-2 29": [("alpha", 3), ("beta-2", 29)],
            "PR gamma 3": [],
            "See https://github.com/me/alpha/pull/12": [("alpha", 12)],
            "Read 3 papers, then the APR 2027 note": [],
        }.items():
            with self.subTest(text):
                self.assertEqual(pm_today.pr_refs(text, names), refs)
        self.assertEqual(pm_today.pr_refs("PR alpha 3 and PR 4"), [(None, 4)])      # no known repository

    def test_merged_prs_of_several_repositories(self):
        a = {"name": "alpha", "remote": "alpha-hub", "prs": [{"number": 5}], "merged": [3, 4]}
        b = {"name": "beta", "prs": [], "merged": [3, 5, 9]}                        # state saved before `remote`
        for text, found in {
            "Merge PR 3": [],                       # merged in both: which one is meant?
            "Merge PR 5": [],                       # merged in one, open in the other
            "Merge PR 4 and 9": ["alpha 4", "beta 9"],
            "Merge PR beta 3": ["beta 3"],
            "Merge PR alpha 9": [],
            "https://github.com/me/alpha-hub/pull/4": ["alpha 4"],
            "https://github.com/me/other/pull/4": [],
        }.items():
            with self.subTest(text):
                self.assertEqual(pm_today.merged_prs(text, [a, b]), found)
        self.assertEqual(pm_today.merged_prs("PR 3", [a]), ["3"])
        self.assertEqual(pm_today.merged_prs("PR 3", []), [])

    def test_catch_up_and_quota(self):
        pm.jsave(pm.STATE / "quota.json", {"seven_day": {"utilization": 0.8, "resetsAt": time.time() + 48 * 3600}})
        self.assertFalse(pm.quota_ok())
        pm.jsave(pm.STATE / "quota.json", {"seven_day": {"utilization": 0.8, "resetsAt": time.time() + 999}})
        self.assertTrue(pm.quota_ok())                 # in the last hours before the reset: everything that is left
        pm.jsave(pm.STATE / "quota.json", {"seven_day": {"utilization": 0.8, "resetsAt": time.time() - 999}})
        self.assertTrue(pm.quota_ok())


if __name__ == "__main__":
    unittest.main()
