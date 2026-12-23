# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF1b (docs/dev/eri-finance-cashflow.md 24.1, 24.5, 24.5a, 24.6): transfers between the person's own accounts paired and kept out of
every number (proposals only: an ambiguous candidate waits for the person), and several roles on one account. Invented data only; the shared golden file holds
the Rust port to the same cases."""
import asyncio
import re
import types
from datetime import date
from pathlib import Path

import pytest

from finance_agent import app as appmod, cashflow
from finance_agent.native import store as nstore
from finance_agent.plan import cashflow_match, cashflow_pairs, cashflow_period as CP, ops_cashflow, store_links  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_links import MemoryLinks
from finance_agent.plan.store_roles import MemoryRoles, RoleRow
from finance_agent.plan.types import PlanAccount, PlanTx, to_plan_txs, tx_ids

NATIVE = Path(nstore.__file__).parent
TODAY = date(2026, 12, 10)
CUR, SPEND, SAV, JOINT, SIDE = (PlanAccount("cur", "Salary"), PlanAccount("spend", "Everyday"), PlanAccount("sav", "Reserve", "savings"),
                                PlanAccount("joint", "Home", holders=("ALICE EXAMPLE", "BOB EXAMPLE")), PlanAccount("side", "Let flat"))
ACCTS = {a.id: a for a in (CUR, SPEND, SAV, JOINT, SIDE)}


def run(c):
    return asyncio.run(c)


def px(i, day, cents, acct, **kw):
    return PlanTx(i, date.fromisoformat(day), cents, acct, kw.pop("desc", "VIR EXAMPLE"), **kw)


def pairs(txs, **kw):
    return CP.own_pairs(txs, list(ACCTS.values()), TODAY, **kw)


# ── the matcher (Python reference; the golden file holds the Rust port to the same cases) ───────────────────────────────

def test_a_lone_pair_is_neutral_and_a_decoy_of_another_amount_is_not():
    r = pairs([px("o", "2026-12-01", -30000, "cur"), px("i", "2026-12-02", 30000, "spend"), px("d", "2026-12-02", 30001, "spend")])
    assert [(p["out"], p["in"], p["days"], p["state"]) for p in r["pairs"]] == [("o", "i", 1, "auto")] and r["neutral"] == ["i", "o"] and r["queue"] == []


def test_two_candidates_are_a_queue_with_every_option_and_nothing_chosen():
    r = pairs([px("o", "2026-12-01", -5000, "cur"), px("a", "2026-12-02", 5000, "spend"), px("b", "2026-12-03", 5000, "sav")])
    assert r["pairs"] == [] and r["neutral"] == []
    assert [(o["out"], o["in"]) for o in r["queue"][0]["options"]] == [("o", "a"), ("o", "b")]
    two = pairs([px("o1", "2026-12-01", -7000, "cur"), px("o2", "2026-12-01", -7000, "spend"), px("i1", "2026-12-01", 7000, "sav"), px("i2", "2026-12-02", 7000, "joint")])
    assert two["pairs"] == [] and len(two["queue"]) == 1 and len(two["queue"][0]["options"]) == 4          # a 2x2 is ONE decision, never guessed


def test_window_signs_accounts_pending_linked_rejected_and_real_spend_are_respected():
    base = [px("o", "2026-12-01", -9000, "cur"), px("i", "2026-12-04", 9000, "spend")]
    assert len(pairs(base)["pairs"]) == 1 and pairs([base[0], px("i", "2026-12-05", 9000, "spend")])["pairs"] == []              # 3 days yes, 4 no
    assert len(pairs([base[0], px("i", "2026-12-05", 9000, "spend")], window_days=5)["pairs"]) == 1
    assert pairs([base[0], px("i", "2026-12-04", 9000, "cur")])["pairs"] == []                                                      # same account
    assert pairs([base[0], px("i", "2026-12-04", -9000, "spend")])["pairs"] == []                                                   # same sign
    assert pairs([base[0], px("i", "2026-12-04", 9000, "spend", pending=True)])["pairs"] == []
    assert pairs([base[0], px("i", "2026-12-04", 9000, "spend", manual_spend=True)])["pairs"] == []
    assert pairs([base[0], px("i", "2026-12-04", 9000, "spend", tipo="trasferimento")])["pairs"] == []                              # already neutral
    assert pairs([base[0], px("i", "2026-12-04", 9000, "spend", currency="USD")])["pairs"] == []
    assert pairs([base[0], px("i", "2026-12-04", 8990, "spend")])["pairs"] == []                                                    # a fee delta is B1's, not this one's
    assert pairs(base, linked=["i"])["pairs"] == [] and pairs(base, rejected=[("o", "i")])["pairs"] == []
    assert pairs(base, own=["cur", "sav"])["pairs"] == []                                                                           # an account that is not on the person's list
    for bad in (-1, 11, True, 2.5):
        with pytest.raises(ValueError):
            pairs(base, window_days=bad)


def test_the_class_and_the_kind_come_from_the_roles_and_a_pool_flow_is_not_dropped():
    txs = [px("o1", "2026-12-02", -45000, "cur"), px("i1", "2026-12-02", 45000, "joint"), px("o2", "2026-12-03", -80000, "side"), px("i2", "2026-12-03", 80000, "cur"),
           px("o3", "2026-12-04", -20000, "cur"), px("i3", "2026-12-04", 20000, "spend")]
    roles = {"cur": ["income", "spending"], "spend": ["spending"], "joint": ["shared_household"], "side": ["side_activity"]}
    got = {p["out"]: (p["class"], p["kind"]) for p in pairs(txs, roles=roles)["pairs"]}
    assert got == {"o1": ("pool_flow", "internal"), "o2": ("pool_flow", "sweep"), "o3": ("internal", "internal")}      # both legs neutral either way
    assert {p["class"] for p in pairs(txs)["pairs"]} == {"internal"}                                                # no roles: nothing to separate


# ── the pairs reach the numbers through the one filter, and a top-up is never an income stream ──────────────────────────

def feed(*rows):
    return [cashflow.Tx(date.fromisoformat(d), c / 100, a, "VIR EXAMPLE", "src", "", "", "entrata" if c > 0 else "uscita") for d, c, a in rows]


def test_the_overlay_retags_an_unambiguous_pair_and_leaves_an_ambiguous_one_alone():
    txs = feed(("2026-12-01", -30000, "cur"), ("2026-12-02", 30000, "spend"), ("2026-12-01", -5000, "cur"), ("2026-12-02", 5000, "spend"), ("2026-12-03", 5000, "sav"))
    out = run(cashflow_pairs.overlay(MemoryLinks(), MemoryRoles(), "alice", txs, ACCTS, TODAY))
    assert [t.tipo for t in out] == ["trasferimento", "trasferimento", "uscita", "entrata", "entrata"]
    assert [t.categoria for t in out[:2]] == [cashflow.TRANSFER_CAT] * 2 and out[2:] == txs[2:]                        # the queue waits for the person
    assert run(cashflow_pairs.overlay(MemoryLinks(), MemoryRoles(), "alice", [], ACCTS, TODAY)) == []
    assert run(cashflow_pairs.overlay(MemoryLinks(), MemoryRoles(), "alice", txs, {}, TODAY)) == txs                  # no accounts: nothing is invented


def test_a_top_up_into_the_income_account_is_not_an_income_stream():
    pay = [px(f"p{k}", f"2026-{k:02d}-27", 200000, "cur", desc="VIR SEPA RECU /DE EXAMPLE EMPLOYER /MOTIF salary") for k in range(1, 12)]
    topup = [px(f"u{k}", f"2026-{k:02d}-15", 30000, "cur", desc="VIR TOPUP") for k in range(1, 12)] + [px(f"w{k}", f"2026-{k:02d}-15", -30000, "spend", desc="VIR TOPUP") for k in range(1, 12)]
    raw = CP.pay_period(pay + topup, list(ACCTS.values()), TODAY)["streams"]
    assert any(s["median_cents"] == 30000 for s in raw)                                              # without the pairing it IS a stream
    rows = feed(*[(t.day.isoformat(), t.cents, t.account) for t in pay + topup])
    after = run(cashflow_pairs.overlay(MemoryLinks(), MemoryRoles(), "alice", rows, ACCTS, TODAY))
    got = CP.pay_period(to_plan_txs(after), list(ACCTS.values()), TODAY)["streams"]
    assert [s["median_cents"] for s in got] == [200000]


# ── the approved writes ─────────────────────────────────────────────────────────────────────────────────────────────────

def ctx_for(rows, actor="person"):
    async def txs(person, days=400):
        return rows if person == "alice" else []

    async def accts(person):
        return dict(ACCTS) if person == "alice" else {"zz": PlanAccount("zz", "Other person's account")}
    c = Ctx({"roles": MemoryRoles(), "links": MemoryLinks(), "settings": MemorySettings()}, actor=actor, tx_loader=txs, accounts_loader=accts)
    c.today = TODAY
    return c


async def apply(name, ctx, person, args):
    op = OPS[name]
    a = op.validate(args)
    p = await op.prepare(ctx, person, a)
    return p.preview, await op.execute(ctx, person, {**a, "rev": p.rev})


def ids(rows):
    return tx_ids(rows)


def test_pair_confirm_stores_a_link_the_filter_reads_audits_and_is_idempotent():
    rows = feed(("2026-12-01", -5000, "cur"), ("2026-12-02", 5000, "spend"), ("2026-12-03", 5000, "sav"))
    o, a, b = ids(rows)
    ctx = ctx_for(rows)
    prev, done = run(apply("pair_confirm", ctx, "alice", {"out_tx": o, "in_tx": b}))
    assert "Pair the 50.00" in prev and "Savings" not in prev and "Reserve" in prev and "Nothing at the bank changes" in prev and "paired" in done
    st = run(ctx.get("links"))
    link = run(st.links("alice"))[0]
    assert (link.status, link.kind, link.decided_by, link.out_tx, link.in_tx) == ("confirmed", "internal", "person", o, b) and "cashflow_pair" in link.reason
    assert "Already paired" in run(apply("pair_confirm", ctx, "alice", {"out_tx": o, "in_tx": b}))[1]
    after = filters_overlay(rows, run(st.links("alice")))
    assert [t.tipo for t in after] == ["trasferimento", "entrata", "trasferimento"]                      # the other candidate stays what it was
    assert [x[2] for x in run(ctx.get("settings")).audits] == ["pair_confirm"]


def filters_overlay(rows, links):
    from finance_agent.plan import filters
    return filters.exclude_transfers(rows, links, tx_ids(rows))


def test_pair_confirm_refuses_what_is_not_proposed_somebody_elses_and_a_moved_request():
    rows = feed(("2026-12-01", -5000, "cur"), ("2026-12-02", 5000, "spend"), ("2026-12-01", -4000, "cur"), ("2026-12-02", 3999, "spend"))
    o1, i1, o2, i2 = ids(rows)
    ctx = ctx_for(rows)
    with pytest.raises(OpError):
        OPS["pair_confirm"].validate({"out_tx": o1})
    with pytest.raises(OpError):
        OPS["pair_confirm"].validate({"out_tx": o1, "in_tx": i1, "x": 1})
    with pytest.raises(OpError):                                                  # same money out and in? no: 40.00 vs 39.99 is not a proposal
        run(OPS["pair_confirm"].prepare(ctx, "alice", {"out_tx": o2, "in_tx": i2}))
    with pytest.raises(StaleRequest):                                             # bob does not own these movements: «not there», nothing more
        run(OPS["pair_confirm"].prepare(ctx, "bob", {"out_tx": o1, "in_tx": i1}))
    a = OPS["pair_confirm"].validate({"out_tx": o1, "in_tx": i1})
    p = run(OPS["pair_confirm"].prepare(ctx, "alice", a))
    run(run(ctx.get("links")).save_link("alice", store_links.Link(0, "alice", o1, i1, None, "internal", "confirmed", 1.0, (), 5000, "cur", "spend")))   # the data moved
    assert "Already paired" in run(OPS["pair_confirm"].execute(ctx, "alice", {**a, "rev": p.rev}))


def test_a_sweep_from_the_activity_account_is_stored_as_a_sweep_and_agents_only_propose():
    rows = feed(("2026-12-03", -80000, "side"), ("2026-12-03", 80000, "cur"))
    o, i = ids(rows)
    ctx = ctx_for(rows, actor="agent_card")
    run(run(ctx.get("roles")).set_role("alice", RoleRow("side", "side_activity", "person")))
    run(apply("pair_confirm", ctx, "alice", {"out_tx": o, "in_tx": i}))
    link = run(run(ctx.get("links")).links("alice"))[0]
    assert (link.kind, link.decided_by) == ("sweep", "agent_card")


def test_pair_clear_undoes_a_stored_pair_or_refuses_a_proposal_and_it_is_not_proposed_again():
    rows = feed(("2026-12-01", -5000, "cur"), ("2026-12-02", 5000, "spend"), ("2026-12-01", -7000, "cur"), ("2026-12-02", 7000, "spend"))
    o1, i1, o2, i2 = ids(rows)
    ctx = ctx_for(rows)
    st = run(ctx.get("links"))
    run(apply("pair_confirm", ctx, "alice", {"out_tx": o1, "in_tx": i1}))
    assert "count again" in run(apply("pair_clear", ctx, "alice", {"out_tx": o1, "in_tx": i1}))[0]
    assert [l.status for l in run(st.links("alice"))] == ["undone"]
    props = run(cashflow_pairs.propose(st, ctx._stores["roles"], "alice", rows, ACCTS, TODAY))
    assert [(p["out"], p["in"]) for p in props["pairs"]] == [(o2, i2)]                                   # the cleared pair is remembered
    prev, _ = run(apply("pair_clear", ctx, "alice", {"out_tx": o2, "in_tx": i2}))
    assert "Refuse" in prev and sorted(l.status for l in run(st.links("alice"))) == ["rejected", "undone"]
    assert run(cashflow_pairs.propose(st, ctx._stores["roles"], "alice", rows, ACCTS, TODAY))["pairs"] == []
    with pytest.raises(OpError):
        run(OPS["pair_clear"].prepare(ctx, "alice", {"out_tx": o1, "in_tx": i2}))                       # nothing to clear for a pair nobody proposed
    assert [x[2] for x in run(ctx.get("settings")).audits] == ["pair_confirm", "pair_clear"] * 1 + ["pair_clear"]


# ── several roles on one account ────────────────────────────────────────────────────────────────────────────────────────

def test_the_store_keeps_one_row_per_account_and_role_and_clears_one_or_all():
    st = MemoryRoles()
    run(st.set_role("alice", RoleRow("cur", "income")))
    run(st.set_role("alice", RoleRow("cur", "spending", "person", 7000)))
    run(st.set_role("alice", RoleRow("cur", "spending", "person", 9000)))                              # the same tag again updates it
    assert [(r.role, r.confidence_bp) for r in run(st.roles("alice"))] == [("income", None), ("spending", 9000)]
    assert run(st.clear_role("alice", "cur", "income")) and [r.role for r in run(st.roles("alice"))] == ["spending"]
    run(st.set_role("alice", RoleRow("cur", "savings")))
    run(st.replace_roles("alice", "cur", [RoleRow("cur", "income"), RoleRow("cur", "spending")]))
    assert [r.role for r in run(st.roles("alice"))] == ["income", "spending"] and run(st.roles("bob")) == []
    assert run(st.clear_role("alice", "cur")) and run(st.roles("alice")) == [] and not run(st.clear_role("alice", "cur"))


def test_role_set_takes_a_set_the_old_single_role_is_a_one_element_set_and_clear_removes_one_tag():
    ctx = ctx_for([])
    st = run(ctx.get("roles"))
    prev, done = run(apply("role_set", ctx, "alice", {"account": "cur", "roles": ["spending", "income"]}))
    assert "none -> income+spending" in prev and "most cautious" in prev and "Done" in done
    assert [(r.role, r.origin) for r in run(st.roles("alice"))] == [("income", "person"), ("spending", "person")]
    assert "already" in run(apply("role_set", ctx, "alice", {"account": "cur", "roles": ["income", "spending"]}))[1]
    run(apply("role_set", ctx, "alice", {"account": "cur", "role": "income"}))                          # the old payload replaces the set with one role
    assert [r.role for r in run(st.roles("alice"))] == ["income"]
    run(apply("role_set", ctx, "alice", {"account": "cur", "roles": ["income", "side_activity"]}))
    prev, done = run(apply("role_clear", ctx, "alice", {"account": "cur", "role": "side_activity"}))
    assert "keep the others (income)" in prev and "removed" in done and [r.role for r in run(st.roles("alice"))] == ["income"]
    assert "no role" in run(apply("role_clear", ctx, "alice", {"account": "cur", "role": "savings"}))[1]
    assert "removed" in run(apply("role_clear", ctx, "alice", {"account": "cur"}))[1] and run(st.roles("alice")) == []
    for bad in ({"account": "cur", "roles": []}, {"account": "cur", "roles": ["income", "income"]}, {"account": "cur", "roles": ["boss"]},
                {"account": "cur", "role": "income", "roles": ["income"]}, {"account": "cur", "roles": "income"}):
        with pytest.raises(OpError):
            OPS["role_set"].validate(bad)
    with pytest.raises(OpError):
        OPS["role_clear"].validate({"account": "cur", "role": "boss"})


def test_a_set_that_moved_since_the_request_is_stale_and_a_kept_tag_keeps_its_activity():
    ctx = ctx_for([])
    st = run(ctx.get("roles"))
    run(st.set_role("alice", RoleRow("cur", "side_activity", "person", None, 4)))
    a = OPS["role_set"].validate({"account": "cur", "roles": ["spending", "side_activity"]})
    p = run(OPS["role_set"].prepare(ctx, "alice", a))
    run(OPS["role_set"].execute(ctx, "alice", {**a, "rev": p.rev}))
    assert {r.role: r.activity_id for r in run(st.roles("alice"))} == {"side_activity": 4, "spending": None}
    run(st.set_role("alice", RoleRow("cur", "savings")))
    with pytest.raises(StaleRequest):
        run(OPS["role_set"].execute(ctx, "alice", {**a, "rev": p.rev}))


def test_suggestions_carry_several_tags_and_the_primary_role_does_not_move():
    sal = [px(f"p{k}", f"2026-{k:02d}-27", 200000, "cur", desc="VIR SEPA RECU /DE EXAMPLE EMPLOYER /MOTIF salary") for k in range(1, 12)]
    spend = [px(f"s{k}", f"2026-11-{1 + k:02d}", -900 - 10 * k, "cur", desc=f"CARTE SHOP {k % 3}") for k in range(12)]
    streams = CP.pay_period(sal + spend, list(ACCTS.values()), TODAY)["streams"]
    got = {x["account"]: x for x in CP.account_roles(list(ACCTS.values()), sal + spend, streams, TODAY, flagged=["side"])}
    assert got["cur"]["role"] == "income" and [t["role"] for t in got["cur"]["roles"]] == ["income", "spending"]
    assert got["cur"]["roles"][0]["confidence_bp"] == got["cur"]["confidence_bp"] and got["cur"]["roles"][1]["confidence_bp"] < got["cur"]["confidence_bp"]
    assert [t["role"] for t in got["side"]["roles"]] == ["side_activity"] and [t["role"] for t in got["sav"]["roles"]] == ["savings"]


def test_roles_resolve_at_read_time_union_of_pools_and_the_most_cautious_class():
    r = CP.resolve_roles([("cur", "income", None), ("cur", "spending", None), ("mix", "spending", None), ("mix", "side_activity", None),
                          ("flat", "side_activity", 3), ("both", "spending", None), ("both", "side_activity", 3), ("sav", "savings", None),
                          ("hh", "shared_household", None), ("hh", "savings", None), ("x", "other", None)])
    assert r["cur"] == {"roles": ["income", "spending"], "pools": ["personal"], "liquidity": "spendable", "activity_bound": []}
    assert (r["mix"]["pools"], r["mix"]["liquidity"]) == (["activity", "personal"], "excluded")                       # excluded wins over spendable
    assert (r["flat"]["pools"], r["flat"]["liquidity"], r["flat"]["activity_bound"]) == (["activity"], "excluded", [3])  # a bound tag ALONE is a plain activity account
    assert (r["both"]["pools"], r["both"]["liquidity"], r["both"]["activity_bound"]) == (["activity:3", "personal"], "spendable", [3])    # only the assigned rows leave
    assert (r["sav"]["liquidity"], r["hh"]["liquidity"], r["hh"]["pools"], r["x"]["pools"]) == ("reserve", "share", ["household", "savings"], [])
    assert CP.resolve_roles([]) == {}


# ── the files, the stores and the switches ──────────────────────────────────────────────────────────────────────────────

def code(name):
    return re.sub(r"--[^\n]*", "", (NATIVE / name).read_text())


def test_the_cf1b_file_widens_the_unique_constraint_by_its_columns_and_the_rollback_keeps_one_tag():
    up, down = code("schema_plan_cf1b.sql"), code("schema_plan_cf1b_rollback.sql")
    assert "UNIQUE (person, account_id, role)" in up and "pg_constraint" in up and "ARRAY['account_id', 'person']" in up
    assert not re.search(r"\bTRUNCATE\b|\bDELETE FROM\b|\bUPDATE finance\.|DROP TABLE|DROP COLUMN", up)
    assert "a.id > b.id" in down and "DROP CONSTRAINT IF EXISTS account_role_person_account_role_key" in down and "UNIQUE (person, account_id)" in down
    assert down.index("DELETE FROM") < down.index("UNIQUE (person, account_id)")                          # the duplicates go BEFORE the narrower unique comes back
    assert "schema_plan_cf1b.sql" in (NATIVE / "store.py").read_text() and "schema_plan_cf1b.sql" in Path(ops_cashflow.store_roles.__file__).read_text()


def test_the_new_statements_are_vetted_and_person_filtered():
    from finance_agent.plan import pg, store_roles as SR
    for s in (SR.SQL_ROLES, SR.SQL_SET_ROLE, SR.SQL_CLEAR_ROLE, SR.SQL_CLEAR_ROLES, SR.SQL_KEEP_ROLES):
        assert s in pg._ALLOWED and "%s" not in s and "person = %(person)s" in s or "VALUES (%(person)s" in s
    assert "ON CONFLICT (person, account_id, role)" in SR.SQL_SET_ROLE


@pytest.mark.parametrize("name", ["pair_confirm", "pair_clear"])
def test_the_pair_writes_are_gated_with_the_cash_flow_layer(name):
    from finance_agent.view import plan_routes
    assert name in OPS and plan_routes.FEATURE_OF[name.split("_", 1)[0]] == "CASHFLOW" and plan_routes.PART_OF.get(name.split("_", 1)[0], "ROLES") == "ROLES"


def test_the_overlay_hook_is_off_without_the_flag_and_the_person_switch(monkeypatch):
    from finance_agent.plan import runtime
    st = appmod.app.state
    st.plan_settings, st.plan_settings_ready = MemorySettings(), True
    req = types.SimpleNamespace(app=appmod.app)
    assert run(runtime.cashflow_on(req, "alice")) is False                                                   # no flag
    for k, v in {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_ROLES": "1"}.items():
        monkeypatch.setenv(k, v)
    assert run(runtime.cashflow_on(req, "alice")) is False                                                   # the person's switches are off
    assert run(runtime.cashflow_on(req, "alice", "RESERVES")) is False
    st.plan_settings, st.plan_settings_ready = None, False


# ── the routes and the load hook, end to end ──────────────────────────────────────────────────────────────────────────────

P = "/app/view/v1"
ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_ROLES": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    from finance_agent.native.store import MemoryStore
    from finance_agent.plan import loaders
    from finance_agent.view import cashflow_routes
    st = appmod.app.state
    st.native_store, st.plan_settings, st.plan_roles, st.plan_links = MemoryStore(), MemorySettings(), MemoryRoles(), MemoryLinks()
    st.plan_settings_ready = st.plan_roles_ready = st.plan_links_ready = True
    rows = feed(("2026-12-01", -30000, "cur"), ("2026-12-02", 30000, "spend"), ("2026-12-01", -5000, "cur"), ("2026-12-02", 5000, "spend"), ("2026-12-03", 5000, "sav"))
    seen = []

    async def load(request, who, dal, al, overlay=True, pairs=True):
        seen.append(pairs)
        return (rows if who.user == "alice" else []), {}, {}

    async def facts(request, who):
        return TODAY, to_plan_txs(rows), dict(ACCTS)

    async def accounts_of(request, person):
        return dict(ACCTS)
    monkeypatch.setattr(appmod, "_load_txs", load)
    monkeypatch.setattr(appmod, "oggi", lambda: TODAY, raising=False)
    monkeypatch.setattr(cashflow_routes, "_facts", facts)
    monkeypatch.setattr(loaders, "accounts_of", accounts_of)
    client.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    yield client, st, rows, seen
    for k in ("native_store", "plan_settings", "plan_roles", "plan_links", "plan_settings_ready", "plan_roles_ready", "plan_links_ready"):
        setattr(st, k, None)


def test_the_transfers_route_is_hidden_until_the_roles_part_is_on_and_reads_the_raw_rows(cf, monkeypatch):
    c, st, rows, seen = cf
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_ROLES")
    assert c.get(P + "/cashflow/transfers").status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ROLES", "1")
    d = c.get(P + "/cashflow/transfers").json()
    assert seen == [False]                                                                           # the proposals are made on rows with no virtual pairing applied
    assert [(p["out_name"], p["in_name"], p["amount"], p["days"]) for p in d["pairs"]] == [("Salary", "Everyday", 300.0, 1)]
    assert len(d["queue"]) == 1 and len(d["queue"][0]["options"]) == 2 and d["confirmed"] == []
    assert "description" not in str(d) and "VIR EXAMPLE" not in str(d)                                 # ids, names and amounts only
    o, a, b = tx_ids(rows)[2:]
    assert c.post(P + "/native/plan/write", json={"operation": "pair_confirm", "args": {"out_tx": o, "in_tx": b}}).status_code == 200
    d = c.get(P + "/cashflow/transfers").json()
    assert [(x["out_tx"], x["in_tx"], x["kind"]) for x in d["confirmed"]] == [(o, b, "internal")] and d["queue"] == [] and len(d["pairs"]) == 1
    assert c.get(P + "/cashflow/transfers", headers={"X-Brain-User": "bob"}).status_code == 404            # bob has not turned the layer on
    assert c.post(P + "/native/plan/write", json={"operation": "pair_confirm", "args": {"out_tx": o, "in_tx": a}}).status_code in (409, 422)    # a pair nobody proposed


def test_the_roles_route_lists_every_tag_with_how_it_resolves(cf):
    c, st, rows, seen = cf
    r = c.get(P + "/cashflow/roles").json()
    assert r["roles"] == [] and all("roles" in s for s in r["suggestions"])
    assert c.post(P + "/native/plan/write", json={"operation": "role_set", "args": {"account": "cur", "roles": ["spending", "income"]}}).status_code == 200
    assert c.post(P + "/native/plan/write", json={"operation": "role_set", "args": {"account": "side", "roles": ["side_activity"]}}).status_code == 200
    r = c.get(P + "/cashflow/roles").json()
    cur = next(x for x in r["roles"] if x["account"] == "cur")
    assert (cur["role"], cur["roles"], cur["resolved"]["pools"], cur["resolved"]["liquidity"]) == ("income", ["income", "spending"], ["personal"], "spendable")
    assert next(x for x in r["roles"] if x["account"] == "side")["resolved"]["liquidity"] == "excluded"


def test_confirmed_links_reach_the_numbers_with_the_transfers_feature_off(cf):
    c, st, rows, seen = cf
    o, a, b = tx_ids(rows)[2:]
    assert c.post(P + "/native/plan/write", json={"operation": "pair_confirm", "args": {"out_tx": o, "in_tx": b}}).status_code == 200
    req = types.SimpleNamespace(app=appmod.app)
    from finance_agent.identity import Caller
    out = run(appmod._own_pairs_overlay(req, Caller(user="alice"), list(rows), date(2026, 12, 1), TODAY, False))
    assert [t.tipo for t in out] == ["trasferimento", "trasferimento", "trasferimento", "entrata", "trasferimento"]      # the unambiguous pair + the confirmed one; the other 50.00 candidate waits
    again = run(appmod._own_pairs_overlay(req, Caller(user="alice"), list(rows), date(2026, 12, 1), TODAY, True))           # with the transfers feature on, B1 has applied the links already
    assert [t.tipo for t in again] == ["trasferimento", "trasferimento", "uscita", "entrata", "entrata"]  # only the virtual pair: no double work, nothing stored
    assert [l.status for l in run(st.plan_links.links("alice"))] == ["confirmed"]


def test_a_pair_that_straddles_the_edge_of_the_window_is_neutral_in_every_window_and_ambiguity_does_not_depend_on_the_window(cf, monkeypatch):
    """The salary top-up leaves on Nov 30 and lands on Dec 1: the November screen and the December screen each show ONE leg and both must drop it."""
    c, st, _rows, _seen = cf
    from finance_agent.identity import Caller
    feed_all = feed(("2026-11-30", -40000, "cur"), ("2026-12-01", 40000, "spend"),               # alone: a top-up across the month edge
                    ("2026-11-29", -6000, "cur"), ("2026-11-30", 6000, "spend"), ("2026-12-02", 6000, "sav"),   # alone inside November, a competitor on Dec 2
                    ("2026-11-10", -1000, "cur"), ("2026-11-11", 1000, "spend"))                 # an ordinary pair in the middle of the month

    async def load(request, who, dal, al, overlay=True, pairs=True):
        return [t for t in feed_all if dal <= t.date <= al], {}, {}
    monkeypatch.setattr(appmod, "_load_txs", load)
    req, who = types.SimpleNamespace(app=appmod.app), Caller(user="alice")

    def tipos(dal, al):
        window = [t for t in feed_all if dal <= t.date <= al]
        got = run(appmod._own_pairs_overlay(req, who, window, dal, al, True))
        return {(t.date.isoformat(), t.account): t.tipo for t in got}
    nov, dec, both = tipos(date(2026, 11, 1), date(2026, 11, 30)), tipos(date(2026, 12, 1), date(2026, 12, 31)), tipos(date(2026, 11, 1), date(2026, 12, 31))
    assert nov[("2026-11-30", "cur")] == "trasferimento" and dec[("2026-12-01", "spend")] == "trasferimento"        # each screen drops the leg it shows
    assert both[("2026-11-30", "cur")] == both[("2026-12-01", "spend")] == "trasferimento"
    assert nov[("2026-11-29", "cur")] == "uscita" and nov[("2026-11-30", "spend")] == "entrata" and dec[("2026-12-02", "sav")] == "entrata"    # queued in EVERY window
    assert both[("2026-11-29", "cur")] == "uscita" and both[("2026-12-02", "sav")] == "entrata"
    assert nov[("2026-11-10", "cur")] == both[("2026-11-10", "cur")] == "trasferimento"
