"""Slides of the week's progress."""
import datetime as dt
import json
import unittest
from unittest import mock

from common import pm

import pm_slides


class Slides(unittest.TestCase):
    def setUp(self):
        pm_slides.STATE.unlink(missing_ok=True)
        for f in pm_slides.SLIDES.glob("*.html") if pm_slides.SLIDES.exists() else []:
            f.unlink()
        pm.get_project("demo").add_event("MILESTONE", "First item <delivered>", date=pm.today())

    def test_named_week_caught_up_on_monday(self):
        self.assertEqual(pm_slides.week_of(wanted="2026-W51")[1:], (dt.date(2026, 12, 14), dt.date(2026, 12, 20)))
        self.assertEqual(pm_slides.week_of(wanted="2026-S51")[0], "2026-W51")
        self.assertEqual(pm_slides.week_of(dt.datetime(2026, 12, 20, 19))[0], "2026-W51")

    def test_ai_that_answers(self):
        answer = {"title": "A <b>week</b>", "subtitle": "ok", "slides": [
            {"title": "Demo", "project": "demo", "bullets": ["Item <script>delivered</script>"], "figure": "3", "caption": "items"},
            "not a slide"]}
        with mock.patch.object(pm, "llm", return_value=(json.dumps(answer), "", 10)):
            f = pm_slides.generate(auto=True)
        page = f.read_text(encoding="utf-8")
        self.assertIn("A &lt;b&gt;week&lt;/b&gt;", page)
        self.assertNotIn("<script>delivered", page)
        self.assertIn('class="figure"', page)
        self.assertEqual(pm_slides.read()["slides"][0]["project"], "demo")

    def test_without_ai_auto_does_nothing(self):
        with mock.patch.object(pm, "llm", return_value=(None, "offline", 0)):
            self.assertIsNone(pm_slides.generate(auto=True))
        self.assertEqual(pm_slides.read(), {})

    def test_without_ai_by_hand_gives_the_facts(self):
        import pm_agents
        with mock.patch.object(pm, "llm", return_value=(None, "offline", 0)), \
                mock.patch.object(pm_agents, "all_runs", return_value=[]):
            f = pm_slides.generate()
        page = f.read_text(encoding="utf-8")
        self.assertIn("First item &lt;delivered&gt;", page)
        self.assertIn("AI unavailable", page)

    def test_telegram_only_shows_visible_projects(self):
        import pm_telegram
        said = []
        bot = mock.Mock(say=lambda s, *a, **k: said.append(s))
        h = {"week": "2026-W51", "file": "/x.html", "slides": [
            {"title": "Demo", "project": "demo", "bullets": ["done"]},
            {"title": "Secret", "project": "hidden", "bullets": ["confidential"]},
            {"title": "What is waiting for you", "project": None, "bullets": ["other"]}]}
        pm_telegram.Bot.slides(bot, h, {"demo": object()})
        self.assertIn("Demo", said[0])
        self.assertNotIn("confidential", said[0])
        self.assertNotIn("other", said[0])


if __name__ == "__main__":
    unittest.main()
