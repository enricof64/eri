#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Codemod of SPEC 947: the mem0-* services become eri-* (folders, package, names).

    python3 scripts/rename-codemod.py            # apply (idempotent: a second run changes nothing)
    python3 scripts/rename-codemod.py --dry-run  # only print the counts

What it does, in this order (re-runnable on a branch that conflicts with a newer main):

1. `git mv` of the four service folders and of the Python package inside the API folder:
   mem0-api -> eri-brain-api (package mem0api -> brain_api), mem0-ingest -> eri-brain-ingest,
   mem0-mcp -> eri-brain-mcp, mem0-dashboard -> eri-brain-dashboard.
2. A text rewrite of every tracked text file that is not history (see SKIP below): service
   names, image names, env variable names, the package name.

What it never touches (data and library names, SPEC 947.4): the database / role / tables
(`mem0`, `mem0_memories`, `mem0migrations`), the host-side Postgres container name, `POSTGRES_USER/DB`, the
`mem0` library imports, `MEM0_TELEMETRY`, `self.mem0`, `mem0ai`.

A line that carries the marker `compat:old-name` is left alone: it is a compatibility
line (an env fallback, a network alias) that must keep the OLD name on purpose.
Metric names `mem0api_up` ... are left alone as well: `eri-brain-api/brain_api/ops.py` emits
both the old and the new names (SPEC 947.3.5).

Standard library plus `git`.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FOLDERS = [
    ("mem0-api", "eri-brain-api"),
    ("mem0-ingest", "eri-brain-ingest"),
    ("mem0-mcp", "eri-brain-mcp"),
    ("mem0-dashboard", "eri-brain-dashboard"),
]
PACKAGE = ("eri-brain-api/mem0api", "eri-brain-api/brain_api")

# Paths whose text is history or is the compatibility itself: never rewritten.
SKIP_PREFIXES = (
    "docs/brain-assist/spec/",   # section files describe what existed on their date
    "docs/history/",
    "docs/design/",
    "docs/benchmarks/",
    "packages/brain_core/db/migrations/",   # released SQL: its checksum is frozen (word-guard [permanent])
    "packages/brain_core/db/rollback/",
    "CHANGELOG.md",
    "scripts/rename-codemod.py",
    "tests/test_old_service_names.py",
    "packages/brain_core/compat_env.py",
    "shared/compat_env.py",
    "tests/test_compat_env.py",
)
MARK = "compat:old-name"
# Old metric names stay (dual emission); the lookahead keeps `mem0api_up` & co intact.
_METRICS = r"(?!_(?:up|uptime_seconds|http_requests_total|http_request_seconds_total|migrations_pending)\b)"

RULES: list[tuple[str, re.Pattern, str]] = [
    ("SB_MEM0_MCP_OAUTH_PORT", re.compile(r"SB_MEM0_MCP_OAUTH_PORT"), "SB_BRAIN_MCP_OAUTH_PORT"),
    ("SB_MEM0_MCP_PORT", re.compile(r"SB_MEM0_MCP_PORT"), "SB_BRAIN_MCP_PORT"),
    ("MEM0_MCP_OAUTH_PORT", re.compile(r"(?<![A-Z_])MEM0_MCP_OAUTH_PORT"), "BRAIN_MCP_OAUTH_PORT"),
    ("MEM0_MCP_PORT", re.compile(r"(?<![A-Z_])MEM0_MCP_PORT"), "BRAIN_MCP_PORT"),
    ("MEM0_API_CONTAINER", re.compile(r"MEM0_API_CONTAINER"), "ERI_BRAIN_API_CONTAINER"),
    ("MEM0_PG_CONTAINER", re.compile(r"MEM0_PG_CONTAINER"), "ERI_POSTGRES_CONTAINER"),
    ("MEM0_TECH_TERMS", re.compile(r"MEM0_TECH_TERMS"), "ERI_TECH_TERMS"),
    ("MEM0_API_URL", re.compile(r"MEM0_API_URL"), "ERI_BRAIN_API_URL"),
    ("MEM0_API", re.compile(r"(?<![A-Za-z0-9_])MEM0_API(?![A-Za-z0-9_])"), "ERI_BRAIN_API_URL"),
    ("mem0-api", re.compile(r"mem0-api"), "eri-brain-api"),
    ("mem0-ingest", re.compile(r"mem0-ingest"), "eri-brain-ingest"),
    ("mem0-mcp", re.compile(r"mem0-mcp"), "eri-brain-mcp"),
    ("mem0-dashboard", re.compile(r"mem0-dashboard"), "eri-brain-dashboard"),
    ("mem0api", re.compile(r"mem0api" + _METRICS), "brain_api"),
]


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def move_folders(dry: bool) -> int:
    moved = 0
    for old, new in FOLDERS:
        if (ROOT / old).exists() and not (ROOT / new).exists():
            if not dry:
                git("mv", old, new)
            moved += 1
    old, new = PACKAGE
    if (ROOT / old).exists() and not (ROOT / new).exists():
        if not dry:
            git("mv", old, new)
        moved += 1
    return moved


def tracked_files(dry: bool) -> list[str]:
    out = git("ls-files", "-z")
    return [p for p in out.split("\0") if p]


def rewrite(dry: bool) -> tuple[int, dict[str, int]]:
    counts = {name: 0 for name, _, _ in RULES}
    files = 0
    for rel in tracked_files(dry):
        if rel.startswith(SKIP_PREFIXES):
            continue
        p = ROOT / rel
        if p.is_symlink() or not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if "mem0" not in text.lower() and "MEM0" not in text:
            continue
        lines = text.split("\n")
        changed = False
        for i, line in enumerate(lines):
            if MARK in line:
                continue
            new = line
            for name, rx, repl in RULES:
                new, n = rx.subn(repl, new)
                counts[name] += n
            if new != line:
                lines[i] = new
                changed = True
        if changed:
            files += 1
            if not dry:
                p.write_text("\n".join(lines), encoding="utf-8")
    return files, counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    moved = move_folders(a.dry_run)
    files, counts = rewrite(a.dry_run)
    print(f"folders moved: {moved}")
    print(f"files rewritten: {files}")
    for name, n in counts.items():
        print(f"  {name}: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
