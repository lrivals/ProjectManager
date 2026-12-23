"""Paths and language. English by default; French when config.json says "language": "fr".

    t("Unknown project: {pid}", pid=x)   English text in the code, French from locales/fr/*.json
    word("status", "active")             canonical value -> word written in project files ("actif" in French)
    canon("status", "en pause")          any known spelling, English or French -> canonical value ("paused")

Project files are read in both languages and written in the configured one, so a card written in French
keeps working after switching to English, and the other way round.
"""
import json
import os
import re
import unicodedata
from pathlib import Path

CODE = Path(__file__).resolve().parent
# Where the data lives: $PM_HOME, else the one-line pointer file written by `pm init --home`, else the XDG default.
POINTER = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "projectmanager" / "home"


def _home():
    if os.environ.get("PM_HOME"):
        return Path(os.environ["PM_HOME"]).expanduser()
    try:
        return Path(POINTER.read_text(encoding="utf-8").strip()).expanduser()
    except OSError:
        return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share").expanduser() / "projectmanager"


HOME = _home()
# Hooks, cron and agents must name the data folder only when nothing else would find it again.
HOME_NEEDS_ENV = bool(os.environ.get("PM_HOME")) and not (POINTER.exists() and POINTER.read_text(encoding="utf-8").strip()
                                                           and Path(POINTER.read_text(encoding="utf-8").strip()).expanduser()
                                                           .resolve() == HOME.resolve())
CONFIG_PATH = HOME / "config.json"
LANGUAGES = {"en": "English", "fr": "French"}

_conf = {"mtime": None, "lang": "en"}
_cat = {}


def lang():
    """"en" or "fr", read from config.json (PM_LANG wins, for tests and one-off commands)."""
    if os.environ.get("PM_LANG") in LANGUAGES:
        return os.environ["PM_LANG"]
    try:
        m = CONFIG_PATH.stat().st_mtime
    except OSError:
        return "en"
    if m != _conf["mtime"]:
        try:
            v = json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("language", "en")
        except (OSError, ValueError, AttributeError):
            v = "en"
        _conf.update(mtime=m, lang=v if v in LANGUAGES else "en")
    return _conf["lang"]


def language_name():
    return LANGUAGES[lang()]


def catalog(code=None):
    """{english: translation} merged from locales/<code>/*.json."""
    code = code or lang()
    if code not in _cat:
        out = {}
        for f in sorted((CODE / "locales" / code).glob("*.json")):
            out.update(json.loads(f.read_text(encoding="utf-8")))
        _cat[code] = out
    return _cat[code]


def t(_text, **kw):
    """Translate `_text` (English) into the configured language, then fill {placeholders}."""
    if lang() != "en":
        _text = catalog().get(_text, _text)
    return _text.format(**kw) if kw else _text


def template(name):
    """A long text (instructions, prompts shown to people) from templates/<language>/, English if missing."""
    f = CODE / "templates" / lang() / name
    return (f if f.exists() else CODE / "templates" / "en" / name).read_text(encoding="utf-8")


# ───────────────────────────── vocabulary of project files ─────────────────────────────
# canonical value (used everywhere in the code) -> word written in files, per language
VOCAB = {
    "en": {
        "key": {"id": "id", "name": "name", "status": "status", "progress": "progress", "tracking": "tracking",
                "priority": "priority", "due": "due", "telegram": "telegram", "collaborators": "collaborators",
                "paths": "paths", "since": "since", "last_activity": "last_activity", "autonomy": "autonomy",
                "links": "links", "drive": "drive"},
        "status": {"active": "active", "paused": "paused", "done": "done", "idea": "idea"},
        "autonomy": {"full": "full", "collaborative": "collaborative", "manual": "manual"},
        "section": {"goal": "Goal", "state": "Current state", "steps": "Next steps",
                    "blockers": "Blockers / open questions"},
        "marker": {"ai": "ai", "me": "me", "wait": "wait", "size": "size", "due": "due", "check": "check"},
        "event": {"MILESTONE": "MILESTONE", "DECISION": "DECISION", "ADDED": "ADDED", "REPORT": "REPORT"},
        "reader": {"table": "table", "numbers": "numbers", "checkboxes": "checkboxes", "keys": "keys", "crops": "crops"},
        "option": {"column": "column", "ids": "ids", "total": "total", "extra": "extra", "done": "done", "ratio": "ratio"},
        "yes": {"no": "no"},
    },
    "fr": {
        "key": {"id": "id", "name": "nom", "status": "statut", "progress": "avancement", "tracking": "suivi",
                "priority": "priorite", "due": "echeance", "telegram": "telegram", "collaborators": "collaborateurs",
                "paths": "chemins", "since": "depuis", "last_activity": "derniere_activite", "autonomy": "autonomie",
                "links": "liens", "drive": "drive"},
        "status": {"active": "actif", "paused": "en pause", "done": "terminé", "idea": "idée"},
        "autonomy": {"full": "libre", "collaborative": "collaboratif", "manual": "toi"},
        "section": {"goal": "Objectif", "state": "Où on en est", "steps": "Prochaines étapes",
                    "blockers": "Blocages / questions ouvertes"},
        "marker": {"ai": "ia", "me": "toi", "wait": "attente", "size": "taille", "due": "pour", "check": "verif"},
        "event": {"MILESTONE": "JALON", "DECISION": "DECISION", "ADDED": "AJOUT", "REPORT": "CR"},
        "reader": {"table": "tableau", "numbers": "nombres", "checkboxes": "cases", "keys": "cles", "crops": "crops"},
        "option": {"column": "colonne", "ids": "ids", "total": "total", "extra": "plus", "done": "fait", "ratio": "ratio"},
        "yes": {"no": "non"},
    },
}
# older spellings still accepted when reading
EXTRA = {"status": {"finished": "done", "completed": "done", "termine": "done", "pause": "paused", "on hold": "paused"},
         "event": {"LOG": "REPORT", "ADD": "ADDED"},
         "yes": {"false": "no", "off": "no"}}


def flat(s):
    """Lower case, no accents, single spaces: to compare words typed by hand."""
    s = unicodedata.normalize("NFD", str(s).casefold())
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).split())


_rev = {}


def canon(kind, value):
    """Canonical value for any spelling of `value` in any language; `value` unchanged when unknown."""
    if kind not in _rev:
        r = {flat(k): k for k in VOCAB["en"][kind]}
        for code in VOCAB:
            r.update({flat(v): k for k, v in VOCAB[code][kind].items()})
        r.update({flat(k): v for k, v in EXTRA.get(kind, {}).items()})
        _rev[kind] = r
    return _rev[kind].get(flat(value), value)


def word(kind, value):
    """Word written in files for a canonical value, in the configured language."""
    return VOCAB[lang()][kind].get(value, value)


def words(kind, value):
    """Every spelling of a canonical value (for regular expressions)."""
    return sorted({VOCAB[c][kind][value] for c in VOCAB if value in VOCAB[c][kind]}, key=len, reverse=True)


def any_of(kind, value):
    """Regex alternative matching every spelling of a canonical value."""
    return "|".join(re.escape(w) for w in words(kind, value))
