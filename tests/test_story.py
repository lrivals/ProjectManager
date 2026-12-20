"""A project's path: nodes per day and type, words asked once and kept while the texts stay the same. No real AI call.

    python3 -m unittest discover tests
"""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import pm  # noqa: E402
from test_tracking import project, quiet  # noqa: E402

import pm_story  # noqa: E402


def answer(*words):
    return json.dumps({"labels": [{"n": i, "label": w} for i, w in enumerate(words, 1)]}), "", 10


def timeline(p, *events):
    for d, k, txt in events:
        p.add_event(k, txt, date=d)


class Story(unittest.TestCase):
    def test_nodes_named_once(self):
        p = project()
        timeline(p, ("2026-01-02", "MILESTONE", "First release: v0.1 with the parser"),
                 ("2026-01-02", "MILESTONE", "Tests green"), ("2026-01-02", "REPORT", "Long session report"),
                 ("2026-01-05", "DECISION", "ADR 0003: SQLite rather than files"))
        self.assertEqual([(n["key"], len(n["texts"])) for n in pm_story.nodes(p)][:2],
                         [("2026-01-02|MILESTONE", 2), ("2026-01-05|DECISION", 1)])
        with mock.patch.object(pm, "llm", return_value=answer("First version out", "Choice of a database", "Project declared")) as m:
            self.assertEqual(pm_story.run([p]), (3, ""))
            self.assertIn("ADR 0003", m.call_args.args[0])
            self.assertNotIn("Long session report", m.call_args.args[0])
            self.assertEqual(pm_story.run([p]), (0, ""))           # nothing changed: nothing asked again
            self.assertEqual(m.call_count, 1)
        self.assertEqual(list(pm_story.labels(p).values()), ["First version out", "Choice of a database", "Project declared"])
        timeline(p, ("2026-01-05", "DECISION", "Postgres later"))   # the node changes: its words are asked again
        self.assertEqual([n["key"] for n in pm_story.missing(p)], ["2026-01-05|DECISION"])
        data = next(d for d in pm.projects_data() if d["id"] == p.id)
        self.assertEqual(data["story"], {k: v for k, v in pm_story.labels(p).items() if k != "2026-01-05|DECISION"})
        self.assertEqual(data["story"]["2026-01-02|MILESTONE"], "First version out")

    def test_bad_answers(self):
        p = project()
        timeline(p, ("2026-02-01", "ADDED", "Export"), ("2026-02-02", "ADDED", "Import"), ("2026-02-03", "ADDED", "Docs"))
        long = "a label far too long to be simple words for a node"
        with mock.patch.object(pm, "llm", return_value=answer("Export added.", long, "", "Project declared")):
            self.assertEqual(pm_story.run([p])[0], 2)
        self.assertEqual(sorted(pm_story.labels(p).values()), ["Export added", "Project declared"])
        with mock.patch.object(pm, "llm", return_value=(None, "offline", 0)) as m:
            self.assertEqual(pm_story.run([p]), (0, "offline"))
            self.assertEqual(pm_story.due([p]), [])                 # a failure waits before asking again
            pm_story.run([p])
            self.assertEqual(m.call_count, 1)
            self.assertNotEqual(quiet(pm_story.cli, [p.id, "--show"]), "")
        self.assertEqual(sorted(pm_story.labels(p).values()), ["Export added", "Project declared"])

    def test_interface_draws_the_path(self):
        page = (pm.CODE / "ui.html").read_text(encoding="utf-8")
        self.assertIn("function parcours(", page)
        self.assertIn("${parc}", page)


if __name__ == "__main__":
    unittest.main()
