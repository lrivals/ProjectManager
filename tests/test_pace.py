"""Pace of the autonomous agents: ceiling of the weekly quota and resuming the work."""
import time
import unittest
from unittest import mock

from common import WORK, finished, pm

import pm_agents as ag
import pm_pace as pace

T = 1_800_000_000.0
H = 3600
SETTINGS = {"pace_auto": True, "explore_quota": 0.90, "pace_release": 6, "pace_5h": 0.95, "pace_agent_5h": 0.35,
            "pace_push": False, "pace_deadline": "", "pace_resume": "", "pace_lead": 1.5}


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


class FiveHours(Base):
    def test_room_for_the_running_agents_and_the_new_one(self):
        self.assertTrue(pace.margin(q(0.5, five=0.55), T)[0])                 # 0.55 + 0.35 <= 0.95
        self.assertFalse(pace.margin(q(0.5, five=0.65), T)[0])                # an agent could be cut off on its way
        self.assertFalse(pace.margin(q(0.5, five=0.3), T, running=1)[0])      # 0.3 + 2 x 0.35 > 0.95

    def test_the_window_resets_soon(self):
        soon = q(0.5, five=0.75)
        soon["five_hour"]["resetsAt"] = T + 20 * 60                          # a third of an hour left: 0.75 + 0.12
        self.assertTrue(pace.margin(soon, T)[0])
        soon["five_hour"]["resetsAt"] = T - 1                                 # already reset
        self.assertTrue(pace.margin(q(0.5, five=0.99) | {"five_hour": soon["five_hour"]}, T)[0])


class Deadline(Base):
    END = pm.dt.datetime.fromtimestamp(T + 6 * H)

    def setUp(self):
        super().setUp()
        settings = {**SETTINGS, "pace_deadline": self.END.isoformat(timespec="minutes"),
                    "pace_resume": (self.END + pm.dt.timedelta(hours=3)).isoformat(timespec="minutes")}
        patch = mock.patch.object(pace, "cfg", side_effect=settings.__getitem__)
        patch.start()
        self.addCleanup(patch.stop)

    def test_no_launch_in_the_last_hours_until_the_resume(self):
        self.assertEqual(pace.quiet(T), "")
        self.assertEqual(pace.quiet(T + 4 * H), "")
        self.assertTrue(pace.quiet(T + 5 * H))                                # 1 h before the deadline
        self.assertTrue(pace.quiet(T + 8 * H))
        self.assertEqual(pace.quiet(T + 10 * H), "")                          # past the resume: as before

    def test_jobs_must_end_before_the_deadline(self):
        self.assertTrue(pace.job_fits({"hours": 2}, T))
        self.assertFalse(pace.job_fits({"hours": 7}, T))
        self.assertTrue(pace.job_fits({}, T))
        self.assertFalse(pace.job_fits({}, T + 5 * H))                        # no estimate, too late to guess
        self.assertTrue(pace.job_fits({"hours": 7}, T + 10 * H))

    def test_stragglers_are_stopped_just_before(self):
        runs = [{"id": "a", "status": "running", "project": "demo"},
                {"id": "b", "status": "running", "project": "demo"}]          # b: launched by hand, not by the pace
        state = {"/x": {"runs": ["a"]}}
        with mock.patch.object(ag, "stop") as stop, mock.patch.object(pm, "emit"):
            self.assertEqual(pace.stragglers(runs, state, T + 5 * H), [])
            self.assertEqual(pace.stragglers(runs, state, T + 6 * H - 5 * 60), ["a"])
            stop.assert_called_once_with("a")

    def test_the_mission_tells_the_deadline(self):
        with mock.patch.object(pace.time, "time", return_value=T):
            text = pace.mission(pm.get_project("demo"), WORK)
        self.assertIn("Deadline", text)
        self.assertIn(self.END.strftime("%H:%M"), text)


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
            self.assertIn("Before any new work, run the project's tests", prompt)
            self.assertEqual(ag.load_run(rid)["mode"], "auto")              # never "plan": nobody answers at night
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
