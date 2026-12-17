# SPDX-License-Identifier: MPL-2.0
"""Valuation providers (SPEC 922.6): an adapter interface and a registry, nothing enabled by default.

* A provider is installed by code (`register`) AND switched on by the operator (`FINANCE_ASSETS_VALUATION_ENABLED`) AND opted into per asset
  (a `valuation_setting` row with `enabled`): without all three nothing is called.
* What a provider receives is an `AssetRef`: the category, the currency and the DESCRIPTIVE attributes the person typed for that asset.
  Never an owner, a balance, a name, another asset. Credentials are host files (`FINANCE_VALUATION_<ID>_KEY_FILE`), never in the repo, the
  database, a log or a push. Each call is audited (provider, asset id, time) and never logs a response.
* An estimate is stored unaccepted (`kind=estimate`, `source=provider:<id>`); only the person's approval, or an explicit per-asset
  `auto_accept`, makes it count. An estimate older than the current value is ignored.
The reference adapter `metals` is COMPUTED (weight x fineness x a spot price read from a host file): it makes no network call at all."""
from __future__ import annotations

import abc
import json
import os
from dataclasses import dataclass
from datetime import date
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .model import AssetRec, Valuation
from .service import current_valuation


class ProviderError(Exception):
    pass


class NotConfigured(ProviderError):
    pass


class RateLimited(ProviderError):
    pass


@dataclass(frozen=True)
class AssetRef:
    """The ONLY thing a provider sees about an asset."""
    category: str
    currency: str
    attributes: Dict[str, Any]


@dataclass(frozen=True)
class Estimate:
    amount: float
    currency: str
    as_of: date
    method: str
    source_label: str
    low: Optional[float] = None
    high: Optional[float] = None
    confidence: Optional[float] = None


class ValuationProvider(abc.ABC):
    id: str = ""
    categories: Tuple[str, ...] = ()
    needs: Tuple[str, ...] = ()                       # the attributes it needs (shown in the UI as what will be sent)

    @abc.abstractmethod
    async def valuate(self, ref: AssetRef, as_of: date) -> Optional[Estimate]: ...

    async def health(self) -> Dict[str, Any]:
        return {"ok": True}


REGISTRY: Dict[str, ValuationProvider] = {}


def register(p: ValuationProvider) -> ValuationProvider:
    REGISTRY[p.id] = p
    return p


def enabled(env: Optional[Dict[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get("FINANCE_ASSETS_VALUATION_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def key_file(provider_id: str, env: Optional[Dict[str, str]] = None) -> str:
    return ((os.environ if env is None else env).get(f"FINANCE_VALUATION_{provider_id.upper()}_KEY_FILE") or "").strip()


def read_secret(provider_id: str, env: Optional[Dict[str, str]] = None) -> str:
    path = key_file(provider_id, env)
    if not path:
        raise NotConfigured(f"{provider_id}: no key file configured")
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        raise NotConfigured(f"{provider_id}: the key file cannot be read") from None


METALS = {"gold": "gold", "silver": "silver", "platinum": "platinum", "palladium": "palladium"}


class MetalsProvider(ValuationProvider):
    """weight (g) x fineness (parts per thousand) x the price of a gram of pure metal. The price comes from `price_source(metal, currency)`
    (tests inject one) or, by default, from the host file named by `FINANCE_VALUATION_METALS_PRICE_FILE`: {"currency": "EUR",
    "as_of": "YYYY-MM-DD", "per_gram": {"gold": 0, ...}}. No network. A weight or a fineness that is missing answers None."""
    id = "metals"
    categories = ("precious_metal",)
    needs = ("metal", "weight_g", "fineness")

    def __init__(self, price_source: Optional[Callable[[str, str], Awaitable[Optional[Tuple[float, date]]]]] = None):
        self._price = price_source or self._from_file

    async def _from_file(self, metal: str, currency: str) -> Optional[Tuple[float, date]]:
        path = (os.environ.get("FINANCE_VALUATION_METALS_PRICE_FILE") or "").strip()
        if not path:
            raise NotConfigured("metals: no price file configured")
        try:
            with open(path, encoding="utf-8") as fh:
                doc = json.load(fh)
            if str(doc.get("currency", "")).upper() != currency.upper():
                return None
            return float(doc["per_gram"][metal]), date.fromisoformat(doc["as_of"])
        except (OSError, ValueError, KeyError, TypeError):
            raise ProviderError("metals: the price file is unreadable") from None

    async def valuate(self, ref: AssetRef, as_of: date) -> Optional[Estimate]:
        a = ref.attributes
        metal = METALS.get(str(a.get("metal", "")).lower())
        try:
            w, f = float(a.get("weight_g")), float(a.get("fineness"))
        except (TypeError, ValueError):
            return None
        if metal is None or w <= 0 or not 0 < f <= 1000:
            return None
        got = await self._price(metal, ref.currency)
        if got is None:
            return None
        price, day = got
        return Estimate(round(w * f / 1000.0 * price, 2), ref.currency, day, "weight x fineness x spot price", "spot price file")


def provider_map(env: Optional[Dict[str, str]] = None) -> Dict[str, List[str]]:
    """The installer's category -> providers mapping (`FINANCE_ASSETS_PROVIDER_MAP`, JSON `{"precious_metal": ["metals"]}`). It only SUGGESTS: a provider
    is called for an asset only after the person opted in for that asset. Unknown ids, other categories and bad JSON are dropped; empty by default."""
    raw = ((os.environ if env is None else env).get("FINANCE_ASSETS_PROVIDER_MAP") or "").strip()
    try:
        doc = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    out: Dict[str, List[str]] = {}
    for cat, ids in (doc.items() if isinstance(doc, dict) else []):
        ok = [i for i in (ids if isinstance(ids, list) else []) if isinstance(i, str) and i in REGISTRY and str(cat) in REGISTRY[i].categories]
        if ok:
            out[str(cat)] = ok
    return out


def installed_for(category: str) -> List[str]:
    return sorted(i for i, p in REGISTRY.items() if category in p.categories)


async def refresh(store: Any, person: str, rec: AssetRec, today: date) -> Dict[str, int]:
    """Ask the providers this asset opted into. Never raises: a failing provider is recorded (`last_error`) and skipped."""
    out = {"added": 0, "errors": 0, "skipped": 0}
    if not enabled():
        return out
    vals = await store.valuations(person, rec.id)
    cur, _ = current_valuation(vals)
    for s in await store.val_settings(person, rec.id):
        p = REGISTRY.get(s["provider"])
        if p is None or not s["enabled"] or rec.category not in p.categories:
            out["skipped"] += 1
            continue
        try:
            est = await p.valuate(AssetRef(rec.category, rec.currency, {k: v for k, v in rec.attributes.items() if k in p.needs}), today)
        except ProviderError as e:
            await store.val_result(rec.id, p.id, False, type(e).__name__)
            await store.provider_result(p.id, False, type(e).__name__)
            out["errors"] += 1
            continue
        except Exception:                                                # noqa: BLE001 - a provider bug must not break a screen
            await store.val_result(rec.id, p.id, False, "error")
            await store.provider_result(p.id, False, "error")
            out["errors"] += 1
            continue
        await store.val_result(rec.id, p.id, True)
        await store.provider_result(p.id, True)
        if est is None or est.currency != rec.currency or (cur is not None and est.as_of < cur.on_date):
            out["skipped"] += 1
            continue
        src = "provider:" + p.id
        if any(v.source == src and v.on_date == est.as_of and v.amount == est.amount for v in vals):
            continue
        await store.add_valuation(person, Valuation(rec.id, est.as_of, est.amount, est.currency, src, "estimate", bool(s["auto_accept"]),
                                                    est.source_label, est.low, est.high, est.method))
        out["added"] += 1
    return out
