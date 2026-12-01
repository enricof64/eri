# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Board contract, pure part (SPEC §778.2): rank between neighbours,
planning a move, card display order, the delta reducer.

The same functions exist in Kotlin (`core:kanban`) and JS (`mem0-dashboard/js/kanban`);
`shared/board-golden/board.jsonl` is read by all three test suites, so they cannot drift.
No I/O here.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

#: Base-62 digits in ASCII order, so a plain string comparison orders the ranks.
DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

#: A rank longer than this triggers a rebalance of its column.
MAX_RANK_LEN = 32


class BoardError(ValueError):
    def __init__(self, msg: str, code: str = "board.rank"):
        super().__init__(msg)
        self.code = code


def _mid(a: str, b: Optional[str]) -> str:
    """Fractional indexing: a string strictly between `a` ('' = start) and `b`
    (None = end). Neither may end with the zero digit."""
    if b is not None:
        n = 0
        while (a[n] if n < len(a) else "0") == (b[n] if n < len(b) else ""):
            n += 1
        if n > 0:
            return b[:n] + _mid(a[n:], b[n:])
    da = DIGITS.index(a[0]) if a else 0
    db = DIGITS.index(b[0]) if b else len(DIGITS)
    if db - da > 1:
        return DIGITS[(da + db + 1) // 2]
    if b is not None and len(b) > 1:
        return b[:1]
    return DIGITS[da] + _mid(a[1:], None)


def rank_between(lo: Optional[str], hi: Optional[str]) -> str:
    """A rank strictly between `lo` and `hi` (None = open end)."""
    a = lo or ""
    b = hi or None
    if b is not None and a >= b:
        raise BoardError("rank neighbours out of order")
    if a.endswith("0") or (b is not None and b.endswith("0")):
        raise BoardError("a rank never ends with the zero digit")
    return _mid(a, b)


def spread(n: int) -> List[str]:
    """`n` evenly spaced, increasing, fixed-width ranks (used to rebalance and for lazy ranking)."""
    base = len(DIGITS) - 1          # digits 1..61: a rank never ends with '0'
    width = 1
    while base ** width <= n:
        width += 1
    out = []
    for i in range(n):
        chars = []
        x = i
        for _ in range(width):
            chars.append(DIGITS[1 + x % base])
            x //= base
        out.append("".join(reversed(chars)))
    return out


def display_order(cards: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """Ranked cards by rank, then unranked ones newest-updated first; ties by id.
    Cards carry `id`, `rank` (or None), `updated_at` (ISO string)."""
    cs = sorted(cards, key=lambda c: str(c.get("id")))
    cs = sorted(cs, key=lambda c: str(c.get("updated") or ""), reverse=True)
    return sorted(cs, key=lambda c: (c.get("rank") is None, c.get("rank") or ""))


def plan_move(column: Sequence[Mapping[str, Any]], moving: str,
              before: Optional[str] = None, after: Optional[str] = None
              ) -> Tuple[str, Dict[str, str]]:
    """Where `moving` lands in `column` (the target column's cards, any order,
    `moving` may or may not be in it). `before`/`after` are card ids of that
    column: «place it just above `before`» / «just below `after`»; none = end.

    Returns (rank of the moving card, {card id: new rank} for OTHER cards that had to be
    (re)written: lazy ranking of a column with NULL ranks, or a rebalance)."""
    others = [c for c in display_order(column) if c["id"] != moving]
    ids = [c["id"] for c in others]
    for ref in (before, after):
        if ref is not None and ref not in ids:
            raise BoardError("neighbour not in the target column")
    if before is not None and after is not None and ids.index(after) >= ids.index(before):
        raise BoardError("after must come before `before`")
    rewrites: Dict[str, str] = {}
    ranks = {c["id"]: c.get("rank") for c in others}
    if any(r is None for r in ranks.values()):
        # lazy ranking of the whole column, in display order
        for cid, r in zip(ids, spread(len(ids) + 1)[:len(ids)]):
            ranks[cid] = r
            rewrites[cid] = r
    if before is not None:
        i = ids.index(before)
    elif after is not None:
        i = ids.index(after) + 1
    else:
        i = len(ids)
    lo = ranks[ids[i - 1]] if i > 0 else None
    hi = ranks[ids[i]] if i < len(ids) else None
    # two moves racing on the same neighbours can leave equal ranks; rebalance instead of refusing for ever
    new = rank_between(lo, hi) if lo is None or hi is None or lo < hi else None
    if new is None or len(new) > MAX_RANK_LEN:
        fresh = spread(len(ids) + 1)
        order = ids[:i] + [moving] + ids[i:]
        full = dict(zip(order, fresh))
        new = full.pop(moving)
        rewrites = full
    return new, rewrites


def reduce_delta(cards: Mapping[str, Mapping[str, Any]], delta: Mapping[str, Any]
                 ) -> Tuple[Dict[str, Mapping[str, Any]], bool]:
    """Apply a Delta to a client's `{id: card}` map. Idempotent and order-safe: a card is
    replaced only by one whose `updated` (ISO) is not older (a rank-only move does not
    change `version`). `removed` ids go; `order`, when present, is the list of every live
    card id — ids not in it are dropped, and `resync` is True when it names a card the
    client does not hold (restored from the trash, say) so the client refetches the board."""
    out = dict(cards)
    for c in delta.get("cards") or []:
        cur = out.get(c["id"])
        if cur is None or str(c.get("updated") or "") >= str(cur.get("updated") or ""):
            out[c["id"]] = c
    for rid in delta.get("removed") or []:
        out.pop(rid, None)
    resync = False
    order = delta.get("order")
    if order is not None:
        keep = set(order)
        for cid in list(out):
            if cid not in keep:
                del out[cid]
        resync = any(cid not in out for cid in keep)
    return out, resync


def columns(statuses: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Workflow statuses -> board columns. A `cancelled` status is kept but flagged
    `archived` (clients fold it into a collapsed strip); order is the workflow's."""
    return [{"key": s["id"], "label": s["name"], "category": s["category"],
             "archived": s["category"] == "cancelled", "wip": None} for s in statuses]
