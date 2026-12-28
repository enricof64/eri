# SPDX-License-Identifier: MPL-2.0
"""One-time move of the wrapper's manually valued assets («Beni») into the native asset store (SPEC 922, native mode).

    python -m finance_agent.assets.wf_migrate {preview|commit|verify|revert} --person NAME [options]

Why: in native mode the Beni screens read the native `finance.asset` tables, which start empty, while the person's real properties,
vehicles and collectibles live in the wrapper (as assets whose latest quote is their valuation). The cash history, the raw ledger and
the investment activities already have their own importers (`native.history`, `native.rawmigrate`, `native.portfolio.wf_import`);
this module covers the one family of data none of them reads.

Shape (the same as the other importers):

* **Read only on the wrapper.** `ReadOnlyWealthfolio` for the asset list, a one-method allow-list facade for the quote history. No write
  method is reachable from here.
* **Preview is the default and writes nothing.** `commit` re-plans and refuses unless `--expect-assets` and `--expect-valuations` are the
  numbers the preview printed.
* **Idempotent.** The native id of an asset is `ast_` + 12 hex of a hash of (tag, wrapper id); a valuation is identified by (asset, day,
  source). A second run adds nothing, an asset that already exists is never overwritten (a later manual edit survives), and the plan
  of a run that was killed half-way simply contains the rest (resumable).
* **Provenance.** Every asset carries `attributes.migration = TAG` and a hash of the wrapper id (never the id itself); every valuation has
  `source = import:TAG`, `kind = declared`. The asset is NOT a wrapper sidecar (`provider` stays empty): its value is ERI's own from now
  on and Wealthfolio is not asked again.
* **Currency per asset.** The asset's currency is the wrapper's quote currency; a quote in another currency is refused (counted), never
  converted or mixed.
* **Revert list.** `commit` writes the list of what it created (ids only, mode 0600) BEFORE the first write. `revert` (dry run unless
  `--apply`) removes an asset only when it still holds nothing but migrated valuations and has no link.
* **Verify.** Compares wrapper and native as equality checks and prints MATCH or MISMATCH with counts, never an amount, a name or an id.
* **Not migrated, reported by count:** liabilities (a native liability is an account plus terms: an owner decision), investments and FX
  rows (the portfolio importer's), assets without a valuation or a currency.
* **COLLECTIBLE** maps to `collection` (a watch is not distinguishable in the wrapper). `--review-file` writes (mode 0600) an opaque
  handle and the name of each collectible so the owner can answer with `--category-map F.json` (`{"<handle>": "<category>"}`); names are
  never printed.

Output is counts and opaque handles. The module makes no call by itself; everything is off unless `FINANCE_ASSETS_ENABLED` and
`FINANCE_NATIVE_ENABLED` are on.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Protocol, Sequence, Set, Tuple

from ..native.store import StoreError
from . import model as M
from .store import AssetStore

TAG = "wrapper-migration-20261228"
SOURCE = "import:" + TAG
# the wrapper's kind -> the native category (the same table as the read-only view, `view/assets.py`)
CATEGORY = {"PROPERTY": "real_estate", "VEHICLE": "vehicle", "COLLECTIBLE": "collection", "PRECIOUS_METAL": "precious_metal", "OTHER": "other"}
LIABILITY = "LIABILITY"
_ON = ("1", "true", "yes", "on")
_CENT = Decimal("0.01")


class MigrateError(ValueError):
    """A refusal with a sentence that is safe to print."""


class AssetSource(Protocol):
    """What the migration may ask the wrapper. Reads only."""
    async def assets(self) -> List[Mapping[str, Any]]: ...
    async def quote_history(self, asset_id: str) -> List[Mapping[str, Any]]: ...


class _QuoteReader:
    """An allow-list facade: the quote history and nothing else."""
    _READS = frozenset({"quote_history"})

    def __init__(self, wf: Any):
        object.__setattr__(self, "_wf", wf)

    def __getattr__(self, name: str) -> Any:
        if name in self._READS:
            return getattr(object.__getattribute__(self, "_wf"), name)
        raise AttributeError(f"{name}: the quote reader is read-only")

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("the quote reader is read-only")


class RestAssetSource:
    """The wrapper's own client behind `ReadOnlyWealthfolio` (assets) and the quote facade (history)."""

    def __init__(self, wf: Any):
        from ..view.adapters import ReadOnlyWealthfolio
        self._ro = ReadOnlyWealthfolio(wf)
        self._q = _QuoteReader(wf)

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "RestAssetSource":
        from ..native.legacy_feed import wf_from_env
        return cls(wf_from_env(dict(env) if env is not None else None))

    async def assets(self) -> List[Mapping[str, Any]]:
        return list(await self._ro.assets())

    async def quote_history(self, asset_id: str) -> List[Mapping[str, Any]]:
        return list(await self._q.quote_history(asset_id))

    async def aclose(self) -> None:
        await self._ro.aclose()


def _h(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def native_id(wrapper_id: str) -> str:
    return "ast_" + _h(TAG, wrapper_id)[:12]


def handle(wrapper_id: str) -> str:
    """Opaque label of one wrapper asset (what a review file and a category map use)."""
    return "ast-" + _h("handle", wrapper_id)[:6]


def cents(x: Any) -> Optional[int]:
    """Amount in whole cents, from str / int / float / Decimal; None when it is not a number."""
    try:
        d = Decimal(str(x))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return int((d.quantize(_CENT, rounding=ROUND_HALF_UP) * 100).to_integral_value())


def _day(raw: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def parse_history(rows: Sequence[Mapping[str, Any]]) -> Dict[date, Tuple[int, str]]:
    """{day: (cents, currency)}; the last row of a day wins. A row without a day or a non-negative number is dropped."""
    out: Dict[date, Tuple[int, str]] = {}
    for q in rows or []:
        d = _day(q.get("timestamp") or q.get("date") or q.get("day"))
        c = cents(q.get("close"))
        if d is None or c is None or c < 0:
            continue
        out[d] = (c, str(q.get("currency") or "").strip().upper())
    return out


@dataclass
class PlannedAsset:
    wrapper_id: str
    native_id: str
    handle: str
    name: str
    kind: str
    category: str
    currency: str
    status: str
    is_new: bool
    valuations: List[Tuple[date, int]] = field(default_factory=list)      # the NEW ones only
    present_valuations: int = 0


@dataclass
class Plan:
    assets: List[PlannedAsset] = field(default_factory=list)
    liabilities: int = 0
    other_kinds: int = 0
    no_currency: int = 0
    no_valuation: int = 0
    foreign_currency_quotes: int = 0
    bad_categories: List[str] = field(default_factory=list)
    review: List[Tuple[str, str]] = field(default_factory=list)           # (handle, name) of each collectible

    @property
    def new_assets(self) -> int:
        return sum(1 for a in self.assets if a.is_new)

    @property
    def present_assets(self) -> int:
        return sum(1 for a in self.assets if not a.is_new)

    @property
    def new_valuations(self) -> int:
        return sum(len(a.valuations) for a in self.assets)

    @property
    def present_valuations(self) -> int:
        return sum(a.present_valuations for a in self.assets)

    @property
    def sha(self) -> str:
        body = "|".join(f"{a.native_id}:{a.category}:{a.currency}:{int(a.is_new)}:" + ",".join(f"{d.isoformat()}={c}" for d, c in a.valuations)
                        for a in sorted(self.assets, key=lambda x: x.native_id))
        return _h("plan", body)[:16]

    def as_dict(self) -> Dict[str, Any]:
        return {"assets_new": self.new_assets, "assets_present": self.present_assets, "valuations_new": self.new_valuations,
                "valuations_present": self.present_valuations, "liabilities_not_imported": self.liabilities,
                "other_kinds_skipped": self.other_kinds, "skipped_no_currency": self.no_currency, "skipped_no_valuation": self.no_valuation,
                "quotes_in_another_currency_refused": self.foreign_currency_quotes, "bad_category_map_entries": len(self.bad_categories),
                "collectibles_to_review": len(self.review), "by_category": dict(sorted(Counter(a.category for a in self.assets).items())),
                "by_currency": dict(sorted(Counter(a.currency for a in self.assets).items())), "plan_sha": self.sha}


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return all((env.get(k) or "").strip().lower() in _ON for k in ("FINANCE_ASSETS_ENABLED", "FINANCE_NATIVE_ENABLED"))


async def build_plan(source: AssetSource, store: AssetStore, person: str, category_map: Optional[Mapping[str, str]] = None) -> Plan:
    plan = Plan()
    cmap = dict(category_map or {})
    plan.bad_categories = [h for h, c in cmap.items() if c not in M.CATEGORIES]
    mine = {a.id: a for a in await store.assets(person)}
    for a in sorted(await source.assets(), key=lambda r: str(r.get("id"))):
        kind = str(a.get("kind") or "").upper()
        wid = str(a.get("id") or "")
        if not wid:
            continue
        if kind == LIABILITY:
            plan.liabilities += 1
            continue
        if kind not in CATEGORY:
            plan.other_kinds += 1
            continue
        hist = parse_history(await source.quote_history(wid))
        if not hist:
            plan.no_valuation += 1
            continue
        ccy = str(a.get("quoteCcy") or "").strip().upper() or sorted(hist.items())[-1][1][1]
        if not M.CCY.match(ccy):
            plan.no_currency += 1
            continue
        usable = {d: c for d, (c, qc) in hist.items() if qc in ("", ccy)}
        plan.foreign_currency_quotes += len(hist) - len(usable)
        if not usable:
            plan.no_valuation += 1
            continue
        hd = handle(wid)
        cat = cmap.get(hd) if cmap.get(hd) in M.CATEGORIES else CATEGORY[kind]
        if kind == "COLLECTIBLE":
            plan.review.append((hd, str(a.get("name") or a.get("displayCode") or "?")))
        nid = native_id(wid)
        have = nid in mine
        present: Set[date] = set()
        if have:
            present = {v.on_date for v in await store.valuations(person, nid) if v.source == SOURCE}
        plan.assets.append(PlannedAsset(
            wrapper_id=wid, native_id=nid, handle=hd, name=str(a.get("name") or a.get("displayCode") or a.get("instrumentSymbol") or "Asset")[:200],
            kind=kind, category=cat, currency=ccy, status="held" if a.get("isActive", True) is not False else "archived", is_new=not have,
            valuations=sorted((d, c) for d, c in usable.items() if d not in present), present_valuations=len(present & set(usable))))
    return plan


def _write_private(path: str, body: str) -> None:
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def write_review(path: str, plan: Plan) -> None:
    _write_private(path, json.dumps({"categories": list(M.CATEGORIES), "collectibles": [{"handle": h, "name": n} for h, n in plan.review]}, indent=2))


def _read_revert(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except FileNotFoundError:
        return {"tag": TAG, "assets": []}
    if d.get("tag") != TAG:
        raise MigrateError("that revert file belongs to another migration")
    return d


async def commit(store: AssetStore, person: str, plan: Plan, expect_assets: int, expect_valuations: int, revert_file: str) -> Dict[str, int]:
    if (plan.new_assets, plan.new_valuations) != (expect_assets, expect_valuations):
        raise MigrateError(f"the plan changed since the preview (assets {plan.new_assets}, valuations {plan.new_valuations}): preview again")
    if plan.bad_categories:
        raise MigrateError("the category map names a category that does not exist")
    todo = [a for a in plan.assets if a.is_new or a.valuations]
    prior = _read_revert(revert_file)
    ids = sorted(set(prior.get("assets", [])) | {a.native_id for a in todo if a.is_new})
    _write_private(revert_file, json.dumps({"tag": TAG, "person": person, "assets": ids}, indent=2))   # BEFORE the first write
    made_a = made_v = 0
    for a in todo:
        if a.is_new:
            await store.save_asset(person, M.AssetRec(
                id=a.native_id, scope=f"person:{person}", person=person, name=a.name, category=a.category, currency=a.currency, status=a.status,
                attributes={"migration": TAG, "wrapper_ref": _h("ref", a.wrapper_id)}, owners=(M.Owner(person, 100.0),)))
            made_a += 1
        for d, c in a.valuations:
            await store.add_valuation(person, M.Valuation(asset_id=a.native_id, on_date=d, amount=c / 100, currency=a.currency, source=SOURCE,
                                                          kind="declared", accepted=True, note="", method="migration"))
            made_v += 1
    return {"assets_added": made_a, "valuations_added": made_v}


async def verify(source: AssetSource, store: AssetStore, person: str, category_map: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Wrapper against native, as equality checks. Counts only."""
    plan = await build_plan(source, store, person, category_map)
    mine = {a.id: a for a in await store.assets(person)}
    missing = sum(1 for a in plan.assets if a.native_id not in mine)
    n_val = bad_count = bad_latest = 0
    tot_w: Counter = Counter()
    tot_n: Counter = Counter()
    for a in plan.assets:
        if a.native_id not in mine:
            continue
        wrapper = {d: v[0] for d, v in parse_history(await source.quote_history(a.wrapper_id)).items() if v[1] in ("", a.currency)}
        native = {v.on_date: cents(v.amount) for v in await store.valuations(person, a.native_id) if v.source == SOURCE and v.accepted}
        n_val += len(native)
        if len(native) != len(wrapper):
            bad_count += 1
        if wrapper and native:
            lw, ln = max(wrapper), max(native)
            tot_w[a.currency] += wrapper[lw]
            tot_n[a.currency] += native[ln] or 0
            if lw != ln or wrapper[lw] != native[ln]:
                bad_latest += 1
        elif wrapper != native:
            bad_latest += 1
    sums_ok = tot_w == tot_n
    res = {"assets": "MATCH" if not missing else "MISMATCH", "assets_missing_in_native": missing,
           "valuation_counts": "MATCH" if not bad_count else "MISMATCH", "assets_with_different_count": bad_count,
           "latest_value_per_asset": "MATCH" if not bad_latest else "MISMATCH", "assets_with_different_latest": bad_latest,
           "latest_value_sum_per_currency": "MATCH" if sums_ok else "MISMATCH", "assets_checked": len(plan.assets) - missing,
           "valuations_in_native": n_val}
    res["ok"] = all(res[k] == "MATCH" for k in ("assets", "valuation_counts", "latest_value_per_asset", "latest_value_sum_per_currency"))
    return res


async def revert(store: AssetStore, person: str, revert_file: str, apply: bool) -> Dict[str, int]:
    d = _read_revert(revert_file)
    out = Counter()
    mine = {a.id: a for a in await store.assets(person)}
    for aid in d.get("assets", []):
        a = mine.get(aid)
        if a is None:
            out["already_gone"] += 1
            continue
        if (a.attributes or {}).get("migration") != TAG:
            out["not_ours_kept"] += 1
            continue
        if any(v.source != SOURCE for v in await store.valuations(person, aid)):
            out["edited_since_kept"] += 1
            continue
        if await store.links(person, aid):
            out["linked_kept"] += 1
            continue
        if apply:
            await store.delete_asset(person, aid)
        out["removed" if apply else "would_remove"] += 1
    return dict(out)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="finance_agent.assets.wf_migrate", description="Move the wrapper's manually valued assets into the native store.")
    p.add_argument("cmd", choices=("preview", "commit", "verify", "revert"))
    p.add_argument("--person", required=True)
    p.add_argument("--review-file", default="", help="write the collectibles (handle + name) to this file, mode 0600")
    p.add_argument("--category-map", default="", help='JSON {"<handle>": "<category>"} for the collectibles')
    p.add_argument("--expect-assets", type=int, default=-1)
    p.add_argument("--expect-valuations", type=int, default=-1)
    p.add_argument("--revert-file", default="", help="where commit writes (and revert reads) the list of created ids")
    p.add_argument("--apply", action="store_true", help="revert: really remove (default is a dry run)")
    p.add_argument("--json", action="store_true")
    return p


async def run(argv: Sequence[str], *, source: Optional[AssetSource] = None, store: Optional[AssetStore] = None,
              env: Optional[Mapping[str, str]] = None, out: Callable[[str], None] = print) -> int:
    a = _parser().parse_args(list(argv))
    if not enabled(env):
        out("refused: the native assets are off (FINANCE_ASSETS_ENABLED and FINANCE_NATIVE_ENABLED)")
        return 2
    close = None
    try:
        if store is None:
            from ..native.store import dsn_from_env
            from .store import PgAssets
            dsn = dsn_from_env(dict(env) if env is not None else None)
            if not dsn:
                out("refused: no native database configured (FINANCE_NATIVE_PG_DSN)")
                return 2
            store = PgAssets(dsn)
        await store.ensure_schema()
        cmap = json.loads(Path(a.category_map).read_text(encoding="utf-8")) if a.category_map else None
        if a.cmd == "revert":
            if not a.revert_file:
                out("refused: revert needs --revert-file")
                return 2
            res = await revert(store, a.person, a.revert_file, a.apply)
            out(json.dumps(res, sort_keys=True))
            return 0
        if source is None:
            source = RestAssetSource.from_env(env)
            close = source.aclose                                    # type: ignore[attr-defined]
        if a.cmd == "verify":
            res = await verify(source, store, a.person, cmap)
            out(json.dumps(res, sort_keys=True) if a.json else "\n".join(f"{k}: {v}" for k, v in res.items() if k != "ok"))
            return 0 if res["ok"] else 1
        plan = await build_plan(source, store, a.person, cmap)
        if a.review_file and plan.review:
            write_review(a.review_file, plan)
        if a.cmd == "preview":
            out(json.dumps(plan.as_dict(), indent=2, sort_keys=True) if a.json else
                " ".join(f"{k}={v}" for k, v in plan.as_dict().items() if not isinstance(v, dict)))
            return 1 if plan.bad_categories else 0
        if not a.revert_file or a.expect_assets < 0 or a.expect_valuations < 0:
            out("refused: commit needs --expect-assets, --expect-valuations (the preview's numbers) and --revert-file")
            return 2
        res = await commit(store, a.person, plan, a.expect_assets, a.expect_valuations, a.revert_file)
        out(json.dumps(res, sort_keys=True))
        return 0
    except (MigrateError, StoreError, OSError, ValueError) as e:
        out(f"refused: {e}" if not isinstance(e, OSError) else "refused: cannot read or write a file")
        return 2
    finally:
        if close is not None:
            await close()


def main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover - thin wrapper
    return asyncio.run(run(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
