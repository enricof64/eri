# SPDX-License-Identifier: AGPL-3.0-only
"""No real person baked into the product (generic-repo audit, 2026-12-08).

ERI is built for everybody: a stranger's install must not meet somebody else's user id in a default
value. This is a STRUCTURAL check on the tracked, non-test source, so it needs no list of real names:

* a user or space id used as a literal default (`user_id="x"`, `personal:x/...`, `shared:x/...`,
  `os.getenv("USER..", "x")`) must be one of the neutral example names below (or empty);
* optionally, a deployment can add its own whole-word names with the environment variable
  `PEOPLE_GUARD_NAMES` (comma separated, kept outside the repository, like the privacy-guard fingerprints):
  any hit in non-test source fails. Unset = only the structural rule runs.

A line can opt out with the marker `people-guard: allow` plus a reason (a documented mechanism, not a person).
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# neutral names and generic scope words: examples, roles, placeholders
NEUTRAL = {
    "alice", "bob", "carol", "dave", "erin", "frank", "me", "you", "user", "users", "owner", "admin", "root",
    "demo", "test", "example", "default", "anonymous", "assistant", "system", "household", "family", "shared",
    "personal", "work", "self", "primary", "someone", "person", "x", "u", "id", "name", "scope",
    # system roles and database accounts, not people
    "sample", "secretary", "service", "mem0", "logout", "postgres", "ingest", "agent",
}
SOURCE_EXT = {".py", ".kt", ".kts", ".ts", ".tsx", ".js", ".mjs", ".yml", ".yaml", ".json", ".sh", ".swift", ".toml"}
SKIP_PARTS = {"tests", "test", "docs", "i18n", "node_modules", "vendor", "static", "commonTest", "androidTest", "fixtures"}
MARK = "people-guard: allow"

# literal user/space ids in default positions
PATTERNS = [
    re.compile(r"""\b(?:user_id|userId|as_user|primary_user|INGEST_USER|WIKI_AS_USER)\b\s*[:=]\s*[rb]?["']([A-Za-z][\w.-]*)["']"""),
    re.compile(r"""\b(?:personal|shared):([A-Za-z][\w.-]*)(?:/|\b)"""),
    re.compile(r"""getenv\(\s*["'](?:\w*USER\w*)["']\s*,\s*["']([A-Za-z][\w.-]*)["']"""),
]


def _tracked() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    files = []
    for raw in out.split(b"\0"):
        if not raw:
            continue
        p = Path(raw.decode())
        if p.suffix not in SOURCE_EXT or SKIP_PARTS & set(p.parts):
            continue
        name = p.name
        if name.startswith("test_") or name.endswith(("_test.py", "Test.kt", ".test.ts", ".test.js", ".test.mjs")) or ".test." in name:
            continue
        if (ROOT / p).is_file():
            files.append(p)
    return files


def _lines(p: Path):
    try:
        text = (ROOT / p).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for i, line in enumerate(text.splitlines(), 1):
        if MARK in line or len(line) > 2000:
            continue
        yield i, line


def test_no_real_person_as_a_default_value():
    bad = []
    for p in _tracked():
        for i, line in _lines(p):
            for rx in PATTERNS:
                for m in rx.finditer(line):
                    who = m.group(1).lower()
                    if who not in NEUTRAL and "example" not in who and not who.startswith(("alice", "bob", "carol", "user")):
                        bad.append(f"{p}:{i}: {who!r}")
    assert not bad, ("literal user/space ids in non-test source (use alice/bob/example names or configuration):\n  "
                     + "\n  ".join(sorted(set(bad))[:40]))


def test_deployment_specific_names_stay_out_of_source():
    names = [n.strip().lower() for n in os.environ.get("PEOPLE_GUARD_NAMES", "").split(",") if n.strip()]
    if not names:
        return  # nothing configured on this machine: the structural test above is the gate
    rx = re.compile(r"\b(" + "|".join(re.escape(n) for n in names) + r")\b", re.I)
    hits = []
    for p in _tracked():
        for i, line in _lines(p):
            if rx.search(line):
                hits.append(f"{p}:{i}")
    assert not hits, "configured names found in non-test source (file:line only):\n  " + "\n  ".join(hits[:40])
