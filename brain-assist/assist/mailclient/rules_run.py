# SPDX-License-Identifier: MPL-2.0
"""Running the ERI-side rules of one mailbox (SPEC §941.5B): preview, apply to existing mail, and on every sync.

`connect` depth (writes off): labels and snoozes become local tags in the store, nothing is written at the provider and no list
state changes. Writes on (the three conditions of `write/actions.py`): the other actions go to the provider first, in batches of
at most 200, each batch undoable. A rule that fails to apply to a message leaves it as it was.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional, Tuple

from . import backend as B
from . import rules as R
from . import service as V
from .write import actions as W

SCAN_CAP = 5000
BATCH = 200


def _ai(box: V.Box, items: List[Dict[str, Any]]) -> None:
    """The verdicts of the live smart inbox, for the rule condition `ai_label` (nothing is added while it is off)."""
    from .ai import smart
    smart.annotate(box.user, box, items)


async def _items(box: V.Box, st: Optional[Any], limit: int) -> List[Dict[str, Any]]:
    """Messages to test: the whole store (newest first), or, for a live mailbox, the newest provider page."""
    out: List[Dict[str, Any]] = []
    if st is not None:
        cur = None
        while len(out) < min(limit, SCAN_CAP):
            items, cur = await asyncio.to_thread(lambda c=cur: st.list(container=None, cursor=c, limit=100))
            out += items
            if not cur or not items:
                break
        _ai(box, out)
        return out[:limit]
    page = await V.backend_for(box).list(B.Scope(container="INBOX"), None, min(limit, 100))
    return [V.env_json(e, box) for e in page.items]


async def preview(box: V.Box, st: Optional[Any], rule: Dict[str, Any], limit: int = 2000) -> Dict[str, Any]:
    items = await _items(box, st, limit)
    from ..mailclient import settings as cfg
    writes = W.operator_released() and cfg.get(box.user, box.id)["write_enabled"] and V.writer_for(box) is not None
    out = R.preview_items(rule, items, writes=bool(writes))
    if st is not None:
        await asyncio.to_thread(R.mark_previewed, st, rule)
    return out


def _by_action(rules: List[Dict[str, Any]], items: List[Dict[str, Any]], only: Optional[str] = None) -> Dict[str, List[Tuple[str, Dict[str, Any]]]]:
    """{message id: [(rule id, action)]} over the enabled rules (or only `only`, enabled or not, for «Apply this one»)."""
    use = [dict(r, enabled=True) for r in rules if only is None or r["id"] == only]
    return {it["id"]: p for it in items if (p := R.plan(use, it))}


async def execute(box: V.Box, st: Any, plans: Dict[str, List[Tuple[str, Dict[str, Any]]]], *, confirm_mass: bool = False) -> Dict[str, Any]:
    """Apply what was planned. Returns counts and the undo ids of the provider batches. The part that reaches the provider is held back,
    whole, when it covers more messages than `W.mass_threshold()` and the person has not confirmed it (`needs_mass_confirm`)."""
    touched: Dict[str, int] = {}
    skipped = 0
    prov: Dict[str, Dict[str, List[str]]] = {}                  # action key -> {"ids": [...], "target": ...}
    for mid, acts in plans.items():
        for rid, a in acts:
            name = a["action"]
            if name == "label":
                await asyncio.to_thread(st.tag, mid, "label:" + a["target"], True)
                touched[rid] = touched.get(rid, 0) + 1
            elif name == "snooze":
                until = int(time.time()) + int(a["target"]) * 86400
                await asyncio.to_thread(st.tag, mid, f"snooze:{until}", True)
                touched[rid] = touched.get(rid, 0) + 1
            else:
                key = name + "|" + str(a.get("target") or "")
                prov.setdefault(key, {"op": {"archive": "archive", "mark_read": "read", "star": "star", "move": "move"}[name],
                                      "target": a.get("target"), "ids": [], "rule": rid})["ids"].append(mid)
    undo_ids: List[str] = []
    written = 0
    held = W.brake(len({m for v in prov.values() for m in v["ids"]}), confirm_mass) if prov else None     # messages, not actions
    if held:
        skipped = held["count"]
        prov = {}
        await asyncio.to_thread(st.audit, "rules.held", held["count"])
    if prov:
        writer = V.writer_for(box)
        try:
            W.gate(box.user, box.id, writer)
        except W.WriteError:
            skipped = sum(len(v["ids"]) for v in prov.values())     # connect depth: these would need the provider
        else:
            be = V.backend_for(box)
            for v in prov.values():
                for i in range(0, len(v["ids"]), BATCH):
                    chunk = v["ids"][i:i + BATCH]
                    res = await W.apply(box.user, box.id, writer, be, st,
                                        [{"op": v["op"], "message_ids": chunk, "target": v["target"]}], actor="rule:" + str(v["rule"])[:40])
                    if res["undo_id"]:
                        undo_ids.append(res["undo_id"])
                    written += len(res["applied"])
                    touched[v["rule"]] = touched.get(v["rule"], 0) + len(res["applied"])
    for rid, n in touched.items():
        await asyncio.to_thread(R.bump, st, rid, n)
    return {"touched": touched, "provider_written": written, "needs_organise": skipped, "undo_ids": undo_ids,
            **({"needs_mass_confirm": True, "threshold": held["threshold"]} if held else {})}


async def apply_one(box: V.Box, st: Any, rule: Dict[str, Any], limit: int = 2000, *, confirm_mass: bool = False) -> Dict[str, Any]:
    """«Apply to existing mail»: only after the person previewed the CURRENT text of the rule."""
    if not rule.get("previewed"):
        raise R.RuleError("mail.rule_preview_needed", "see what this rule would do (Preview) first")
    items = await _items(box, st, limit)
    return await execute(box, st, _by_action(await asyncio.to_thread(R.listing, st), items, only=rule["id"]), confirm_mass=confirm_mass)


def mark_now(st: Any) -> None:
    """Everything stored so far is old mail for the rules: only what arrives after this point is theirs to touch."""
    top = st.meta.execute("SELECT COALESCE(MAX(row), 0) FROM message").fetchone()[0]
    st.set_state(rules_row=str(top))


async def run_new(box: V.Box, st: Any) -> int:
    """After a sync: the enabled rules over mail that arrived since the last pass (a high-water row mark in the store)."""
    rules = [r for r in await asyncio.to_thread(R.listing, st) if r["enabled"]]
    if not rules:
        return 0
    if not st.get_state("rules_row"):                  # no mark yet: everything stored now is the BACKLOG, which only «Apply to existing mail» may touch
        await asyncio.to_thread(mark_now, st)
        return 0
    last = int(st.get_state("rules_row", "0") or 0)
    rows = await asyncio.to_thread(lambda: [dict(r) for r in st.meta.execute(
        "SELECT row, mid FROM message WHERE row > ? AND own=0 ORDER BY row LIMIT 500", (last,))])
    if not rows:
        return 0
    got = await asyncio.to_thread(lambda: [st.get(r["mid"]) for r in rows])
    items = [x for x in got if x]
    _ai(box, items)
    out = await execute(box, st, _by_action(rules, items))
    await asyncio.to_thread(st.set_state, rules_row=str(rows[-1]["row"]))
    return sum(out["touched"].values())
