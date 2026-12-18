"""Decision briefs: source checks, state, interface and Telegram. No real AI call.

    python3 -m unittest discover tests
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ag, pm, pm_ui  # noqa: E402
from test_docs import repo  # noqa: E402
from test_telegram import Fake  # noqa: E402

import pm_brief  # noqa: E402
import pm_explore  # noqa: E402
import pm_today  # noqa: E402

STEP = "Settle the licence and the supplier"


def question(q="Which licence?", excerpt="Status: open", file="decisions/0006-licences.md", **k):
    return {"question": q, "context": "Context.", "options": [{"choice": "MIT", "pro": "simple", "con": ""},
            {"choice": "GPL", "pro": "", "con": "constraining"}], "recommendation": "MIT", "reason": "R.",
            "source": {"file": file, "excerpt": excerpt}, **k}


def brief(*questions, step=STEP):
    return {"step": step, "summary": "The project must choose.", "stakes": "Nothing leaves before.", "questions": list(questions)}


def write(p, *briefs, cause=""):
    with mock.patch.object(pm_explore, "call", return_value=(None if cause else {"briefs": list(briefs)}, 0.1, cause)) as m:
        e = pm_brief.run(p.id)
    return e, m


class Briefs(unittest.TestCase):
    def test_writing_and_checks(self):
        p = repo(STEP + " @me", "Review the code @me", "Code @ai")
        self.assertEqual(pm_brief.to_explain(p), [STEP])
        e, m = write(p, brief(question(), question("Made up?", excerpt="sentence absent from the file"),
                              question("No choice?", options=[{"choice": "MIT"}, {"choice": "mit"}]),
                              question("Unknown advice?", recommendation="BSD")), brief(question(), step="Step never asked"))
        self.assertIn(STEP, m.call_args.args[1])
        f = pm_brief.brief(p, STEP + " @me @size(S)")
        self.assertEqual([(q["question"], q["recommendation"]) for q in f["questions"]], [("Which licence?", "MIT"), ("Unknown advice?", "")])
        self.assertEqual((len(e["briefs"]), f["changed"], pm_brief.to_explain(p)), (1, False, []))
        x = next(x for x in pm_today.today()["for_you"] if x["project"] == p.id and x["title"] == STEP)
        self.assertEqual(x["detail"], "The project must choose.")
        self.assertIn("− constraining", pm_brief.as_text(f))
        with mock.patch.object(pm_brief.time, "time", return_value=time.time() - 9999):
            write(p, brief(question()))
        e = pm_brief.read(p.id)
        e["briefs"][next(iter(e["briefs"]))]["ts"] = 1
        pm_brief._write(p.id, briefs=e["briefs"])
        self.assertEqual((pm_brief.brief(p, STEP)["changed"], pm_brief.to_explain(p)), (True, [STEP]))

    def test_failure_keeps_the_briefs(self):
        p = repo(STEP + " @me")
        write(p, brief(question()))
        pm.add_step(p, "Choose the board @me")
        e, _ = write(p, cause="No network")
        self.assertEqual((e["state"], e["message"], len(e["briefs"])), ("failed", "No network", 1))
        e, _ = write(p, brief(question(excerpt="nothing like it here"), step="Choose the board"))
        self.assertIn("source checks", e["message"])

    def test_server(self):
        p = repo(STEP + " @me")
        with mock.patch.object(pm, "detach") as d:
            pm_ui.ACTIONS["explain"]({"project": p.id, "text": STEP + " @me"})
            self.assertEqual(d.call_args.args, ("brief", p.id, "--background", "--step", STEP))
            with self.assertRaises(ag.Refused):
                pm_ui.ACTIONS["explain"]({"project": p.id})
        pm_brief._write(p.id, state="")
        write(p, brief(question()))
        self.assertEqual(pm_ui.brief({"project": p.id, "text": STEP})["brief"]["stakes"], "Nothing leaves before.")
        d = next(x for x in pm_ui.state()["projects"] if x["id"] == p.id)
        self.assertEqual((d["brief"]["left"], d["steps"][0]["summary"]), (0, "The project must choose."))

    def test_labelled_title(self):
        p = repo(STEP + " @me", "Choose the board @me")
        e, _ = write(p, brief(question(), step="STEP 1: " + STEP), brief(question(), step="Step 2: choose the board"))
        self.assertEqual(len(e["briefs"]), 2)

    def test_postpone(self):
        p = repo(STEP + " @me @size(S)")
        here = lambda b: [x["title"] for x in pm_today.today()[b] if x["project"] == p.id]      # noqa: E731
        pm_ui.ACTIONS["postpone"]({"project": p.id, "text": STEP + " @me @size(S)", "due": "2099-01-01"})
        self.assertEqual((here("for_you"), pm.step_lines(pm.Project(p.id))),
                         ([], [f"- [ ] {STEP} @wait(postponed by you) @size(S) @due(2099-01-01)"]))
        pm.retype(p, pm.step_lines(pm.Project(p.id))[0][6:], due=pm.today())
        self.assertEqual(here("for_you"), [STEP])
        pm_explore._save(p.id, {"items": [{"id": "aa", "kind": "decision", "status": "proposed", "question": "Which board?",
                                           "reason": "", "options": ["A", "B"], "source": {}}]})
        pm_ui.ACTIONS["postpone"]({"project": p.id, "id": "aa"})
        self.addCleanup(pm.Project(p.id).update, status="done")      # does not jump ahead in the other tests
        self.assertIn("- [ ] Which board? @wait(postponed by you)", pm.step_lines(pm.Project(p.id)))
        self.assertEqual(pm.recent_decisions(p.id), [])

    def test_french_postponed_step_comes_back(self):
        p = repo(f"{STEP} @attente(reportée par toi) @pour({pm.today()})")
        self.assertIn(STEP, [x["title"] for x in pm_today.today()["for_you"] if x["project"] == p.id])


class Telegram(Fake):
    def test_step_by_step_then_launch(self):
        p = repo(STEP + " @me")
        self.bot.watch()
        write(p, brief(question(), question("Which supplier?", options=[{"choice": "A"}, {"choice": "B"}], recommendation="")))
        self.bot.watch()
        self.assertIn("The project must choose", self.texts()[-1])
        self.bot.step(p.id, STEP + " @me")
        self.assertIn("2 questions", self.texts()[-1])
        self.press("See the options")
        self.assertIn("constraining", self.texts()[-1])
        self.press("2. GPL")
        self.write("A third one", reply_to=len(self.sent))
        self.assertEqual(pm.recent_decisions(p.id)[-1]["choice"], "Which licence? GPL ; Which supplier? A third one")
        self.assertIn("[x] " + STEP, pm.Project(p.id).sections["steps"])
        self.press("Launch an agent to apply it")
        self.assertIn("Which supplier? A third one", self.texts()[-1])
        self.assertEqual([r for r in ag.all_runs() if r["project"] == p.id], [])

    def test_postpone(self):
        p = repo(STEP + " @me")
        self.bot.step(p.id, STEP + " @me")
        self.press("Postpone")
        self.press("No date")
        self.assertEqual(pm.step_lines(pm.Project(p.id)), [f"- [ ] {STEP} @wait(postponed by you)"])

    def test_without_brief(self):
        p = repo(STEP + " @me")
        self.bot.step(p.id, STEP + " @me")
        with mock.patch.object(pm, "detach") as d:
            self.press("Explain this decision")
        self.assertTrue(d.called)


if __name__ == "__main__":
    unittest.main()
