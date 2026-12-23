"""Drive space: what is followed, what is recoverable, the plan, erasing (checked again first), uploads, alerts.

    python3 -m unittest discover tests

A fake rclone plays a Drive kept in a JSON file; each test has its own project with a fake tools/get_datasets.sh.
"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import TMP, ag, pm, pm_ui  # noqa: E402
from test_tracking import project  # noqa: E402

import pm_drive as pd  # noqa: E402

DRIVE, CALLS = TMP / "fake-drive.json", TMP / "rclone-calls.jsonl"
RCLONE = TMP / "rclone"
RCLONE.write_text(f"""#!{sys.executable}
import json, sys
S = json.load(open({str(DRIVE)!r}))
a = sys.argv[1:]
open({str(CALLS)!r}, "a").write(json.dumps(a) + "\\n")
pos = [x for x in a[1:] if not x.startswith("-")]
def rel(p):
    return p.split(":", 1)[1].strip("/")
def under(p):
    r = rel(p)
    if r in S["files"]:
        return {{r.rsplit("/", 1)[-1]: S["files"][r]}}
    return {{k[len(r) + 1:] if r else k: v for k, v in S["files"].items() if not r or k.startswith(r + "/")}}
def save():
    json.dump(S, open({str(DRIVE)!r}, "w"))
if a[0] == "about":
    print(json.dumps(S["quota"]))
elif a[0] == "lsjson":
    f = under(pos[0])
    if not f:
        sys.exit(print("directory not found", file=sys.stderr) or 3)
    print(json.dumps([{{"Path": k, "Size": v[0], "ModTime": v[1] + "T10:00:00Z", "IsDir": False}} for k, v in f.items()]))
elif a[0] == "deletefile":
    del S["files"][rel(pos[0])]
    save()
elif a[0] == "delete":
    lst = a[a.index("--files-from-raw") + 1]
    for line in open(lst).read().split():
        del S["files"][rel(pos[0]) + "/" + line]
    save()
else:
    sys.exit(2)
""", encoding="utf-8")
RCLONE.chmod(0o755)
os.environ["PM_RCLONE"] = str(RCLONE)

CHECK = "toy: ready (toy/.complete)\nbig: ready (big/x.json)\nold: missing (old/x)\nfresh: ready (fresh/.complete)\n"
SMALL = {"drive_margin_gb": 1000 / pd.GIB, "drive_runs_min_mb": 0.0001, "drive_runs_depth": 3}


def calls():
    return [json.loads(x) for x in CALLS.read_text().splitlines()] if CALLS.exists() else []


class Drive(unittest.TestCase):
    def setUp(self):
        self.cfg = mock.patch.dict(pm.DEFAULT_CONFIG, SMALL)
        self.cfg.start()
        self.p = project()
        self.repo, f = TMP / self.p.id, f"D{self.p.id}"
        (self.repo / "tools").mkdir()
        s = self.repo / "tools" / "get_datasets.sh"
        s.write_text('#!/bin/sh\nDRIVE_REMOTE="${DRIVE_REMOTE:-fake:' + f + '/data}"\n'
                     '[ "$1" = check ] && cat "$(dirname "$0")/check.txt"\nexit 0\n')
        s.chmod(0o755)
        (self.repo / "tools" / "check.txt").write_text(CHECK)
        (self.repo / "data_archives").mkdir()
        (self.repo / "data_archives" / "toy.tar").write_bytes(b"t" * 1000)
        (self.repo / "data_archives" / "fresh.tar").write_bytes(b"f" * 3000)
        (self.repo / "build" / "nb" / "a").mkdir(parents=True)
        for name, size in (("f1", 600), ("f2", 500)):
            (self.repo / "build" / "nb" / "a" / name).write_bytes(b"r" * size)
        day = "2026-10-06"
        DRIVE.write_text(json.dumps({"quota": {"total": 100000, "used": 9000, "free": 3500, "other": 0, "trashed": 0},
                                     "files": {f"{f}/data/toy.tar": [1000, day], f"{f}/data/big.tar": [2000, day],
                                               f"{f}/data/old.tar": [4000, day], f"{f}/docs/readme.txt": [10, day],
                                               f"{f}/runs/build/nb/a/f1": [600, day],
                                               f"{f}/runs/build/nb/a/f2": [500, day],
                                               f"{f}/runs/build/nb/b/g1": [700, day],
                                               f"{f}/runs/loose.txt": [5, day]}}))
        CALLS.unlink(missing_ok=True)
        pd.NEEDS.unlink(missing_ok=True)
        pd.set_need(self.id("fresh"), "soon")

    def tearDown(self):
        (self.repo / "tools" / "get_datasets.sh").unlink()       # the next tests follow their own project only
        for f in (pd.CACHE, pd.NEEDS):                           # and no Drive alert reaches the other modules
            f.unlink(missing_ok=True)
        self.cfg.stop()

    def id(self, name):
        return f"{self.p.id}/{name}"

    def items(self, v=None):
        v = v or pd.view(pd.refresh())
        return {i["name"]: i for P in v["projects"] if P["project"] == self.p.id for i in P["items"]}

    def plan(self):
        return pd.view(pd.refresh())["plans"]["fake:"]

    def test_states(self):
        I = self.items()
        self.assertEqual(I["toy"]["recover"], "tar")                 # archive still in data_archives/, same size
        self.assertEqual(I["big"]["recover"], "data")                # dataset ready: push rebuilds the archive
        self.assertEqual(I["old"]["recover"], "")                    # only on the Drive
        self.assertFalse(I["old"]["erasable"])
        self.assertEqual(I["runs/build/nb/a"]["recover"], "harvested")
        self.assertEqual(I["runs/build/nb/b"]["recover"], "")
        self.assertFalse([n for n in I if n.startswith("runs") and "loose" in n])     # never a group of runs/ itself
        self.assertEqual((I["fresh"]["kind"], I["fresh"]["size"]), ("local", 3000))
        self.assertNotIn("readme.txt", I)

    def test_redownload_makes_recoverable(self):
        pd.set_need(self.id("old"), "later", "wget https://example.org/old.tar")
        self.assertEqual(self.items()["old"]["recover"], "download")

    def test_plan_order_and_needs(self):
        p = self.plan()
        self.assertEqual((p["waiting_bytes"], p["deficit"]), (3000, 500))          # 3000 + margin 1000 - free 3500
        self.assertEqual(p["chosen"], [self.id("big")])                            # same need: the biggest first
        self.assertNotIn(self.id("old"), p["candidates"])
        pd.set_need(self.id("toy"), "never")
        self.assertEqual(self.plan()["chosen"], [self.id("toy")])                  # never: first to go
        pd.set_need(self.id("toy"), "now")
        pd.set_need(self.id("big"), "now")
        p = self.plan()
        self.assertNotIn(self.id("toy"), p["candidates"])                          # needed now: never proposed
        self.assertEqual(p["chosen"], [self.id("runs/build/nb/a")])
        pd.set_need(self.id("fresh"), "later")
        self.assertEqual(self.plan()["deficit"], 0)

    def test_free_archive(self):
        self.plan()
        r = pd.free([self.id("toy")])
        self.assertEqual((len(r["done"]), r["refused"], r["freed"]), (1, [], 1000))
        self.assertIn(["deletefile", f"fake:D{self.p.id}/data/toy.tar", "--drive-use-trash=false"], calls())
        self.assertNotIn(f"D{self.p.id}/data/toy.tar", json.loads(DRIVE.read_text())["files"])
        self.assertEqual(json.loads(pd.JOURNAL.read_text().splitlines()[-1])["id"], self.id("toy"))
        v = pd.view()
        self.assertEqual(self.items(v)["toy"]["kind"], "local")                   # still ready on the computer
        self.assertEqual(v["plans"]["fake:"]["free"], 4500)

    def test_protected_never_erased(self):
        self.plan()
        r = pd.free([self.id("old"), self.id("runs/build/nb/b")])
        self.assertEqual(len(r["refused"]), 2)
        self.assertFalse([c for c in calls() if c[0] in ("deletefile", "delete")])

    def test_checked_again_before_erasing(self):
        self.plan()
        (self.repo / "data_archives" / "toy.tar").unlink()                        # gone since the measure
        (self.repo / "tools" / "check.txt").write_text(CHECK.replace("toy: ready", "toy: missing"))
        r = pd.free([self.id("toy")])
        self.assertEqual(r["done"], [])
        self.assertIn("no copy left", r["refused"][0]["error"])
        self.assertIn(f"D{self.p.id}/data/toy.tar", json.loads(DRIVE.read_text())["files"])

    def test_free_runs_exact_files(self):
        self.plan()
        r = pd.free([self.id("runs/build/nb/a")])
        self.assertEqual(r["freed"], 1100)
        files = json.loads(DRIVE.read_text())["files"]
        self.assertNotIn(f"D{self.p.id}/runs/build/nb/a/f1", files)
        self.assertIn(f"D{self.p.id}/runs/build/nb/b/g1", files)                   # the other group stays
        self.assertIn(f"D{self.p.id}/runs/loose.txt", files)
        self.assertFalse([c for c in calls() if c[0] == "purge"])

    def test_new_run_file_not_harvested_keeps_the_group(self):
        self.plan()
        d = json.loads(DRIVE.read_text())
        d["files"][f"D{self.p.id}/runs/build/nb/a/f3"] = [50, "2026-12-22"]       # a Colab run wrote after the measure
        DRIVE.write_text(json.dumps(d))
        r = pd.free([self.id("runs/build/nb/a")])
        self.assertIn("not harvested", r["refused"][0]["error"])
        self.assertIn(f"D{self.p.id}/runs/build/nb/a/f1", json.loads(DRIVE.read_text())["files"])

    def test_only_you_erase(self):
        self.plan()
        with mock.patch.dict(os.environ, {"PM_AGENT_RUN": "20260101-000000-abcd"}):
            with self.assertRaises(ag.Refused):
                pd.free([self.id("toy")])

    def test_top_of_a_drive_is_not_followed(self):
        s = self.repo / "tools" / "get_datasets.sh"
        s.write_text(s.read_text().replace(f"fake:D{self.p.id}/data", "fake:"))
        self.assertNotIn(self.p.id, [f["project"] for f in pd.followed()])

    def test_push_needs_room(self):
        self.plan()
        with mock.patch("pm_compute.add", return_value={"id": "j1"}) as add:
            with self.assertRaises(ag.Refused):                                    # 3000 > 3500 - margin 1000
                pd.push(self.id("fresh"))
            pd.free([self.id("toy")])
            pd.push(self.id("fresh"))
        self.assertEqual(add.call_args.args[1], "tools/get_datasets.sh push fresh")
        self.assertEqual(add.call_args.kwargs["folder"], str(self.repo))

    def test_alert_and_interface(self):
        self.plan()
        k, text = pd.alert()
        self.assertEqual(k, "deficit:fake:")
        self.assertIn("Google Drive fake: 0.0 GB missing", text)
        pm_ui.ACTIONS["drive-need"]({"item": self.id("fresh"), "need": "later"})
        self.assertEqual(pd.alert(), ("", ""))                                     # only the margin is short: no alert
        with self.assertRaises(ag.Refused):
            pm_ui.ACTIONS["drive-free"]({"items": "everything"})
        with self.assertRaises(ag.Refused):
            pm_ui.ACTIONS["drive-need"]({"item": self.id("fresh"), "need": "always"})


if __name__ == "__main__":
    unittest.main()
