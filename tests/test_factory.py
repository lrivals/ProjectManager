"""Factory: when a new project starts, what its agent is told, and the user's decision."""
import contextlib
import io
import shutil
import time
import unittest
from unittest import mock

from common import TMP, finished, pm

import pm_agents as ag
import pm_factory as factory
import pm_pace as pace

T = 1_800_000_000.0
H = 3600
ROOT = TMP / "factory"
LIST = """Common rule: be careful.

## one-idea | First idea
Find defects.

## two-idea | Second idea
Follow a camera.
"""


def q(week, gone=0.5, five=0.1, now=None):
    now = now or time.time()
    return {"ts": now, "seven_day": {"utilization": week, "resetsAt": now + (1 - gone) * factory.WEEK},
            "five_hour": {"utilization": five, "resetsAt": now + 2 * H}}


def entry(status="building", runs=(), slug="one-idea", **kw):
    return {"status": status, "title": slug, "idea": "x", "folder": str(ROOT / slug), "runs": list(runs), **kw}


def run(rid, status="done", message="", created=1.0):
    return {"id": rid, "status": status, "message": message, "created": created, "folder": "/x", "worktree": False}


class Base(unittest.TestCase):
    def setUp(self):
        factory.STATE.unlink(missing_ok=True)
        shutil.rmtree(ROOT, ignore_errors=True)            # inside the throw-away TMP
        shutil.rmtree(pm.PROJ / factory.CARD, ignore_errors=True)
        factory.LIST.write_text(LIST, encoding="utf-8")
        for patch in (mock.patch.dict(pm.DEFAULT_CONFIG, factory_dir=str(ROOT)), mock.patch.object(pm, "render")):
            patch.start()
            self.addCleanup(patch.stop)

    def quota(self, value):
        for name in ("read_quota", "measure"):
            patch = mock.patch.object(pace, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def step(self, runs=(), **kw):
        said = []
        with mock.patch.object(ag, "launch", return_value={"id": "r-new"}) as launch:
            out = factory.step(time.time(), list(runs), said.append, **kw)
        return out, launch, " ".join(said)


class When(Base):
    def test_only_when_the_week_is_late(self):
        self.assertTrue(factory.behind(q(0.29, now=T), T)[0])
        self.assertTrue(factory.behind(q(0.30, now=T), T)[0])
        self.assertFalse(factory.behind(q(0.31, now=T), T)[0])
        self.assertFalse(factory.behind(q(0.0, gone=0.1, now=T), T)[0])      # too early in the week, whatever is left
        self.assertFalse(factory.behind({}, T)[0])                           # never measured
        self.assertFalse(factory.behind(q(0.1, now=T), T + 8 * 24 * H)[0])   # measure of another week

    def test_a_refusal_costs_no_measure(self):
        with mock.patch.object(pace, "read_quota", return_value=q(0.5)), mock.patch.object(pace, "measure") as measure:
            self.assertIsNone(factory.step(time.time(), []))
            measure.assert_not_called()

    def test_force_skips_the_delay_but_not_the_ceilings(self):
        self.quota(q(0.5))
        self.assertIsNone(self.step()[0])
        self.assertEqual(self.step(force=True)[0], "r-new")
        self.quota(q(0.5, five=0.9))
        self.assertIsNone(self.step([run("r-new")], force=True)[0])

    def test_off_without_a_folder(self):
        self.quota(q(0.1))
        with mock.patch.dict(pm.DEFAULT_CONFIG, factory_dir=""):
            self.assertIsNone(self.step()[0])
        self.assertFalse(factory.STATE.exists())


class Pace(Base):
    """The factory comes after every autonomous project."""
    def pace(self, cands, runs=()):
        with mock.patch.object(pace, "free_projects", return_value=[pm.get_project("demo")] if cands else []), \
                mock.patch.object(pace, "folders", return_value=[TMP / "work"]), \
                mock.patch.object(pace, "cfg", side_effect=lambda k: pace.DEFAULTS[k]), \
                mock.patch.object(pace, "measure", return_value=q(0.1)), mock.patch.object(pm, "emit"), \
                mock.patch.object(ag, "all_runs", return_value=list(runs)), \
                mock.patch.object(ag, "launch", return_value={"id": "r-pace"}), \
                mock.patch.object(factory, "step", return_value="r-factory") as step:
            return pace.step(), step.called

    def test_order(self):
        self.addCleanup(lambda: pace.STATE.unlink(missing_ok=True))
        self.assertEqual(self.pace(cands=True), ("r-pace", False))
        self.assertEqual(self.pace(cands=False), ("r-factory", True))
        full = [run(str(i), "running") for i in range(pm.cfg()["agent_max"])]
        self.assertEqual(self.pace(cands=False, runs=full), (None, False))


class Following(Base):
    def test_list(self):
        rules, items = factory.read_list()
        self.assertEqual(rules, "Common rule: be careful.")
        self.assertEqual([i["slug"] for i in items], ["one-idea", "two-idea"])
        self.assertEqual(items[1]["idea"], "Follow a camera.")

    def test_one_at_a_time_then_the_next_idea(self):
        items = factory.read_list()[1]
        self.assertEqual(factory.pick({}, items)[0], "one-idea")
        self.assertEqual(factory.pick({"one-idea": entry()}, items)[0], "one-idea")
        self.assertIsNone(factory.pick({"one-idea": entry()}, items, "two-idea")[0])
        self.assertEqual(factory.pick({"one-idea": entry("review")}, items)[0], "two-idea")
        self.assertIsNone(factory.pick({"one-idea": entry("dropped")}, items, "one-idea")[0])
        three = {str(i): entry("review") for i in range(3)}
        self.assertIsNone(factory.pick(three, items)[0])

    def settled(self, e, runs):
        state = {"one-idea": e}
        with mock.patch.object(factory, "edit_card") as card:
            factory.settle(state, runs)
        return e["status"], e["why"], card.call_count

    def test_handing_over(self):
        self.assertEqual(self.settled(entry(runs=["a"]), [run("a")]), ("building", "", 0))
        self.assertEqual(self.settled(entry(runs=["a"]), [run("a", "failed")]), ("building", "", 0))
        self.assertEqual(self.settled(entry(runs=["a"]), [run("a", "question")]), ("review", "question", 1))
        six = [run(str(i), created=i) for i in range(6)]
        self.assertEqual(self.settled(entry(runs=[r["id"] for r in six]), six), ("review", "passes", 1))
        ready = [run("a", message="DOSSIER READY")]
        self.assertEqual(self.settled(entry(runs=["a"]), ready), ("building", "", 0))        # said, but not written
        f = ROOT / "written" / factory.DOSSIER
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
        self.assertEqual(self.settled(entry(runs=["a"], slug="written"), ready), ("review", "dossier", 1))

    def test_an_answer_resumes_the_work(self):
        e = entry("review", ["a"], why="question")
        self.assertEqual(self.settled(e, [run("a", "running")]), ("building", "", 1))


class WholeLife(Base):
    def test_from_the_idea_to_a_project(self):
        self.quota(q(0.1))
        rid = factory.step(time.time(), ag.all_runs())
        self.assertTrue(rid)
        folder = ROOT / "one-idea"
        self.assertTrue((folder / ".git").exists())
        prompt = (ag.RUNS / rid / "prompt.md").read_text(encoding="utf-8")
        for x in ("Common rule: be careful.", "Find defects.", "pass 1 of 6", "Forbidden: pushing"):
            self.assertIn(x, prompt)
        self.assertNotIn("Follow a camera", prompt)
        finished(rid)
        self.assertEqual(pm.project_for_path(folder).id, "factory")

        state = pm.jload(factory.STATE, {})                # six passes later
        state["one-idea"]["runs"] = [rid] * 6
        pm.jsave(factory.STATE, state)
        with mock.patch.object(ag, "launch", return_value={"id": "x"}):
            factory.step(time.time(), ag.all_runs())       # hands over the first, starts the second
        state = pm.jload(factory.STATE, {})
        self.assertEqual((state["one-idea"]["status"], state["two-idea"]["status"]), ("review", "building"))
        self.assertIn("- [ ] Factory one-idea: promote or drop?", pm.Project("factory").sections["steps"])
        self.assertIn("one-idea", factory.status_text())

        with contextlib.redirect_stdout(io.StringIO()):
            factory.cli(["promote", "one-idea", "--autonomy", "full"])
        p, card = pm.Project("one-idea"), pm.Project("factory")
        self.assertEqual((p.meta["autonomy"], p.paths()), ("full", [folder]))
        self.assertNotIn(folder, card.paths())             # one owner per folder
        self.assertIn("- [x] Factory one-idea", card.sections["steps"])
        self.assertIn("report one-idea", (folder / "CLAUDE.local.md").read_text(encoding="utf-8"))
        self.assertRaises(ag.Refused, factory.promote, "one-idea")

        factory.drop("two-idea")
        self.assertTrue((ROOT / "two-idea" / ".git").exists())
        self.assertEqual(pm.Project("factory").paths(), [])

    def test_never_takes_over_an_existing_folder(self):
        self.quota(q(0.1))
        (ROOT / "mine").mkdir(parents=True, exist_ok=True)
        (ROOT / "mine" / "notes.txt").write_text("keep")
        factory.LIST.write_text("## mine | Mine\nx\n")
        out, launch, said = self.step()
        self.assertIsNone(out)
        launch.assert_not_called()
        self.assertIn("not empty", said)
        self.assertFalse((ROOT / "mine" / ".git").exists())

    def test_no_decision_while_an_agent_works(self):
        pm.jsave(factory.STATE, {"one-idea": entry(runs=["a"])})
        with mock.patch.object(ag, "all_runs", return_value=[run("a", "running")]):
            self.assertRaises(ag.Refused, factory.drop, "one-idea")


if __name__ == "__main__":
    unittest.main()
