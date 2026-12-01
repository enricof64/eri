# SPDX-License-Identifier: AGPL-3.0-only
"""Summarise a benchmark JSONL: `python -m bench_dag.report runs.jsonl` (from `brain-assist/tests`).

Per arm: success with a Wilson 95% interval, per-check partial credit, steps, tokens, wall time, loop-guard
stops, duplicate calls, run-cap hits; per family; and PAIRED comparisons (same task and seed) with an exact
two-sided sign test on the discordant pairs."""
from __future__ import annotations

import json
import math
import statistics
import sys
from collections import defaultdict
from typing import Any, Dict, List, Tuple


def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    if not n:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - m) / d, (c + m) / d)


def sign_test(b: int, c: int) -> float:
    """Two-sided exact p for b vs c discordant pairs."""
    n = b + c
    if not n:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)


def load(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def _med(xs: List[float]) -> float:
    return round(statistics.median(xs), 1) if xs else 0.0


def arm_row(rs: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rs)
    k = sum(1 for r in rs if r["success"])
    lo, hi = wilson(k, n)
    checks = [v for r in rs for v in (r["checks"] or {}).values()]
    return {"n": n, "success": k, "rate": round(100 * k / n) if n else 0, "ci": f"{round(100 * lo)}-{round(100 * hi)}",
            "partial": round(100 * sum(checks) / len(checks)) if checks else 0,
            "steps_med": _med([r["steps"] for r in rs]), "calls_med": _med([r["tool_calls"] for r in rs]),
            "prompt_k_med": _med([r["prompt_tokens"] / 1000 for r in rs]),
            "compl_med": _med([r["completion_tokens"] for r in rs]),
            "cached_pct": round(100 * sum(r["cached_tokens"] for r in rs) / max(1, sum(r["prompt_tokens"] for r in rs))),
            "wall_med": _med([r["wall_s"] for r in rs]),
            "wall_p90": round(sorted(r["wall_s"] for r in rs)[int(0.9 * (n - 1))], 1) if n else 0,
            "loop_stops": sum(r["loop_stops"] for r in rs), "dup": sum(1 for r in rs if r["duplicate_calls"]),
            "run_cap": sum(1 for r in rs if r["error"] == "run_cap"),
            "errors": sum(1 for r in rs if r["error"] and r["error"] != "run_cap")}


def paired(rs: List[Dict[str, Any]], a: str, b: str) -> Dict[str, Any]:
    by = defaultdict(dict)
    for r in rs:
        by[(r["task"], r["rep"])][r["arm"]] = r
    both = [v for v in by.values() if a in v and b in v]
    wa = sum(1 for v in both if v[a]["success"] and not v[b]["success"])
    wb = sum(1 for v in both if v[b]["success"] and not v[a]["success"])
    return {"pairs": len(both), f"{a}_only": wa, f"{b}_only": wb, "p": round(sign_test(wa, wb), 3)}


def main(path: str) -> None:
    rs = load(path)
    arms = sorted({r["arm"] for r in rs})
    print(f"{len(rs)} runs\n")
    for arm in arms:
        print(arm, arm_row([r for r in rs if r["arm"] == arm]))
    print("\nby family (success n/k):")
    for fam in sorted({r["family"] for r in rs}):
        print(fam.ljust(9), {a: "{}/{}".format(sum(1 for r in rs if r["arm"] == a and r["family"] == fam and r["success"]),
                                               sum(1 for r in rs if r["arm"] == a and r["family"] == fam)) for a in arms})
    print("\nby task (success/n):")
    for t in sorted({r["task"] for r in rs}):
        print(t.ljust(20), {a: "{}/{}".format(sum(1 for r in rs if r["arm"] == a and r["task"] == t and r["success"]),
                                              sum(1 for r in rs if r["arm"] == a and r["task"] == t)) for a in arms})
    print("\npaired:")
    for i, a in enumerate(arms):
        for b in arms[i + 1:]:
            print(a, "vs", b, paired(rs, a, b))
    # wall-time ratio on the pairs both arms finished
    print("\nwall-time ratio (median of per-pair ratios):")
    for a, b in (("C", "A"), ("C", "B"), ("B", "A")):
        by = defaultdict(dict)
        for r in rs:
            by[(r["task"], r["rep"])][r["arm"]] = r["wall_s"]
        ratios = [v[a] / v[b] for v in by.values() if a in v and b in v and v[b] > 0]
        if ratios:
            print(f"{a}/{b}", round(statistics.median(ratios), 2), f"(n={len(ratios)})")


if __name__ == "__main__":
    main(sys.argv[1])
