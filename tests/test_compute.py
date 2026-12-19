"""Compute: admission of heavy jobs, forecast, real runs without systemd, orchestrators, interface and Telegram.

    python3 -m unittest discover tests
"""
import contextlib
import datetime as dt
import io
import os
import shutil
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["PM_NO_SYSTEMD"] = "1"           # never a real scope in the tests
os.environ["PM_IDLE_SECONDS"] = "0"         # you are at the computer
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ag, pm, pm_ui  # noqa: E402
from test_tracking import project  # noqa: E402
from test_telegram import Fake  # noqa: E402

import pm_compute as pc  # noqa: E402
import pm_today  # noqa: E402

CAP = {"threads": 20, "ram": 60.0, "free": 50.0, "gpu": False, "share": 0.6, "margin": 4}


def job(i, project="a", cpus=4, ram=4.0, gpu=False, created=0.0, hours=None, status="queued", **k):
    return {"id": i, "project": project, "cpus": cpus, "ram": ram, "gpu": gpu, "created": created, "hours": hours,
            "status": status, "kind": "local", "start": k.pop("start", None), **k}


def wait_for(jid, *states, s=20):
    limit = time.time() + s
    while time.time() < limit:
        j = pc.load_job(jid)
        if j["status"] in states:
            return j
        time.sleep(0.05)
    raise AssertionError(f"{j['status']} instead of {states}")


def fake_run(test, p):
    """A finished orchestrator of project p, to stand for the one that asks."""
    rid = f"20260102-000000-{os.urandom(2).hex()}"
    (ag.RUNS / rid).mkdir(parents=True)
    test.addCleanup(shutil.rmtree, ag.RUNS / rid)
    ag.save_run({"id": rid, "project": p.id, "name": p.name, "mission": "m", "steps": [], "model": "opus",
                 "mode": "auto", "budget": 1, "folder": str(p.paths()[0]), "worktree": False, "sid": "s",
                 "created": 1, "start": 1, "end": 1, "turns": 1, "cost": 0, "status": "done", "message": ""})
    return rid


class Admission(unittest.TestCase):
    """admit() and fits() are pure: a machine of 20 threads and 60 GB, simulated."""
    NOW = 1_000_000.0

    def test_share_depends_on_presence(self):
        q = [job("x", cpus=14)]
        self.assertEqual(pc.admit(q, [], CAP, self.NOW, {})[0], [])                       # 60 % of 20 = 12
        self.assertEqual(pc.admit(q, [], {**CAP, "share": 0.9}, self.NOW, {})[0], q)      # 90 % = 18

    def test_running_jobs_count(self):
        start, why = pc.admit([job("x", cpus=6)], [job("r", cpus=8, status="running")], CAP, self.NOW, {})
        self.assertEqual(start, [])
        self.assertIn("4", why["x"])

    def test_memory_guards(self):
        self.assertFalse(pc.fits(job("x", ram=40), [], CAP)[0])                          # over 60 % of 60 GB
        self.assertFalse(pc.fits(job("x", ram=8), [], {**CAP, "free": 10})[0])           # 8 + 4 of margin > 10
        self.assertTrue(pc.fits(job("x", ram=8), [], {**CAP, "free": None})[0])

    def test_gpu(self):
        self.assertFalse(pc.fits(job("x", gpu=True), [], CAP)[0])
        ok = {**CAP, "gpu": True}
        self.assertTrue(pc.fits(job("x", gpu=True), [], ok)[0])
        self.assertFalse(pc.fits(job("x", gpu=True), [job("r", gpu=True, status="running")], ok)[0])

    def test_priority_then_age(self):
        q = [job("old", project="low", cpus=8, created=1), job("new", project="high", cpus=8, created=2)]
        start, why = pc.admit(q, [], CAP, self.NOW, {"high": 100, "low": 10})
        self.assertEqual([j["id"] for j in start], ["new"])
        self.assertIn("old", why)

    def test_a_small_job_passes_a_big_one(self):
        q = [job("big", cpus=10, created=self.NOW - 60), job("small", cpus=2, created=self.NOW)]
        start, _ = pc.admit(q, [job("r", cpus=6, status="running")], CAP, self.NOW, {})
        self.assertEqual([j["id"] for j in start], ["small"])

    def test_unless_the_big_one_waited_too_long(self):
        q = [job("big", cpus=10, created=self.NOW - 7 * 3600), job("small", cpus=2, created=self.NOW)]
        start, why = pc.admit(q, [job("r", cpus=6, status="running")], CAP, self.NOW, {})
        self.assertEqual(start, [])
        self.assertIn("small", why)

    def test_or_was_put_first(self):
        q = [job("big", cpus=10, created=self.NOW, first=True), job("small", cpus=2, created=self.NOW - 60)]
        self.assertEqual(pc.admit(q, [job("r", cpus=6, status="running")], CAP, self.NOW, {})[0], [])

    def test_quotas_shrink_when_you_come_back(self):
        run = [job("a", cpus=12, status="running"), job("b", cpus=6, status="running")]
        self.assertEqual(pc.quota_for(run[0], run, {**CAP, "share": 0.9}), 1200)          # 18 declared, 18 allowed
        self.assertEqual(pc.quota_for(run[0], run, CAP), 800)                             # 12 allowed: 2/3 each


class Forecast(unittest.TestCase):
    def test_who_starts_when(self):
        now = dt.datetime(2026, 6, 1, 10, 0).astimezone().timestamp()
        jobs = [job("r", cpus=8, status="running", start=now - 3600, hours=2),
                job("b", cpus=8, hours=1, created=1), job("c", cpus=8, created=2), job("d", cpus=8, hours=1, created=3)]
        f = pc.forecast(jobs, {**CAP, "free": None}, now, {}, True)
        self.assertEqual(f["r"]["end"], now + 3600)
        self.assertEqual((f["b"]["start"], f["b"]["end"]), (now + 3600, now + 7200))      # 8 + 8 > 12 until r ends
        self.assertEqual((f["c"]["start"], f["c"]["end"]), (now + 7200, None))            # no estimate: no end
        night = dt.datetime(2026, 6, 1, 23, 0).astimezone().timestamp()
        self.assertEqual(f["d"]["start"], night)                                          # c never ends: 18 at night


class Runs(unittest.TestCase):
    def setUp(self):
        self.p = project([])

    def test_done_failed_and_log(self):
        a = pc.add(self.p, "echo hello && sleep 0.3", cpus=1, ram=0.2, hours=0.01, by="")
        b = pc.add(self.p, "echo oops >&2; exit 3", cpus=1, ram=0.2, by="")
        ja, jb = wait_for(a["id"], "done", "failed"), wait_for(b["id"], "done", "failed")
        self.assertEqual((ja["status"], ja["exit"]), ("done", 0))
        self.assertEqual((jb["status"], jb["exit"]), ("failed", 3))
        self.assertIn("hello", pc.tail(a["id"]))
        self.assertIn("oops", pc.tail(b["id"]))
        self.assertEqual(ja["folder"], str(self.p.paths()[0]))
        self.assertFalse(ja["limited"])

    def test_stop_and_the_next_one_leaves(self):
        room = int(pc.share(True) * (os.cpu_count() or 1))
        big = pc.add(self.p, "sleep 30", cpus=room, ram=0.2, by="")
        self.assertEqual(wait_for(big["id"], "running")["status"], "running")
        small = pc.add(self.p, "true", cpus=1, ram=0.2, by="")
        self.assertEqual(pc.load_job(small["id"])["status"], "queued")
        self.assertIn(str(room), pc.load_job(small["id"])["why"])
        time.sleep(0.3)
        pc.stop(big["id"])
        self.assertEqual(wait_for(big["id"], "stopped", "done", "failed")["status"], "stopped")
        self.assertEqual(wait_for(small["id"], "done", "failed")["status"], "done")

    def test_removed_from_the_queue_and_retried(self):
        jid = pc.add(self.p, "true", cpus=1, ram=0.2, by="")["id"]
        if pc.load_job(jid)["status"] == "queued":
            pc.stop(jid)
        wait_for(jid, "stopped", "done")
        again = pc.retry(jid)
        self.assertNotEqual(again["id"], jid)
        self.assertEqual(wait_for(again["id"], "done", "failed")["status"], "done")

    def test_dead_watcher(self):
        j = pc.add(self.p, "sleep 30", cpus=1, ram=0.2, by="")
        wait_for(j["id"], "running")
        while not pc.load_job(j["id"]).get("child"):
            time.sleep(0.05)
        os.kill(pc.load_job(j["id"])["pid"], 9)
        time.sleep(0.3)
        pc.tick(time.time() + 10)
        self.assertEqual(pc.load_job(j["id"])["status"], "interrupted")

    def test_refusals(self):
        with self.assertRaises(ag.Refused):
            pc.add(self.p, "", by="")
        with self.assertRaises(ag.Refused):
            pc.add(self.p, "x", cpus=10_000, by="")
        with self.assertRaises(ag.Refused):
            pc.add(self.p, "x", folder="/", by="")
        with mock.patch.object(pc, "gpu", return_value={"name": "Card", "usable": False, "driver": "nouveau"}):
            with self.assertRaisesRegex(ag.Refused, "nouveau"):
                pc.add(self.p, "x", gpu_=True, by="")
        with self.assertRaises(ag.Refused):
            pc.add(self.p, "colab run", colab=True, by="")         # no duration

    def test_colab_is_followed_not_launched(self):
        j = pc.add(self.p, "training on Colab", hours=4, colab=True, by="")
        self.assertEqual((j["status"], j["kind"], j["cpus"]), ("running", "colab", 0))
        self.assertEqual(pc.done(j["id"])["status"], "done")


class Orchestrators(unittest.TestCase):
    def test_approval_unless_full_autonomy(self):
        p, q = project([]), project([], autonomy="full")
        a = pc.add(p, "true", cpus=1, ram=0.2, by=fake_run(self, p))
        b = pc.add(q, "true", cpus=1, ram=0.2, by=fake_run(self, q))
        self.assertEqual(a["status"], "approval")
        self.assertNotEqual(b["status"], "approval")
        with mock.patch.dict(os.environ, PM_AGENT_RUN=a["by"]):
            with self.assertRaises(ag.Refused):
                pc.approve(a["id"])                                  # an agent does not approve its own job
        pc.approve(a["id"])
        self.assertEqual(wait_for(a["id"], "done", "failed")["status"], "done")

    def test_own_project_and_ceiling(self):
        p, other = project([]), project([])
        with self.assertRaisesRegex(ag.Refused, "own project"):
            pc.add(p, "true", by=fake_run(self, other))
        top = int(pc.cfg("compute_agent_share") * (os.cpu_count() or 1))
        with self.assertRaises(ag.Refused):
            pc.add(p, "true", cpus=top + 1, by=fake_run(self, p))

    def test_environment_marks_the_agent(self):
        p = project([])
        rid = fake_run(self, p)
        with mock.patch.dict(os.environ, PM_AGENT_RUN=rid):
            self.assertEqual(pc.add(p, "true", cpus=1, ram=0.2)["by"], rid)

    def test_instructions_mention_the_queue(self):
        self.assertIn("job add", ag.SYSTEM)
        self.assertIn("job add", pm.template("claude_local.md"))


class Machine(unittest.TestCase):
    def test_owner_by_folder_or_command_line(self):
        R = [("/w/proj/sub", "sub"), ("/w/proj", "proj")]
        self.assertEqual(pc.owner(["/w/proj/sub/x"], R), "sub")
        self.assertEqual(pc.owner(["/tmp/run", "/w/proj/.venv/bin/python"], R), "proj")
        self.assertIsNone(pc.owner(["/w/project"], R))

    def test_measure(self):
        m = pc.machine()
        self.assertGreaterEqual(m["threads"], 1)
        self.assertGreater(m["ram_total"], 0)
        self.assertTrue(0 <= m["load"] <= 1)
        self.assertTrue(m["active"])                                 # PM_IDLE_SECONDS=0
        self.assertFalse(m["limits"])                                # PM_NO_SYSTEMD

    def test_away(self):
        with mock.patch.dict(os.environ, PM_IDLE_SECONDS="3600"), mock.patch.dict(pc._ACTIVE, ts=0, v=None):
            self.assertFalse(pc.activity()[0])
            self.assertEqual(pc.capacity()["share"], pc.cfg("compute_idle"))
        pc._ACTIVE.update(ts=0, v=None)

    def test_cli(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            pm.main(["machine"])
            pm.main(["jobs"])
        self.assertIn("threads", out.getvalue())


class Interface(unittest.TestCase):
    def test_state_today_and_actions(self):
        p = project([])
        j = pc.add(p, "python train.py", cpus=1, ram=0.2, hours=1, by=fake_run(self, p))
        s = pm_ui.state()
        self.assertIn(j["id"], [x["id"] for x in s["jobs"]])
        self.assertFalse(any("pid" in x for x in s["jobs"]))
        mine = [x for x in s["today"]["for_you"] if x.get("job") == j["id"]]
        self.assertEqual(mine[0]["kind"], "job")
        self.assertIn("1 threads", mine[0]["detail"])
        pm_ui.ACTIONS["job-stop"]({"job": j["id"]})
        self.assertEqual(pc.load_job(j["id"])["status"], "stopped")
        self.assertIn("forecast", pc.view()["jobs"][0])
        self.assertNotIn(j["id"], [x.get("job") for x in pm_today.today()["for_you"]])


class JobsTelegram(Fake):
    def test_jobs_and_approval(self):
        p = project([])
        rid = fake_run(self, p)
        self.bot.watch()                                             # first passes: the history is not news
        self.bot.watch()
        j = pc.add(p, "python train.py", cpus=1, ram=0.2, by=rid)
        self.bot.watch()
        self.assertTrue(any("python train.py" in x for x in self.texts()))
        self.press("Approve")
        self.assertNotEqual(pc.load_job(j["id"])["status"], "approval")
        wait_for(j["id"], "done", "failed")
        self.write("/jobs")
        self.assertIn("Machine", self.texts()[-1])

    def test_hidden_project(self):
        p = project([], telegram="no")
        self.bot.watch()
        self.bot.watch()
        pc.add(p, "secret-training", cpus=1, ram=0.2, by=fake_run(self, p))
        self.bot.watch()
        self.write("/jobs")
        self.assertFalse(any("secret-training" in x for x in self.texts()))


if __name__ == "__main__":
    unittest.main()
