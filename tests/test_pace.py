"""Pace of the autonomous agents: ceiling of the weekly quota and resuming the work."""
import time
import unittest
from unittest import mock

from common import WORK, finished, pm

import pm_agents as ag
import pm_pace as pace

T = 1_800_000_000.0
H = 3600
SETTINGS = {"pace_auto": True, "explore_quota": 0.90, "pace_release": 6, "pace_5h": 0.85, "pace_push": False}


def q(week, five=0.1, reset=T + 48 * H):
    return {"ts": T, "seven_day": {"utilization": week, "resetsAt": reset},
            "five_hour": {"utilization": five, "resetsAt": T + 2 * H}}


class Base(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(pace, "cfg", side_effect=SETTINGS.__getitem__)
        patch.start()
        self.addCleanup(patch.stop)


class Ceiling(Base):
    def test_90_until_the_last_hours_then_100(self):
        self.assertEqual(pace.ceiling(q(0.5), T), 0.90)
        self.assertEqual(pace.ceiling(q(0.5, reset=T + 5 * H), T), 1.0)       # less than 6 h before the reset

    def test_margin(self):
        self.assertTrue(pace.margin(q(0.72), T)[0])
        self.assertFalse(pace.margin(q(0.90), T)[0])
        self.assertTrue(pace.margin(q(0.95, reset=T + 3 * H), T)[0])
        self.assertFalse(pace.margin(q(0.5, five=0.9), T)[0])
        self.assertFalse(pace.margin({}, T)[0])                              # never measured: nothing is launched
        self.assertTrue(pace.margin(q(0.99, reset=T - 1), T)[0])             # week reset

    def test_quota_ok_follows_the_ceiling(self):
        with mock.patch.object(pm, "jload", return_value=q(0.85, reset=time.time() + 48 * H)):
            self.assertTrue(pm.quota_ok())
        with mock.patch.object(pm, "jload", return_value=q(0.91, reset=time.time() + 48 * H)):
            self.assertFalse(pm.quota_ok())


class Folders(unittest.TestCase):
    D = "/x/repo"

    def run_(self, status, created=1.0, end=None, message="", rid="r1"):
        return {"id": rid, "folder": self.D, "worktree": False, "status": status, "created": created,
                "end": end, "message": message}

    def test_free(self):
        self.assertTrue(pace.free(self.D, [], {}, T)[0])
        self.assertFalse(pace.free(self.D, [self.run_("running")], {}, T)[0])
        self.assertFalse(pace.free(self.D, [self.run_("question")], {}, T)[0])
        self.assertFalse(pace.free(self.D, [self.run_("failed", end=T - H)], {}, T)[0])
        self.assertTrue(pace.free(self.D, [self.run_("failed", end=T - 4 * H)], {}, T)[0])
        self.assertTrue(pace.free(self.D, [self.run_("done")], {}, T)[0])

    def test_nothing_to_do_twice_pauses(self):
        runs = [self.run_("done", 1, message="NOTHING TO DO: everything waits for the user", rid="a"),
                self.run_("done", 2, message="Rien à faire, matériel absent", rid="b")]
        state = {self.D: {"runs": ["a", "b"]}}
        pace.review(runs, state, T)
        self.assertFalse(pace.free(self.D, runs, state, T)[0])
        self.assertTrue(pace.free(self.D, runs, state, T + 25 * H)[0])


class Step(Base):
    def setUp(self):
        super().setUp()
        pace.STATE.unlink(missing_ok=True)
        self.p = pm.get_project("demo")
        self.p.update(autonomy="full")
        self.addCleanup(lambda: pm.get_project("demo").update(autonomy=""))

    def test_launches_an_agent_when_the_quota_allows_it(self):
        with mock.patch.object(pace, "folders", return_value=[WORK]), \
                mock.patch.object(pace, "measure", return_value=q(0.5, reset=time.time() + 48 * H)):
            rid = pace.step()
            self.assertTrue(rid)
            finished(rid)
            prompt = (ag.RUNS / rid / "prompt.md").read_text(encoding="utf-8")
            self.assertIn("NOTHING TO DO", prompt)
            self.assertIn("do not push", prompt)                            # pushing is opt-in (pace_push)
            self.assertEqual(pm.jload(pace.STATE, {})[str(WORK)]["runs"], [rid])

    def test_nothing_above_the_ceiling(self):
        with mock.patch.object(pace, "folders", return_value=[WORK]), \
                mock.patch.object(pace, "measure", return_value=q(0.93, reset=time.time() + 48 * H)), \
                mock.patch.object(ag, "launch") as launch:
            self.assertIsNone(pace.step())
            launch.assert_not_called()

    def test_only_full_autonomy_counts(self):
        pm.get_project("demo").update(autonomy="manual")
        self.assertNotIn("demo", [p.id for p in pace.free_projects()])
        pm.get_project("demo").update(autonomy="libre")                       # the French word is read too
        self.assertIn("demo", [p.id for p in pace.free_projects()])


if __name__ == "__main__":
    unittest.main()
