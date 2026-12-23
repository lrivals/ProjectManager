"""Orchestration practices: plan first, the loop watchdog, the rules given to the orchestrators.

    python3 -m unittest discover tests
"""
import contextlib
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HOME, ag, calls, finished, pm, pm_ui  # noqa: E402


@contextlib.contextmanager
def setting(**kv):
    """Settings read by the detached watcher: they go through config.json."""
    f = HOME / "config.json"
    before = f.read_text(encoding="utf-8")
    f.write_text(json.dumps({**json.loads(before), **kv}), encoding="utf-8")
    try:
        yield
    finally:
        f.write_text(before, encoding="utf-8")


def args_of(text):
    return next(x for x in reversed(calls()) if text in x["prompt"])


class PlanFirst(unittest.TestCase):
    def setUp(self):
        self.p = pm.get_project("demo")

    def test_default_for_the_user(self):
        self.assertEqual(pm.DEFAULT_CONFIG["agent_mode"], "plan")
        self.assertEqual(pm.DEFAULT_CONFIG["agent_plan_then"], "auto")

    def test_read_only_plan_then_the_answer_starts_the_work(self):
        r = finished(ag.launch(self.p, "Refactor DOUBT", mode="plan")["id"])
        self.assertEqual((r["status"], r["mode"], r["approved"], r["then"]), ("question", "plan", False, "auto"))
        a = args_of("Refactor DOUBT")
        self.assertIn("=== Plan first", a["prompt"])
        self.assertEqual(a["args"][a["args"].index("--permission-mode") + 1], "plan")
        self.assertNotIn("--allowedTools", a["args"])                     # no report while planning
        r2 = finished(ag.reply(r["id"], "Go, option B")["id"])
        b = args_of("Go, option B")
        self.assertIn("approves the plan", b["prompt"])
        self.assertEqual(b["args"][b["args"].index("--permission-mode") + 1], "auto")
        self.assertEqual(b["args"][b["args"].index("--resume") + 1], r["sid"])
        self.assertIn("--allowedTools", b["args"])
        self.assertTrue(r2["approved"])
        finished(ag.reply(r["id"], "One more thing DOUBT")["id"])          # later answers are plain answers
        self.assertNotIn("approves the plan", calls()[-1]["prompt"])

    def test_edit_after_the_plan(self):
        with setting(agent_plan_then="edit"):
            r = finished(ag.launch(self.p, "Small DOUBT", mode="plan")["id"])
            finished(ag.reply(r["id"], "ok")["id"])
        a = calls()[-1]["args"]
        self.assertEqual(a[a.index("--permission-mode") + 1], "acceptEdits")

    def test_end_of_session_does_not_approve(self):
        r = finished(ag.launch(self.p, "Plan DOUBT", mode="plan")["id"])
        finished(ag.reply(r["id"], "fin de session")["id"])
        a = calls()[-1]["args"]
        self.assertEqual(a[a.index("--permission-mode") + 1], "plan")
        self.assertFalse(ag.load_run(r["id"])["approved"])

    def test_an_approved_plan_is_not_planned_again(self):
        pm.add_step(self.p, "Write the docs @ai")
        launched = []
        real = ag.launch
        ag.launch = lambda *a, **k: launched.append(a) or real(*a, **k)
        try:
            out = pm_ui.do_plan({"project": "demo", "answers": {}, "keep": ["Write the docs @ai"], "mode": "plan"})
        finally:
            ag.launch = real
        self.assertEqual(launched[0][4], "auto")
        finished(out["id"])


class Watchdog(unittest.TestCase):
    def setUp(self):
        self.p = pm.get_project("demo")

    def test_the_same_call_in_a_row_is_stopped(self):
        t0 = time.time()
        r = finished(ag.launch(self.p, "LOOP", mode="auto")["id"], 20)
        self.assertEqual(r["status"], "blocked")
        self.assertIn("5 times in a row", r["message"])
        self.assertIn("pytest -q", r["message"])
        self.assertLess(time.time() - t0, 20)

    def test_silence_is_stopped(self):
        with setting(agent_idle_minutes=0.02):
            r = finished(ag.launch(self.p, "LONG", mode="auto")["id"], 20)
        self.assertEqual(r["status"], "blocked")
        self.assertIn("no activity", r["message"])

    def test_tests_after_each_different_fix_are_not_a_loop(self):
        dog = ag.Watchdog(Path("/nonexistent"), 0, 5, 0)
        say = lambda b: dog._event({"type": "assistant", "message": {"content": [b]}})      # noqa: E731
        for i in range(10):
            self.assertEqual(say({"type": "tool_use", "name": "Bash", "input": {"command": "pytest"}}), "")
            self.assertEqual(say({"type": "tool_use", "name": "Edit", "input": {"old_string": str(i)}}), "")

    def test_waiting_for_a_background_task_is_not_a_loop(self):
        dog = ag.Watchdog(Path("/nonexistent"), 0, 5, 0)
        say = lambda b: dog._event({"type": "assistant", "message": {"content": [b]}})      # noqa: E731
        for _ in range(8):
            self.assertEqual(say({"type": "tool_use", "name": "Bash", "input": {"command": "sleep 30; tail -3 log"}}), "")
            self.assertEqual(say({"type": "tool_use", "name": "TaskOutput", "input": {"task_id": "b1"}}), "")

    def test_a_cycle_on_two_actions_is_a_loop(self):
        dog = ag.Watchdog(Path("/nonexistent"), 0, 5, 0)
        say = lambda b: dog._event({"type": "assistant", "message": {"content": [b]}})      # noqa: E731
        why = ""
        for _ in range(6):
            why = why or say({"type": "tool_use", "name": "Bash", "input": {"command": "pytest"}})
            why = why or say({"type": "tool_use", "name": "Edit", "input": {"old_string": "x"}})
        self.assertIn("same two actions", why)


class Rules(unittest.TestCase):
    def test_orchestrator_rules(self):
        for x in ("3 to 5 at a time", 'isolation "worktree"', "fresh read-only subagent", "what it must not touch",
                  "never by copying whole files"):
            self.assertIn(x, " ".join(ag.SYSTEM.split()))


def tearDownModule():
    """The folder's last agent ends finished: pace's tests expect a folder that is not waiting for an answer."""
    finished(ag.launch(pm.get_project("demo"), "Leave the folder free", mode="auto")["id"])


if __name__ == "__main__":
    unittest.main()
