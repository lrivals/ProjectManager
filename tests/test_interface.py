"""Interface and orchestrators, with a fake `claude`: no token, no real data.

    python3 -m unittest discover tests
"""
import http.client
import json
import os
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ag, calls, finished, pm, pm_ui  # noqa: E402


class Orchestrators(unittest.TestCase):
    def setUp(self):
        self.p = pm.get_project("demo")

    def test_complete_mission(self):
        r = finished(ag.launch(self.p, "Do the work", ["Step 1"], mode="edit")["id"])
        self.assertEqual((r["status"], r["message"], r["cost"], r["turns"]), ("done", "Everything is done.", 0.25, 1))
        a = next(x for x in reversed(calls()) if "Step 1" in x["prompt"])
        self.assertIn("Do the work", a["prompt"])
        self.assertEqual(a["args"][a["args"].index("--permission-mode") + 1], "acceptEdits")
        self.assertNotIn("bypassPermissions", a["args"])
        self.assertNotIn("Do the work", " ".join(a["args"]))      # invisible in `ps`

    def test_french_mode_names(self):
        r = finished(ag.launch(self.p, "Read only", mode="analyse")["id"])
        self.assertEqual(r["mode"], "analysis")

    def test_question_then_answer(self):
        r = finished(ag.launch(self.p, "DOUBT")["id"])
        self.assertEqual((r["status"], r["message"]), ("question", "Which one do I choose?"))
        r2 = finished(ag.reply(r["id"], "Take B")["id"])
        self.assertEqual((r2["status"], r2["turns"], r2["cost"]), ("done", 2, 0.5))
        a = next(x for x in reversed(calls()) if x["prompt"] == "Take B")["args"]
        self.assertEqual(a[a.index("--resume") + 1], r["sid"])

    def test_end_of_session_reply(self):
        r = finished(ag.launch(self.p, "DOUBT")["id"])
        r2 = finished(ag.reply(r["id"], "fin de session DOUBT")["id"])
        self.assertEqual(r2["status"], "done")                    # finished, even if the agent asks again
        self.assertIn("report demo", calls()[-1]["prompt"])
        r3 = finished(ag.reply(r["id"], "DOUBT again")["id"])
        self.assertEqual(r3["status"], "question")

    def test_failure_shows_the_cause(self):
        r = finished(ag.launch(self.p, "CRASH")["id"])
        self.assertEqual(r["status"], "failed")
        self.assertIn("invalid key", r["message"])

    def test_stop(self):
        r = ag.launch(self.p, "LONG")
        with self.assertRaises(ag.Refused):
            ag.reply(r["id"], "again")
        ag.stop(r["id"])                                              # during start-up
        self.assertEqual(finished(r["id"])["status"], "stopped")
        r = ag.launch(self.p, "LONG")
        time.sleep(1.5)                                               # in the middle of the work
        ag.stop(r["id"])
        self.assertEqual(finished(r["id"])["status"], "stopped")

    def test_refusals(self):
        for kw in ({"mission": " "}, {"mission": "x", "mode": "bypass"}, {"mission": "x", "folder": "/etc"},
                   {"mission": "x", "budget": "0"}, {"mission": "x", "model": "--x"}, {"mission": "x", "worktree": True}):
            with self.assertRaises(ag.Refused, msg=str(kw)):
                ag.launch(self.p, **kw)
        for rid in ("../../etc", "20260101-000000-abcd"):
            with self.assertRaises(ag.Refused):
                ag.load_run(rid)

    def test_stream(self):
        rid = finished(ag.launch(self.p, "Read")["id"])["id"]
        s = ag.stream(rid)
        self.assertEqual([i["k"] for i in s.items], ["turn", "agent", "turn", "tool", "end"])
        self.assertEqual((s.agents["t1"]["title"], s.agents["t1"]["state"]), ("Item A", "done"))
        self.assertEqual(next(i for i in s.items if i["k"] == "tool")["a"], "t1")
        self.assertTrue(s.agents["t1"]["start"] < s.agents["t1"]["end"])
        self.assertEqual(len(ag.stream(rid).items), 5)               # reading again adds nothing

    def test_no_recursion(self):
        os.environ["PM_AGENT_RUN"] = "x"
        try:
            with self.assertRaises(ag.Refused):
                ag.launch(self.p, "x")
        finally:
            del os.environ["PM_AGENT_RUN"]


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), pm_ui.Handler)
        cls.srv.key = pm_ui.key()
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def req(self, path, body=None, key=True, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
        h = {"Cookie": f"pm_key={self.srv.key}"} if key else {}
        if body is not None:
            h["X-PM"] = "1"
        h.update({k.replace("_", "-"): v for k, v in headers.items()})
        c.request("POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        txt = r.read().decode()
        c.close()
        return r, json.loads(txt) if "json" in r.headers["Content-Type"] else txt

    def test_lock(self):
        self.assertEqual(oct(pm_ui.KEY.stat().st_mode & 0o777), "0o600")
        step = {"project": "demo", "text": "intruder"}
        for r, txt in (self.req("/", key=False), self.req("/api/state", key=False), self.req("/?k=wrong", key=False),
                       self.req("/api/state", Host="evil.example"),
                       self.req("/api/new-step", step, key=False), self.req("/api/new-step", step, X_PM="0"),
                       self.req("/api/new-step", step, Origin="http://evil.example")):
            self.assertEqual(r.status, 403)
            self.assertNotIn(self.srv.key, str(txt))
        self.assertNotIn("intruder", pm.Project("demo").card.read_text())
        r, _ = self.req(f"/?k={self.srv.key}", key=False)
        self.assertEqual((r.status, r.headers["Location"]), (303, "/"))
        self.assertIn("HttpOnly", r.headers["Set-Cookie"])

    def test_page_carries_its_language(self):
        r, html = self.req("/")
        self.assertEqual(r.status, 200)
        self.assertIn('<script type="application/json" id="i18n">', html)
        self.assertIn('<html lang="en">', html)
        csp = r.headers["Content-Security-Policy"]
        self.assertEqual(csp.count("sha256-"), 2)                     # the data block is not a script to allow

    def test_state_and_version(self):
        _, s = self.req("/api/state")
        self.assertIn("demo", [p["id"] for p in s["projects"]])
        self.assertEqual(self.req("/api/state?v=" + s["v"])[1], {"v": s["v"]})

    def test_steps(self):
        self.assertEqual(self.req("/api/new-step", {"project": "demo", "text": "Write\n## Trap"})[0].status, 200)
        p = pm.Project("demo")
        self.assertIn("- [ ] Write ## Trap", p.sections["steps"])
        self.assertEqual(self.req("/api/step", {"project": "demo", "text": "Write ## Trap", "done": True})[0].status, 200)
        p.load()
        self.assertIn("- [x] Write ## Trap", p.sections["steps"])
        r, d = self.req("/api/step", {"project": "demo", "text": "Gone", "done": True})
        self.assertEqual(r.status, 400)
        self.assertIn("changed", d["error"])

    def test_card(self):
        ok = [("status", "paused"), ("status", "active"), ("priority", "2"), ("progress", "40"), ("due", "2027-01-15"), ("due", "")]
        ko = [("status", "pirate"), ("priority", "9"), ("progress", "140"), ("due", "tomorrow"), ("paths", "/etc"), ("name", "x")]
        for c, v in ok + ko:
            r, _ = self.req("/api/card", {"project": "demo", "field": c, "value": v})
            self.assertEqual(r.status, 200 if (c, v) in ok else 400, (c, v))
        self.assertEqual(pm.Project("demo").progress(), 40)

    def test_simultaneous_writes(self):
        threads = [threading.Thread(target=self.req, args=("/api/new-step", {"project": "demo", "text": f"thread {i}."}))
                   for i in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        txt = pm.Project("demo").sections["steps"]
        self.assertEqual([i for i in range(12) if f"thread {i}." not in txt], [])

    def test_launch(self):
        r, d = self.req("/api/launch", {"project": "demo", "mission": "From the page", "steps": []})
        self.assertEqual(r.status, 200)
        finished(d["id"])
        _, x = self.req(f"/api/runs/{d['id']}?since=0")
        self.assertEqual((x["run"]["status"], x["total"]), ("done", 5))
        self.assertEqual(self.req("/api/runs/..%2f..")[0].status, 404)


if __name__ == "__main__":
    unittest.main()
