"""Telegram, with a fake API: no real message, no network.

    python3 -m unittest discover tests
"""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ag, finished, pm  # noqa: E402
from test_tracking import project  # noqa: E402

import pm_explore  # noqa: E402
import pm_telegram as tg  # noqa: E402

ME = {"id": 7, "type": "private"}


class Fake(unittest.TestCase):
    def setUp(self):
        tg.STATE.unlink(missing_ok=True)
        self.sent, self.outage = [], None
        self.bot = tg.Bot({"token": "SECRET", "bot": "b", "user": 7, "chat": 7}, self.api)
        self.bot.state["morning"] = pm.today()     # between 8 am and noon the summary would come last and hide the rest

    def api(self, method, **k):
        if self.outage and method == "sendMessage":
            raise self.outage
        self.sent.append((method, k))
        return {"message_id": len(self.sent)}

    def texts(self):
        return [k["text"] for m, k in self.sent if m == "sendMessage"]

    def write(self, text, reply_to=None, sender=7, chat=None):
        m = {"from": {"id": sender}, "chat": chat or ME, "text": text}
        if reply_to:
            m["reply_to_message"] = {"message_id": reply_to}
        self.bot.handle({"message": m})

    def press(self, start, sender=7):
        """Press the last button whose text starts with `start`."""
        for m, k in reversed(self.sent):
            for row in k.get("reply_markup", {}).get("inline_keyboard", []):
                for b in row:
                    if "url" in b:
                        continue
                    self.assertLessEqual(len(b["callback_data"].encode()), 64)
                    if b["text"].startswith(start):
                        return self.bot.handle({"callback_query": {"id": "1", "from": {"id": sender}, "data": b["callback_data"],
                                                                   "message": {"message_id": 1, "chat": ME}}})
        raise AssertionError(f"no button {start!r}")

    def propose(self, p, **item):
        pm_explore._save(p.id, {"project": p.id, "state": "done", "end": time.time(), "items": [
            {"id": "abcd1234", "status": "proposed", "ts": time.time(), "reason": "r", "source": {"file": "f", "excerpt": "x"}, **item}]})


class Access(Fake):
    def test_strangers_ignored(self):
        project(["A @ai"])
        self.write("/today", sender=8)
        self.write("/today", chat={"id": -5, "type": "group"})
        self.write("/today", chat={"id": 7, "type": "group"})
        self.bot.handle({"edited_message": {}})
        self.assertEqual(self.sent, [])
        self.write("/launch")
        n = len(self.sent)
        self.press("1", sender=8)
        self.assertEqual(len(self.sent), n)

    def test_hidden_project(self):
        p = project(["Secret step @ai", "Other secret @me"], telegram="no", priority="1")
        for s in ("/today", "/launch", "/agents", "/explore", f"/explore {p.id}", f"/mission {p.id} do it", "/projects",
                  f"/projects {p.id}", "/decisions", "/check", "/waiting", "/journal", "/jour"):
            self.write(s)
        self.assertNotIn("secret", " ".join(self.texts()).lower())
        self.assertNotIn(p.id, " ".join(self.texts()))
        self.assertIn("hidden", self.texts()[0])
        r = ag.launch(p, "secret mission")
        self.bot.watch()
        finished(r["id"])
        self.bot.state["runs"][r["id"]] = "running:0"
        self.bot.watch()
        self.assertIn("hidden project", self.texts()[-1] + self.texts()[-2])
        self.assertNotIn("secret", " ".join(self.texts()).lower())
        with self.assertRaises(ag.Refused):
            self.bot.run(r["id"])

    def test_french_card_value_hides_too(self):
        p = project(["Étape cachée @ia"])
        q = pm.Project(p.id)
        q.meta["telegram"] = "non"
        self.assertFalse(tg.visible(q))

    def test_pairing(self):
        seen, code = [], []

        def api(token, method, **k):
            if method == "getMe":
                return {"username": "b"}
            seen.append(k["offset"])
            msg = lambda i, s: {"update_id": i, "message": {"from": {"id": i}, "chat": {"id": i, "type": "private"}, "text": s}}  # noqa: E731
            return [msg(1, "/start 00000000x"), msg(2, "hello"), msg(3, f"/start {code[0]}")] if k["offset"] == 0 else []
        c = tg.pair("J", api, say=lambda s: code.append(s.split("/start ")[1][:8]))
        self.assertEqual((c["user"], c["chat"]), (3, 3))
        self.assertEqual(seen[-1], 4)
        with self.assertRaises(ag.Refused):
            tg.pair("J", lambda j, m, **k: {"username": "b"} if m == "getMe" else [], delay=0.01, say=lambda s: None)

    def test_private_files_and_token(self):
        tg.private(tg.CONF, {"token": "SECRET"})
        self.assertEqual(os.stat(tg.CONF).st_mode & 0o777, 0o600)
        tg.CONF.unlink()
        with mock.patch.object(tg.urllib.request, "urlopen", side_effect=OSError("https://api.telegram.org/botSECRET/x")):
            with self.assertRaises(tg.Outage) as c:
                tg.call_api("SECRET", "getMe")
        self.assertNotIn("SECRET", str(c.exception))


class Gestures(Fake):
    def test_launch_confirmed_and_only_once(self):
        p = project(["Write the module @ai @size(S)"], priority="1")
        self.write(f"/mission {p.id} Check <b>everything</b>")
        self.assertEqual([r for r in ag.all_runs() if r["project"] == p.id], [])
        self.assertIn("&lt;b&gt;everything", self.texts()[-1])
        self.press("Cancel")
        self.write("/launch")
        self.press("1")
        self.press("Launch an agent")
        self.assertIn("Launch an agent?", self.texts()[-1])
        i = len(self.sent)
        self.press("Launch, autonomous")
        self.sent.append(self.sent[i - 1])
        self.press("Launch, autonomous")
        runs = [r for r in ag.all_runs() if r["project"] == p.id]
        self.assertEqual([(r["steps"], r["mode"]) for r in runs], [(["Write the module @ai @size(S)"], "auto")])
        self.assertIn("no longer valid", self.texts()[-1])
        finished(runs[0]["id"])

    def test_end_answer_and_resume(self):
        p = project()
        self.bot.watch()
        r = ag.launch(p, "DOUBT about the choice")
        finished(r["id"])
        self.outage = tg.Outage(0, "cut")
        with self.assertRaises(tg.Outage):
            self.bot.watch()
        self.outage = None
        self.bot.watch()                         # the news was not lost
        self.assertIn("Which one do I choose", self.texts()[-1])
        n = len(self.sent)
        self.bot.watch()
        self.assertEqual(len(self.sent), n)
        self.write("the first one", reply_to=n)
        self.assertIn("resumes", self.texts()[-1])
        self.assertEqual(finished(r["id"])["turns"], 2)

    def test_decide_by_button_then_by_text(self):
        p = project(["Which licence @me"], priority="1", due=pm.today())
        item = dict(kind="decision", question="Which licence", options=["MIT", "GPL"], recommendation="MIT", choice="")
        self.propose(p, **item)
        self.write("/decisions")
        self.assertIn("Which licence", self.texts()[-1])
        self.bot.see("p:abcd1234")              # other tests may leave agents' questions, which come first
        self.press("GPL")
        self.assertEqual(pm.recent_decisions(p.id)[-1]["choice"], "GPL")
        self.assertIn("[x] Which licence", pm.Project(p.id).sections["steps"])
        self.propose(p, **item)
        self.bot.decision(p.id, "abcd1234")
        self.write("Apache", reply_to=len(self.sent))
        self.assertEqual(pm.recent_decisions(p.id)[-1]["choice"], "Apache")

    def test_decide_a_step_of_mine(self):
        p = project(["Decide on stop 3 @me", "Choose the journal @me"], priority="1")
        self.write(f"/projects {p.id}")
        self.press("Steps")
        self.press("1")
        self.press("Decide")
        self.assertEqual(self.sent[-1][1]["reply_markup"], {"force_reply": True})
        self.write("We carry on with L07")       # without "reply"
        self.bot.step(p.id, "Choose the journal @me")
        self.write("IEEE", reply_to=len(self.sent))
        self.assertEqual([(d["question"], d["choice"]) for d in pm.recent_decisions(p.id)],
                         [("Decide on stop 3", "We carry on with L07"), ("Choose the journal", "IEEE")])
        self.assertEqual(pm.step_lines(pm.Project(p.id)), ["- [x] Decide on stop 3 @me", "- [x] Choose the journal @me"])
        self.assertIn("We carry on with L07", pm.Project(p.id).timeline()[-2]["text"])
        self.write("a lone text")                # the question is closed: it is filed nowhere
        self.assertEqual(len(pm.recent_decisions(p.id)), 2)

    def test_set_up_a_project(self):
        p = project(["A"])
        for start, text in (("Due date", "2027-01-15"), ("Progress", "40 %"), ("Add a step", "Review the plan")):
            self.write(f"/projects {p.id}")
            self.press(start)
            self.write(text)
        self.press("For an agent")
        self.write(f"/projects {p.id}")
        self.press("Priority")
        self.press("2")
        self.bot.step(p.id, "A")
        self.press("Waiting for…")
        self.write("the board")
        self.bot.step(p.id, "A @wait(the board)")
        self.press("Due date")
        self.write("tomorrow")
        self.assertIn("Date refused", self.texts()[-1])
        q = pm.Project(p.id)
        self.assertEqual([q.meta[k] for k in ("due", "progress", "priority")], ["2027-01-15", "40", "2"])
        self.assertEqual(pm.step_lines(q), ["- [ ] A @wait(the board)", "- [ ] Review the plan @ai"])

    def test_proposals_and_corrections(self):
        p = project(["Old step @me"], priority="1")
        self.propose(p, kind="correction", section="steps", old="- [ ] Old step @me", new="")
        self.write("/check")
        self.assertIn("The card contradicts", self.texts()[-1])
        self.bot.see("p:abcd1234")
        self.press("Correct the card")
        self.assertIn("[x] Old", pm.Project(p.id).sections["steps"])
        self.propose(p, kind="step", title="Write the bench", who="ai", wait="", size="S", criterion="green", mission="Do the bench")
        self.bot.result(p, pm_explore.read(p.id))
        self.press("Launch: Write the bench")
        self.assertIn("Do the bench", self.texts()[-1])
        self.press("Keep")
        self.assertIn("Write the bench @ai", pm.Project(p.id).sections["steps"])

    def test_launch_several(self):
        ps = [project([f"Task {i} @ai"], priority="1", due=pm.today()) for i in range(2)]
        self.write("/launch")
        self.press("Launch several")
        keys = [x["key"] for x in self.bot.elements("ready")[0][:8]]
        for p in ps:
            self.press(str(1 + next(i for i, c in enumerate(keys) if p.id in c)))
        self.assertEqual([m for m, _ in self.sent[-4:] if m == "editMessageText"], ["editMessageText"] * 2)
        self.press("Review and launch (2)")
        self.assertIn("Launch 2 agent(s)?", self.texts()[-1])
        self.press("Analysis only")
        runs = [r for r in ag.all_runs() if r["project"] in [p.id for p in ps]]
        self.assertEqual([r["mode"] for r in runs], ["analysis"] * 2)
        for r in runs:
            finished(r["id"])

    def test_journal_without_hidden_project(self):
        p, q = project(), project(telegram="no")
        pm.write_report(p, "Visible work")
        pm.write_report(q, "Confidential work")
        self.write("/journal")
        self.assertIn("Visible work", self.texts()[-1])
        self.assertNotIn("Confidential", self.texts()[-1])

    def test_every_screen_holds(self):
        p = project([f"Step number {i} " + "very long " * 30 + q for i in range(12) for q in ("@ai", "@me", "@wait(x)", "")],
                    priority="1")
        self.addCleanup(lambda: pm.Project(p.id).update(status="done"))     # does not jump ahead in the other tests
        for s in ("/today", "/decisions", "/launch", "/agents", "/projects", "/check", "/waiting", "/explore", "/journal",
                  "/settings", "/help", f"/projects {p.id}"):
            self.write(s)
            self.assertFalse(self.texts()[-1].startswith("⚠"), (s, self.texts()[-1]))
        for _ in range(2):
            self.write("/launch")
            self.press("More")
        self.press("Launch several")
        self.assertLess(max(len(x) for x in self.texts()), 4096)

    def test_formatting_refused(self):
        refused = iter([tg.Outage(400, "can't parse entities")])

        def api(method, **k):
            if "parse_mode" in k:
                for x in refused:
                    raise x
            return self.api(method, **k)
        self.bot.api = api
        self.bot.say("<b>a &lt; b</b>")
        self.assertEqual(self.texts(), ["a < b"])

    def test_plain_text(self):
        self.assertEqual(tg.plain("## Done\n| a | b |\n|---|---|\n**x** <y> `z`"), "<b>Done</b>\na · b\n<b>x</b> &lt;y&gt; <code>z</code>")


if __name__ == "__main__":
    unittest.main()
