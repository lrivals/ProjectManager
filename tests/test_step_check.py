"""Checked steps: `@check(command)` is run by `pm report --done` before the step is ticked.

    python3 -m unittest discover tests
"""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HOME, WORK, ag, pm, pm_ui  # noqa: E402
import pm_tracking  # noqa: E402


def report(*done):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pm.main(["report", "demo", "Work done.", *[x for d in done for x in ("--done", d)]])
    return out.getvalue()


def is_open(text):
    return any(e["raw"] == text and not e["done"] for e in pm_tracking.steps(pm.get_project("demo")))


class Format(unittest.TestCase):
    def test_parse_and_compose(self):
        e = pm_tracking.parse("Fix the parser @ai @size(S) @check(pytest -q tests/test_parse.py)")
        self.assertEqual((e["title"], e["who"], e["size"], e["check"]), ("Fix the parser", "ai", "S",
                                                                          "pytest -q tests/test_parse.py"))
        self.assertEqual(pm_tracking.parse("Corriger @ia @vérif(make test)")["check"], "make test")
        self.assertEqual(pm_tracking.compose("Fix", "ai", check="make (fast) test"), "Fix @ai @check(make fast test)")


class Report(unittest.TestCase):
    def setUp(self):
        self.p = pm.get_project("demo")

    def step(self, text):
        pm.add_step(self.p, text)
        return text

    def test_a_passing_check_ticks(self):
        s = self.step("Write the ok file @ai @check(test -d .)")
        out = report("Write the ok file")
        self.assertIn("Check passed", out)
        self.assertFalse(is_open(s))
        self.assertIn("check passed: test -d .", self.p.tl.read_text(encoding="utf-8"))

    def test_a_failing_check_leaves_it_open_with_the_output(self):
        s = self.step("Make the bench green @ai @check(echo boom-12 && false)")
        out = report("Make the bench green")
        self.assertIn("Check failed (1)", out)
        self.assertIn("boom-12", out)
        self.assertTrue(is_open(s))

    def test_runs_in_the_project_folder(self):
        (WORK / "marker-file").write_text("x")
        s = self.step("Find the marker @ai @check(test -f marker-file)")
        report("Find the marker")
        self.assertFalse(is_open(s))

    def test_dangerous_commands_are_refused(self):
        s = self.step("Clean up @ai @check(sudo true)")
        self.assertIn("Check refused", report("Clean up"))
        self.assertTrue(is_open(s))

    def test_timeout(self):
        f = HOME / "config.json"
        before = f.read_text(encoding="utf-8")
        f.write_text(json.dumps({**json.loads(before), "step_check_minutes": 0.01}), encoding="utf-8")
        try:
            s = self.step("Slow thing @ai @check(sleep 5)")
            self.assertIn("Check failed (timeout)", report("Slow thing"))
            self.assertTrue(is_open(s))
        finally:
            f.write_text(before, encoding="utf-8")

    def test_the_summary_never_ticks_a_checked_step(self):
        s = self.step("Summary cannot tick @ai @check(true)")
        plain = self.step("Summary can tick @ai")
        with pm.lock():
            self.p.load()
            missed = pm.merge_steps(self.p, ["Summary cannot tick", "Summary can tick"])
            self.p.save()
        self.assertEqual(missed, ["Summary cannot tick"])
        self.assertTrue(is_open(s))
        self.assertFalse(is_open(plain))


class Instructions(unittest.TestCase):
    def test_orchestrators_and_templates(self):
        self.assertIn("@check(command)", ag.SYSTEM)
        t = pm_ui.state()["defaults"]["templates"]
        self.assertIn("4 read-only subagents", t["review"])
        self.assertIn("worktree", t["best_of"])


if __name__ == "__main__":
    unittest.main()
