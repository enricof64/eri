# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF8 (docs/dev/eri-finance-cashflow.md 12, 18, 19): the Allocation of the spendable month. The arithmetic (a proportional reduction by largest remainder,
never below what is spent, the suggested split scaled to the pool) held to the golden kind `cf_distribute` and to properties on random cases, the screen's view (the live remainder, the banner
with its two choices), the two approved writes on the envelopes' own month targets (no second table, nothing silent, nothing taken from anything but a flexible envelope) and the hidden route.
Invented data only."""
import asyncio
import json
import random
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_allocation_read as AR, cashflow_distribute as CD, ops_allocation  # noqa: F401
from finance_agent.plan.envelopes import EnvDef
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_env import MemoryEnvelopeStore
from finance_agent.plan.types import PlanTx

GOLDEN = Path(__file__).resolve().parents[4] / "shared" / "finance-match-golden" / "cases.jsonl"
CASES = [c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "cf_distribute"]
P = "/app/view/v1"
TODAY = date(2027, 1, 20)


def run(c):
    return asyncio.run(c)


# ── the arithmetic against the golden cases ─────────────────────────────────

@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_the_arithmetic_is_what_the_golden_file_says(case):
    q = case["request"]
    fn = CD.reduce_proportionally if q["op"] == "reduce" else CD.suggest_split
    if case["expect"].get("error"):
        with pytest.raises(ValueError):
            fn(q["pool_cents"], q["rows"])
        return
    assert fn(q["pool_cents"], q["rows"]) == case["expect"]


def test_reductions_are_exact_never_below_the_floor_and_the_same_every_time():
    rng = random.Random(8)
    for _ in range(400):
        rows = [{"id": f"e{i}", "target_cents": rng.randint(0, 90000), "spent_cents": rng.choice([0, 0, rng.randint(0, 100000)])} for i in range(rng.randint(0, 9))]
        pool = rng.randint(-5000, 200000)
        got = CD.reduce_proportionally(pool, rows)
        by = {r["id"]: r for r in got["rows"]}
        assert sum(r["new_cents"] for r in got["rows"]) == got["allocated_cents"] - got["cut_cents"]
        assert got["cut_cents"] == min(got["over_cents"], sum(r["target_cents"] - r["floor_cents"] for r in got["rows"])) and got["fits"] == (got["unfit_cents"] == 0)
        for r in rows:
            o = by[r["id"]]
            assert o["floor_cents"] <= o["new_cents"] <= o["target_cents"] and o["floor_cents"] == min(r["target_cents"], r["spent_cents"])
        assert {k: v for k, v in CD.reduce_proportionally(pool, list(reversed(rows))).items() if k != "rows"} == {k: v for k, v in got.items() if k != "rows"}
        assert sorted(CD.reduce_proportionally(pool, list(reversed(rows)))["rows"], key=lambda r: r["id"]) == sorted(got["rows"], key=lambda r: r["id"])
        if got["fits"] and got["over_cents"]:
            assert sum(r["new_cents"] for r in got["rows"]) == pool                                                      # the plan sums to the pool EXACTLY
    s = CD.suggest_split(30000, [{"id": "a", "median_cents": 30000}, {"id": "b", "median_cents": 20000}, {"id": "c", "median_cents": 10000}])
    assert s["scaled"] is True and sum(r["suggested_cents"] for r in s["rows"]) == 30000


# ── the screen's view ───────────────────────────────────────────────────────

def tx(day, cents, cat, i=[0]):
    i[0] += 1
    return PlanTx(f"t{i[0]}", date.fromisoformat(day), cents, "cur", "x", "M", cat, "uscita")


def history():
    rows = []
    for m in ("2026-10", "2026-11", "2026-12"):
        rows += [tx(f"{m}-05", -20000, "dining"), tx(f"{m}-12", -3000, "gifts")]
    rows += [tx("2027-01-08", -9000, "dining"), tx("2027-01-09", -500, "gifts")]
    return rows


def defs(store, person="alice"):
    out = {}
    for name, cats, target, kind in (("Dining", ("dining",), 24000, "flexible"), ("Gifts", ("gifts",), 4000, "flexible"), ("Rent", ("rent",), 90000, "fixed")):
        out[name] = run(store.save(person, EnvDef("", name, cats, target, kind)))
    return out


def test_the_view_shows_the_live_remainder_the_suggestion_and_the_banner():
    store = MemoryEnvelopeStore()
    d = defs(store)
    rows = AR.flexible_rows(run(store.list("alice")), run(store.overrides("alice")), history(), "2027-01", TODAY)
    assert [(r["name"], r["target_cents"], r["spent_cents"], r["median_cents"]) for r in rows] == [("Dining", 24000, 9000, 20000), ("Gifts", 4000, 500, 3000)]      # the fixed envelope is not here
    ok = AR.view(rows, "2027-01", 40000, True)
    assert ok["pool_cents"] == 40000 and ok["allocated_cents"] == 28000 and ok["remainder_cents"] == 12000 and ok["unassigned_cents"] == 12000 and ok["banner"] is None and ok["over_cents"] == 0
    assert [(f["id"], f["suggested_cents"]) for f in ok["flexible"]] == [(d["Dining"].id, 20000), (d["Gifts"].id, 3000)] and ok["suggestion"] == {"scaled": False, "total_cents": 23000, "applied": False}
    over = AR.view(rows, "2027-01", 20000, True)
    b = over["banner"]
    assert over["over_cents"] == 8000 and over["remainder_cents"] == -8000 and over["unassigned_cents"] == 0 and "80.00 above" in b["text"]
    assert [c["kind"] for c in b["choices"]] == ["reduce_proportionally", "edit_by_hand"] and b["choices"][0]["fits"] is True and over["suggestion"]["scaled"] is True
    assert {p["id"]: p["new_cents"] for p in b["choices"][0]["preview"]} == {d["Dining"].id: 17514, d["Gifts"].id: 2486}
    none = AR.view(rows, "2026-12", None, False)
    assert none["pool_cents"] is None and none["banner"] is None and none["remainder_cents"] is None and none["current"] is False and none["flexible"][0]["suggested_cents"] is None


# ── the writes ──────────────────────────────────────────────────────────────

def ctx(store=None, pool=40000):
    store = store or MemoryEnvelopeStore()
    c = Ctx(stores={"env": store, "settings": MemorySettings()}, actor="person", tx_loader=None)

    async def txs(person, days, **k):
        return RAW
    c.tx_loader = txs
    c.today = TODAY

    async def pool_loader(person):
        return c.pool
    c.pool_loader = pool_loader
    c.pool = pool
    return c, store


def _raw():
    """The bank rows (`Tx`: amount in euros) the op turns into `PlanTx`."""
    from finance_agent.cashflow import Tx
    out = []
    for t in history():
        out.append(Tx(date=t.day, amount=t.cents / 100, account=t.account, desc=t.desc, source="bank", merchant=t.merchant, categoria=t.category, tipo=t.tipo))
    return out


RAW = _raw()


def test_allocation_set_writes_the_month_target_only_and_says_what_it_does():
    c, store = ctx(pool=30000)
    d = defs(store)
    op = OPS["allocation_set"]
    a = op.validate({"targets": [{"id": d["Dining"].id, "target_cents": 30000}, {"id": d["Gifts"].id, "target_cents": 4000}]})
    prep = run(op.prepare(c, "alice", a))
    assert "Dining 240.00 -> 300.00" in prep.preview and "Gifts" not in prep.preview.split("Allocated")[0] and "above it" in prep.preview and "Nothing is forced" in prep.preview
    assert "Reserves, fixed bills, goals and debts are not touched" in prep.preview
    assert run(op.execute(c, "alice", {**a, "rev": prep.rev})).startswith("Done: 1 target")
    assert run(store.overrides("alice")) == {d["Dining"].id: {"2027-01": 30000}} and run(store.list("alice"))[0].target_cents == 24000                    # a month override, the definition untouched
    assert run(op.execute(c, "alice", a)) == "It was already like that."
    back = op.validate({"targets": [{"id": d["Dining"].id, "target_cents": 24000}]})
    assert run(op.execute(c, "alice", back)).startswith("Done") and run(store.overrides("alice")) == {d["Dining"].id: {}}                              # back to the base target: the override goes
    assert run(c.get("settings")).audits[-1][2].startswith("allocation_set")


def test_allocation_set_refuses_what_is_not_a_flexible_envelope_other_months_and_bad_input():
    c, store = ctx()
    d = defs(store)
    op = OPS["allocation_set"]
    with pytest.raises(OpError):
        run(op.prepare(c, "alice", op.validate({"targets": [{"id": d["Rent"].id, "target_cents": 1}]})))                                                   # a fixed bill is not taken from
    with pytest.raises(OpError):
        run(op.prepare(c, "alice", op.validate({"targets": [{"id": "999", "target_cents": 1}]})))
    with pytest.raises(OpError):
        run(op.prepare(c, "alice", op.validate({"month": "2027-02", "targets": [{"id": d["Dining"].id, "target_cents": 1}]})))
    bobs = run(store.save("bob", EnvDef("", "Bobs", ("x",), 100, "flexible")))
    with pytest.raises(OpError):
        run(op.prepare(c, "alice", op.validate({"targets": [{"id": bobs.id, "target_cents": 5}]})))                                                            # another person's envelope is «unknown»
    for bad in ({}, {"targets": []}, {"targets": [{"id": "a", "target_cents": -1}]}, {"targets": [{"id": "a", "target_cents": 1.5}]}, {"targets": [{"id": "a", "target_cents": 1}, {"id": "a", "target_cents": 2}]},
                {"targets": [{"id": "a"}]}, {"targets": [{"id": "a", "target_cents": 1, "x": 1}]}, {"month": "soon", "targets": [{"id": "a", "target_cents": 1}]}, {"targets": [{"id": "a", "target_cents": 1}], "x": 1}):
        with pytest.raises(OpError):
            op.validate(bad) if "month" not in bad or bad["month"] == "2027-01" else run(op.prepare(c, "alice", op.validate(bad)))


def test_a_set_is_stale_when_the_spendable_month_or_the_targets_moved_since_the_preview():
    c, store = ctx()
    d = defs(store)
    op = OPS["allocation_set"]
    a = op.validate({"targets": [{"id": d["Dining"].id, "target_cents": 20000}]})
    prep = run(op.prepare(c, "alice", a))
    c.pool = 30000
    with pytest.raises(StaleRequest):
        run(op.execute(c, "alice", {**a, "rev": prep.rev}))
    assert run(store.overrides("alice")) == {}


def test_reduce_proportionally_is_a_preview_then_a_write_that_sums_to_the_pool_and_never_goes_below_spent():
    c, store = ctx(pool=20000)
    d = defs(store)
    op = OPS["allocation_reduce"]
    a = op.validate({})
    prep = run(op.prepare(c, "alice", a))
    assert "Reduce 2027-01 proportionally by 80.00" in prep.preview and "Dining 240.00 -> 175.14" in prep.preview and "It fits the spendable month" in prep.preview
    assert run(store.overrides("alice")) == {}                                                                                                             # a preview changes nothing
    assert run(op.execute(c, "alice", {**a, "rev": prep.rev})).startswith("Done: 2 target(s)")
    ov = run(store.overrides("alice"))
    assert ov[d["Dining"].id]["2027-01"] + ov[d["Gifts"].id]["2027-01"] == 20000 and ov[d["Dining"].id]["2027-01"] >= 9000 and ov[d["Gifts"].id]["2027-01"] >= 500
    assert run(op.execute(c, "alice", a)) == "It was already like that."
    with pytest.raises(OpError):
        run(op.prepare(c, "alice", a))                                                                                                                     # it fits now: nothing to reduce
    c.pool = 5000
    p2 = run(op.prepare(c, "alice", a))
    assert "stays" in p2.preview and "edit by hand" in p2.preview                                                                                           # even the floors do not fit: said, not hidden
    c.pool = None
    with pytest.raises(OpError):
        run(op.prepare(c, "alice", a))


def test_a_reduce_is_stale_when_the_targets_changed_since_the_preview():
    c, store = ctx(pool=20000)
    d = defs(store)
    op = OPS["allocation_reduce"]
    a = op.validate({})
    prep = run(op.prepare(c, "alice", a))
    run(store.set_override("alice", d["Gifts"].id, "2027-01", 9000))
    with pytest.raises(StaleRequest):
        run(op.execute(c, "alice", {**a, "rev": prep.rev}))


# ── the route ───────────────────────────────────────────────────────────────

ENV = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_PLAN": "1", "FINANCE_PLAN_ENVELOPES": "1"}


@pytest.fixture
def al(client, monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    from finance_agent.native.store import MemoryStore
    from finance_agent.view import cashflow_routes as CF, plan_env_routes as PE
    st = appmod.app.state
    store = MemoryEnvelopeStore()
    for n, v in (("native_store", MemoryStore()), ("plan_settings", MemorySettings()), ("plan_env", store)):
        setattr(st, n, v)
        setattr(st, n + "_ready", True)
    d = defs(store)
    pool = {"v": 20000}

    async def spend(request, who, s):
        return {"month": {"spendable_month_cents": pool["v"]}} if pool["v"] is not None else {}

    async def txs(request, who, month, back=14, attributed=True):
        return history()

    async def load(request, who, a, b, **k):
        return RAW, {}, {}                                                       # the op reads the same rows the screen does
    monkeypatch.setattr(CF, "spendable_for", spend)
    monkeypatch.setattr(PE, "_txs", txs)
    monkeypatch.setattr(appmod, "_load_txs", load)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY)
    yield client, st, d, pool
    for k in ("native_store", "plan_settings", "plan_env"):
        setattr(st, k, None)
        setattr(st, k + "_ready", None)


def test_the_route_is_hidden_until_the_part_the_feature_the_person_and_the_switch_are_on(al, monkeypatch):
    c, st, d, pool = al
    assert c.get(P + "/cashflow/allocation").status_code == 404
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/cashflow/allocation").status_code == 404
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    assert c.get(P + "/cashflow/allocation").status_code == 200
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_PLAN")
    assert c.get(P + "/cashflow/allocation").status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_PLAN", "1")
    monkeypatch.delenv("FINANCE_PLAN_ENVELOPES")
    assert c.get(P + "/cashflow/allocation").status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_ENVELOPES", "1")
    assert c.get(P + "/cashflow/allocation?month=2027-13").status_code == 422
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_the_route_end_to_end_the_banner_the_reduction_and_the_single_editor(al, monkeypatch):
    c, st, d, pool = al
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    got = c.get(P + "/cashflow/allocation").json()
    assert got["capability"] == "cashflow" and got["unit"] == "cents" and got["estimate"] is True and got["month"] == "2027-01" and got["current"] is True
    assert got["pool_cents"] == 20000 and got["allocated_cents"] == 28000 and got["remainder_cents"] == -8000 and got["over_cents"] == 8000 and got["banner"]["choices"][0]["fits"] is True
    assert [f["name"] for f in got["flexible"]] == ["Dining", "Gifts"] and "reserves" in got["basis"]
    prep = c.post(P + "/native/plan/prepare", json={"operation": "allocation_reduce", "args": {}}).json()
    assert "Dining 240.00 -> 175.14" in prep["preview"] and run(st.plan_env.overrides("alice")) == {}
    r = c.post(P + "/native/plan/write", json={"operation": "allocation_reduce", "args": {"rev": prep["rev"]}, "via": "screen"})
    assert r.status_code == 200, r.text
    after = c.get(P + "/cashflow/allocation").json()
    assert after["allocated_cents"] == 20000 and after["remainder_cents"] == 0 and after["banner"] is None and after["unassigned_cents"] == 0
    pool["v"] = 25000
    grown = c.get(P + "/cashflow/allocation").json()
    assert grown["remainder_cents"] == 5000 and grown["unassigned_cents"] == 5000 and grown["banner"] is None                                                   # a positive remainder is just «unassigned»
    pool["v"] = None
    nopool = c.get(P + "/cashflow/allocation").json()
    assert nopool["pool_cents"] is None and nopool["banner"] is None and nopool["flexible"]
    past = c.get(P + "/cashflow/allocation?month=2026-12").json()
    assert past["current"] is False and past["pool_cents"] is None
    eid = d["Dining"].id
    from finance_agent.plan import cardproof
    monkeypatch.setenv("FINANCE_CARD_SECRET", "test-card-secret")
    targs = {"targets": [{"id": eid, "target_cents": 12000}]}
    targs = {**targs, "rev": c.post(P + "/native/plan/prepare", json={"operation": "allocation_set", "args": targs}).json()["rev"]}     # what the card froze
    w = c.post(P + "/native/plan/write", json={"operation": "allocation_set", "args": targs, "via": "card"},
               headers={"X-Finance-Card-Proof": cardproof.sign(b"test-card-secret", "alice", "allocation_set", targs)})
    assert w.status_code == 200, w.text
    assert next(f for f in c.get(P + "/cashflow/allocation").json()["flexible"] if f["id"] == eid)["target_cents"] == 12000
    assert c.post(P + "/native/plan/write", json={"operation": "allocation_set", "args": {"targets": [{"id": d["Rent"].id, "target_cents": 1}]}, "via": "screen"}).status_code == 422
    assert c.get(P + "/cashflow/allocation", headers={"X-Brain-User": "bob"}).status_code == 404
