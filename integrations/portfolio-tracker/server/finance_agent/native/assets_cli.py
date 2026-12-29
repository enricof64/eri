# SPDX-License-Identifier: MPL-2.0
"""Operator batch for the person's properties: the same writes as the asset operations (`asset_create`, `asset_update`, `asset_set_value`,
`asset_line_set`, `asset_link_liability`), from a JSON plan, with a dry run by default and a revert file.

    python -m finance_agent.native.accounts_cli asset        --person NAME --plan-file P.json --revert-file R.json [--apply]
    python -m finance_agent.native.accounts_cli asset-revert --person NAME --revert-file R.json [--apply]

Plan: `{"assets": [{"asset": ID | "create": {"id": "ast_...", ...create fields}, "update": {...update fields}, "value": {"amount": N, "date": D, "source": S},
"lines": [{"section", "kind", "amount", "date", "until", "every", "note"}], "liabilities": [{"liability": ACCOUNT, "allocation_percent": P}]}]}`.
`update` takes what `asset_update` takes (`owners`, `subtype`, `purchase`, `attributes`, ...); `purchase` and `attributes` are MERGED into what is
stored, so a plan can add purchase lines without restating the price. A create carries its own `id` (so a second run adds nothing). In an
`attributes` value, `@ID` is replaced by the id of an asset of the same plan (`@` plus its `id`).
Everything is idempotent: a value already recorded, a line already there, a link already as asked change nothing. A dry run prints only counts.
The revert file (mode 0600) holds the previous state and is written BEFORE each asset's first write. A value cannot be deleted: reverting a value
adds the previous amount back on the same date (an asset that had no value before is reported, restore it from the dump)."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, replace
from datetime import date
from typing import Any, Callable, Dict, List

_DATES = ("acquired_on", "disposed_on")


def _rec_dump(r) -> Dict[str, Any]:
    d = asdict(r)
    for k in _DATES:
        d[k] = d[k].isoformat() if d[k] else None
    d["owners"] = [[o.person, o.share_percent] for o in r.owners]
    return d


def _rec_load(d: Dict[str, Any]):
    from ..assets import model as M
    d = dict(d)
    for k in _DATES:
        d[k] = date.fromisoformat(d[k]) if d[k] else None
    d["owners"] = tuple(M.Owner(p, s) for p, s in d["owners"])
    return M.AssetRec(**d)


def _write(path: str, data: Dict[str, Any]) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


async def asset_plan(plan: Dict[str, Any], person: str, *, native, assets, apply: bool, revert_file: str, out: Callable[[str], None] = print) -> int:
    from ..assets import model as M, ops_assets as O
    from ..plan.opsbase import Ctx, OpError
    ctx = Ctx({"assets": assets})

    async def loans(p: str):
        owners = {p}
        return {x.id: x for q in owners for x in await native.accounts(q) if x.kind == "loan" and x.person == q}
    ctx.loans_loader = loans                                              # type: ignore[attr-defined]
    entries = plan.get("assets")
    if not isinstance(entries, list) or not entries:
        out("refused: the plan has no `assets`")
        return 2
    ids: Dict[str, str] = {}
    for e in entries:
        i = (e.get("create") or {}).get("id") or e.get("asset") or ""
        if not M.ID.match(str(i)):
            out("refused: every entry names an existing `asset` or a `create` with an `id`")
            return 2
        ids[str(i)] = str(i)

    def sub(v):
        return ids[v[1:]] if isinstance(v, str) and v.startswith("@") and v[1:] in ids else v
    revert: Dict[str, Any] = {"person": person, "prior": {}, "created": [], "values": [], "lines": [], "links_added": [], "links_removed": []}
    n = {"create": 0, "update": 0, "value": 0, "line": 0, "link": 0}
    try:
        for e in entries:
            cr, aid = e.get("create"), str((e.get("create") or {}).get("id") or e.get("asset"))
            rec = await assets.asset(person, aid)
            if cr and rec is None:
                body = {k: v for k, v in cr.items() if k != "id"}
                if body.get("attributes"):
                    body["attributes"] = {k: sub(v) for k, v in body["attributes"].items()}
                body["rev"] = "new:" + aid
                O._v_create(dict(body))
                n["create"] += 1
                if cr.get("value") not in (None, ""):
                    n["value"] += 1
                if apply:
                    revert["created"].append(aid)
                    _write(revert_file, revert)                            # the way back is on disk BEFORE the write
                    await O._x_create(ctx, person, body)
                rec = await assets.asset(person, aid)
            if rec is None:
                if not cr:
                    out("refused: an asset of the plan is not yours")
                    return 2
                rec = None                                                 # dry run of a create: the rest is counted without it
            up = dict(e.get("update") or {})
            if up and rec is not None:
                if "purchase" in up:
                    up["purchase"] = {**(rec.purchase or {}), **up["purchase"]}
                if "attributes" in up:
                    up["attributes"] = {**(rec.attributes or {}), **{k: sub(v) for k, v in up["attributes"].items()}}
                O._v_update({"asset": rec.id, **up})
                f = O._fields(up, person, rec)
                f["owners"] = f.get("owners") or rec.owners
                changed = [k for k, v in f.items() if getattr(rec, k) != v]
                if changed:
                    n["update"] += 1
                    if apply:
                        revert["prior"].setdefault(rec.id, _rec_dump(rec))
                        _write(revert_file, revert)
                        await O._x_update(ctx, person, {"asset": rec.id, **up})
            v = e.get("value")
            if v and rec is not None:
                d = M.day(v.get("date"), "date") or date.today()
                amt = M.money(v["amount"], "amount")
                vals = await assets.valuations(person, rec.id)
                if not any(x.on_date == d and x.amount == amt and x.accepted for x in vals):
                    n["value"] += 1
                    if apply:
                        last = [x for x in vals if x.accepted]
                        revert["values"].append({"asset": rec.id, "date": d.isoformat(), "prior": (last[-1].amount if last else None)})
                        _write(revert_file, revert)
                        await O._x_value(ctx, person, {"asset": rec.id, "amount": amt, "date": d.isoformat(), "source": v.get("source", "manual")})
            for ln in e.get("lines") or []:
                if rec is None:
                    n["line"] += 1
                    continue
                c = M.clean_line(ln, rec.id, (up.get("subtype") if "subtype" in up else rec.subtype) or None)
                have = await assets.lines(person, rec.id)
                if not any((x.section, x.kind, x.amount, x.on_date, x.until, x.every) == (c.section, c.kind, c.amount, c.on_date, c.until, c.every) for x in have):
                    n["line"] += 1
                    if apply:
                        await O._x_line(ctx, person, {"asset": rec.id, **ln})
                        now = await assets.lines(person, rec.id)
                        revert["lines"] += [{"asset": rec.id, "id": x.id} for x in now if x.id not in {y.id for y in have}]
                        _write(revert_file, revert)
            for lk in e.get("liabilities") or []:
                al = M.pct(lk["allocation_percent"], "allocation_percent") if lk.get("allocation_percent") not in (None, "") else None
                if rec is None:
                    n["link"] += 1
                    continue
                cur = next((x for x in await assets.links(person, rec.id, "liability") if x.target_id == str(lk["liability"])), None)
                if cur is not None and cur.allocation_percent == al:
                    continue
                if str(lk["liability"]) not in await loans(person):
                    out("refused: a liability of the plan is not a loan account of yours")
                    return 2
                n["link"] += 1
                if apply:
                    if cur:
                        revert["links_removed"].append({"asset": rec.id, "target": cur.target_id, "alloc": cur.allocation_percent})
                    await O._x_liab(ctx, person, {"asset": rec.id, "liability": lk["liability"], "allocation_percent": al})
                    new = next(x for x in await assets.links(person, rec.id, "liability") if x.target_id == str(lk["liability"]))
                    revert["links_added"].append({"asset": rec.id, "id": new.id})
                    _write(revert_file, revert)
    except (OpError, ValueError, KeyError) as ex:
        out(f"refused: {str(ex)[:160]}")
        return 2
    total = sum(n.values())
    out(f"{total} change(s) planned: " + ", ".join(f"{k}={v}" for k, v in n.items()) + ("" if apply or not total else " (dry run: add --apply)"))
    if apply and total:
        out("applied")
    return 0


async def asset_revert(person: str, revert_file: str, *, assets, apply: bool, out: Callable[[str], None] = print) -> int:
    from ..assets import model as M
    d = json.load(open(revert_file, encoding="utf-8"))
    if d.get("person") != person:
        out("refused: that revert file is another person's")
        return 2
    n = len(d["prior"]) + len(d["created"]) + len(d["values"]) + len(d["lines"]) + len(d["links_added"]) + len(d["links_removed"])
    out(f"{n} item(s) to restore" + ("" if apply else " (dry run: add --apply)"))
    if not apply:
        return 0
    for x in d["links_added"]:
        await assets.delete_link(person, x["id"])
    for x in d["links_removed"]:
        await assets.add_link(person, M.Link("liability", x["target"], x["asset"], "", x["alloc"]))
    for x in d["lines"]:
        await assets.delete_line(person, x["asset"], x["id"])
    missing = 0
    for x in d["values"]:
        rec = await assets.asset(person, x["asset"])
        if rec is None or x["prior"] is None:
            missing += 1
            continue
        await assets.add_valuation(person, M.Valuation(rec.id, date.fromisoformat(x["date"]), x["prior"], rec.currency, "manual", "declared", True, "revert"))
    for aid, r in d["prior"].items():
        await assets.save_asset(person, _rec_load(r))
    for aid in d["created"]:
        await assets.delete_asset(person, aid)
    out("restored" + (f" ({missing} value(s) with no earlier amount: restore from the dump)" if missing else ""))
    return 0
