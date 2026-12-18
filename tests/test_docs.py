"""A step's documents: search, reading, confinement to the project.

    python3 -m unittest discover tests
"""
import http.client
import json
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import TMP, ag, pm, pm_ui  # noqa: E402,F401
from test_tracking import project  # noqa: E402

import pm_docs  # noqa: E402
import pm_explore  # noqa: E402


def repo(*steps, **files):
    p = project(steps)
    r = TMP / p.id
    for name, txt in {
            "decisions/0006-licences.md": "# Licences\n\n- Status: open\n\n| Folder | Licence |\n|---|---|\n| upstream | see [tracking](../TRACKING.md) |\n",
            "TRACKING.md": "# Tracking\n\nNothing here.\n\n- The zirconium is waiting for an order at the supplier.\n",
            "docs/05-edge.md": "# Edge\n", "docs/report.pdf": "%PDF-1.4", "notes/kitchen.md": "A pie recipe.\n",
            "secret/.env": "KEY=1", ".git/config": "token", "src/a.py": "x = 1\n", **files}.items():
        (r / name).parent.mkdir(parents=True, exist_ok=True)
        (r / name).write_text(txt, encoding="utf-8")
    return p


class Documents(unittest.TestCase):
    def paths(self, p, text, **k):
        return [d["path"] for d in pm_docs.find(p, text, **k)]

    def test_named_then_passages(self):
        p = repo()
        self.assertEqual(self.paths(p, "Decide point 4 of ADR 0006: zirconium @me")[0], "decisions/0006-licences.md")
        self.assertEqual(self.paths(p, "Review doc 05 and `report.pdf`"), ["docs/report.pdf", "docs/05-edge.md"])
        d = pm_docs.find(p, "Order the zirconium from the supplier")
        self.assertEqual((d[0]["path"], d[0]["line"]), ("TRACKING.md", 4))
        self.assertIn("zirconium is waiting", d[0]["excerpt"])
        self.assertEqual(self.paths(p, "Subject entirely absent from the files"), [])
        self.assertEqual(self.paths(p, "pdf annual report", free=True), ["docs/report.pdf"])
        q = repo(**{"a/thesis.tex": "The quantum monitor is at the centre.", "a/thesis.pdf": "%PDF"})
        self.assertEqual([(d["path"], d["excerpt"][:10]) for d in pm_docs.find(q, "Quantum monitor at the centre")],
                         [("a/thesis.pdf", "The quantu")])
        self.assertEqual(pm_docs._numbers("0004 to 0007, 12"), [4, 5, 6, 7, 12])
        self.assertEqual(pm_docs._numbers("0004 à 0007, 12"), [4, 5, 6, 7, 12])

    def test_explorer_source_first(self):
        p = repo()
        d = pm_docs.find(p, "ADR 0006", source={"file": "TRACKING.md", "excerpt": "waiting for an order at the supplier"})
        self.assertEqual((d[0]["path"], d[0]["reason"], d[0]["line"]), ("TRACKING.md", "Quoted by the explorer", 4))

    def test_reading_and_links(self):
        p = repo()
        d = pm_docs.read(p, "../TRACKING.md", "decisions/0006-licences.md")
        self.assertEqual((d["path"], d["type"]), ("TRACKING.md", "md"))
        self.assertEqual(pm_docs.read(p, "src/a.py")["type"], "code")
        self.assertEqual(pm_docs.raw_file(p, "docs/report.pdf")[1], "application/pdf")

    def test_nothing_outside_the_project(self):
        p = repo()
        (TMP / "outside.md").write_text("private")
        (TMP / p.id / "link.md").symlink_to(TMP / "outside.md")
        for c in ("../outside.md", str(TMP / "outside.md"), "link.md", "secret/.env", ".git/config", "", "docs", "missing.md"):
            with self.assertRaises(ag.Refused, msg=c):
                pm_docs.read(p, c)
        with self.assertRaises(ag.Refused):
            pm_docs.read(p, "../../outside.md", "docs/05-edge.md")
        with self.assertRaises(ag.Refused):
            pm_docs.raw_file(p, "TRACKING.md")       # only PDFs and images go out raw

    def test_server(self):
        p = repo("Decide ADR 0006 @me")
        srv = ThreadingHTTPServer(("127.0.0.1", 0), pm_ui.Handler)
        srv.key = "k"
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def get(page, cookie="pm_key=k", **q):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
            c.request("GET", f"/api/{page}?{urlencode(q)}", headers={"Cookie": cookie})
            r = c.getresponse()
            return r, r.read()
        r, b = get("documents", project=p.id, text="Decide ADR 0006 @me")
        self.assertEqual(json.loads(b)["documents"][0]["path"], "decisions/0006-licences.md")
        self.assertIn("Status", json.loads(get("document", project=p.id, path="decisions/0006-licences.md")[1])["text"])
        r, b = get("file", project=p.id, path="docs/report.pdf")
        self.assertEqual((r.status, b, r.getheader("Content-Type")[:15]), (200, b"%PDF-1.4", "application/pdf"))
        self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
        self.assertEqual(get("document", project=p.id, path="../x.md")[0].status, 400)
        self.assertEqual(get("document", cookie="", project=p.id, path="TRACKING.md")[0].status, 403)
        pm_explore._save(p.id, {"items": [{"id": "aa", "kind": "decision", "status": "proposed", "question": "Q?",
                                           "source": {"file": "docs/05-edge.md", "excerpt": "Edge"}}]})
        self.assertEqual(json.loads(get("documents", project=p.id, text="Q?", id="aa")[1])["documents"][0]["path"], "docs/05-edge.md")


if __name__ == "__main__":
    unittest.main()
