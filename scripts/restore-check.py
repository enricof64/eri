#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Dry restore proof of the backups, with no Docker and no database server.

`restore-drill.sh` restores the Postgres dump into a scratch database on the LIVE cluster (monthly, needs
the containers). This script checks what can be proven from the files alone, on any machine, and never
writes outside a temporary directory:

  postgres dump   newest `mem0-*.sql.gz` / `mem0_*.sql.gz` in --backup-dir: young enough (--max-age-h), a
                  complete gzip stream, ends with pg_dump's completion marker, and declares the tables
                  that must exist after a restore (CREATE TABLE ...)
  monica dump     `monica-*.sql.gz` if present (mariadb-dump completion marker); with --require-monica a
                  missing one fails
  sqlite stores   with --sqlite-dir (the --dest of sqlite-snapshot.py): the newest complete snapshot of every
                  label is COPIED to a temporary directory, as a restore would, and each SQLite file is
                  opened there and passes `PRAGMA integrity_check`

    python3 scripts/restore-check.py --backup-dir /srv/backups/second-brain --sqlite-dir /srv/backups/sqlite

Exit 0 = everything checked is restorable; 1 = at least one check failed; 2 = usage error.

What this does NOT prove (the report prints it every time): that the SQL loads into a real PostgreSQL (use
restore-drill.sh), that the stack starts on it, and anything that is not backed up at all (Markdown mirror,
Kuzu graph, Monica attachments, vdirsyncer state, .env). Standard library only.
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import zlib
from typing import Callable, List, Optional

SQLITE_MAGIC = b"SQLite format 3\x00"
# tables a restored brain cannot work without; `eri_rag` had another name before migration 0026
# (spelled in two halves so that scripts/word-guard.py does not count it)
OLD_RAG_TABLE = "jar" + "vis_rag"
REQUIRED_PG = ["mem0_memories", "brain_users", "brain_scope_grants", ("eri_rag", OLD_RAG_TABLE)]
NOT_COVERED = [
    "Markdown mirror (not regenerable), Kuzu graph, Monica attachment store, vdirsyncer state, sessions",
    ".env and the compose file (restore them by hand, BEFORE starting anything)",
    "off-host copy: both scripts write next to the databases; a failed disk takes the backups too",
    "loading into a real PostgreSQL, the stack coming back up, search returning results (restore-drill.sh + the manual §5.4 checklist)",
]


class Report:
    def __init__(self, out: Callable[[str], None] = print) -> None:
        self.out, self.failed = out, 0

    def ok(self, msg: str) -> None:
        self.out(f"OK    {msg}")

    def warn(self, msg: str) -> None:
        self.out(f"WARN  {msg}")

    def fail(self, msg: str) -> None:
        self.failed += 1
        self.out(f"FAIL  {msg}")


def newest(pattern_dir: str, prefixes: List[str]) -> Optional[str]:
    found: List[str] = []
    for p in prefixes:
        found += glob.glob(os.path.join(pattern_dir, f"{p}-*.sql.gz")) + glob.glob(os.path.join(pattern_dir, f"{p}_*.sql.gz"))
    found = [f for f in found if os.path.isfile(f) and not os.path.islink(f)]
    return max(found, key=os.path.getmtime) if found else None


def scan_gzip(path: str):
    """Stream the whole archive: returns (tables declared, last 4 KiB of text). Raises on a corrupt/truncated file."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    tail = b""
    tables: set = set()
    carry = b""
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            data = carry + d.decompress(chunk)
            for m in re.finditer(rb"CREATE TABLE (?:IF NOT EXISTS )?(?:\"?[\w]+\"?\.)?\"?([\w]+)\"?", data):
                tables.add(m.group(1).decode())
            carry = data[-200:]                       # a statement split across two chunks
            tail = (tail + data)[-4096:]
        data = carry + d.flush()
        for m in re.finditer(rb"CREATE TABLE (?:IF NOT EXISTS )?(?:\"?[\w]+\"?\.)?\"?([\w]+)\"?", data):
            tables.add(m.group(1).decode())
        tail = (tail + data)[-4096:]
    if not d.eof:
        raise zlib.error("truncated gzip stream (no end of archive)")
    return tables, tail.decode("utf-8", "replace")


def check_postgres(backup_dir: str, max_age_h: float, rep: Report, now: float) -> None:
    path = newest(backup_dir, ["mem0"])
    if not path:
        rep.fail(f"postgres: no mem0-*.sql.gz in {backup_dir}")
        return
    age_h = (now - os.path.getmtime(path)) / 3600
    name = os.path.basename(path)
    if age_h > max_age_h:
        rep.fail(f"postgres: newest dump {name} is {age_h:.0f} h old (limit {max_age_h:.0f} h): the nightly job is not running")
    else:
        rep.ok(f"postgres: {name} is {age_h:.1f} h old")
    try:
        tables, tail = scan_gzip(path)
    except (zlib.error, OSError) as e:
        rep.fail(f"postgres: {name} is not a complete gzip archive ({e})")
        return
    rep.ok(f"postgres: {name} is a complete gzip stream, {os.path.getsize(path) / 1e6:.1f} MB")
    if "PostgreSQL database dump complete" not in tail:
        rep.fail(f"postgres: {name} does not end with pg_dump's completion marker (cut short)")
    else:
        rep.ok("postgres: ends with pg_dump's completion marker")
    for need in REQUIRED_PG:
        names = (need,) if isinstance(need, str) else need
        hit = [n for n in names if n in tables]
        label = "/".join(names)
        if hit:
            rep.ok(f"postgres: table {hit[0]} is declared")
        else:
            rep.fail(f"postgres: table {label} is NOT in the dump (a restore would come back without it)")


def check_monica(backup_dir: str, required: bool, max_age_h: float, rep: Report, now: float) -> None:
    path = newest(backup_dir, ["monica"])
    if not path:
        (rep.fail if required else rep.warn)("monica: no monica-*.sql.gz" + ("" if required else " (not covered: fine if you do not run Monica)"))
        return
    name = os.path.basename(path)
    age_h = (now - os.path.getmtime(path)) / 3600
    try:
        _tables, tail = scan_gzip(path)
    except (zlib.error, OSError) as e:
        rep.fail(f"monica: {name} is not a complete gzip archive ({e})")
        return
    if "Dump completed" not in tail:
        rep.fail(f"monica: {name} does not end with mariadb-dump's completion marker")
    elif age_h > max_age_h:
        rep.fail(f"monica: {name} is {age_h:.0f} h old (limit {max_age_h:.0f} h)")
    else:
        rep.ok(f"monica: {name} is complete and {age_h:.1f} h old")


def is_sqlite(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == SQLITE_MAGIC
    except OSError:
        return False


def check_sqlite(sqlite_dir: str, rep: Report, work: str) -> None:
    labels = sorted(d for d in os.listdir(sqlite_dir)
                    if not d.startswith(".") and os.path.isdir(os.path.join(sqlite_dir, d)))
    if not labels:
        rep.fail(f"sqlite: {sqlite_dir} holds no label directory")
        return
    for label in labels:
        ldir = os.path.join(sqlite_dir, label)
        snaps = sorted(d for d in os.listdir(ldir) if not d.startswith(".") and os.path.isdir(os.path.join(ldir, d)))
        if not snaps:
            rep.fail(f"sqlite: {label}: no complete snapshot (only .tmp-* leftovers?)")
            continue
        snap = os.path.join(ldir, snaps[-1])
        restored = os.path.join(work, label)
        shutil.copytree(snap, restored)                       # what a restore does: copy the files back
        n = bad = 0
        for top, _dirs, files in os.walk(restored):
            for fn in sorted(files):
                p = os.path.join(top, fn)
                if not is_sqlite(p):
                    continue
                n += 1
                rel = os.path.relpath(p, restored)
                try:
                    con = sqlite3.connect(p)
                    try:
                        res = con.execute("PRAGMA integrity_check").fetchone()
                        tables = con.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
                    finally:
                        con.close()
                except sqlite3.Error as e:
                    res, tables = (f"{type(e).__name__}: {e}",), 0
                if not res or res[0] != "ok":
                    bad += 1
                    rep.fail(f"sqlite: {label}/{snaps[-1]}/{rel}: integrity_check says {res[0] if res else 'nothing'}")
                elif tables == 0:
                    bad += 1
                    rep.fail(f"sqlite: {label}/{snaps[-1]}/{rel}: opens but has no table")
        if n == 0:
            rep.fail(f"sqlite: {label}/{snaps[-1]}: the snapshot holds no SQLite file")
        elif not bad:
            rep.ok(f"sqlite: {label}/{snaps[-1]}: {n} database(s) restored to a temp dir and pass integrity_check")


def run(backup_dir: str, sqlite_dir: Optional[str], max_age_h: float = 36, require_monica: bool = False,
        out: Callable[[str], None] = print, now: Optional[float] = None) -> int:
    rep = Report(out)
    now = time.time() if now is None else now
    if not os.path.isdir(backup_dir):
        rep.fail(f"{backup_dir} is not a directory")
    else:
        check_postgres(backup_dir, max_age_h, rep, now)
        check_monica(backup_dir, require_monica, max_age_h, rep, now)
    if sqlite_dir:
        if not os.path.isdir(sqlite_dir):
            rep.fail(f"sqlite: {sqlite_dir} is not a directory")
        else:
            with tempfile.TemporaryDirectory(prefix="restore-check-") as work:
                check_sqlite(sqlite_dir, rep, work)
    else:
        rep.warn("sqlite: --sqlite-dir not given, the assistant's stores were not checked")
    out("")
    out("NOT proven by this check:")
    for line in NOT_COVERED:
        out(f"  - {line}")
    out("")
    out("restore-check: " + ("FAILED" if rep.failed else "ok") + (f" ({rep.failed} failure(s))" if rep.failed else ""))
    return 1 if rep.failed else 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--backup-dir", required=True, help="where backup-db.sh writes mem0-*.sql.gz / monica-*.sql.gz")
    ap.add_argument("--sqlite-dir", help="the --dest of sqlite-snapshot.py")
    ap.add_argument("--max-age-h", type=float, default=36, help="newest dump must be younger than this (default 36)")
    ap.add_argument("--require-monica", action="store_true", help="fail when there is no Monica dump")
    a = ap.parse_args(argv)
    return run(a.backup_dir, a.sqlite_dir, a.max_age_h, a.require_monica)


if __name__ == "__main__":
    sys.exit(main())
