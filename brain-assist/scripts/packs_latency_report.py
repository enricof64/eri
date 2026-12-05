#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Latency guard of the tool packs on the pill (SPEC §180, P3 rollout).

Reads the per-step telemetry of recorded turns (`meta.trace` of the
assistant messages in history.sqlite, SPEC §180.8: numbers and names only)
READ-ONLY, and prints per surface (`assist/voice` = the pill spoken,
`assist` = the pill typed, `app` = the ERI chat…) and per pack mode (`off`,
or the mode when the turn carried a pack profile) the p50/p90 of the first
LLM step's time to first token and of the turn time, before and after
`--split` (when the switch changed).

The verdict line applies the owner's rule for the pill: keep the packs on
`assist/voice` only while its p50 first token after the split stays within
the before-split baseline + `--budget-ms` (default 200 ms).

    python3 brain-assist/scripts/packs_latency_report.py \\
        --db /path/to/brain-assist/data/history.sqlite \\
        --split 2026-11-08T15:50 [--days 14] [--owner alice]

Standard library only (runs on the host, not in the image).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

GUARDED = "assist/voice"


def pct(values: Sequence[Optional[float]], p: float) -> Optional[float]:
    v = sorted(float(x) for x in values if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 1)


def when(s: str) -> float:
    """Epoch seconds, or an ISO date/time in local time (`2026-11-08T15:50`)."""
    try:
        return float(s)
    except ValueError:
        return dt.datetime.fromisoformat(s).timestamp()


def mode_of(tr: Dict[str, Any]) -> str:
    """`off` unless the turn ran with a pack profile (its surface is in
    TOOL_PACKS_SURFACES): then the recorded mode (dispatch / native)."""
    if not tr.get("pack_profile"):
        return "off"
    return str(tr.get("tool_packs") or "on")


def read(db: str, since: float, until: float, owner: str = "") -> List[Tuple[float, Dict[str, Any]]]:
    q = ("SELECT m.created_at, m.channel, m.meta FROM messages m "
         "JOIN conversations c ON c.id = m.conversation_id "
         "WHERE m.role='assistant' AND m.created_at>=? AND m.created_at<? AND m.meta LIKE '%llm_steps%'")
    args: List[Any] = [since, until]
    if owner:
        q += " AND c.owner=?"
        args.append(owner)
    con = None
    for uri in (f"file:{db}?mode=ro", f"file:{db}?mode=ro&immutable=1"):
        try:
            con = sqlite3.connect(uri, uri=True, timeout=5)
            rows = con.execute(q, args).fetchall()
            break
        except sqlite3.Error:
            if con is not None:
                con.close()
            con = None
    else:
        sys.exit(f"cannot read {db}")
    con.close()
    out = []
    for created, channel, meta in rows:
        try:
            tr = (json.loads(meta) or {}).get("trace") or {}
        except (TypeError, ValueError):
            continue
        steps = [s for s in tr.get("llm_steps") or [] if isinstance(s, dict)]
        if not steps:
            continue
        tr.setdefault("surface", channel or "unknown")
        out.append((float(created), tr))
    return out


def figures(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    ttft = [(r["llm_steps"][0] or {}).get("first_token_ms") for r in rows]
    turn = [r.get("total_ms") for r in rows]
    return {"n": len(rows), "ttft_p50": pct(ttft, 0.5), "ttft_p90": pct(ttft, 0.9),
            "turn_p50": pct(turn, 0.5), "turn_p90": pct(turn, 0.9)}


def report(traces: List[Tuple[float, Dict[str, Any]]], split: float) -> Dict[Tuple[str, str, str], Dict]:
    groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for created, tr in traces:
        key = (str(tr["surface"]), mode_of(tr), "before" if created < split else "after")
        groups.setdefault(key, []).append(tr)
    return {k: figures(v) for k, v in sorted(groups.items())}


def verdict(rep: Dict[Tuple[str, str, str], Dict], budget_ms: float,
            baseline_ms: Optional[float] = None) -> str:
    """The owner's rule on `assist/voice`: after-split p50 first token with
    packs vs the before-split p50 with packs off (or `baseline_ms`, when no
    packs-off turn was recorded before the split)."""
    base = rep.get((GUARDED, "off", "before"))
    if baseline_ms is not None:
        base = {"ttft_p50": baseline_ms, "n": "given"}
    now = next((v for (s, m, w), v in rep.items() if s == GUARDED and w == "after" and m != "off"), None)
    if not base or not now or base["ttft_p50"] is None or now["ttft_p50"] is None:
        return f"{GUARDED}: not enough turns yet (need packs-off before and packs-on after the split)"
    d = now["ttft_p50"] - base["ttft_p50"]
    ok = d <= budget_ms
    return (f"{GUARDED}: step-1 first token p50 {base['ttft_p50']:.0f} → {now['ttft_p50']:.0f} ms "
            f"({d:+.0f} ms, budget +{budget_ms:.0f}; n={base['n']}/{now['n']}) → "
            + ("KEEP packs on the pill" if ok else
               "ROLL BACK: TOOL_PACKS_SURFACES=chat in the brain-assist .env, recreate brain-assist"))


def _ms(v: Optional[float]) -> str:
    return "-" if v is None else f"{v:.0f}"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default=os.getenv("BRAIN_ASSIST_HISTORY_DB", "./history.sqlite"),
                    help="history.sqlite of brain-assist (env BRAIN_ASSIST_HISTORY_DB)")
    ap.add_argument("--split", required=True, help="when the switch changed: epoch or ISO local time")
    ap.add_argument("--days", type=float, default=14.0, help="window before the split (default 14)")
    ap.add_argument("--owner", default="", help="only this owner's conversations")
    ap.add_argument("--budget-ms", type=float, default=200.0)
    ap.add_argument("--baseline-ms", type=float, default=None,
                    help="baseline p50 first token of assist/voice when history has none before the split")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    split = when(a.split)
    rep = report(read(a.db, split - a.days * 86400, time.time(), a.owner.strip().lower()), split)
    if a.json:
        print(json.dumps({"split": split, "rows": [dict(zip(("surface", "mode", "when"), k), **v)
                                                   for k, v in rep.items()],
                          "verdict": verdict(rep, a.budget_ms, a.baseline_ms)}, indent=1))
        return 0
    print(f"split {dt.datetime.fromtimestamp(split):%Y-%m-%d %H:%M}  (ms; ttft = step-1 first token)")
    print(f"{'surface':<16}{'mode':<10}{'when':<8}{'n':>5}{'ttft p50':>10}{'p90':>8}{'turn p50':>10}{'p90':>8}")
    for (s, m, w), f in rep.items():
        print(f"{s:<16}{m:<10}{w:<8}{f['n']:>5}{_ms(f['ttft_p50']):>10}{_ms(f['ttft_p90']):>8}"
              f"{_ms(f['turn_p50']):>10}{_ms(f['turn_p90']):>8}")
    print(verdict(rep, a.budget_ms, a.baseline_ms))
    return 0


if __name__ == "__main__":
    sys.exit(main())
