"""Languages: the French catalog is complete, project files read in both languages and written in the configured one.

    python3 -m unittest discover tests
"""
import contextlib
import io
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PM, SRC, TMP, pm, pm_ui  # noqa: E402,F401
from test_tracking import project, quiet  # noqa: E402

import pm_i18n  # noqa: E402

sys.path.insert(0, str(SRC / "tools"))
import i18n_keys  # noqa: E402

FRENCH_CARD = """---
id: {pid}
nom: Vieux projet
statut: en pause
avancement: 40
chemins: {pid}
autonomie: libre
telegram: non
---

## Objectif
Faire un truc.

## Où on en est
- Rien encore

## Prochaines étapes
- [ ] Mesurer sur carte @attente(KV) @taille(S)
- [x] Fait @toi

## Blocages / questions ouvertes
- aucun identifié
"""


class French(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ, PM_LANG="fr")
        patch.start()
        self.addCleanup(patch.stop)

    def test_catalog_is_complete(self):
        missing = {k: v for k, v in i18n_keys.keys().items() if k not in i18n_keys.catalog("fr")}
        self.assertEqual(missing, {})

    def test_placeholders_match(self):
        for k, v in i18n_keys.catalog("fr").items():
            names = lambda s: sorted(re.findall(r"\{(\w*)[^}]*\}", s))      # noqa: E731
            self.assertEqual(names(k), names(v), k)

    def test_templates_exist_in_both_languages(self):
        for f in (SRC / "templates" / "en").iterdir():
            self.assertTrue((SRC / "templates" / "fr" / f.name).exists(), f.name)

    def test_french_card_round_trip(self):
        p = project()
        p.card.write_text(FRENCH_CARD.format(pid=p.id), encoding="utf-8")
        q = pm.Project(p.id)
        self.assertEqual((q.meta["status"], q.meta["autonomy"], q.meta["telegram"]), ("paused", "full", "no"))
        self.assertEqual(sorted(q.sections), ["blockers", "goal", "state", "steps"])
        before = q.card.read_text(encoding="utf-8")
        q.save()
        self.assertEqual(q.card.read_text(encoding="utf-8").strip(), before.strip())
        with mock.patch.dict(os.environ, PM_LANG="en"):
            q.save()
            txt = q.card.read_text(encoding="utf-8")
        self.assertIn("status: paused", txt)
        self.assertIn("## Next steps", txt)

    def test_written_in_french(self):
        p = project(["Lot A"])
        quiet(pm.main, ["report", p.id, "fait", "--fait", "lot a", "--etape", "Mesurer @attente(carte)"])
        txt = p.card.read_text(encoding="utf-8")
        self.assertIn("statut: actif", txt)
        self.assertIn("## Prochaines étapes", txt)
        self.assertIn("- [ ] Mesurer @attente(carte)", txt)
        self.assertIn("| CR ", p.tl.read_text(encoding="utf-8"))
        self.assertIn("Report enregistré", quiet(pm.main, ["report", p.id, "encore"]))

    def test_compose_uses_french_markers(self):
        import pm_tracking
        self.assertEqual(pm_tracking.compose("X", "wait", "S", "carte", "2027-01-01"), "X @attente(carte) @taille(S) @pour(2027-01-01)")

    def test_claude_local_in_french(self):
        p = project()
        quiet(pm.main, ["docs", p.id])
        txt = (TMP / p.id / "CLAUDE.local.md").read_text(encoding="utf-8")
        self.assertIn("Suivi ProjectManager", txt)
        self.assertIn("@ia", txt)

    def test_page_in_french(self):
        html = pm_ui.page()
        data = json.loads(re.search(r'<script type="application/json" id="i18n">(.*?)</script>', html, re.S).group(1))
        self.assertEqual((data["lang"], data["strings"]["Today"], data["sections"]["steps"]), ("fr", "Aujourd'hui", "Prochaines étapes"))
        self.assertIn('<html lang="fr">', html)


class English(unittest.TestCase):
    def test_canon_and_word(self):
        self.assertEqual(pm_i18n.canon("status", "En Pause"), "paused")
        self.assertEqual(pm_i18n.canon("section", "Prochaines étapes"), "steps")
        self.assertEqual(pm_i18n.canon("event", "JALON"), "MILESTONE")
        self.assertEqual(pm_i18n.canon("status", "whatever"), "whatever")
        self.assertEqual(pm_i18n.word("status", "paused"), "paused")

    def test_init_discovers_repositories(self):
        import subprocess
        root = TMP / "init-root"
        for d in ("alpha", "group/beta", "node_modules/gamma", ".hidden/delta"):
            (root / d).mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(root / d)], check=True)
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch.object(sys.stdin, "isatty", return_value=False):
            pm.init(["--root", str(root), "--yes", "--language", "en"])
        ids = {p.id for p in pm.all_projects()}
        self.assertTrue({"alpha", "beta"} <= ids)
        self.assertFalse({"gamma", "delta"} & ids)
        self.assertIn("project(s) added", out.getvalue())
        pm.CONFIG_PATH.write_text(json.dumps({**json.loads(pm.CONFIG_PATH.read_text()), "docs_root": str(TMP)}))


if __name__ == "__main__":
    unittest.main()
