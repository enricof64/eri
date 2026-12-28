#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Where the assistant SPEAKS, it uses its own name, not the bare platform name «ERI».

The assistant has a per-person name (`assist.speaker.speaker_name(person)`, owner decision of 2026-12-25).
«ERI» stays the name of the platform, of the modules (ERI Brain, ERI Note, ERI Finance...), of the CLI and of
the ecosystem. So in the strings that reach a PERSON in the assistant's voice (push notifications, approval
cards, auto-replies and signatures, WhatsApp/mail texts, background-job reports) a bare «ERI» is a defect:
the text must carry the name of the assistant of the person it is for (`speaker_name(person)`, filled in
through a `{name}`/`{who}`/`{assistant}` placeholder).

This check reads the string constants (not docstrings, not comments) of the files that produce those texts
and fails on a NEW bare «ERI». A bare «ERI» is the word ERI that is not followed by a module name (ERI Brain,
ERI Code...) nor part of an identifier (ERI_APPROVAL, ERI-miglioramento).

Exceptions
  * put `speaker-name:allow` on any line of the string when «ERI» there really is the product, the app or a
    module («Open ERI to see the details», «not enabled for ERI»), or when the text is addressed to the model
    and is owned by the prompt work (prompt.py, presets);
  * or list the finding in `.github/scripts/assistant-name-baseline.txt` (a ratchet: it may only shrink; a line
    that no longer matches anything fails, so the list cannot rot). The line is `file::first 48 characters`.

Standard library only.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ASSIST = ROOT / "brain-assist" / "assist"
BASELINE = ROOT / ".github" / "scripts" / "assistant-name-baseline.txt"
ALLOW = "speaker-name:allow"

# Product / module names that legitimately keep «ERI» (the word that follows it).
MODULES = ("Brain", "Note", "Notes", "Task", "Tasks", "Chat", "Code", "Mail", "Finance", "Files", "Share", "Search",
           "Archive", "Messaggi", "Team", "Hub", "Studio", "Contatti", "Pay", "Calendar", "Booking", "Telefono", "Phone",
           "News", "Agenda", "Setup", "Desktop", "Sync", "Filing", "Hostd", "Ops", "proattivo", "Android", "iOS", "Mac")
BARE = re.compile(rf"(?<![\w:/.\-])ERI\b(?!\s+(?:{'|'.join(MODULES)})\b)(?![\w\-]|:\w)")

# The files whose strings are notifications, cards, auto-replies or reports in the assistant's voice.
SCOPE_FILES = (
    "apns.py", "webpush.py", "notify.py", "internal.py", "approvals.py", "card_actions.py", "turns.py",
    "followups.py", "user_texts.py", "server_texts.py", "needs_you.py", "secret_card.py", "share_card.py",
    "mail_autoreply.py", "mail_intake.py", "mail_profile_run.py", "mail_profile_actions.py", "mail_card.py",
    "mail_report_intake.py", "work_status.py", "checkins.py", "messaging_digest.py",
)
SCOPE_DIRS = ("approvals_pkg", "schedules", "browser", "code", "proactive", "selfreview", "channels", "news",
              "agenda", "tickets")
SCOPE_EXTRA = ("matrix/monica_sync.py", "mcp_client/registry.py", "tools/code_task.py", "office/tool.py")


def scope() -> list:
    out = [ASSIST / f for f in SCOPE_FILES] + [ASSIST / f for f in SCOPE_EXTRA]
    for d in SCOPE_DIRS:
        out += sorted((ASSIST / d).rglob("*.py"))
    return [p for p in out if p.exists()]


def _docstrings(tree: ast.AST) -> set:
    ids = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body \
                and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant):
            ids.add(id(n.body[0].value))
    return ids


def _sentinels(tree: ast.AST) -> set:
    """A bare "ERI" used as a parameter default or compared against is the fallback value, not text shown."""
    ids = set()
    for n in ast.walk(tree):
        nodes = []
        if isinstance(n, ast.arguments):
            nodes = list(n.defaults) + [d for d in n.kw_defaults if d is not None]
        elif isinstance(n, ast.Compare):
            nodes = list(n.comparators)
        for c in nodes:
            for x in ([c] + (list(c.elts) if isinstance(c, (ast.Tuple, ast.List, ast.Set)) else [])):
                if isinstance(x, ast.Constant) and x.value == "ERI":
                    ids.add(id(x))
    return ids


def findings(path: Path) -> list:
    """(line, key) for each string constant with a bare «ERI» and no allow marker."""
    src = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    lines = src.splitlines()
    docs = _docstrings(tree) | _sentinels(tree)
    rel = path.relative_to(ROOT).as_posix()
    out = []
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs):
            continue
        if not BARE.search(n.value):
            continue
        end = getattr(n, "end_lineno", n.lineno) or n.lineno
        if any(ALLOW in lines[i - 1] for i in range(n.lineno, min(end, len(lines)) + 1)):
            continue
        out.append((n.lineno, f"{rel}::{' '.join(n.value.split())[:48].strip()}"))
    return out


def read_baseline() -> set:
    if not BASELINE.exists():
        return set()
    return {l.strip() for l in BASELINE.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")}


def main() -> int:
    base = read_baseline()
    seen, bad = set(), []
    for p in scope():
        for line, key in findings(p):
            seen.add(key)
            if key not in base:
                bad.append((p.relative_to(ROOT).as_posix(), line, key))
    stale = sorted(base - seen)
    if "--write-baseline" in sys.argv:
        head = ("# Bare «ERI» in strings where the assistant speaks (ratchet: may only shrink).\n"
                "# Replace it with the person's assistant name (assist.speaker.speaker_name) and delete the line,\n"
                "# or mark a legitimate product/module use with `speaker-name:allow`.\n")
        BASELINE.write_text(head + "\n".join(sorted(seen)) + "\n", encoding="utf-8")
        print(f"baseline written: {len(seen)} entries")
        return 0
    rc = 0
    if bad:
        rc = 1
        print("assistant-name-check: a bare «ERI» in a string where the assistant speaks.\n"
              "Use speaker_name(person) through a {name}/{who} placeholder, or mark a product/module use with "
              f"`{ALLOW}`:")
        for f, line, key in bad:
            print(f"  {f}:{line}: {key.split('::', 1)[1]!r}")
    if stale:
        rc = 1
        print("assistant-name-check: the baseline lists findings that no longer exist (delete these lines):")
        for k in stale:
            print("  " + k)
    if rc == 0:
        print(f"assistant-name-check: ok ({len(seen)} baselined)")
    return rc


if __name__ == "__main__":
    sys.exit(main())
