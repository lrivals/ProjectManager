"""Tools: migration of a v0 (French) data folder, privacy check, data-folder pointer."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SRC, TMP, pm  # noqa: E402

sys.path.insert(0, str(SRC / "tools"))
import migrate_v0  # noqa: E402
import privacy_check  # noqa: E402


def v0_folder():
    h = TMP / "v0"
    for d in ("projects/demo", "CR", "bilans", "hebdo", "state/runs/20260101-000000-abcd", "state/propositions",
              "state/briefs", "state/decisions", "state/planifie"):
        (h / d).mkdir(parents=True, exist_ok=True)
    (h / "projects/demo/PROJECT.md").write_text("---\nid: demo\nnom: Démo\nstatut: actif\n---\n", encoding="utf-8")
    (h / "bilans/2026-S51.md").write_text("# Bilan", encoding="utf-8")
    (h / "hebdo/2026-S50.html").write_text("<html>", encoding="utf-8")
    (h / "PRIORITES.md").write_text("# Priorités", encoding="utf-8")
    (h / "pm.py").write_text("# old code", encoding="utf-8")
    w = lambda p, d: (h / p).write_text(json.dumps(d), encoding="utf-8")      # noqa: E731
    w("config.json", {"verif_reseau": False, "rythme_auto": False})
    w("state/runs/20260101-000000-abcd/run.json", {"id": "x", "nom": "Démo", "etapes": ["a @ia"], "cree": 1, "tours": 1,
                                                   "status": "termine", "mode": "analyse", "a_toi": [{"texte": "relire", "fait": False}]})
    w("state/propositions/demo.json", {"projet": "demo", "etat": "fini", "items": [
        {"id": "1", "genre": "etape", "statut": "proposee", "titre": "T", "qui": "ia", "source": {"fichier": "f", "extrait": "e"}},
        {"id": "2", "genre": "correction", "statut": "acceptee", "section": "Où on en est", "ancien": "a", "nouveau": "b"}]})
    w("state/briefs/demo.json", {"etat": "fini", "fiches": {"choisir la licence": {"etape": "Choisir", "resume": "r",
        "enjeu": "e", "questions": [{"question": "q", "options": [{"choix": "MIT", "pour": "+", "contre": "-"}]}]}}})
    w("state/decisions/demo.json", [{"ts": 1, "question": "q", "choix": "c"}])
    w("state/hebdo.json", {"semaine": "2026-S50", "fichier": str(h / "hebdo/2026-S50.html"), "fin": 1, "slides": []})
    w("state/telegram.json", {"jeton": "t", "utilisateur": 1, "chat": 1, "bot": "b"})
    w("state/sessions.json", {"demo": {"manuel": {"start": 1}}})
    return h


class Migration(unittest.TestCase):
    def test_v0_folder(self):
        h = v0_folder()
        migrate_v0.Migration(h, False).run()
        r = json.loads((h / "state/runs/20260101-000000-abcd/run.json").read_text())
        self.assertEqual((r["name"], r["steps"], r["status"], r["mode"], r["for_you"]),
                         ("Démo", ["a @ia"], "done", "analysis", [{"text": "relire", "done": False}]))
        p = json.loads((h / "state/proposals/demo.json").read_text())
        self.assertEqual((p["state"], p["items"][0]["kind"], p["items"][0]["who"], p["items"][0]["source"]["file"],
                          p["items"][1]["section"], p["items"][1]["status"]), ("done", "step", "ai", "f", "state", "accepted"))
        b = json.loads((h / "state/briefs/demo.json").read_text())
        self.assertEqual(list(b["briefs"]), ["choisir la licence"])             # data keys are kept
        self.assertEqual(b["briefs"]["choisir la licence"]["questions"][0]["options"][0], {"choice": "MIT", "pro": "+", "con": "-"})
        self.assertEqual(json.loads((h / "state/decisions/demo.json").read_text())[0]["choice"], "c")
        s = json.loads((h / "state/slides.json").read_text())
        self.assertEqual((s["week"], s["file"].endswith("slides/2026-W50.html")), ("2026-W50", True))
        self.assertEqual(json.loads((h / "state/telegram.json").read_text())["token"], "t")
        self.assertEqual(json.loads((h / "state/sessions.json").read_text()), {"demo": {"manual": {"start": 1}}})
        c = json.loads((h / "config.json").read_text())
        self.assertEqual((c["language"], c["check_network"], c["pace_auto"]), ("fr", False, False))
        for f in ("reviews/2026-W51.md", "slides/2026-W50.html", "PRIORITIES.md", "archives/code-v0/pm.py"):
            self.assertTrue((h / f).exists(), f)
        self.assertEqual(migrate_v0.Migration(h, False).run(), [])           # a second run changes nothing

    def test_refuses_while_agents_run(self):
        h = v0_folder()
        f = h / "state/runs/20260101-000000-abcd/run.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "status": "encours"}))
        with self.assertRaises(SystemExit):
            migrate_v0.main([str(h)])


class Privacy(unittest.TestCase):
    def test_scan(self):
        rx = privacy_check.pattern(["Acme Corp", "jdoe"])
        hits = privacy_check.scan([("a.py", "x = 1\n# built for acme corp\n"), ("b.md", "jdoe2 is fine, jdoe is not")], rx)
        self.assertEqual(hits, ["a.py:2: “acme corp”", "b.md:1: “jdoe”"])

    def test_hooks_block_a_commit(self):
        repo = TMP / "public"
        repo.mkdir()
        g = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],  # noqa: E731
                                      capture_output=True, text=True)
        g("init", "-q")
        tool = repo / "privacy_check.py"
        tool.write_text((SRC / "tools/privacy_check.py").read_text().replace("CODE = Path(__file__).resolve().parent.parent",
                                                                             f"CODE = Path({str(repo)!r})")
                        .replace("sys.path.insert(0, str(CODE))", f"sys.path.insert(0, {str(pm.CODE)!r})"))
        (pm.HOME / "private-words.txt").write_text("# private\nAcme Corp\n", encoding="utf-8")
        self.addCleanup((pm.HOME / "private-words.txt").unlink)
        subprocess.run([sys.executable, str(tool), "--install"], check=True, capture_output=True, env=os.environ)
        (repo / "ok.md").write_text("nothing to hide\n")
        g("add", "ok.md")
        self.assertEqual(g("commit", "-qm", "ok").returncode, 0)
        (repo / "bad.md").write_text("made for ACME corp\n")
        g("add", "bad.md")
        r = g("commit", "-qm", "bad")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Private words found", r.stderr)


class Pointer(unittest.TestCase):
    def test_command_needs_no_env_when_the_pointer_finds_home(self):
        import pm_i18n
        with mock.patch.object(pm, "HOME_NEEDS_ENV", True):
            self.assertTrue(pm.pm_cmd().startswith("PM_HOME="))
        with mock.patch.object(pm, "HOME_NEEDS_ENV", False):
            self.assertTrue(pm.pm_cmd().startswith("python3 "))
        self.assertTrue(pm_i18n.HOME_NEEDS_ENV)          # tests run with PM_HOME and no pointer to it


class Documentation(unittest.TestCase):
    """The README and `pm help` follow the code: a new command or setting must be documented."""
    INTERNAL = {"hook-start", "hook-end", "hook-prompt", "hook-stop", "hook-commit", "agent-run", "explore-run",
                "explore-auto", "job-run", "slides-auto"}                    # run by hooks, cron or pm itself

    def test_every_command_is_documented(self):
        import re
        src = (SRC / "pm.py").read_text(encoding="utf-8")
        main = src[src.index("def main(argv)"):]
        cmds = set(re.findall(r'cmd == "([a-z-]+)"', main))
        for group in re.findall(r"cmd in \(([^)]*)\)", main):
            cmds |= set(re.findall(r'"([a-z-]+)"', group))
        self.assertIn("report", cmds)
        usage, readme = pm.__doc__, (SRC / "README.md").read_text(encoding="utf-8")
        for c in sorted(cmds - self.INTERNAL):
            with self.subTest(command=c):
                self.assertRegex(usage, rf"\bpm {re.escape(c)}\b")
                self.assertRegex(readme, rf"\bpm(\.py)? {re.escape(c)}\b")

    def test_every_setting_is_documented(self):
        readme = (SRC / "README.md").read_text(encoding="utf-8")
        for k in pm.DEFAULT_CONFIG:
            with self.subTest(setting=k):
                self.assertIn(f"`{k}`", readme)


if __name__ == "__main__":
    unittest.main()
