"""Speed measures with a fake py-spy: nothing installed, no AI.

    python3 -B -m unittest discover tests
"""
import contextlib
import io
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import TMP, WORK, pm  # noqa: E402
import pm_audit as au  # noqa: E402
import pm_perf as pf  # noqa: E402

# Writes what py-spy would write, without running the command.
SPY = TMP / "py-spy"
SPY.write_text(f"""#!{sys.executable}
import sys
a = sys.argv
kind, out = a[a.index("--format") + 1], a[a.index("--output") + 1]
open(out, "w").write("main (m.py);slow (m.py) 90\\nmain (m.py) 10\\n" if kind == "raw" else "<svg/>")
""", encoding="utf-8")
SPY.chmod(0o755)
PY = [sys.executable, "-c"]


def cli(*a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pm.main(["perf", *a])
    return out.getvalue()


class Perf(unittest.TestCase):
    def setUp(self):
        pf._file("demo").unlink(missing_ok=True)
        patch = mock.patch.object(pf, "profiler", lambda: str(SPY))
        patch.start()
        self.addCleanup(patch.stop)

    def test_measure_then_show_and_facts(self):
        cli("demo", "--add", "quick", "--", *PY, "pass")
        self.assertIn("slow (m.py)", cli("demo"))
        res = pf.read("demo")["quick"]["results"]
        self.assertEqual((len(res), len(res[0]["runs"])), (1, 3))
        self.assertTrue(Path(res[0]["svg"]).exists())
        self.assertIn("quick", cli("demo", "--show"))
        self.assertEqual(len(pf.read("demo")["quick"]["results"]), 1)          # --show runs nothing
        self.assertIn("slow (m.py) 90%", "\n".join(au.facts(pm.get_project("demo"))))

    def test_a_new_measure_changes_the_audit_fingerprint(self):
        cli("demo", "--add", "quick", "--", *PY, "pass")
        before = au.fingerprint(pm.get_project("demo"))
        self.assertEqual(before, au.fingerprint(pm.get_project("demo")))
        pf.measure("demo", "quick", runs=1)
        self.assertNotEqual(before, au.fingerprint(pm.get_project("demo")))

    def test_another_copy_does_not_describe_the_project(self):
        other = TMP / "copy"
        other.mkdir(exist_ok=True)
        cli("demo", "--add", "quick", "--", *PY, "pass")
        pf.measure("demo", "quick", runs=1)
        facts = pf.facts("demo")
        self.assertEqual(pf.measure("demo", "quick", runs=1, folder=other)["elsewhere"], str(other))
        self.assertEqual(facts, pf.facts("demo"))
        self.assertNotEqual(str(other), str(WORK))

    def test_failure_and_limit_record_nothing(self):
        cli("demo", "--add", "broken", "--", *PY, "import sys; print('why'); sys.exit(3)")
        with self.assertRaisesRegex(pf.Refused, r"code 3.*why"):
            pf.measure("demo", "broken")
        cli("demo", "--add", "endless", "--limit", "1", "--", *PY, "import time; time.sleep(60)")
        start = time.time()
        with self.assertRaisesRegex(pf.Refused, "Stopped after 1 s"):
            pf.measure("demo", "endless")
        self.assertLess(time.time() - start, 10)
        self.assertFalse(any(x["results"] for x in pf.read("demo").values()))
        with self.assertRaises(SystemExit):
            cli("demo")

    def test_without_profiler_durations_are_kept(self):
        cli("demo", "--add", "quick", "--", *PY, "pass")
        with mock.patch.object(pf, "profiler", lambda: None):
            res = pf.measure("demo", "quick", runs=1)
        self.assertEqual(res["top"], [])
        self.assertIn("durations only", res["note"])

    def test_hottest_counts_a_recursion_once(self):
        top = {x["function"]: (x["self"], x["total"]) for x in pf.hottest("process 1:x;a;b;a 3\na 1\nnot a stack\n")}
        self.assertEqual(top, {"a": (100.0, 100.0), "b": (0.0, 75.0)})

    def test_bad_declarations(self):
        for a in (("--add", "Bad Name", "--", "true"), ("--add", "empty"), ("--remove", "absent")):
            with self.assertRaises(SystemExit):
                cli("demo", *a)


if __name__ == "__main__":
    unittest.main()
