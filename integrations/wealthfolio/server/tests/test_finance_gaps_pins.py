# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `cf` fixture is imported and used as an argument)
"""Pins that close two gaps of docs/dev/finance-gaps.md: the weekend tolerance of the FX own-transfer match (exact day boundaries), and the replay
and stale-revision behaviour of the cash-flow writes. Invented data only."""
from datetime import date

import pytest

from finance_agent.plan import transfers as T
from finance_agent.plan.types import PlanTx
from test_plan_cf4 import ALL, P, cf, run  # noqa: F401  (the fixture and its constants)

P_ = T.Params()
# 1.00 USD = 0.90 EUR on every day; the sides differ by 2.0%: inside the weekend tolerance (3%), outside the weekday one (1.5%)
RATE = lambda day, cur: 0.9 if cur == "USD" else 1.0   # noqa: E731


def _case(d_out: date, d_in: date):
    o = PlanTx("o", d_out, -10000, "eur", "OUT", currency="EUR")
    i = PlanTx("i", d_in, 11333, "usd", "IN", currency="USD")        # 113.33 * 0.9 = 101.997 EUR against 100.00: 2.0% apart
    return T._amount_case(o, i, T.Params(rate=RATE))


@pytest.mark.parametrize("d_out,d_in,wide", [
    (date(2026, 12, 4), date(2026, 12, 4), False),        # Friday to Friday: no Saturday or Sunday inside
    (date(2026, 12, 4), date(2026, 12, 3), False),        # Thursday to Friday
    (date(2026, 12, 5), date(2026, 12, 5), True),         # Saturday only
    (date(2026, 12, 6), date(2026, 12, 6), True),         # Sunday only
    (date(2026, 12, 4), date(2026, 12, 7), True),         # Friday to Monday: both weekend days inside
    (date(2026, 12, 6), date(2026, 12, 7), True),         # Sunday to Monday
    (date(2026, 12, 7), date(2026, 12, 8), False),        # Monday to Tuesday
])
def test_the_fx_tolerance_is_wide_only_when_a_saturday_or_a_sunday_is_inside(d_out, d_in, wide):
    assert (_case(d_out, d_in) is not None) is wide


# ── replay and stale revisions of the cash-flow writes ───────────────────────────────────────────────────────────

def _body(op, **args):
    return {"operation": op, "args": args}


def _on(c):
    assert c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True}).status_code == 200


def test_a_write_without_a_revision_or_with_a_stale_one_changes_nothing(cf):
    c, _ = cf
    _on(c)
    b = _body("reserve_set", sid="aaaaaaaaaaaa", action="clear")
    assert c.post(P + "/native/plan/write", json=b).status_code == 422                                # no rev: refused
    rev = c.post(P + "/native/plan/prepare", json=b).json()["rev"]
    assert c.post(P + "/native/plan/write", json=_body("reserve_set", sid="aaaaaaaaaaaa", action="clear", rev="0" * len(rev))).status_code == 409
    assert len(c.get(P + "/cashflow/reserves").json()["reserves"]) == 1                              # still there
    assert c.post(P + "/native/plan/write", json=_body("reserve_set", sid="aaaaaaaaaaaa", action="clear", rev=rev)).status_code == 200
    assert c.get(P + "/cashflow/reserves").json()["reserves"] == []


def test_replaying_an_approved_write_never_applies_it_twice(cf):
    c, _ = cf
    _on(c)
    b = _body("reserve_set", sid="aaaaaaaaaaaa", action="clear")
    rev = c.post(P + "/native/plan/prepare", json=b).json()["rev"]
    w = _body("reserve_set", sid="aaaaaaaaaaaa", action="clear", rev=rev)
    first = c.post(P + "/native/plan/write", json=w)
    again = c.post(P + "/native/plan/write", json=w)
    assert first.status_code == 200
    assert again.status_code in (200, 409)                  # idempotent or refused as stale, never an error that leaves a half state
    assert c.get(P + "/cashflow/reserves").json()["reserves"] == []


# ── the agent's purchases and sales never reach the raw ledger ───────────────────────────────────────────────────

def test_the_activity_entry_path_has_no_way_to_write_the_raw_ledger():
    """An approved purchase or sale (`finance_activity_create/supersede`) is written to the person's own activity store. Nothing it imports can reach
    the append-only raw ledger or its importers: the guarantee is structural, so a new import in these modules fails here first."""
    import ast
    from pathlib import Path
    base = Path(__file__).resolve().parents[1] / "finance_agent" / "native" / "portfolio"
    banned = ("rawledger", "rawdb", "rawimport", "rawsync", "rawmigrate", "rawswitch", "rawmap", "rawcrypto")
    for name in ("entry.py", "store.py", "lots.py", "matching.py", "recompute.py"):
        tree = ast.parse((base / name).read_text())
        mods = []
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                mods.append((n.module or "") + " " + " ".join(a.name for a in n.names))
            elif isinstance(n, ast.Import):
                mods.append(" ".join(a.name for a in n.names))
        hit = [m for m in mods if any(b in m for b in banned)]
        assert not hit, f"{name} imports the raw ledger: {hit}"
