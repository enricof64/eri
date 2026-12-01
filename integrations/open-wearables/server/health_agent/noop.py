# SPDX-License-Identifier: AGPL-3.0-only
"""NOOP data (WHOOP recovery, strain, skin temperature…) read from the
person's own noop_sync receiver database — READ-ONLY, operator-mapped.

Open Wearables has no type for WHOOP recovery/strain, so the days after the
WHOOP cloud export (2026-10-12) have those only in noop_sync
(github.com/bhelm/noop_sync, one receiver and one SQLite PER PERSON).

Who reads which database is OPERATOR configuration, never a per-person
setting (a connector field would let anybody point at somebody else's file):
- the same convention as noop-bridge: `HEALTH_NOOP_ROOT` (default `/noop`),
  one folder per Brain user, `<root>/<user>/noop_sync.sqlite3` — the folder
  name IS the user, the caller's id selects it and nothing else can;
- or an explicit map `HEALTH_NOOP_MAP` = JSON {"alice": "/noop/alice/noop_sync.sqlite3"}.
A person with no mapped file simply has no NOOP data (fail closed).

The database is opened with `mode=ro` + `PRAGMA query_only` (it is in WAL:
the container needs the receiver's UID, 10001, to open the `-shm` file, like
noop-bridge; it never writes).
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Optional

USER_RX = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
DB_NAME = "noop_sync.sqlite3"

# NOOP computes its own recovery and strain (strain on its own scale, ~0-100
# observed, NOT WHOOP's 0-21): kept as separate metrics, never mixed with the
# WHOOP cloud scores in a baseline.
FIELDS = {"recovery": "recovery_noop", "strain": "strain_noop", "avgHrv": "hrv", "restingHr": "rhr", "spo2Pct": "spo2",
          "respRateBpm": "resp", "totalSleepMin": "sleep_min", "deepMin": "deep", "remMin": "rem",
          "lightMin": "light", "efficiency": "efficiency", "steps": "steps", "activeKcalEst": "kcal_noop",
          "skinTempDevC": "skin_temp_dev"}


def db_for(user: str) -> Optional[Path]:
    if not USER_RX.match(user or ""):
        return None
    raw = os.environ.get("HEALTH_NOOP_MAP", "").strip()
    if raw:
        try:
            m = json.loads(raw)
        except ValueError:
            m = {}
        p = m.get(user) if isinstance(m, dict) else None
        return Path(p) if isinstance(p, str) and p and Path(p).is_file() else None
    root = Path(os.environ.get("HEALTH_NOOP_ROOT", "/noop").strip() or "/noop")
    p = root / user / DB_NAME
    return p if p.is_file() else None


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def daily(user: str, start: str, end: str) -> Dict[str, Dict[str, float]]:
    """{YYYY-MM-DD: {metric: value}} from the caller's dailyMetric rows."""
    path = db_for(user)
    if path is None:
        return {}
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return {}
    out: Dict[str, Dict[str, float]] = {}
    with closing(db):
        try:
            db.execute("PRAGMA query_only=ON")
            rows = db.execute("SELECT selector_day, key_json, data_json FROM records WHERE stream='dailyMetric' "
                              "AND selector_day BETWEEN ? AND ?", (start, end)).fetchall()
        except sqlite3.Error:
            return {}
    for day, key_json, data_json in rows:
        try:
            key, data = json.loads(key_json), json.loads(data_json)
        except (TypeError, ValueError):
            continue
        d = day or (key.get("day") if isinstance(key, dict) else None)
        if not d or not isinstance(data, dict):
            continue
        rec = out.setdefault(str(d)[:10], {})
        for src, dst in FIELDS.items():
            v = _num(data.get(src))
            if v is not None:
                if dst == "efficiency" and v <= 1.5:      # NOOP: fraction
                    v = round(v * 100, 1)
                rec[dst] = v
    return out
