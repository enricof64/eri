#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Model-facing text is English (rule of 2026-10-29).

Prompts, tool descriptions and agent instructions are written in English;
the model still replies in the user's language (Italian by default, see
`LANGUAGE` in brain-assist/assist/prompt.py). This check fails on the
openings that Italian system prompts had («Sei ERI…», «Sei un assistente…»,
«Sei l'assistente…») in the Python and JSON sources of brain-assist and of
the packaged agents (`integrations/*/agent/*.json`), and in the dashboard's JS
(`mem0-dashboard/js`: «Sei …», «Rispondi in italiano»). It also reads the
descriptions the model sees as tool descriptions: the `summary=` and
`description=` of the routes and fields of the domain agents (`integrations/*/server/**/*.py`,
FastAPI/OpenAPI) and the docstrings of their routes. Those must be English.
Tests are not scanned: a test may quote an old prompt on purpose.

Exceptions: put `prompt-lang:allow` on the line (for example the Italian
variant of a user-editable Studio template). Standard library only.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATTERN = re.compile(r"\bSei (ERI\b|un assistente|l['’]assistente)")
JS_PATTERN = re.compile(r"\b(Sei (ERI|un |l['’]assistente|\$\{)|Rispondi (in italiano|nella lingua))")
ALLOW = "prompt-lang:allow"
# Italian function words / forms that do not exist in English; two of them (or one
# accented vowel with one of them) mark a description as Italian.
IT_WORDS = re.compile(
    r"\b(il|lo|gli|dei|del|della|delle|degli|con|che|nel|nella|sono|come|solo|anche|più|può|fra|tra|"
    r"sul|sulla|suo|sua|ogni|quando|dove|cosa|questo|questa|senza|fino|oppure|vuoto|tutti|tutte|"
    r"voci|giorni|mesi|conti|utensili|utensile|ricettario|ricetta|ricette|esami|farmaci|spesa|quelli|quelle|cerca|legge|aggiunge|toglie|elimina)\b|\bes\. ", re.I)
ITALIAN_VOWELS = re.compile(r"[àèìòù]")


def looks_italian(text: str) -> bool:
    words = re.findall(r"[A-Za-zÀ-ÿ']+", text)
    if len(words) < 2:
        return False
    n = len(IT_WORDS.findall(text))
    return n >= 2 or (n >= 1 and bool(ITALIAN_VOWELS.search(text)))


def agent_descriptions(path: Path):
    """(line, text) of the `summary=`/`description=` constants and route docstrings of a domain agent."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg in ("summary", "description"):
            for c in ast.walk(node.value):
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    yield c.lineno, c.value
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(d, ast.Call) and getattr(d.func, "attr", "") in ("get", "post", "put", "delete", "patch")
                for d in node.decorator_list):
            doc = ast.get_docstring(node)
            if doc:
                yield node.lineno, doc


def files():
    yield from sorted((ROOT / "brain-assist" / "assist").rglob("*.py"))
    yield from sorted((ROOT / "brain-assist" / "presets").glob("*.json"))
    for agent in sorted(ROOT.glob("integrations/*/agent")):
        svc = agent.parent
        yield from sorted(agent.glob("*.json"))
        yield from (p for p in sorted(svc.rglob("*.py")) if "tests" not in p.relative_to(svc).parts)


def agent_files():
    for agent in sorted(ROOT.glob("integrations/*/agent")):
        svc = agent.parent
        for p in sorted((svc / "server").rglob("*.py")):
            rel = p.relative_to(svc).parts
            if "tests" not in rel and "scripts" not in rel and "data" not in rel:
                yield p


def main() -> int:
    bad = []
    for path in sorted((ROOT / "mem0-dashboard" / "js").rglob("*.js")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if JS_PATTERN.search(line) and ALLOW not in line:
                bad.append(f"{path.relative_to(ROOT)}:{n}: {JS_PATTERN.search(line).group(0)!r}")
    for path in agent_files():
        lines = path.read_text(encoding="utf-8").splitlines()
        for n, text in agent_descriptions(path):
            line = lines[n - 1] if n - 1 < len(lines) else ""
            if looks_italian(text) and ALLOW not in line:
                bad.append(f"{path.relative_to(ROOT)}:{n}: Italian tool description {text[:50]!r}")
    for path in files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if PATTERN.search(line) and ALLOW not in line:
                bad.append(f"{path.relative_to(ROOT)}:{n}: {PATTERN.search(line).group(0)!r}")
    if bad:
        print("Italian model-facing text found (write prompts and tool descriptions in English and "
              "keep the reply language as an instruction, e.g. prompt.LANGUAGE):")
        print("\n".join("  " + b for b in bad))
        return 1
    print("prompt-language-check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
