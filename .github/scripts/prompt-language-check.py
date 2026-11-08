#!/usr/bin/env python3
"""Model-facing text is English (rule of 2026-10-29).

Prompts, tool descriptions and agent instructions are written in English;
the model still replies in the user's language (Italian by default, see
`LANGUAGE` in brain-assist/assist/prompt.py). This check fails on the
openings that Italian system prompts had («Sei ERI…», «Sei un assistente…»,
«Sei l'assistente…») in the Python and JSON sources of brain-assist and of
the packaged agents (`*-agent/agent/*.json`). Tests are not scanned: a test
may quote an old prompt on purpose.

Exceptions: put `prompt-lang:allow` on the line (for example the Italian
variant of a user-editable Studio template). Standard library only.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATTERN = re.compile(r"\bSei (ERI\b|un assistente|l['’]assistente)")
ALLOW = "prompt-lang:allow"


def files():
    yield from sorted((ROOT / "brain-assist" / "assist").rglob("*.py"))
    yield from sorted((ROOT / "brain-assist" / "presets").glob("*.json"))
    for agent in sorted(ROOT.glob("*-agent")):
        yield from sorted((agent / "agent").glob("*.json"))
        yield from (p for p in sorted(agent.rglob("*.py")) if "tests" not in p.relative_to(agent).parts)


def main() -> int:
    bad = []
    for path in files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if PATTERN.search(line) and ALLOW not in line:
                bad.append(f"{path.relative_to(ROOT)}:{n}: {PATTERN.search(line).group(0)!r}")
    if bad:
        print("Italian model-facing prompt found (write prompts in English and keep the reply "
              "language as an instruction, e.g. prompt.LANGUAGE):")
        print("\n".join("  " + b for b in bad))
        return 1
    print("prompt-language-check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
