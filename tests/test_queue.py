"""Agents queued after another one.

    python3 -m unittest discover tests
"""
import os
import shutil
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import TMP, ag, calls, finished, pm, pm_ui  # noqa: E402
from test_tracking import project  # noqa: E402
from test_telegram import Fake  # noqa: E402


def wait_for(rid, *states, s=15):
    limit = time.time() + s
    while time.time() < limit:
        r = ag.load_run(rid)
        if r["status"] in states:
            return r
        time.sleep(0.05)
    raise AssertionError(f"{r['status']} instead of {states}")


def cut(*rids):
    for rid in rids:
        if ag.load_run(rid)["status"] in ("running", "queued"):
            time.sleep(0.5)
            ag.stop(rid)
        finished(rid)


def launch(p, mission, **k):
    return pm_ui.do_launch({"project": p.id, "mission": mission, "budget": 1, **k})


class Queue(unittest.TestCase):
    def setUp(self):
        (TMP / "calls.jsonl").touch()

    def fake_run(self, p, status, n, **k):
        rid = f"20260101-0000{n:02d}-{os.urandom(2).hex()}"
        (ag.RUNS / rid).mkdir(parents=True)
        self.addCleanup(shutil.rmtree, ag.RUNS / rid)       # one more question would disturb the other tests
        (ag.RUNS / rid / "prompt.md").write_text("x")
        ag.save_run({"id": rid, "project": p.id, "name": p.name, "mission": "before", "steps": [], "model": "opus", "mode": "auto",
                     "budget": 1, "folder": str(p.paths()[0]), "worktree": False, "sid": "s", "created": n, "start": n, "end": n,
                     "turns": 1, "cost": 0, "status": status, "message": "The bench is ready.", **k})
        return rid

    def test_leaves_after_the_previous_one_with_its_report(self):
        p = project([])
        a = launch(p, "First work")
        b = launch(p, "Second work", after=a["id"])
        rb = finished(wait_for(b["id"], "running", "done")["id"])
        self.assertEqual((rb["status"], rb["after"]), ("done", a["id"]))
        got = next(x["prompt"] for x in reversed(calls()) if x["prompt"].startswith("Second work"))
        self.assertIn("Everything is done.", got)
        self.assertGreaterEqual(rb["start"], ag.load_run(a["id"])["end"] - 0.01)

    def test_what_was_refused_is_queued(self):
        p = project([])
        a = launch(p, "LONG")
        b, c = launch(p, "b"), launch(p, "c", after=a["id"])
        self.assertTrue(b["queued"] and c["queued"])
        self.assertEqual((ag.load_run(b["id"])["after"], ag.load_run(c["id"])["after"]), (a["id"], b["id"]))
        ag.stop(b["id"])                          # the queue closes up
        self.assertEqual(ag.load_run(c["id"])["after"], a["id"])
        with self.assertRaises(ag.Refused):       # never two agents in the same folder
            ag.go_anyway(c["id"])
        cut(a["id"])
        ag.advance_queue()
        self.assertEqual(ag.load_run(c["id"])["status"], "queued")      # the previous one was stopped: held
        ag.go_anyway(c["id"])
        self.assertEqual(finished(wait_for(c["id"], "running", "done")["id"])["status"], "done")

    def test_question_holds_then_frees(self):
        p = project([])
        a = finished(launch(p, "DOUBT")["id"])["id"]
        b = launch(p, "after the answer", after=a)["id"]
        ag.advance_queue()
        self.assertEqual(ag.load_run(b)["status"], "queued")
        finished(ag.reply(a, "Take B")["id"])
        self.assertEqual(finished(wait_for(b, "running", "done")["id"])["status"], "done")

    def test_failure_and_interruption_hold(self):
        for st in ("failed", "blocked", "stopped", "interrupted"):
            p = project([])
            b = launch(p, "x", after=self.fake_run(p, st, 1))["id"]
            ag.advance_queue()
            self.assertEqual(ag.load_run(b)["status"], "queued", st)
            ag.stop(b)

    def test_started_by_an_old_watcher(self):
        """A watcher started before followers existed does not know about holding: the agent checks it itself."""
        p = project([])
        b = launch(p, "too early", after=self.fake_run(p, "question", 1))["id"]
        with pm.lock("runs"):
            ag._spawn(ag.load_run(b))
        self.assertEqual(wait_for(b, "queued")["turns"], 0)
        self.assertFalse(any(x["prompt"].startswith("too early") for x in calls()))
        ag.stop(b)

    def test_refusals(self):
        p, other = project([]), project([])
        for x in (self.fake_run(other, "done", 1), "../../etc", "20260101-000000-abcd"):
            with self.assertRaises(ag.Refused):
                launch(p, "x", after=x)

    def test_now_ahead_of_a_held_queue(self):
        p = project([])
        b = launch(p, "held", after=self.fake_run(p, "question", 1))["id"]
        c = launch(p, "right now", after="")
        self.assertFalse(c["queued"])
        finished(c["id"])
        self.assertEqual(ag.load_run(b)["status"], "queued")
        ag.stop(b)


class QueueTelegram(Fake):
    def test_queue_after_then_force(self):
        p = project([])
        a = launch(p, "LONG")["id"]
        self.bot.run(a)
        self.press("Queue an agent after it")
        self.write("Review the work")
        self.assertIn("when it has finished", self.texts()[-1])
        self.press("Launch, autonomous")
        self.assertIn("queued after the previous one", self.texts()[-1])
        b = ag.followers(a)[0]["id"]
        cut(a)
        self.bot.run(a)
        self.assertIn("Held after it", self.texts()[-1])
        self.bot.run(b)
        self.assertIn("the previous agent is stopped", self.texts()[-1])
        self.press("Launch anyway")
        self.assertEqual(finished(wait_for(b, "running", "done")["id"])["status"], "done")


if __name__ == "__main__":
    unittest.main()
