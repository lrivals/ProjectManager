"""Friday decks: one Beamer deck (tex + pdf) and one HTML slideshow per project that moved."""
import datetime as dt
import json
import shutil
import subprocess
import unittest
from unittest import mock

from common import pm

import pm_slides

ANSWER = {"title": "A <b>week</b>", "subtitle": "ok & done",
          "context": {"bullets": ["What it is for", "Where it stood"],
                      "diagram": {"type": "hub", "center": "Core", "items": ["A", "B", "C"]}},
          "done": [{"title": f"Item {i} $ & _", "bullets": ["Item <script>delivered</script> → 100 %"],
                    "diagram": d} for i, d in enumerate([
                        {"type": "flow", "steps": ["In", "Model", "Out"], "new": [1, 9]},
                        {"type": "before_after", "before": ["slow"], "after": ["fast"]},
                        {"type": "bars", "items": [{"label": "tests", "value": "65"}, {"label": "bad", "value": "x"}]},
                        {"type": "numbers", "items": [{"value": "932", "label": "tests"}]},
                        {"type": "unknown"}, None, None, None])],
          "next": [{"text": "Decide the licence", "who": "me"}, {"text": "Write the tests", "who": "robot"}]}
PDFLATEX = bool(shutil.which("pdflatex"))
FRIDAY = dt.datetime(2026, 12, 18, 18)            # the decks cover Saturday 12 to Friday 18


def fake_pdf(f):
    pdf = f.with_suffix(".pdf")
    pdf.write_bytes(b"%PDF-1.4")
    return pdf, ""


class Slides(unittest.TestCase):
    def setUp(self):
        pm_slides.STATE.unlink(missing_ok=True)
        shutil.rmtree(pm_slides.SLIDES, ignore_errors=True)
        pm.get_project("demo").add_event("MILESTONE", "First item <delivered>", date="2026-12-17")
        if not PDFLATEX:
            patch = mock.patch.object(pm_slides, "compile_pdf", side_effect=fake_pdf)
            patch.start()
            self.addCleanup(patch.stop)

    def test_week_ends_on_friday(self):
        self.assertEqual(pm_slides.week_of(dt.datetime(2026, 12, 20, 19)),
                         ("2026-W51", dt.date(2026, 12, 12), dt.date(2026, 12, 18)))
        self.assertEqual(pm_slides.week_of(dt.datetime(2026, 12, 16, 9))[2], dt.date(2026, 12, 16))   # never after today
        self.assertEqual(pm_slides.week_of(dt.datetime(2027, 1, 30), wanted="2026-S51")[0], "2026-W51")
        self.assertEqual(pm_slides.last_friday(dt.datetime(2026, 12, 21, 10)), dt.datetime(2026, 12, 18, 17))
        self.assertEqual(pm_slides.last_friday(dt.datetime(2026, 12, 18, 10)), dt.datetime(2026, 12, 18, 17))

    def test_latex_text_is_safe(self):
        s = pm_slides.tex("a&b_c%d$e#f{g}h~i^j\\k → ≥ 🚀 « é » ı")
        for x in (r"\&", r"\_", r"\%", r"\$", r"\#", r"\{", r"\}", r"$\rightarrow$", r"$\geq$", "é"):
            self.assertIn(x, s)
        self.assertTrue(all(ord(c) < 256 for c in s))

    def test_answer_is_bounded(self):
        d = pm_slides.clean(ANSWER, pm.get_project("demo"))
        self.assertEqual(len(d["done"]), pm_slides.MAX_DONE)
        self.assertEqual(d["done"][0]["diagram"]["new"], [1])
        self.assertEqual(d["done"][2]["diagram"]["items"], [{"label": "tests", "value": 65}])
        self.assertIsNone(d["done"][4]["diagram"])
        self.assertEqual(d["next"][1]["who"], "me")
        self.assertIsNone(pm_slides.clean({"done": []}, pm.get_project("demo")))

    def test_ai_that_answers(self):
        with mock.patch.object(pm, "llm", return_value=(json.dumps(ANSWER), "", 10)):
            s = pm_slides.generate(auto=True, now=FRIDAY)
        self.assertTrue(s["complete"])
        (deck,) = [x for x in s["decks"] if x["project"] == "demo"]
        self.assertEqual(deck["pages"], pm_slides.MAX_PAGES)
        folder = pm_slides.folder(s["week"])
        page = (folder / "demo.html").read_text(encoding="utf-8")
        self.assertIn("A &lt;b&gt;week&lt;/b&gt;", page)
        self.assertNotIn("<script>delivered", page)
        self.assertIn('class="flow"', page)
        src = (folder / "demo.tex").read_text(encoding="utf-8")
        self.assertIn(r"Item 0 \$ \& \_", src)
        self.assertIn(r"\begin{tikzpicture}", src)
        self.assertTrue((folder / "demo.pdf").exists())
        self.assertTrue(pm_slides.done(s["week"]))
        self.assertEqual(pm_slides.read()["end"], s["end"])

    @unittest.skipUnless(PDFLATEX and shutil.which("pdfinfo"), "pdflatex or pdfinfo is not installed")
    def test_pdf_has_at_most_ten_pages(self):
        with mock.patch.object(pm, "llm", return_value=(json.dumps(ANSWER), "", 10)):
            s = pm_slides.generate(now=FRIDAY)
        info = subprocess.run(["pdfinfo", str(pm_slides.folder(s["week"]) / "demo.pdf")], capture_output=True, text=True)
        self.assertEqual(int(info.stdout.split("Pages:")[1].split()[0]), pm_slides.MAX_PAGES)

    def test_automatic_retries_then_raw_facts(self):
        with mock.patch.object(pm, "llm", return_value=(None, "offline", 0)):
            s = pm_slides.generate(auto=True, now=FRIDAY)
            self.assertFalse(s["complete"])
            self.assertFalse((pm_slides.folder(s["week"]) / "demo.tex").exists())
            self.assertFalse(pm_slides.done(s["week"]))
            for _ in range(pm_slides.ATTEMPTS - 1):
                s = pm_slides.generate(auto=True, now=FRIDAY)
        self.assertTrue(s["complete"])
        page = (pm_slides.folder(s["week"]) / "demo.html").read_text(encoding="utf-8")
        self.assertIn("First item &lt;delivered&gt;", page)
        self.assertIn("AI unavailable", page)

    def test_one_project_by_hand_leaves_the_week_alone(self):
        with mock.patch.object(pm, "llm", return_value=(json.dumps(ANSWER), "", 10)):
            s = pm_slides.generate(only="demo", now=FRIDAY)
        self.assertEqual([x["project"] for x in s["decks"]], ["demo"])
        self.assertFalse(pm_slides.done(s["week"]))
        self.assertEqual(pm_slides.read(), {})

    def test_upload_skips_projects_kept_off_drive(self):
        week = "2026-W51"
        pm_slides.folder(week).mkdir(parents=True)
        for pid in ("demo", "secret"):
            for ext in ("pdf", "tex", "html"):
                (pm_slides.folder(week) / f"{pid}.{ext}").write_text("x")
        sent = []

        def run(cmd, **k):
            if cmd[1] == "copy":
                with open(cmd[cmd.index("--files-from-raw") + 1]) as f:
                    sent.extend(f.read().split())
                return mock.Mock(returncode=0, stderr="")
            return mock.Mock(returncode=0, stdout=json.dumps([{"Name": "2026-W50", "ID": "old"}, {"Name": week, "ID": "abc"}]))
        with mock.patch.object(pm, "cfg", return_value={**pm.cfg(), "slides_drive": "gdrive:Decks/"}), \
                mock.patch.object(pm_slides.shutil, "which", return_value="/usr/bin/rclone"), \
                mock.patch.object(pm_slides.subprocess, "run", side_effect=run):
            url, err = pm_slides.upload(week, [{"project": "demo", "drive": True}, {"project": "secret", "drive": False}])
        self.assertEqual((url, err), ("https://drive.google.com/drive/folders/abc", ""))
        self.assertEqual(sorted(sent), ["demo.html", "demo.pdf", "demo.tex"])

    def test_paused_without_work_did_not_move(self):
        p = pm.get_project("demo")
        start, end = dt.date(2026, 12, 12), dt.date(2026, 12, 18)
        self.assertIsNotNone(pm_slides.activity(p, start, end, []))
        p.meta["status"] = "paused"
        self.assertIsNone(pm_slides.activity(p, start, end, []))
        self.assertIsNotNone(pm_slides.activity(p, start, end, [{"project": "demo"}]))

    def test_drive_field_of_the_card(self):
        p = pm.get_project("demo")
        self.assertTrue(pm_slides.on_drive(p))
        p.meta["drive"] = "non"
        self.assertFalse(pm_slides.on_drive(p))

    def test_telegram_names_only_visible_projects(self):
        import pm_telegram
        said = []
        bot = mock.Mock(say=lambda s, *a, **k: said.append(s))
        h = {"week": "2026-W51", "url": "https://drive.google.com/drive/folders/abc", "drive": True, "decks": [
            {"project": "demo", "name": "Demo", "subtitle": "done", "pdf": "/x.pdf", "drive": True},
            {"project": "hidden", "name": "Secret", "subtitle": "confidential", "pdf": "/y.pdf", "drive": False}]}
        pm_telegram.Bot.slides(bot, h, {"demo": object()})
        self.assertIn("Demo", said[0])
        self.assertIn("drive.google.com", said[0])
        self.assertNotIn("Secret", said[0])
        self.assertNotIn("confidential", said[0])
        self.assertIn("1 deck(s) of projects hidden here", said[0])


if __name__ == "__main__":
    unittest.main()
