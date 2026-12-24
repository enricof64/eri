# SPDX-License-Identifier: MPL-2.0
"""Opt-in maintenance of a mailbox store directory. Nothing here runs by itself: an operator starts it.

    python -m assist.mailclient.maint vacuum <store-dir>          # dry run: says what it would do
    python -m assist.mailclient.maint vacuum <store-dir> --yes    # converts to auto_vacuum=INCREMENTAL, then reclaims

Stores created after the change are born `auto_vacuum=INCREMENTAL`. An older one stays as it is until this command runs:
SQLite can only change the mode with a full `VACUUM`, which rewrites the file (about its size again in free disk space and an
exclusive lock), so stop the service that holds the store first, and take a backup. `--reclaim-only` just gives free pages back
on a store that is already incremental. It prints sizes and modes, never mail.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from typing import Any, Dict, List

DBS = ("meta.db", "fts.db")
_NAMES = {0: "none", 1: "full", 2: "incremental"}


def mode_of(path: str) -> int:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        return int(c.execute("PRAGMA auto_vacuum").fetchone()[0])
    finally:
        c.close()


def vacuum_store(dir_: str, apply: bool = False, reclaim_only: bool = False) -> List[Dict[str, Any]]:
    """One report row per database. Without `apply` nothing is written."""
    rows: List[Dict[str, Any]] = []
    for name in DBS:
        p = os.path.join(dir_, name)
        if not os.path.isfile(p):
            continue
        size = os.path.getsize(p)
        mode = mode_of(p)
        row: Dict[str, Any] = {"db": name, "bytes": size, "mode": _NAMES.get(mode, str(mode)), "action": "none"}
        if mode == 2:
            row["action"] = "reclaim"
        elif not reclaim_only:
            row["action"] = "convert"
        if apply and row["action"] != "none":
            if row["action"] == "convert" and shutil.disk_usage(dir_).free < size * 1.2 + (64 << 20):
                row["action"] = "refused: not enough free disk space for the rewrite"
                rows.append(row)
                continue
            c = sqlite3.connect(p, timeout=10, isolation_level=None)
            try:
                if row["action"] == "convert":
                    c.execute("PRAGMA auto_vacuum=INCREMENTAL")
                    c.execute("VACUUM")
                else:
                    c.executescript("PRAGMA incremental_vacuum;")        # `execute` steps it once: a single page
                row["done"] = True
                row["bytes_after"] = os.path.getsize(p)
            except sqlite3.Error as e:
                row["action"] = f"failed: {type(e).__name__}"
            finally:
                c.close()
        rows.append(row)
    return rows


def main(argv: List[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    flags = {a for a in argv if a.startswith("--")}
    if len(args) != 2 or args[0] != "vacuum" or not os.path.isdir(args[1]) or flags - {"--yes", "--reclaim-only"}:
        print(__doc__)
        return 2
    rows = vacuum_store(args[1], apply="--yes" in flags, reclaim_only="--reclaim-only" in flags)
    for r in rows:
        print(" ".join(f"{k}={v}" for k, v in r.items()))
    if "--yes" not in flags:
        print("dry run: add --yes to apply (stop the service and take a backup first)")
    return 0 if all(not str(r["action"]).startswith(("failed", "refused")) for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
