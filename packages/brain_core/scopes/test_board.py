# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Board contract (SPEC §778.2): the Python side of the shared golden file."""
import json
from pathlib import Path

import pytest

from brain_core.scopes import board as b

GOLDEN = Path(__file__).resolve().parents[3] / "shared" / "board-golden" / "board.jsonl"
CASES = [json.loads(line) for line in GOLDEN.read_text().splitlines() if line.strip()]


def run(c):
    fn = c["fn"]
    if fn == "rank_between":
        return b.rank_between(c["lo"], c["hi"])
    if fn == "spread":
        return b.spread(c["n"])
    if fn == "chain_front":
        hi, seq = c["start"], []
        for _ in range(c["steps"]):
            hi = b.rank_between(None, hi)
            seq.append(hi)
        return seq
    if fn == "display_order":
        return [x["id"] for x in b.display_order(c["cards"])]
    if fn == "plan_move":
        r, rw = b.plan_move(c["column"], c["moving"], c["before"], c["after"])
        return {"rank": r, "rewrites": rw}
    if fn == "reduce_delta":
        held = {x["id"]: x for x in c["cards"]}
        res, rs = b.reduce_delta(held, c["delta"])
        return {"ids": sorted(res), "ranks": {k: res[k]["rank"] for k in sorted(res)}, "resync": rs}
    if fn == "columns":
        return b.columns(c["statuses"])
    raise AssertionError(fn)


@pytest.mark.parametrize("c", CASES, ids=[f"{i}-{c['fn']}" for i, c in enumerate(CASES)])
def test_golden(c):
    if c.get("error"):
        with pytest.raises(b.BoardError):
            run(c)
    else:
        assert run(c) == c["out"]


def test_golden_is_current():
    import subprocess, sys
    gen = GOLDEN.parent / "gen.py"
    assert subprocess.run([sys.executable, str(gen), "--check"]).returncode == 0


def test_rank_properties():
    import random
    rnd = random.Random(7)
    col = []
    for _ in range(300):
        i = rnd.randint(0, len(col))
        lo = col[i - 1] if i else None
        hi = col[i] if i < len(col) else None
        r = b.rank_between(lo, hi)
        assert (lo or "") < r and (hi is None or r < hi) and not r.endswith("0")
        col.insert(i, r)
    assert col == sorted(col)


def test_spread_is_sorted_and_never_zero_ended():
    for n in (1, 5, 61, 62, 200):
        s = b.spread(n)
        assert s == sorted(s) and len(set(s)) == n and not any(x.endswith("0") for x in s)


def test_rebalance_keeps_order_and_shortens():
    col = [{"id": "a", "rank": "V" * 31 + "1"}, {"id": "b", "rank": "V" * 31 + "2"}]
    r, rw = b.plan_move(col, "x", "b", "a")
    assert len(r) <= b.MAX_RANK_LEN and set(rw) == {"a", "b"}
    assert rw["a"] < r < rw["b"]
