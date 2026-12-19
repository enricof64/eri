# SPDX-License-Identifier: MPL-2.0
"""SPEC 947.7: the old service names do not come back.

Four services were `mem0-api`, `mem0-ingest`, `mem0-mcp`, `mem0-dashboard` (Python package `mem0api`,
env `MEM0_API*`, `SB_MEM0_*` ...). They are `eri-brain-api`, `eri-brain-ingest`, `eri-brain-mcp`,
`eri-brain-dashboard` (package `brain_api`). This test fails on a NEW use of an old name in any tracked
text file, unless the file is on the allow-list below or the line carries the marker
`compat:old-name` (an env fallback, a network alias: the compatibility that SPEC 947.6 S6 removes).

Not covered on purpose (data and library names, SPEC 947.4, none of them a service name): the
database / role `mem0`, the tables `mem0_memories` / `mem0migrations`, `postgresql16-mem0`,
`POSTGRES_USER/DB`, `mem0ai`, `MEM0_TELEMETRY`, `self.mem0` and the other `mem0_*` identifiers.
"""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OLD = re.compile(r"mem0-(?:api|ingest|mcp|dashboard)|mem0api|MEM0_(?:API|MCP|TECH_TERMS|PG)|SB_MEM0")
MARK = "compat:old-name"

# path prefix -> why the old name is allowed there
ALLOWED = {
    "docs/brain-assist/spec/": "section files describe what existed on their date (SPEC 947.7)",
    "docs/history/": "history of past renames",
    "docs/design/": "dated design records",
    "docs/benchmarks/": "dated measurements",
    "packages/brain_core/db/migrations/": "released migrations: the checksum of the SQL is frozen",
    "packages/brain_core/db/rollback/": "rollbacks of released migrations",
    "CHANGELOG.md": "release notes name what was released",
    "scripts/rename-codemod.py": "the codemod spells the old names to replace them",
    "tests/test_old_service_names.py": "this file",
    "packages/brain_core/compat_env.py": "the compat helper and its example",
    "shared/compat_env.py": "byte copy of the compat helper",
    "tests/test_compat_env.py": "tests of the compat helper",
    "scripts/env-audit-doc-baseline.txt": "plain list of env names that exist today (one per line, no room for a marker)",
}


def tracked_text():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    for rel in filter(None, out.split("\0")):
        if rel.startswith(tuple(ALLOWED)):
            continue
        p = ROOT / rel
        if p.is_symlink() or not p.is_file():
            continue
        try:
            yield rel, p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue


def test_no_new_use_of_the_old_service_names():
    hits = []
    for rel, text in tracked_text():
        for n, line in enumerate(text.split("\n"), 1):
            if OLD.search(line) and MARK not in line:
                hits.append(f"{rel}:{n}: {line.strip()[:110]}")
    assert not hits, (
        "old mem0-* service names (SPEC 947): use eri-brain-api / eri-brain-ingest / eri-brain-mcp / "
        "eri-brain-dashboard / brain_api / ERI_BRAIN_API_URL. A compatibility line carries `compat:old-name`.\n"
        + "\n".join(hits[:40]))


def test_old_service_folders_are_gone():
    for old in ("mem0-api", "mem0-ingest", "mem0-mcp", "mem0-dashboard"):
        assert not (ROOT / old).exists(), f"{old}/ came back: the folder is renamed (SPEC 947)"
    assert not (ROOT / "eri-brain-api" / "mem0api").exists()


if __name__ == "__main__":  # the fast gate (checks.yml, scripts/precheck.py): standard library, no pytest
    import sys
    try:
        test_no_new_use_of_the_old_service_names()
        test_old_service_folders_are_gone()
    except AssertionError as e:
        print(e)
        sys.exit(1)
    print("old-service-names: ok")
