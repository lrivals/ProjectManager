"""Keep private words out of a public repository: commits and pushes that contain one are refused.

    python3 tools/privacy_check.py --init        build $PM_HOME/private-words.txt from your data (project ids and names,
                                                 your name, collaborators, git email, home folder); edit it freely
    python3 tools/privacy_check.py --install     add pre-commit and pre-push hooks to this repository (local, never pushed)
    python3 tools/privacy_check.py --staged      check what is staged (what the pre-commit hook runs)
    python3 tools/privacy_check.py --tree        check every tracked file, and the messages of unpushed commits

The list lives in your data folder, never in the repository: one word or phrase per line, `#` for comments,
case-insensitive, matched as a whole word.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE))
from pm_i18n import HOME  # noqa: E402

LIST = HOME / "private-words.txt"
SKIP = re.compile(r"\.(png|jpe?g|gif|pdf|ico|woff2?)$", re.I)


def git(*a):
    return subprocess.run(["git", "-C", str(CODE), *a], capture_output=True, text=True, errors="replace").stdout


def words():
    if not LIST.exists():
        sys.exit(f"No list of private words: run `python3 tools/privacy_check.py --init` (it writes {LIST}).")
    return sorted({w.strip() for w in LIST.read_text(encoding="utf-8").splitlines()
                   if w.strip() and not w.lstrip().startswith("#")}, key=len, reverse=True)


def pattern(ws):
    return re.compile("|".join(rf"(?<![\w]){re.escape(w)}(?![\w])" for w in ws), re.I) if ws else None


def scan(items, rx):
    """items: [(where, text)]. Returns the hits as readable lines."""
    out = []
    for where, text in items:
        for n, line in enumerate(text.splitlines(), 1):
            for m in rx.finditer(line):
                out.append(f"{where}:{n}: “{m.group()}”")
    return out


def staged():
    items, cur = [], None
    for line in git("diff", "--cached", "-U0", "--no-color").splitlines():
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
            if cur:
                items.append(("(file name)", cur))
        elif cur and line.startswith("+") and not SKIP.search(cur):
            items.append((cur, line[1:]))
    return items


def tree():
    items = [(f, git("show", f"HEAD:{f}")) for f in git("ls-tree", "-r", "--name-only", "HEAD").splitlines()
             if not SKIP.search(f)]
    items += [("(file name)", "\n".join(git("ls-tree", "-r", "--name-only", "HEAD").splitlines()))]
    # only what the remotes do not have yet: a new branch must not be judged on commits already published
    items.append(("(commit messages)", git("log", "--format=%an %ae%n%B", "HEAD", "--not", "--remotes")))
    return items


def init():
    found = set(LIST.read_text(encoding="utf-8").splitlines()) if LIST.exists() else set()
    new = []

    def add(w):
        w = " ".join(str(w).split())
        if len(w) >= 3 and w not in found:
            found.add(w)
            new.append(w)
    conf = json.loads((HOME / "config.json").read_text(encoding="utf-8")) if (HOME / "config.json").exists() else {}
    add(conf.get("user_name", ""))
    add(str(Path.home()))
    add(git("config", "user.email").strip())
    for card in sorted((HOME / "projects").glob("*/PROJECT.md")):
        add(card.parent.name)
        for line in card.read_text(encoding="utf-8").splitlines()[:20]:
            k, _, v = line.partition(":")
            if k.strip() in ("name", "nom"):
                add(v)
            if k.strip() in ("collaborators", "collaborateurs") and v.strip() != "solo":
                for c in v.split(";"):
                    add(re.sub(r"\(.*?\)", "", c))
    header = not LIST.exists() or not LIST.read_text(encoding="utf-8").strip()
    with open(LIST, "a", encoding="utf-8") as f:
        if header:
            f.write("# Words that must never reach a public repository (one per line, case-insensitive).\n")
        f.write("".join(w + "\n" for w in new))
    print(f"{len(new)} word(s) added to {LIST}. Read it and add your own (employer, people, places…).")


def install():
    hooks = Path(git("rev-parse", "--git-path", "hooks").strip())
    hooks = hooks if hooks.is_absolute() else CODE / hooks
    for name, arg in (("pre-commit", "--staged"), ("pre-push", "--tree")):
        (hooks / name).write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).resolve()}" {arg}\n', encoding="utf-8")
        (hooks / name).chmod(0o755)
    print(f"Hooks installed in {hooks}: commits and pushes are checked against {LIST}.")


def main(a):
    if "--init" in a:
        return init()
    if "--install" in a:
        return install()
    rx = pattern(words())
    hits = scan(staged() if "--staged" in a else tree(), rx) if rx else []
    if hits:
        print("Private words found, nothing was committed or pushed:\n  " + "\n  ".join(hits[:50]), file=sys.stderr)
        sys.exit(1)
    print("No private word found.")


if __name__ == "__main__":
    main(sys.argv[1:])
