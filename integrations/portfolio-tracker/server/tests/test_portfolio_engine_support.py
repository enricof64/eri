# SPDX-License-Identifier: MPL-2.0
"""Builders shared by the portfolio engine tests (SPEC 942, slice P1). Synthetic data only: invented tickers (TST1..), invented amounts."""
import json
import os
from datetime import date
from decimal import Decimal

from finance_agent.native.portfolio import lots as L
from finance_agent.native.portfolio import valuation as V
from finance_agent.native.portfolio.types import (Activity, ActivityType, CostMethod, Flow, FxPoint, PriceKind,
                                                  PricePoint, dec)

HERE = os.path.dirname(os.path.abspath(__file__))
VECTORS = os.path.join(HERE, "..", "..", "contract", "finance-read-v1", "golden_vectors_portfolio.json")
D = date.fromisoformat


def load_vectors():
    with open(VECTORS, encoding="utf-8") as fh:
        return json.load(fh)["vectors"]


def act(id, day, type, account="A", **kw):
    """Compact Activity builder: numbers may be str/int/Decimal; `day` may be an ISO string."""
    for k in ("quantity", "unit_price", "amount", "fee", "tax", "fx_rate", "split_ratio"):
        if kw.get(k) is not None:
            kw[k] = dec(kw[k])
    if isinstance(day, str):
        day = D(day)
    if "flow" in kw:
        kw["flow"] = Flow(kw["flow"])
    return Activity(id=str(id), account_id=account, day=day, type=ActivityType(type), **kw)


def activity_from_vector(d):
    kw = {k: v for k, v in d.items() if k not in ("id", "account", "day", "type")}
    return act(d["id"], d["day"], d["type"], account=d["account"], **kw)


def prices_from_vector(rows):
    return V.InMemoryPrices(PricePoint(r["listing"], D(r["day"]), dec(r["close"]), r["currency"], r.get("adjusted", False),
                                       r.get("source", ""), PriceKind(r.get("kind", "provider"))) for r in rows)


def fx_from_vector(rows):
    return V.InMemoryFx(FxPoint(r["base"], r["quote"], D(r["day"]), dec(r["rate"])) for r in rows)


def price(listing, day, close, currency="EUR", **kw):
    return PricePoint(listing, D(day) if isinstance(day, str) else day, dec(close), currency, **kw)


def config(base="EUR", method="fifo", **kw):
    return L.EngineConfig(base, CostMethod(method), **kw)
