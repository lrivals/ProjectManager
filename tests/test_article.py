"""Articles, with the explorer's fake `claude`: no token, no real data. One test really runs pdflatex, if present.

    python3 -B -m unittest discover tests
"""
import contextlib
import io
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_explore as te  # noqa: E402
from common import pm  # noqa: E402
import pm_article as ar  # noqa: E402
import pm_explore as x  # noqa: E402
import pm_slides as sl  # noqa: E402

QUOTE = {"file": "TRACKING.md", "excerpt": "Write the test bench of the uart_rx module"}


def setUpModule():
    te.setUpModule()


def tearDownModule():
    te.tearDownModule()


def article(sections=None, **k):
    return {"title": "A UART receiver & its bench", "subtitle": "Where it stands", "keywords": ["UART", "FPGA"],
            "abstract": "The receiver is written. Its latency is [[TODO: measure the latency]].",
            "sections": sections if sections is not None else [
                {"title": "Architecture", "paragraphs": ["The module samples the line, then shifts the bits in."],
                 "bullets": ["50 % of the tests_written"], "sources": [QUOTE],
                 "diagram": {"type": "flow", "steps": ["Line", "Sampler", "Shift register"], "new": []}},
                {"title": "Results", "paragraphs": ["Nothing measured yet."], "bullets": [], "diagram": None,
                 "sources": [{"file": "TRACKING.md", "excerpt": "an invented quotation, nowhere in the file"}]}],
            "references": ["A. Author, A paper the notes cite, 2024."], "todo": ["Add the timing diagram"], **k}


def fake_pdf(tex_file):
    pdf = tex_file.with_suffix(".pdf")
    pdf.write_bytes(b"%PDF-1.4")
    return pdf, ""


class Base(te.Base):
    def setUp(self):
        super().setUp()
        shutil.rmtree(ar.ARTICLES / self.id, ignore_errors=True)
        patch = mock.patch.object(sl, "compile_pdf", side_effect=fake_pdf)
        self.compile = patch.start()
        self.addCleanup(patch.stop)

    def write(self, answer=None, kind="report", **k):
        te.scenario(answer if answer is not None else article())
        return ar.run(self.id, kind, **k)


class Write(Base):
    def test_article_written_and_checked(self):
        w = self.write()
        self.assertEqual(w["message"], "")
        self.assertEqual((w["sections"], w["verified"], w["todo"]), (2, 1, 2))      # the invented quote is not counted
        tex = Path(w["tex"]).read_text(encoding="utf-8")
        self.assertIn(r"\section{Results}\unverified", tex)
        self.assertIn(r"\section{Architecture}" + "\n", tex)
        self.assertIn(r"\todo{measure the latency}", tex)
        self.assertIn(r"50 \% of the tests\_written", tex)                          # escaped for pdflatex
        self.assertIn(r"\begin{tikzpicture}", tex)
        self.assertIn(r"\texttt{TRACKING.md}", tex)
        self.assertTrue(Path(w["pdf"]).exists())
        self.assertEqual(Path(w["tex"]).parent, ar.ARTICLES / self.id)               # never in the project
        self.assertEqual(json.loads(Path(w["tex"]).with_suffix(".json").read_text())["kind"], "report")

    def test_prompt_and_command(self):
        with mock.patch.object(pm, "cfg", return_value={**pm.cfg(), "article_model": "opus", "article_budget": 3}):
            self.write(kind="paper", language="fr")
        c = te.calls()[-1]
        args = c["args"]
        self.assertEqual((args[args.index("--model") + 1], args[args.index("--max-budget-usd") + 1]), ("opus", "3"))
        self.assertEqual(args[args.index("--tools") + 1], "Read,Grep,Glob")
        system = args[args.index("--system-prompt") + 1]
        self.assertIn("scientific article", system)
        self.assertIn("French", system)
        self.assertIn("FACTS MEASURED BY A PROGRAM", c["prompt"])

    def test_nothing_changed_nothing_spent(self):
        first = self.write()
        n = len(te.calls())
        self.assertTrue(ar.run(self.id)["reused"])
        self.assertEqual(len(te.calls()), n)
        self.write(kind="paper")                                                    # another kind is another article
        self.write(force=True)
        self.assertEqual(len(te.calls()), n + 2)
        self.assertNotEqual(ar.last(self.id)["ts"], first["ts"])

    def test_diagram_that_does_not_compile(self):
        tries = iter([lambda f: (None, "! Undefined control sequence"), fake_pdf])
        self.compile.side_effect = lambda f: next(tries)(f)
        w = self.write()
        self.assertTrue(w["pdf"])
        self.assertNotIn("tikzpicture", Path(w["tex"]).read_text(encoding="utf-8"))   # second try without diagrams

    def test_unusable_answers(self):
        self.assertIn("Unreadable", self.write({"sections": [{"title": "", "paragraphs": []}]})["message"])
        self.assertIsNone(ar.last(self.id))                                         # a failure is no article
        with self.assertRaises(x.Refused):
            ar.run(self.id, "poem")

    def test_running_refused(self):
        ar._mark(self.id, os.getpid())
        try:
            self.assertTrue(ar.running(self.id))
            with self.assertRaises(x.Refused):
                ar.launch(self.p)
        finally:
            (ar.ARTICLES / self.id / ".running").unlink()


class Cli(Base):
    def test_json_and_show(self):
        te.scenario(article())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ar.cli([self.id, "--json", "--kind", "paper"])
        self.assertEqual(json.loads(out.getvalue())["kind"], "paper")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ar.cli([self.id, "--show"])
        self.assertIn("1/2 section(s) backed by a quote", out.getvalue())


@unittest.skipUnless(shutil.which("pdflatex"), "pdflatex is not installed")
class RealLatex(te.Base):
    def test_compiles(self):
        te.scenario(article(abstract="Accents é à ç, symbols ≤ ≥ µs → and # $ % & _ { } ~ ^ \\ [[TODO: a figure]]"))
        w = ar.run(self.id)
        self.assertTrue(w["pdf"], w.get("latex_error"))
        self.assertTrue(Path(w["pdf"]).read_bytes().startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
