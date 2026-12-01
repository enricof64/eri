#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Consistent snapshots of SQLite stores (and the small files next to them).

File-level backups (restic, rsync, tar) of a LIVE SQLite database can capture
a torn file: a write between two blocks, or the last transactions still in the
-wal file. This script makes a consistent copy with SQLite's online backup
API (the same as `sqlite3 .backup`), checks it, and leaves it in a snapshot
directory that the nightly file backup then picks up.

    sqlite-snapshot.py --dest /srv/backups/sqlite --keep 7 \
        brain-assist=/srv/brain-assist/data health-agent=/srv/health-agent/data

For every SOURCE (`label=directory`, or just a directory: label = its name):
- every regular file whose first 16 bytes are the SQLite header is copied with
  `Connection.backup()` (consistent, WAL included, writers are not stopped)
  and verified with `PRAGMA quick_check` on the copy;
- every other regular file (JSON, JSONL, keys...) is copied as is: the stores
  of brain-assist write them atomically (temporary file + rename);
- skipped: SQLite sidecars (`-wal`, `-shm`, `-journal`), `*.tmp`, `*.bak*`
  (manual one-off copies), sockets and symlinks, and the snapshot dir itself;
- the snapshot is built in `<dest>/<label>/.tmp-<stamp>` and renamed to
  `<dest>/<label>/<stamp>` only when complete, so a half snapshot never looks
  like a good one; then only the newest `--keep` snapshots are kept (pruning
  happens AFTER a success, never before).

Permissions: directories 0700, files 0600 (they contain chat history, mail
state, keys). Standard library only; any Python 3.8+ (the host's is fine).

Exit status: 0 = every source snapshotted; 1 = at least one failed (the others
are still done); 2 = usage error. A missing source directory is a failure: a
service whose data vanished must not look backed up.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import time
from typing import List, Optional, Tuple

SQLITE_MAGIC = b"SQLite format 3\x00"
SIDE_SUFFIXES = ("-wal", "-shm", "-journal")


def is_sqlite(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == SQLITE_MAGIC
    except OSError:
        return False


# minutes of work in flight (SPEC §219), not data to keep: never in a backup
EPHEMERAL = ("suspended_turns.sqlite",)


def skipped(name: str) -> bool:
    return (name.endswith(SIDE_SUFFIXES) or name.endswith(".tmp") or ".bak" in name
            or name.startswith(".tmp-") or name in EPHEMERAL)


def backup_sqlite(src: str, dst: str) -> None:
    """Online backup of `src` into a new file `dst`, then a quick_check."""
    try:
        con = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
        con.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.Error:
        # read-only open can fail on a WAL database without a -shm the process
        # may create; a normal connection only reads here as well.
        con = sqlite3.connect(src, timeout=30)
    try:
        out = sqlite3.connect(dst)
        try:
            con.backup(out)
            # the copy is a plain rollback-journal database, self-contained
            out.execute("PRAGMA journal_mode=DELETE")
            res = out.execute("PRAGMA quick_check").fetchone()
            if not res or res[0] != "ok":
                raise sqlite3.DatabaseError(f"quick_check: {res[0] if res else 'no result'}")
        finally:
            out.close()
    finally:
        con.close()
    os.chmod(dst, 0o600)


def copy_plain(src: str, dst: str) -> None:
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o600)


def snapshot_dir(src_root: str, out_root: str, exclude: List[str]) -> Tuple[int, int]:
    """Copy `src_root` into `out_root`. Returns (sqlite files, other files)."""
    n_db = n_other = 0
    excl = [os.path.realpath(e) for e in exclude]
    for top, dirs, files in os.walk(src_root, followlinks=False):
        real = os.path.realpath(top)
        dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(top, d))
                         and not any(os.path.realpath(os.path.join(top, d)) == e for e in excl))
        if any(real == e for e in excl):
            continue
        rel = os.path.relpath(top, src_root)
        dst_dir = out_root if rel == "." else os.path.join(out_root, rel)
        os.makedirs(dst_dir, mode=0o700, exist_ok=True)
        for name in sorted(files):
            src = os.path.join(top, name)
            if skipped(name) or os.path.islink(src) or not os.path.isfile(src):
                continue
            dst = os.path.join(dst_dir, name)
            if is_sqlite(src):
                backup_sqlite(src, dst)
                n_db += 1
            else:
                copy_plain(src, dst)
                n_other += 1
    return n_db, n_other


def prune(label_dir: str, keep: int) -> List[str]:
    snaps = sorted(d for d in os.listdir(label_dir)
                   if not d.startswith(".") and os.path.isdir(os.path.join(label_dir, d)))
    gone = snaps[:-keep] if keep > 0 else []
    for d in gone:
        shutil.rmtree(os.path.join(label_dir, d))
    for d in os.listdir(label_dir):          # leftovers of a run that died
        if d.startswith(".tmp-"):
            shutil.rmtree(os.path.join(label_dir, d), ignore_errors=True)
    return gone


def parse_source(raw: str) -> Tuple[str, str]:
    if "=" in raw:
        label, path = raw.split("=", 1)
    else:
        path = raw
        label = os.path.basename(os.path.normpath(raw))
    label = label.strip()
    if not label or "/" in label or label.startswith("."):
        raise ValueError(f"invalid label in {raw!r}")
    return label, path


def run(sources: List[str], dest: str, keep: int, stamp: Optional[str] = None,
        log=print) -> int:
    stamp = stamp or time.strftime("%Y%m%d-%H%M%S")
    os.makedirs(dest, mode=0o700, exist_ok=True)
    os.chmod(dest, 0o700)
    failed = 0
    for raw in sources:
        try:
            label, src = parse_source(raw)
        except ValueError as e:
            log(f"sqlite-snapshot: {e}")
            failed += 1
            continue
        if not os.path.isdir(src):
            log(f"sqlite-snapshot: {label}: source {src} is missing")
            failed += 1
            continue
        label_dir = os.path.join(dest, label)
        os.makedirs(label_dir, mode=0o700, exist_ok=True)
        tmp = os.path.join(label_dir, f".tmp-{stamp}")
        final = os.path.join(label_dir, stamp)
        shutil.rmtree(tmp, ignore_errors=True)
        t0 = time.time()
        try:
            os.makedirs(tmp, mode=0o700)
            n_db, n_other = snapshot_dir(src, tmp, exclude=[dest])
            if os.path.exists(final):
                shutil.rmtree(final)
            os.rename(tmp, final)
        except (OSError, sqlite3.Error) as e:
            shutil.rmtree(tmp, ignore_errors=True)
            log(f"sqlite-snapshot: {label}: FAILED ({type(e).__name__}: {e})")
            failed += 1
            continue
        gone = prune(label_dir, keep)
        log(f"sqlite-snapshot: {label}: {n_db} sqlite + {n_other} other files -> {final} "
            f"({time.time() - t0:.1f}s, pruned {len(gone)})")
    return 1 if failed else 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dest", required=True, help="snapshot root (one sub-directory per label)")
    ap.add_argument("--keep", type=int, default=7, help="snapshots kept per label (default 7)")
    ap.add_argument("sources", nargs="+", help="label=directory (or a directory)")
    a = ap.parse_args(argv)
    if a.keep < 1:
        ap.error("--keep must be at least 1")
    os.umask(0o077)
    return run(a.sources, a.dest, a.keep)


if __name__ == "__main__":
    sys.exit(main())
