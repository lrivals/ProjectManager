"""Shared base of the tests: a throw-away ProjectManager and a fake `claude`. No real data, no network.

    python3 -m unittest discover tests
"""
import atexit
import json
import os
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="pm-test-"))
PM, WORK, HOME = TMP / "pm", TMP / "work", TMP / "home"
for d in (PM, WORK, HOME):
    d.mkdir()
for f in [*SRC.glob("pm*.py"), SRC / "ui.html", SRC / "dashboard.template.html"]:
    shutil.copy(f, PM / f.name)
for d in ("locales", "templates"):
    shutil.copytree(SRC / d, PM / d)

# The fake claude records its arguments, then plays the scenario asked for in the mission.
FAKE = TMP / "claude"
FAKE.write_text(f"""#!{sys.executable}
import json, sys, time
m = sys.stdin.read()
open({str(TMP / 'calls.jsonl')!r}, "a").write(json.dumps({{"args": sys.argv[1:], "prompt": m}}) + "\\n")
def say(**k): print(json.dumps(k), flush=True)
def block(b, **k): say(type="assistant", timestamp="2026-01-01T10:00:00Z", message={{"content": [b]}}, **k)
say(type="system", subtype="init", cwd={str(WORK)!r})
if "CRASH" in m: print("invalid key", file=sys.stderr); sys.exit(1)
if "LONG" in m: time.sleep(60)
if "LOOP" in m:
    for i in range(6):
        block({{"type": "tool_use", "id": f"l{{i}}", "name": "Bash", "input": {{"command": "pytest -q"}}}})
    time.sleep(60)
block({{"type": "tool_use", "id": "t1", "name": "Agent", "input": {{"description": "Item A", "prompt": "do A"}}}})
say(type="system", subtype="task_started", task_id="k1", tool_use_id="t1")
block({{"type": "tool_use", "id": "t2", "name": "Bash", "input": {{"command": "ls"}}}}, parent_tool_use_id="t1")
say(type="system", subtype="task_updated", task_id="k1", patch={{"status": "completed"}}, written_at="2026-01-01T10:01:00Z")
end = "Which one do I choose?\\n\\n**STATUS: QUESTION**" if "DOUBT" in m else "Everything is done.\\nSTATUS: DONE"
say(type="result", subtype="success", is_error=False, result=end, total_cost_usd=0.25)
""", encoding="utf-8")
FAKE.chmod(0o755)
(HOME / "config.json").write_text(json.dumps({"docs_root": str(TMP), "llm_cmd": [str(FAKE), "-p"], "auto_summarize": False,
                                              "agent_max": 2, "agent_mode": "auto", "check_network": False, "notifications": False,
                                              "language": "en"}))

os.environ["PATH"] = os.path.dirname(sys.executable) + ":/usr/bin:/bin"
os.environ["PM_HOME"] = str(HOME)
for k in ("CLAUDE_CODE_SESSION_ID", "PM_LANG"):             # the tests may run inside a Claude session
    os.environ.pop(k, None)
sys.path.insert(0, str(PM))
sys.dont_write_bytecode = True
import pm  # noqa: E402
import pm_agents as ag  # noqa: E402
import pm_ui  # noqa: E402,F401  (re-exported to the tests)

pm.main(["new", "demo", "Demo project", "work"])


def _cleanup():
    for r in ag.all_runs():
        if r["status"] == "running":
            os.kill(r["pid"], signal.SIGTERM)
    time.sleep(0.5)
    shutil.rmtree(TMP, ignore_errors=True)


atexit.register(_cleanup)


def finished(rid, s=15):
    limit = time.time() + s
    while time.time() < limit:
        r = ag.load_run(rid)
        if r["status"] != "running":
            return r
        time.sleep(0.05)
    raise AssertionError("the orchestrator does not finish")


def calls():
    return [json.loads(x) for x in (TMP / "calls.jsonl").read_text().splitlines()]
