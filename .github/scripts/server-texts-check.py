#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Decrement-only ratchets on the server's language (SPEC §421, i18n).

1. Italian string literals in server modules (brain-assist/assist, eri-brain-api,
   packages/brain_core, tests excluded). What a person reads goes through the
   `texts` dictionaries (`user_texts`, `needs_you`, `schedules/texts`: keys en/it/fr,
   language from the person or `lang.default_lang()`), not through a literal.
   The count per file is in `.github/scripts/server-texts-baseline.json` and may
   only go DOWN. Not counted: docstrings, values of a dict that carries an `it`
   key, arguments of log calls, `print`, and lines marked `i18n:allow` (put a short
   reason: historical Italian identifier, log text, regex of an Italian input).
2. A new Italian language default in the code (`or "it"`, `getenv(..., "it")`,
   `lang="it"` as a parameter default, `.get("lang", "it")`). The default is
   `lang.default_lang()`. Same baseline, same rule.

    python3 .github/scripts/server-texts-check.py            # check
    python3 .github/scripts/server-texts-check.py --update   # lower the baseline (never raises it)
    python3 .github/scripts/server-texts-check.py --list FILE

Standard library only."""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = Path(__file__).with_name("server-texts-baseline.json")
ALLOW = "i18n:allow"
SCOPES = ("brain-assist/assist", "eri-brain-api", "packages/brain_core")
LOG_NAMES = {"log", "logger", "logging", "_log", "LOG", "LOGGER", "print", "warnings"}
# Italian function words that are not English words (strong signal).
IT_WORDS = re.compile(
    r"\b(il|lo|gli|dei|del|della|delle|degli|dello|nel|nella|nelle|sono|come|anche|più|può|puoi|"
    r"sul|sulla|suo|sua|ogni|quando|dove|cosa|questo|questa|questi|queste|senza|fino|oppure|tutti|tutte|"
    r"non|hai|ho|sei|siamo|stato|stata|fatto|fatta|oggi|domani|ieri|ancora|prima|dopo|alle|dalle|dal|dalla|"
    r"nessun|nessuna|perché|già|però|così|quindi|invece|appena|ricorda|ricordati|messaggio|messaggi|"
    r"chiamata|chiamate|promemoria|giornata|mattina|sera|riprova|prova|controlla|apri|chiedi|"
    r"scusa|ciao|grazie|buongiorno|buonasera|compleanno|compleanni|scaduto|scaduta|trovato|trovata|"
    r"errore|attività|risposta|rispondi|rispondere|scrivi|scrivere|usa|usare|mai|sempre|fra|tra|"
    r"mi|ti|ci|vi|loro|nostro|nostra|vostro|persona|persone|giorno|giorni|ore|minuti|settimana|"
    r"mese|mesi|anno|anni|un'|l'|dell'|nell'|all'|sull'|dall'|c'è|è|e')\b|[àèéìòù]\b", re.I)
STRONG = re.compile(r"\b(il|lo|gli|dei|del|della|delle|degli|nel|nella|sono|anche|più|può|puoi|sul|sulla|"
                    r"ogni|quando|questo|questa|senza|oppure|tutti|tutte|non|hai|ho|sei|oggi|domani|ieri|"
                    r"ancora|dopo|alle|dalle|nessun|nessuna|perché|già|però|così|quindi|invece|ricorda|"
                    r"ricordati|messaggio|chiamata|promemoria|riprova|controlla|scusa|ciao|grazie|"
                    r"compleanno|trovato|errore|attività|risposta|rispondi|scrivi|mai|sempre|mi|ti|"
                    r"persona|persone|giorno|giorni|settimana|c'è|è)\b|[àèéìòù]\b", re.I)
DEFAULT_IT = [
    re.compile(r"""(?:getenv|environ\.get|\.get)\(\s*["'][A-Za-z_]*(?:LANG|lang|language)[A-Za-z_]*["']\s*,\s*["']it["']"""),
    re.compile(r"""\bor\s+["']it["']"""),
    re.compile(r"""\b(?:lang|language|locale|lang_code)\s*(?::\s*[\w\[\], |]+)?=\s*["']it(?:-IT)?["']"""),
]


def looks_italian(text: str) -> bool:
    words = re.findall(r"[A-Za-zÀ-ÿ']+", text)
    if len(words) < 2 or len(text.strip()) < 6:
        return False
    hits = {m.group(0).lower() for m in STRONG.finditer(text)}
    weak = {m.group(0).lower() for m in IT_WORDS.finditer(text)} - hits
    return len(hits) >= 2 or (len(hits) >= 1 and len(weak) >= 1) or len(weak) >= 3


def _dict_has_lang_keys(node: ast.Dict) -> bool:
    keys = {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return "it" in keys and bool(keys & {"en", "fr"})


def _skip_ids(tree: ast.AST) -> set[int]:
    """ids of Constant nodes we do not count: docstrings, dict-with-`it` values, log args."""
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            b = node.body
            if b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant):
                skip.add(id(b[0].value))
        elif isinstance(node, ast.Dict) and _dict_has_lang_keys(node):
            for v in node.values:
                for c in ast.walk(v):
                    if isinstance(c, ast.Constant):
                        skip.add(id(c))
        elif isinstance(node, ast.Call):
            f = node.func
            root = f
            while isinstance(root, ast.Attribute):
                root = root.value
            name = root.id if isinstance(root, ast.Name) else ""
            if name in LOG_NAMES or (isinstance(f, ast.Attribute) and f.attr in
                                     ("debug", "info", "warning", "warn", "error", "exception", "critical")
                                     and name in LOG_NAMES | {"self", "app", "logging"}):
                for a in list(node.args) + [k.value for k in node.keywords]:
                    for c in ast.walk(a):
                        if isinstance(c, ast.Constant):
                            skip.add(id(c))
        elif isinstance(node, ast.Subscript):  # TEXTS["x"]["it"] = ... style is rare; ignore
            pass
    return skip


def scan_file(path: Path) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    try:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
    except (OSError, UnicodeDecodeError, SyntaxError):
        return [], []
    lines = src.splitlines()
    skip = _skip_ids(tree)
    lits: list[tuple[int, str]] = []
    seen_lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            ln = node.lineno
            if ALLOW in (lines[ln - 1] if ln - 1 < len(lines) else ""):
                continue
            end = getattr(node, "end_lineno", ln) or ln
            if any(ALLOW in lines[i - 1] for i in range(ln, min(end, len(lines)) + 1)):
                continue
            if looks_italian(node.value):
                lits.append((ln, node.value[:60].replace("\n", " ")))
    defaults: list[tuple[int, str]] = []
    for i, line in enumerate(lines, 1):
        code = line.split("#", 1)[0] if '"' not in line.split("#", 1)[0][-1:] else line
        if ALLOW in line:
            continue
        for rx in DEFAULT_IT:
            if rx.search(code):
                defaults.append((i, line.strip()[:80]))
                break
    return sorted(set(lits)), defaults


def files():
    for scope in SCOPES:
        for p in sorted((ROOT / scope).rglob("*.py")):
            rel = p.relative_to(ROOT).parts
            if "tests" in rel or p.name.startswith("test_") or "scripts" in rel or "migrations" in rel:
                continue
            yield p


def measure() -> dict:
    out = {"literals": {}, "defaults": {}}
    for p in files():
        lits, defs = scan_file(p)
        rel = str(p.relative_to(ROOT))
        if lits:
            out["literals"][rel] = len(lits)
        if defs:
            out["defaults"][rel] = len(defs)
    return out


def main(argv: list[str]) -> int:
    if argv[:1] == ["--list"]:
        lits, defs = scan_file(ROOT / argv[1])
        for ln, s in lits:
            print(f"{argv[1]}:{ln}: {s!r}")
        for ln, s in defs:
            print(f"{argv[1]}:{ln}: default-it: {s}")
        return 0
    cur = measure()
    base = json.loads(BASELINE.read_text()) if BASELINE.exists() else {"literals": {}, "defaults": {}}
    if argv[:1] == ["--update"]:
        new = {k: {f: min(n, base.get(k, {}).get(f, n)) for f, n in cur[k].items()} for k in cur}
        BASELINE.write_text(json.dumps(new, indent=1, sort_keys=True) + "\n")
        print(f"baseline: {sum(new['literals'].values())} literals in {len(new['literals'])} files, "
              f"{sum(new['defaults'].values())} it-defaults")
        return 0
    bad = []
    for kind, what in (("literals", "Italian literal(s)"), ("defaults", "Italian language default(s)")):
        for f, n in sorted(cur[kind].items()):
            allowed = base.get(kind, {}).get(f, 0)
            if n > allowed:
                bad.append(f"  {f}: {n} {what}, baseline {allowed}")
    if bad:
        print("server-texts-check: more Italian in the server than the baseline allows.\n"
              "Texts a person reads go in a `texts` dict (en/it/fr) chosen by the person's language or\n"
              "lang.default_lang(); internal Italian (logs, identifiers) gets `# i18n:allow <reason>`.\n"
              "List the offenders with --list <file>.")
        print("\n".join(bad))
        return 1
    stale = sum(1 for k in ("literals", "defaults") for f, n in base.get(k, {}).items() if cur[k].get(f, 0) < n)
    print(f"server-texts-check: ok ({sum(cur['literals'].values())} literals, "
          f"{sum(cur['defaults'].values())} it-defaults" + (f"; {stale} files can lower the baseline: --update" if stale else "") + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
