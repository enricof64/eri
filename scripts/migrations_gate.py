#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Gate: every migration is reversible or says it is not.

Convention (packages/brain_core/db/README.md, docs/operate/upgrade.md §5):

  migrations/NNNN_name.sql          the up file
  rollback/NNNN_name.sql            its down: undoes it and, last, deletes the
                                    row of schema_migrations (or the next start
                                    would think it is still applied)
  -- irreversible: <reason>         instead of a down: a comment line in the up
                                    file, with a reason of at least 10 characters

Exactly one of the two. Migrations released before the convention (<= 0005) may
be declared in rollback/IRREVERSIBLE (`version: reason`), because editing a
released file would change its checksum.

    python3 scripts/migrations_gate.py                 # check the whole tree
    python3 scripts/migrations_gate.py --base origin/main   # and name what this branch adds
    python3 scripts/migrations_gate.py --table         # Markdown table for the upgrade guide

Standard library only. Exit 1 with one line per problem.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path("packages/brain_core/db")
LEGACY_MAX = "0005"
NAME_RE = re.compile(r"^(\d{4})_[A-Za-z0-9][A-Za-z0-9_.-]*$")
MARKER_RE = re.compile(r"^\s*--\s*irreversible:\s*(\S.*?)\s*$", re.M | re.I)
MIN_REASON = 10


def read_manifest(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        version, sep, reason = line.partition(":")
        if not sep or not NAME_RE.match(version.strip()) or not reason.strip():
            raise ValueError(f"rollback/IRREVERSIBLE line {n}: expected '<version>: <reason>'")
        out[version.strip()] = reason.strip()
    return out


def classify(root: Path = ROOT) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """({version: ("down"|"irreversible", reason-or-file)}, problems)."""
    base = root / DB
    problems: list[str] = []
    ups = {p.stem: p for p in sorted((base / "migrations").glob("*.sql"))}
    downs = {p.stem: p for p in sorted((base / "rollback").glob("*.sql"))}
    try:
        manifest = read_manifest(base / "rollback" / "IRREVERSIBLE")
    except ValueError as e:
        manifest, problems = {}, [str(e)]
    result: dict[str, tuple[str, str]] = {}
    for version, up in ups.items():
        if not NAME_RE.match(version):
            problems.append(f"{version}: malformed migration name")
            continue
        marker = MARKER_RE.search(up.read_text(encoding="utf-8"))
        legacy = manifest.get(version)
        has_down = version in downs
        kinds = [k for k, v in (("a rollback file", has_down), ("an '-- irreversible:' marker", bool(marker)),
                                ("an entry in rollback/IRREVERSIBLE", bool(legacy))) if v]
        if not kinds:
            problems.append(f"{version}: neither rollback/{version}.sql nor a '-- irreversible: <reason>' line in the migration")
            continue
        if len(kinds) > 1:
            problems.append(f"{version}: declared twice ({' and '.join(kinds)}): keep one")
            continue
        if has_down:
            body = downs[version].read_text(encoding="utf-8")
            want = re.compile(r"DELETE\s+FROM\s+schema_migrations\s+WHERE\s+version\s*=\s*'" + re.escape(version) + "'", re.I)
            if not want.search("\n".join(l for l in body.splitlines() if not l.lstrip().startswith("--"))):
                problems.append(f"rollback/{version}.sql: must end by deleting its row: DELETE FROM schema_migrations WHERE version = '{version}';")
            result[version] = ("down", f"rollback/{version}.sql")
            continue
        reason = marker.group(1) if marker else legacy
        if len(reason) < MIN_REASON:
            problems.append(f"{version}: the irreversible reason is too short to be one ('{reason}')")
        if legacy and version[:4] > LEGACY_MAX:
            problems.append(f"{version}: only migrations up to {LEGACY_MAX} may use rollback/IRREVERSIBLE; put '-- irreversible: <reason>' in the file")
        result[version] = ("irreversible", reason)
    for version in downs:
        if version not in ups:
            problems.append(f"rollback/{version}.sql has no migration {version}.sql")
    for version in manifest:
        if version not in ups:
            problems.append(f"rollback/IRREVERSIBLE names {version}, which does not exist")
    return result, problems


def added_vs_base(base: str, root: Path = ROOT) -> list[str]:
    """Versions of migrations added on this branch since BASE (merge-base)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "diff", "--name-only", "--diff-filter=A", f"{base}...HEAD",
             "--", str(DB / "migrations")],
            capture_output=True, text=True, check=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    return sorted(Path(l).stem for l in out.splitlines() if l.endswith(".sql"))


def table(result: dict[str, tuple[str, str]]) -> str:
    rows = ["| Migration | Undo | Why not |", "|---|---|---|"]
    for v, (kind, info) in sorted(result.items()):
        rows.append(f"| `{v}` | " + (f"`{info}`" if kind == "down" else "**none**") + " | " + (info if kind == "irreversible" else "") + " |")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", help="git ref to compare with (names the migrations this branch adds)")
    ap.add_argument("--table", action="store_true", help="print the Markdown table and exit")
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    root = Path(a.root)
    result, problems = classify(root)
    if a.table:
        print(table(result))
        return 1 if problems else 0
    new = added_vs_base(a.base, root) if a.base else []
    for p in problems:
        tag = "NEW  " if any(p.startswith(v) or f"rollback/{v}" in p for v in new) else ""
        print(f"migrations-gate: {tag}{p}")
    if problems:
        print("migrations-gate: every migration needs a rollback/NNNN_name.sql (ending with the DELETE FROM schema_migrations row) "
              "or a '-- irreversible: <reason>' line. See packages/brain_core/db/README.md.")
        return 1
    print(f"migrations-gate: ok ({len(result)} migrations: "
          f"{sum(1 for k, _ in result.values() if k == 'down')} reversible, "
          f"{sum(1 for k, _ in result.values() if k == 'irreversible')} irreversible"
          + (f"; new here: {', '.join(new)}" if new else "") + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
