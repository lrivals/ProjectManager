"""Audit, with the explorer's fake `claude`: no token, no real data.

    python3 -B -m unittest discover tests
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_explore as te  # noqa: E402
from common import pm  # noqa: E402
import pm_audit as au  # noqa: E402
import pm_explore as x  # noqa: E402

README = "# Bench\nRun the bench by hand: open the notebook, change the seed, run all cells, copy the table.\n"
BY_HAND = {"file": "README.md", "excerpt": "Run the bench by hand: open the notebook, change the seed"}


def setUpModule():
    te.setUpModule()


def tearDownModule():
    te.tearDownModule()


def audit(plan=(), findings=None, scores=None, boost="Script the bench: one command instead of an hour by hand."):
    return {"summary": "A bench of models. It runs by hand. Nothing checks the results.", "boost": boost,
            "scores": scores if scores is not None else [
                {"axis": a, "score": 3, "why": "Seen in the README."} for a in au.AXES],
            "findings": findings if findings is not None else [
                {"axis": "workflow", "severity": "medium", "finding": "Each run is done by hand.", "source": BY_HAND},
                {"axis": "risks", "severity": "high", "finding": "Invented.",
                 "source": {"file": "README.md", "excerpt": "this sentence is nowhere in the file"}}],
            "architecture": ["src/main.py: entry -> core", ""], "plan": list(plan)}


class Base(te.Base):
    def setUp(self):
        super().setUp()
        (self.dir / "README.md").write_text(README, encoding="utf-8")
        for f in (au.AUDITS / f"{self.id}.json", au.AUDITS / f"{self.id}.md", au.AUDITS / f"{self.id}.running"):
            f.unlink(missing_ok=True)

    def audit(self, *a, force=False, **k):
        te.scenario(audit(*a, **k))
        return au.run(self.id, force)


class Facts(Base):
    def test_measured_without_ai(self):
        subprocess.run(["git", "init", "-q", str(self.dir)], check=True)
        (self.dir / "tests").mkdir()
        (self.dir / "tests" / "test_bench.py").write_text("", encoding="utf-8")
        (self.dir / ".env").write_text("KEY=1", encoding="utf-8")
        (self.dir / "requirements.txt").write_text("numpy\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.dir), "add", "-A"], check=True)
        text = "\n".join(au.facts(self.p))
        self.assertIn("(git)", text)
        self.assertIn("README: yes", text)
        self.assertIn("test files: 1", text)
        self.assertIn("CI or pre-commit: NONE", text)
        self.assertIn("dependencies: requirements.txt; lock: none", text)
        self.assertIn("TRACKED files that look secret (not opened): .env", text)
        self.assertNotIn("KEY=1", text)                                    # a secret is named, never read

    def test_architecture_and_documentation(self):
        (self.dir / "src" / "core").mkdir(parents=True)
        (self.dir / "src" / "main.py").write_text("import core\n" * 50, encoding="utf-8")
        (self.dir / "src" / "core" / "model.py").write_text("x = 1\n", encoding="utf-8")
        (self.dir / "docs" / "ARCHITECTURE.md").write_text("# Layers\n```mermaid\ngraph LR; a-->b\n```\n",
                                                         encoding="utf-8")
        (self.dir / "README.md").write_text(README + "## Install\n## How it works\n", encoding="utf-8")
        text = "\n".join(au.facts(self.p))
        self.assertRegex(text, r"structure: .*src/ 2")
        self.assertIn("largest: src/main.py", text)
        self.assertIn("entry points: src/main.py", text)
        self.assertIn("outline: Bench | Install | How it works", text)
        self.assertIn("guides: docs/ARCHITECTURE.md", text)
        self.assertIn("mermaid in 1 doc(s)", text)

    def test_language_models(self):
        (self.dir / "src").mkdir(exist_ok=True)
        (self.dir / "src" / "agent.py").write_text('import anthropic\nMODEL = "claude-3-5-sonnet-20241022"\n',
                                                  encoding="utf-8")
        (self.dir / "src" / "run.py").write_text('cmd = ["claude", "-p", "--model", "haiku"]\n', encoding="utf-8")
        (self.dir / "notes.md").write_text("import openai, claude-2.1\n", encoding="utf-8")   # not code: not read
        text = "\n".join(au.facts(self.p))
        self.assertIn("calls a language model: Claude API in src/agent.py; Claude CLI in src/run.py", text)
        self.assertIn("model ids of an earlier generation: claude-3-5-sonnet-20241022 in src/agent.py", text)
        self.assertNotIn("another LLM", text)
        self.assertNotIn("claude-2.1", text)

    def test_without_git(self):
        text = "\n".join(au.facts(self.p))
        self.assertIn("(no git)", text)
        self.assertIn("files with TODO/FIXME: ?", text)


class Run(Base):
    def test_audit_and_plan(self):
        a = self.audit([te.step()])
        self.assertEqual(a["message"], "")
        self.assertEqual(au.total(a), (24, 40))
        self.assertEqual([f["finding"] for f in a["findings"]], ["Each run is done by hand."])   # the invented one is gone
        self.assertEqual(a["discarded"], 1)
        item = au.plan_items(self.id, a)[0]
        self.assertEqual((item["origin"], item["rank"], item["status"]), ("audit", 1, "proposed"))
        self.assertEqual(self.opened(), ["Review the final report @me"])          # nothing enters the card alone
        x.decide(self.id, item["id"], "accept")                                   # the explorer's flow takes it in
        self.assertEqual(len(self.opened()), 2)
        self.assertIn(te.step()["title"], self.opened()[1])
        self.assertEqual(a["architecture"], ["src/main.py: entry -> core"])
        report = (au.AUDITS / f"{self.id}.md").read_text(encoding="utf-8")
        self.assertIn("`src/main.py: entry -> core`", report)
        self.assertIn("10x lever", report)
        self.assertIn("Script the bench", report)
        self.assertFalse((au.AUDITS / f"{self.id}.running").exists())

    def test_command_line(self):
        with mock.patch.object(pm, "cfg", return_value={**pm.cfg(), "audit_model": "opus", "audit_budget": 2}):
            self.audit()
        args = te.calls()[-1]["args"]
        self.assertEqual(args[args.index("--model") + 1], "opus")
        self.assertEqual(args[args.index("--max-budget-usd") + 1], "2")
        self.assertEqual(args[args.index("--tools") + 1], "Read,Grep,Glob")
        self.assertEqual(json.loads(args[args.index("--json-schema") + 1]), au.schema())
        prompt = te.calls()[-1]["prompt"]
        self.assertIn("FACTS MEASURED BY A PROGRAM", prompt)
        self.assertIn("Review the final report", prompt)                          # open steps: not proposed again

    def test_nothing_changed_nothing_spent(self):
        first = self.audit()
        n = len(te.calls())
        again = au.run(self.id)
        self.assertTrue(again["reused"])
        self.assertEqual((again["id"], len(te.calls())), (first["id"], n))
        (self.dir / "new.txt").write_text("", encoding="utf-8")                   # the folder's listing changes
        self.assertNotEqual(self.audit()["id"], first["id"])
        self.assertNotEqual(self.audit(force=True)["id"], first["id"])
        self.assertEqual(len(te.calls()), n + 2)

    def test_trend(self):
        self.audit()
        a = self.audit(scores=[{"axis": ax, "score": 4, "why": "Better."} for ax in au.AXES], force=True)
        self.assertIn("+8", au.trend(self.id, a))

    def test_failures_are_recorded_and_readable(self):
        good = self.audit()
        te.scenario(events=[{"type": "result", "is_error": True, "total_cost_usd": 1.5,
                             "subtype": "error_max_budget_usd"}], code=1)
        bad = au.run(self.id, force=True)
        self.assertIn("audit_budget", bad["message"])
        self.assertEqual(au.last(self.id)["id"], good["id"])                      # the last success still shows
        self.assertEqual(au.last(self.id, done=False)["id"], bad["id"])
        with mock.patch.object(pm, "online", return_value=False):
            self.assertIn("network", au.run(self.id, force=True)["message"])

    def test_bad_values_cleaned(self):
        a = self.audit(scores=[{"axis": "code", "score": 9, "why": ""}, {"axis": "code", "score": 1, "why": ""},
                               {"axis": "made-up", "score": 2, "why": ""}, {"axis": "risks", "score": True, "why": ""}],
                       findings=[{"axis": "code", "severity": "fatal", "finding": "x", "source": BY_HAND}])
        self.assertEqual([(s["axis"], s["score"]) for s in a["scores"]], [("code", 5)])
        self.assertEqual(a["findings"], [])

    def test_one_at_a_time_with_the_explorer(self):
        held, done = threading.Event(), threading.Event()

        def hold():                                # the lock is reentrant in one thread: another one holds it
            with pm.lock(f"explore-{self.id}"):
                held.set()
                done.wait(10)
        threading.Thread(target=hold, daemon=True).start()
        held.wait(10)
        try:
            with self.assertRaises(x.Refused):
                self.audit()
        finally:
            done.set()
        au._mark(self.id, os.getpid())
        try:
            self.assertTrue(au.running(self.id))
            with self.assertRaises(x.Refused):
                x.launch(self.p)
            with self.assertRaises(x.Refused):
                au.launch(self.p)
        finally:
            (au.AUDITS / f"{self.id}.running").unlink()
        self.assertFalse(au.running(self.id))


class Cli(Base):
    def test_json_and_show(self):
        te.scenario(audit([te.step()]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            au.cli([self.id, "--json"])
        j = json.loads(out.getvalue())
        self.assertEqual(j["plan"][0]["title"], te.step()["title"])
        self.assertTrue(j["report"].endswith(f"{self.id}.md"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            au.cli([self.id, "--show"])
        self.assertIn("24/40", out.getvalue())
        self.assertIn(j["plan"][0]["id"], out.getvalue())

    def test_never_audited(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            au.cli([self.id, "--show"])
        self.assertIn("never audited", out.getvalue())


if __name__ == "__main__":
    unittest.main()
