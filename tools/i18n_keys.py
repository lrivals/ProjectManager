"""List the English strings the code translates, and those missing from a catalog.

    python3 tools/i18n_keys.py [lang] [files…]     prints the missing keys as JSON

Python: the first argument of t("…"). Pages: T("…"), the two forms of pl(n, "…", "…"), and the static markup
(elements marked data-i18n / data-i18n-html, title / aria-label / placeholder attributes outside the scripts).
"""
import ast
import json
import re
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
JS = re.compile(r"""\bT\(\s*(["'])((?:\\.|(?!\1).)*)\1""", re.S)
PLURAL = re.compile(r'''\bpl\([^,()]+(?:\([^()]*\))?[^,()]*,\s*"((?:\\.|[^"])*)",\s*"((?:\\.|[^"])*)"\)''')
STATIC = re.compile(r"<(\w+)[^>]*\bdata-i18n(?:-html)?\b[^>]*>(.*?)</\1>", re.S)
ATTR = re.compile(r'\b(?:title|aria-label|placeholder)="([^"$<>{}]+)"')


def py_keys(path):
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "t" \
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            out.append(node.args[0].value)
    return out


def _js_string(raw, quote='"'):
    if quote == "'":
        raw = raw.replace("\\'", "'").replace('"', '\\"')
    return json.loads('"' + raw + '"')


def js_keys(path):
    txt = path.read_text(encoding="utf-8")
    out = [_js_string(m.group(2), m.group(1)) for m in JS.finditer(txt)]
    out += [_js_string(x) for m in PLURAL.finditer(txt) for x in m.groups()]
    static = re.sub(r"<script\b.*?</script>", "", txt, flags=re.S)        # markup outside the scripts
    out += [m.group(2) for m in STATIC.finditer(static)] + [a for a in ATTR.findall(static) if a.strip()]
    return out


def keys(files=None):
    files = files or [*sorted(CODE.glob("pm*.py")), CODE / "ui.html", CODE / "dashboard.template.html"]
    out = {}
    for f in map(Path, files):
        for k in (py_keys(f) if f.suffix == ".py" else js_keys(f)):
            out.setdefault(k, f.name)
    return out


def catalog(lang):
    cat = {}
    for f in sorted((CODE / "locales" / lang).glob("*.json")):
        cat.update(json.loads(f.read_text(encoding="utf-8")))
    return cat


if __name__ == "__main__":
    lang = sys.argv[1] if len(sys.argv) > 1 else "fr"
    cat = catalog(lang)
    missing = {k: v for k, v in keys(sys.argv[2:] or None).items() if k not in cat}
    print(json.dumps(missing, ensure_ascii=False, indent=1))
