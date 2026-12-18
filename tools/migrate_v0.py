"""Convert a data folder of the first, French-only ProjectManager (v0, code and data in one folder) to the current layout.

    python3 tools/migrate_v0.py <data folder> [--dry-run] [--force]

What it does, in place (make a backup first, e.g. `tar czf pm-backup.tgz <data folder>`):
- renames folders and files: CR -> reports, bilans -> reviews (2026-S51 -> 2026-W51), hebdo -> slides,
  PRIORITES.md -> PRIORITIES.md, state/historique -> history, propositions -> proposals, planifie -> focus,
  fins.json -> ends.json, rythme.json -> pace.json, hebdo.json -> slides.json, telegram-etat.json -> telegram-state.json;
- renames the keys and values of the state files (runs, proposals, briefs, decisions, scan, sessions, Telegram…);
- adapts config.json (French by default, since a v0 folder is French) and moves the old code into archives/code-v0/.
Project cards and timelines need nothing: they are read in French as they are.
Refuses to run while an agent of the old version is running (--force to override).
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

KEYS = {
    "nom": "name", "etapes": "steps", "precisions": "details", "modele": "model", "dossier": "folder", "cree": "created",
    "tours": "turns", "cout": "cost", "debut": "start", "fin": "end", "arret": "stop", "apres": "after", "libre": "free",
    "a_toi": "for_you", "texte": "text", "fait": "done", "projet": "project", "etat": "state", "resume": "summary",
    "ecartees": "discarded", "genre": "kind", "statut": "status", "titre": "title", "qui": "who", "attente": "wait",
    "taille": "size", "critere": "criterion", "raison": "reason", "fichier": "file", "extrait": "excerpt",
    "recommandation": "recommendation", "choix": "choice", "traite": "handled", "ancien": "old", "nouveau": "new",
    "fiches": "briefs", "titres": "titles", "neuves": "new", "etape": "step", "enjeu": "stakes", "contexte": "context",
    "pour": "pro", "contre": "con", "erreur": "error", "tronque": "truncated", "dernier": "last",
    "pause_jusqua": "paused_until", "vu_rien": "seen_nothing", "semaine": "week", "sous_titre": "subtitle",
    "puces": "bullets", "chiffre": "figure", "legende": "caption", "jeton": "token", "utilisateur": "user",
    "matin": "morning", "hebdo": "slides", "bilan": "review",
}
STATUS = {"encours": "running", "attente": "queued", "termine": "done", "bloque": "blocked", "echec": "failed",
          "arrete": "stopped", "interrompu": "interrupted", "fini": "done", "proposee": "proposed", "acceptee": "accepted",
          "refusee": "rejected", "tranchee": "decided"}
VALUES = {"kind": {"etape": "step"}, "who": {"ia": "ai", "toi": "me", "attente": "wait"},
          "mode": {"edition": "edit", "analyse": "analysis"},
          "section": {"Où on en est": "state", "Prochaines étapes": "steps", "Blocages / questions ouvertes": "blockers",
                      "Objectif": "goal"},
          "status": STATUS, "state": STATUS}
DATA_KEYED = {"briefs", "fiches"}          # dicts whose keys are data (step titles), not field names


def convert(obj, parent=None):
    if isinstance(obj, list):
        return [convert(x) for x in obj]
    if not isinstance(obj, dict):
        return obj
    out = {}
    for k, v in obj.items():
        if parent in DATA_KEYED:
            out[k] = convert(v)
            continue
        nk = KEYS.get(k, k)
        v = convert(v, nk)
        if isinstance(v, str) and nk in VALUES:
            v = VALUES[nk].get(v, v)
        out[nk] = v
    return out


def week(name):
    return re.sub(r"-S(\d\d)", r"-W\1", name)


class Migration:
    def __init__(self, home, dry):
        self.home, self.dry, self.log = Path(home), dry, []

    def move(self, a, b):
        a, b = self.home / a, self.home / b
        if a.exists() and not b.exists():
            self.log.append(f"move {a.relative_to(self.home)} -> {b.relative_to(self.home)}")
            if not self.dry:
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(a), str(b))

    def rewrite(self, rel, f):
        p = self.home / rel
        if not p.exists():
            return
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            self.log.append(f"skip unreadable {rel}")
            return
        new = f(old)
        if new != old:
            self.log.append(f"convert {rel}")
            if not self.dry:
                p.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")

    def running(self):
        out = []
        for r in (self.home / "state" / "runs").glob("*/run.json"):
            s = json.loads(r.read_text(encoding="utf-8")).get("status")
            if s in ("encours", "attente", "running", "queued"):
                out.append(r.parent.name)
        return out

    def run(self):
        h, s = self.home, "state"
        for a, b in (("CR", "reports"), ("bilans", "reviews"), ("hebdo", "slides"), ("PRIORITES.md", "PRIORITIES.md"),
                     (f"{s}/historique", f"{s}/history"), (f"{s}/propositions", f"{s}/proposals"),
                     (f"{s}/planifie", f"{s}/focus"), (f"{s}/fins.json", f"{s}/ends.json"),
                     (f"{s}/rythme.json", f"{s}/pace.json"), (f"{s}/hebdo.json", f"{s}/slides.json"),
                     (f"{s}/telegram-etat.json", f"{s}/telegram-state.json")):
            self.move(a, b)
        for d in ("reviews", "slides"):
            for f in sorted((h / d).glob("*-S*.*")) if (h / d).exists() else []:
                self.move(f"{d}/{f.name}", f"{d}/{week(f.name)}")
        if (h / s / "depots.json").exists():
            self.log.append("delete state/depots.json (rebuilt by the next scan)")
            if not self.dry:
                (h / s / "depots.json").unlink()
        for pattern in ("runs/*/run.json", "proposals/*.json", "briefs/*.json", "decisions/*.json", "pending/*.json"):
            for f in sorted((h / s).glob(pattern)):
                self.rewrite(f.relative_to(h), convert)
        for name in ("scan.json", "pace.json"):
            self.rewrite(f"{s}/{name}", lambda d: {k: convert(v) for k, v in d.items()})
        self.rewrite(f"{s}/sessions.json", lambda d: {p: {("manual" if k == "manuel" else k): v for k, v in ss.items()}
                                                      for p, ss in d.items()})
        self.rewrite(f"{s}/auto.json", convert)
        self.rewrite(f"{s}/telegram.json", lambda d: {("stopped" if k == "stop" else k): v for k, v in convert(d).items()})
        self.rewrite(f"{s}/telegram-state.json",          # buttons and message links of the old bot are dropped
                     lambda d: {"offset": d.get("offset", 0), "actions": {}, "messages": {}, "runs": None, "explore": {},
                                "morning": d.get("matin", d.get("morning", ""))})
        self.rewrite(f"{s}/slides.json", lambda d: {**convert(d), "week": week(str(convert(d).get("week", ""))),
                                                    "file": week(str(convert(d).get("file", "")).replace("/hebdo/", "/slides/"))}
                     if d else d)
        self.rewrite("config.json", self.config)
        code = [f for f in h.iterdir() if f.name.startswith("pm") and f.suffix == ".py"
                or f.name in ("ui.html", "dashboard.template.html", "LISEZMOI.md", "FORMAT.md", "tests", "__pycache__",
                              ".ruff_cache", "tstex_modules")]
        for f in code:
            self.move(f.name, f"archives/code-v0/{f.name}")
        return self.log

    @staticmethod
    def config(c):
        c = dict(c)
        for a, b in (("verif_reseau", "check_network"), ("rythme_auto", "pace_auto"), ("rythme_liberation", "pace_release"),
                     ("rythme_5h", "pace_5h")):
            if a in c:
                c[b] = c.pop(a)
        c.setdefault("language", "fr")
        return c


def main(argv):
    ap = argparse.ArgumentParser(prog="migrate_v0.py")
    ap.add_argument("home")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    o = ap.parse_args(argv)
    m = Migration(o.home, o.dry_run)
    if not (m.home / "projects").is_dir():
        sys.exit(f"{m.home} is not a ProjectManager data folder (no projects/).")
    busy = m.running()
    if busy and not o.force:
        sys.exit(f"Agents of the old version are still running ({', '.join(busy)}): wait for them, or --force.")
    print("\n".join(m.run()) or "Nothing to migrate.")


if __name__ == "__main__":
    main(sys.argv[1:])
