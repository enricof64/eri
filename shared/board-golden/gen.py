#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Regenerates board.jsonl from packages/brain_core/scopes/board.py (SPEC §778.2).

    python3 shared/board-golden/gen.py          # rewrite
    python3 shared/board-golden/gen.py --check  # exit 1 when the file is stale

Kotlin (`core:kanban` commonTest), JS (`mem0-dashboard/js/kanban`) and Python read the SAME
file and must produce the same `out`. All data is synthetic."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "packages"))
from brain_core.scopes import board as b  # noqa: E402


def card(i, rank=None, updated="2026-11-30T10:00:00+00:00"):
    return {"id": i, "rank": rank, "updated": updated}


def cases():
    out = []
    for lo, hi in [(None, None), (None, "V"), ("V", None), ("V", "k"), ("V", "W"), ("V", "V1"),
                   ("Vz", "W"), ("A", "B"), ("zz", None), (None, "1"), ("a", "a1"), ("Ab", "Ac")]:
        out.append({"fn": "rank_between", "lo": lo, "hi": hi, "out": b.rank_between(lo, hi)})
    for lo, hi in [("V", "V"), ("W", "V"), ("V0", "W")]:
        try:
            b.rank_between(lo, hi)
            raise SystemExit("expected an error")
        except b.BoardError:
            out.append({"fn": "rank_between", "lo": lo, "hi": hi, "error": True})
    for n in (0, 1, 3, 61, 62, 100):
        out.append({"fn": "spread", "n": n, "out": b.spread(n)})
    # repeated insertion at the front and in the middle (growth of the rank)
    lo, hi, seq = None, "V", []
    for _ in range(8):
        hi = b.rank_between(lo, hi)
        seq.append(hi)
    out.append({"fn": "chain_front", "start": "V", "steps": 8, "out": seq})
    out.append({"fn": "display_order", "cards": [
        card("c", None, "2026-11-30T09:00:00+00:00"), card("a", "V"), card("b", "k"),
        card("d", None, "2026-11-30T11:00:00+00:00"), card("e", None, "2026-11-30T11:00:00+00:00")],
        "out": [c["id"] for c in b.display_order([
            card("c", None, "2026-11-30T09:00:00+00:00"), card("a", "V"), card("b", "k"),
            card("d", None, "2026-11-30T11:00:00+00:00"), card("e", None, "2026-11-30T11:00:00+00:00")])]})
    col = [card("a", "H"), card("b", "V"), card("c", "k")]
    for name, mv, bf, af in [("end", "x", None, None), ("top", "x", "a", None), ("between", "x", "c", "b"),
                             ("after_only", "x", None, "a"), ("same_column_down", "a", None, "b"),
                             ("same_column_up", "c", "a", None)]:
        r, rw = b.plan_move(col, mv, bf, af)
        out.append({"fn": "plan_move", "name": name, "column": col, "moving": mv, "before": bf,
                    "after": af, "out": {"rank": r, "rewrites": rw}})
    lazy = [card("a", None, "2026-11-30T09:00:00+00:00"), card("b", None, "2026-11-30T10:00:00+00:00"),
            card("c", "V")]
    r, rw = b.plan_move(lazy, "x", "c", None)
    out.append({"fn": "plan_move", "name": "lazy_ranking", "column": lazy, "moving": "x", "before": "c",
                "after": None, "out": {"rank": r, "rewrites": rw}})
    long = [card("a", "V" * 31 + "1"), card("b", "V" * 31 + "2")]
    r, rw = b.plan_move(long, "x", "b", "a")
    out.append({"fn": "plan_move", "name": "rebalance", "column": long, "moving": "x", "before": "b",
                "after": "a", "out": {"rank": r, "rewrites": rw}})
    dup = [card("a", "V"), card("b", "V"), card("c", "k")]      # two racing moves left equal ranks
    r, rw = b.plan_move(dup, "x", "b", None)
    out.append({"fn": "plan_move", "name": "equal_ranks_rebalance", "column": dup, "moving": "x", "before": "b",
                "after": None, "out": {"rank": r, "rewrites": rw}})
    for name, mv, bf, af in [("stranger", "x", "zzz", None), ("reversed", "x", "a", "b")]:
        try:
            b.plan_move(col, mv, bf, af)
            raise SystemExit("expected an error")
        except b.BoardError:
            out.append({"fn": "plan_move", "name": name, "column": col, "moving": mv, "before": bf,
                        "after": af, "error": True})
    held = {"a": card("a", "V", "2026-11-30T10:00:00+00:00"), "b": card("b", "k", "2026-11-30T10:00:00+00:00")}
    deltas = [
        ("newer_replaces", {"cards": [card("a", "W", "2026-11-30T10:05:00+00:00")], "removed": [], "order": None}),
        ("older_ignored", {"cards": [card("a", "W", "2026-11-30T09:00:00+00:00")], "removed": [], "order": None}),
        ("removed", {"cards": [], "removed": ["b"], "order": None}),
        ("order_prunes", {"cards": [], "removed": [], "order": ["a"]}),
        ("order_unknown_resync", {"cards": [], "removed": [], "order": ["a", "b", "z"]}),
    ]
    for name, d in deltas:
        res, rs = b.reduce_delta(held, d)
        out.append({"fn": "reduce_delta", "name": name, "cards": list(held.values()), "delta": d,
                    "out": {"ids": sorted(res), "ranks": {k: res[k]["rank"] for k in sorted(res)}, "resync": rs}})
    st = [{"id": "backlog", "name": "Backlog", "category": "backlog"},
          {"id": "todo", "name": "To do", "category": "unstarted"},
          {"id": "wontfix", "name": "Won't fix", "category": "cancelled"},
          {"id": "done", "name": "Done", "category": "done"}]
    out.append({"fn": "columns", "statuses": st, "out": b.columns(st)})
    return out


def render():
    return "".join(json.dumps(c, sort_keys=True, ensure_ascii=False) + "\n" for c in cases())


if __name__ == "__main__":
    p = HERE / "board.jsonl"
    if "--check" in sys.argv:
        sys.exit(0 if p.exists() and p.read_text() == render() else 1)
    p.write_text(render())
    print(f"wrote {p} ({len(cases())} cases)")
