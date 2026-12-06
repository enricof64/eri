# SPDX-License-Identifier: AGPL-3.0-only
"""Loop eval on cassettes (SPEC §843.5): the agent loop scored against recorded runs, with NO live model.

Two eval levels, on purpose:

- the LOOP eval (this module): routing, guards, approvals, fallbacks, the tool sequence, answered from cassettes
  (assist/trace/cassette.py). Offline, deterministic, no GPU: it runs in CI on every change;
- the MODEL eval (`python -m assist.eval run`): the hand-written case sets against the live model, on demand,
  when the driver or the prompt changes.

Each cassette becomes an eval case (`Cassette.as_case`), runs through the same `runner.run_case` and is scored by
the same `cases.score`; on top of that the player must find that the run did exactly what the cassette says
(every recorded model call made, the same tools in the same order). A cassette that fails is a regression of
the loop, never of the model.

    python -m assist.eval cassettes [--dir DIR] [--case ID ...] [--json]
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import cases, runner
from ..trace import cassette as cs

#: committed cassettes (synthetic only; see cassette.lint)
DEFAULT_DIR = Path(__file__).resolve().parent.parent.parent / "tests" / "cassettes"


def files(directory: Any = None, only: Optional[List[str]] = None) -> List[Path]:
    d = Path(directory) if directory else DEFAULT_DIR
    out = sorted(d.glob("*.jsonl"))
    return [p for p in out if not only or p.stem in only]


async def run_one(p: Any, path: Path) -> Dict[str, Any]:
    """One cassette: replayed, scored, and checked for loop drift. Never raises (a failure is a red row)."""
    t0 = time.perf_counter()
    row: Dict[str, Any] = {"id": path.stem, "category": "cassette", "checks": []}
    problems = cs.lint(path)
    if problems:
        return {**row, "ok": False, "ms": 0, "checks": [{"check": "lint", "ok": False, "detail": "; ".join(problems)}]}
    c = cs.Cassette.load(path)
    case = c.as_case()
    row["category"] = case.get("category") or "cassette"
    with cs.Player(c) as player:
        out = await runner.run_case(p, case, client=case.get("client") or "app", allow=[], verify_mode="off", prefs={})
    scored = cases.score(case, out)
    checks = list(scored["checks"])
    try:
        player.check_complete()
        checks.append({"check": "loop matches the cassette", "ok": True, "detail": ""})
    except cs.CassetteMismatch as e:
        checks.append({"check": "loop matches the cassette", "ok": False, "detail": str(e)})
    row.update(checks=checks, ok=all(x["ok"] for x in checks),
               ms=round((time.perf_counter() - t0) * 1000), tools=out.get("tools"),
               steps=out.get("steps"), text=out.get("text"))
    return row


async def run_dir(p: Any, directory: Any = None, only: Optional[List[str]] = None) -> Dict[str, Any]:
    results = [await run_one(p, f) for f in files(directory, only)]
    return {"results": results, "totals": cases.totals(results), "ok": bool(results) and all(r["ok"] for r in results)}
