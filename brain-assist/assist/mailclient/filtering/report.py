# SPDX-License-Identifier: MPL-2.0
"""Read-only report of the mail filter: `python -m assist.mailclient.filtering.report [--days N]`.

Opens `MAIL_FILTER_DB` read-only (SQLite `mode=ro`) and prints, per mailbox, AGGREGATES: how many messages were seen, the share of each
label, what the filter would have sorted or silenced, and how often the person agreed. A mailbox is shown by a short hash, never by name; no
sender, subject, address or message id is read, so the person can decide sort or tag-only for each address without anyone opening a mailbox.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import time
from typing import Dict, List, Optional

from . import db


def _rows(days: int) -> Dict[str, Dict[str, int]]:
    p = db.path()
    if not os.path.exists(p):
        return {}
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=10)
    try:
        since = db.day_of(time.time() - days * 86400)
        out: Dict[str, Dict[str, int]] = {}
        for user, mb, k, n in con.execute("SELECT user, mailbox, k, SUM(n) FROM counter WHERE day>=? GROUP BY user, mailbox, k", (since,)):
            out.setdefault(hashlib.sha256(f"{user}|{mb}".encode()).hexdigest()[:8], {})[k] = int(n or 0)
        return out
    finally:
        con.close()


def render(days: int) -> List[str]:
    lines: List[str] = []
    for box, c in sorted(_rows(days).items()):
        labels = {k[6:]: n for k, n in c.items() if k.startswith("label:")}
        tot = sum(labels.values())
        share = " ".join(f"{k}={round(100 * n / tot)}%" for k, n in sorted(labels.items(), key=lambda kv: -kv[1])) if tot else "none"
        ws = {k[11:]: n for k, n in c.items() if k.startswith("would_sort:")}
        conf, rest = c.get("fb_confirmed", 0), c.get("fb_restored", 0) + c.get("reverted", 0)
        lines.append(f"mailbox {box}: seen={c.get('seen', 0)} undecided={c.get('undecided', 0)} labels[{share}] would_sort={sum(ws.values())} "
                     f"{dict(sorted(ws.items()))} would_silence={c.get('would_silence', 0)} would_notify={c.get('would_notify', 0)} "
                     f"restored={rest} confirmed_spam={conf} missed_spam={c.get('fb_missed', 0)}")
    return lines or ["no counts yet (the filter has not seen mail, or MAIL_FILTER_ENABLED is off)"]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="mail filter shadow report (aggregates, read only)")
    ap.add_argument("--days", type=int, default=14)
    a = ap.parse_args(argv)
    print("\n".join(render(max(1, min(365, a.days)))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
