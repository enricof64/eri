# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF2 (docs/dev/eri-finance-cashflow.md 5, 19): the annual and irregular detector with drift and seasonality, its decoys,
the regularity profile, the review queue and its approved writes. Invented data only; the shared golden file holds the Rust port to the same cases."""
import asyncio
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_annual as CA, cashflow_match, cashflow_recurring as CR, flags, ops_cashflow, subscriptions as S  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_subs import MemorySubsStore
from finance_agent.plan.types import PlanTx

GOLDEN = Path(__file__).resolve().parents[4] / "shared" / "finance-match-golden" / "cases.jsonl"
P = "/app/view/v1"


def run(c):
    return asyncio.run(c)


def cases():
    return {c["name"]: c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "subs_drift"}


CASES = cases()


def sid(key, cad, acc="cur"):
    return S.sid_of(key, acc, "out", cad)


def by_key(block):
    return {c["key"] + ":" + c["cadence"]: c for c in block["streams"] + block["irregular"]}


def plan_txs(case):
    r = case["request"]
    return [PlanTx(t["id"], date.fromisoformat(t["date"]), t["cents"], t["account"], t["desc"], tipo=t.get("tipo", "")) for t in r["txs"]], \
        date.fromisoformat(r["today"]), {k: S.MerchantInfo(v.get("id", 0), v.get("name", ""), v.get("kind", "other"), v.get("service_group", ""), v.get("category", ""),
                                                           v.get("person_defined", False)) for k, v in r["merchants"].items()}


def block(name):
    return CASES[name]["expect"]


# ── the detector: three real costs among decoys (spec 19) ───────────────────

def test_the_three_real_costs_are_found_with_ranges_and_the_expected_month():
    b = by_key(block("real-and-decoys"))
    ins = b["INSURANC:annual"]
    assert (ins["n"], ins["drift_bp"], ins["season"]["month"], ins["season"]["day"], ins["next_due"]) == (3, 400, 4, 14, "2027-04-14")
    # 56 243 * 1.04 = 58 492.72; low = 0.95 * min(last two); high = 1.10 * max(last two, expected); planned = the middle of expected and high
    assert ins["range"] == {"low_cents": 51376, "expected_cents": 58493, "high_cents": 64342} and ins["planned_cents"] == 61418
    assert ins["accept_ready"] and "drifting_amount" in ins["reasons"] and ins["season"]["anchor_confidence"] == ins["season"]["anchor_bp"] / 10000
    tax = b["VEHICLET:annual"]                                                # an exact amount: no drift, the strict detector found it too
    assert (tax["drift_bp"], tax["in_strict"], tax["range"]["expected_cents"], tax["next_due"]) == (0, True, 18900, "2027-06-01")
    assert not ins["in_strict"]                                               # the drifting one is the strict detector's blind spot
    g = b["GARAGEDE:irregular"]                                               # six visits, no fixed date: 36-month weight, set aside smoothed
    assert (g["n"], g["reserve_mode"], g["tier"], g["confidence_bp"]) == (6, "smoothed", "maybe", 6000) and "next_due" not in g
    assert g["annualised_cents"] == 120500 // 2 and g["per_month_cents"] == -(-g["annualised_cents"] // 12)      # 2 full years of history, not 3
    assert not g["accept_ready"]


def test_no_decoy_is_offered_as_ready_and_the_numbers_are_locked():
    blk = block("real-and-decoys")
    ready = {c["key"] for c in blk["streams"] if c["accept_ready"]}
    truth = {"INSURANC", "VEHICLET", "TAXINSTD"}                              # the semiannual instalments are a real cost, in their own class
    pred = ready | {c["key"] for c in blk["irregular"]}
    pred_all = pred
    tp = len(pred_all & (truth | {"GARAGEDE"}))
    precision, recall = tp / len(pred_all), tp / len(truth | {"GARAGEDE"})
    assert (precision, recall) == (1.0, 1.0)                                  # locked: the doc records them
    keys = {c["key"] for c in blk["streams"] + blk["irregular"]}
    assert not keys & {"FACTURE", "GIFTSHOP", "BIGSHOPD", "REFUNDDE", "BONIFICO", "JOHN", "VIR CPTE"}
    store = {c["key"]: c for c in blk["streams"]}
    assert store["STOREDEM"]["needs_confirmation"] and store["STOREDEM"]["tier"] == "maybe" and not store["STOREDEM"]["accept_ready"]   # a retail kind: asks first
    assert store["OLDCLUBD"]["state"] == "ended" and store["OLDCLUBD"]["next_due"] is None and not store["OLDCLUBD"]["accept_ready"]  # stopped: no reserve
    assert store["TAXINSTD"]["cadence"] == "semiannual" and not [c for c in blk["streams"] if c["key"] == "TAXINSTD" and c["cadence"] == "annual"]
    assert [c["sid"] for c in blk["irregular"] if c["accept_ready"]] == []


def test_a_short_history_a_narrow_band_and_two_occurrences():
    assert block("short-history-no-annual")["streams"] == []                  # under 13 months: nothing, unless the person defines it
    assert block("narrow-band-refuses-the-step")["streams"] == []             # +11.5% against a 6% band
    wide = by_key(block("two-occurrences-wide-band"))["INSURANC:annual"]
    assert (wide["drift_bp"], wide["range"]) == (0, {"low_cents": 49300, "expected_cents": 58000, "high_cents": 66700})   # one prior value: no drift, +-15%
    assert by_key(block("person-defined-with-two-years"))["CLUBPERS:annual"]["confidence_bp"] == 10000
    assert by_key(block("short-window"))["INSURANC:annual"]["n"] == 2          # a 24-month window sees two of the three charges


def test_a_new_year_does_not_make_a_monthly_payment_annual_and_a_yearly_fee_next_to_a_monthly_one_is_found():
    jan = block("january-monthly-is-not-annual")
    assert jan["streams"] == [] and jan["irregular"] == []
    fee = by_key(block("monthly-plus-yearly-fee"))
    assert list(fee) == ["CLOUDBOX:annual"] and fee["CLOUDBOX:annual"]["last_amount_cents"] == 5500
    assert not fee["CLOUDBOX:annual"]["in_strict"]                            # the monthly rows are explained by their own class; the fee is what is left


def test_the_median_change_truncates_toward_zero_like_the_crate_does():
    f = by_key(block("falling-price"))["INSURANC:annual"]
    assert f["drift_bp"] == -194 and f["range"]["expected_cents"] == (49996 * (10000 - 194) + 5000) // 10000   # -192 and -197 -> -194.5 -> -194, not -195
    assert CA._median([-192, -197]) == -194 and CA._median([3, 4]) == 3


def test_strict_mode_changes_nothing_and_bad_parameters_are_refused():
    txs, today, info = plan_txs(CASES["real-and-decoys"])
    assert CA.annual_block(txs, today, info, S.detect(txs, today, info), {}) is None
    assert CA.annual_block(txs, today, info, [], {"annual_mode": "strict", "irregular": True}) is None
    for bad in ({"annual_mode": "loose"}, {"history_months": 2}, {"drift_band_bp": 500}, {"anchor_days": -1}, {"irregular": "yes"}, {"history_months": True}):
        with pytest.raises(ValueError):
            CA.clean_params({"annual_mode": "drift", **bad})
    assert CA.annual_block(txs, today, info, [], {"annual_mode": "drift", "irregular": False})["irregular"] == []


def test_an_irregular_cost_needs_two_years_of_history_and_a_known_kind_for_two_charges():
    txs, today, info = plan_txs(CASES["real-and-decoys"])
    assert CA.annual_block(txs, date(2025, 11, 1), info, [], {"annual_mode": "drift", "irregular": True})["irregular"] == []     # < 24 months of history
    two = [PlanTx("a", date(2024, 2, 1), -9000, "cur", "FACTURE CARTE DU 010126 VETDEMO PARIS CARTE 4000XXXX"),
           PlanTx("b", date(2026, 9, 3), -14000, "cur", "FACTURE CARTE DU 010126 VETDEMO PARIS CARTE 4000XXXX")]
    vet = {"VETDEMO": S.MerchantInfo(11, "Vet", "health")}
    got = CA.annual_block(two, date(2026, 12, 1), vet, [], {"annual_mode": "drift", "irregular": True})["irregular"]
    assert [(c["key"], c["n"], c["reasons"][0]) for c in got] == [("VETDEMO", 2, "kind_signal")]
    assert CA.annual_block(two, date(2026, 12, 1), {}, [], {"annual_mode": "drift", "irregular": True})["irregular"] == []        # two charges and no signal: nothing


# ── regularity ──────────────────────────────────────────────────────────────

def test_each_regularity_class_is_reached_by_its_own_item():
    prof = {r["sid"]: r for r in block("regularity-classes")["regularity"]}
    got = {k: prof[sid(k, "monthly")]["class"] for k in ("GYMDEMO", "MUSICDEM", "NEWSLETT", "BOXCO")}
    assert got == {"GYMDEMO": "regular", "MUSICDEM": "drifting", "NEWSLETT": "irregular_timing", "BOXCO": "at_risk"}
    assert prof[sid("NEWSVC", "monthly")]["class"] == "new"
    m, n, b = prof[sid("MUSICDEM", "monthly")], prof[sid("NEWSLETT", "monthly")], prof[sid("BOXCO", "monthly")]
    assert m["rises"] == 6 and m["drift_bp"] > 3000                           # six rises in a row; the yearly drift is shown
    assert (n["late_n"], b["missing_n"]) == (3, 1)                            # a late payment counts once; a skipped month is one missing
    g = prof[sid("GYMDEMO", "monthly")]
    assert (g["date_spread_cd"], g["amount_cv_bp"], g["late_n"], g["missing_n"]) == (0, 0, 0, 0)
    assert g["date_spread_days"] == 0 and g["amount_cv"] == 0


def test_an_annual_cost_is_judged_on_its_own_cycle_not_a_monthly_one():
    ins = {r["sid"]: r for r in block("real-and-decoys")["regularity"]}[sid("INSURANC", "annual")]
    assert ins["class"] == "drifting" and ins["drift_bp"] == 390 and ins["n"] == 3     # a one-month shift in March->April is not «irregular»


def test_the_profile_does_not_depend_on_the_order_of_the_movements():
    txs, today, info = plan_txs(CASES["regularity-classes"])
    a = CA.annual_block(txs, today, info, S.detect(txs, today, info), {"annual_mode": "drift"})
    b = CA.annual_block(list(reversed(txs)), today, info, S.detect(list(reversed(txs)), today, info), {"annual_mode": "drift"})
    assert a == b


# ── the door to the Rust crate, with the Python reference as the fallback ───

def test_the_door_uses_rust_when_it_answers_and_python_when_it_does_not():
    txs, today, info = plan_txs(CASES["real-and-decoys"])
    seen = []

    def ok(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"v": 1, "op": "subscriptions", "result": {"streams": [], "events": [], "totals": {},
                                                                                    "annual": {"streams": [], "irregular": [], "regularity": []}}})
    env = {"FINANCE_MATCH_URL": "http://127.0.0.1:8798"}
    got = run(cashflow_match.recurring(txs, today, info, {}, env=env, transport=httpx.MockTransport(ok)))
    assert got["engine"] == "rust" and seen[0]["annual_mode"] == "drift" and seen[0]["op"] == "subscriptions" and "INSURANC" in seen[0]["merchants"]
    down = run(cashflow_match.recurring(txs, today, info, {"irregular": True}, env=env, transport=httpx.MockTransport(lambda r: httpx.Response(500, json={}))))
    assert down["engine"] == "python" and {c["key"] for c in down["streams"]} >= {"INSURANC", "VEHICLET"}
    old = run(cashflow_match.recurring(txs, today, info, {}, env=env, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"v": 1, "op": "subscriptions", "result": {"streams": [], "events": [], "totals": {}}}))))
    assert old["engine"] == "python"                                          # an older crate ignores the parameters and returns no block: the reference answers
    assert run(cashflow_match.recurring(txs, today, info, {}, env={"FINANCE_MATCH_URL": "http://match.example.com:1"}))["engine"] == "python"
    with pytest.raises(ValueError):
        run(cashflow_match.recurring(txs, today, info, {"history_months": 1}, env={}))


# ── the review queue and its approved writes ────────────────────────────────

def make_ctx(case="real-and-decoys"):
    txs, today, info = plan_txs(CASES[case])
    store = MemorySubsStore()
    for k, v in CASES[case]["request"]["merchants"].items():
        pid = run(store.add_profile("alice", {"name": v.get("name", k), "kind": v.get("kind", "other"), "service_group": v.get("service_group", "")}))
        run(store.add_alias("alice", k, {}, pid))
    from finance_agent import cashflow

    async def loader(person, days=400):
        return [cashflow.Tx(t.day, t.cents / 100, t.account, t.desc, "src", cashflow.merchant(t.desc), "", "uscita" if t.cents < 0 else "entrata") for t in txs] \
            if person == "alice" else []
    ctx = Ctx({"subs": store, "settings": MemorySettings()}, tx_loader=loader)
    ctx.today = today
    return ctx, txs, today, store


async def apply(ctx, person, args, name="recurring_set"):
    op = OPS[name]
    a = op.validate(args)
    p = await op.prepare(ctx, person, a)
    return p.preview, await op.execute(ctx, person, {**a, "rev": p.rev})


def test_the_queue_lists_candidates_marks_the_accepted_and_remembers_an_ignored_one():
    ctx, txs, today, store = make_ctx()
    q = run(CR.queue(store, "alice", txs, today))
    keys = {c["key"] for c in q["candidates"]}
    assert {"INSURANC", "VEHICLET"} <= keys and [c["key"] for c in q["irregular"]] == ["GARAGEDE"] and q["engine"] == "python"
    ins = next(c for c in q["candidates"] if c["key"] == "INSURANC")
    assert ins["accepted"] is False and ins["occurrences"][0] == {"date": "2024-03-12", "amount": 520.0} and "tx_ids" not in ins and "price_history" not in ins
    assert "never counted" in q["basis"].lower() or "nothing is reserved" in q["basis"].lower()
    prev, done = run(apply(ctx, "alice", {"sid": ins["sid"], "action": "accept"}))
    assert "no reserve is created" in prev and "Done" in done and "INSURANC" not in prev
    assert "already" in run(apply(ctx, "alice", {"sid": ins["sid"], "action": "accept"}))[1]
    q = run(CR.queue(store, "alice", txs, today))
    assert next(c for c in q["candidates"] if c["key"] == "INSURANC")["accepted"] is True
    g = q["irregular"][0]
    assert "Done" in run(apply(ctx, "alice", {"sid": g["sid"], "action": "ignore"}))[1]
    assert run(CR.queue(store, "alice", txs, today))["irregular"] == []        # ignored: not offered again
    item = next(i for i in run(store.items("alice")) if i.sid == g["sid"])
    assert item.state == "candidate" and item.flags["drift"] is True           # an ignore is a flag: the item's state is not touched
    seen = item.flags["cf_ignored"]["amount_cents"]
    assert not CR.ignored_still(item, {"last_amount_cents": seen * 2, "season": {"month": 1}})      # its amount doubled: it may come back
    assert CR.ignored_still(item, {"annualised_cents": seen + 1})


def test_edit_accepts_with_the_persons_values_and_writes_are_validated_and_stale_safe():
    ctx, txs, today, store = make_ctx()
    sid_ = sid("VEHICLET", "annual")
    prev, done = run(apply(ctx, "alice", {"sid": sid_, "action": "edit", "amount_cents": 20000, "month": 7, "label": "Car tax"}))
    assert "with your changes" in prev and "Done" in done
    it = next(i for i in run(store.items("alice")) if i.sid == sid_)
    assert (it.state, it.user_label, it.flags["edit"]) == ("active", "Car tax", {"amount_cents": 20000, "month": 7}) and it.flags["confirmed"] is True
    for bad in ({}, {"sid": sid_}, {"sid": sid_, "action": "delete"}, {"sid": "nope", "action": "accept"}, {"sid": sid_, "action": "accept", "amount_cents": 5},
                {"sid": sid_, "action": "edit"}, {"sid": sid_, "action": "edit", "month": 13}, {"sid": sid_, "action": "edit", "amount_cents": True},
                {"sid": sid_, "action": "edit", "label": ""}, {"sid": sid_, "action": "edit", "label": "x" * 61}, {"sid": sid_, "action": "accept", "x": 1}):
        with pytest.raises(OpError):
            OPS["recurring_set"].validate(bad)
    with pytest.raises(OpError):                                              # a candidate that is gone
        run(OPS["recurring_set"].prepare(ctx, "alice", OPS["recurring_set"].validate({"sid": "ffffffffffff", "action": "accept"})))
    a = OPS["recurring_set"].validate({"sid": sid("INSURANC", "annual"), "action": "ignore"})
    p = run(OPS["recurring_set"].prepare(ctx, "alice", a))
    run(apply(ctx, "alice", {"sid": sid("INSURANC", "annual"), "action": "accept"}))     # the data moved between the card and the approval
    with pytest.raises(StaleRequest):
        run(OPS["recurring_set"].execute(ctx, "alice", {**a, "rev": p.rev}))
    assert "recurring_set:edit" in [x[2] for x in run(ctx.get("settings")).audits]


def test_accepting_or_ignoring_moves_no_number_of_the_subscriptions_view_and_never_hides_a_listed_subscription():
    from finance_agent.plan import read_subs
    ctx, txs, today, store = make_ctx()
    before = run(read_subs.subscriptions_view(store, "alice", txs, today))
    for key, cad, action in (("INSURANC", "annual", "accept"), ("GARAGEDE", "irregular", "accept"), ("VEHICLET", "annual", "ignore"), ("TAXINSTD", "semiannual", "ignore"),
                             ("STOREDEM", "annual", "edit")):
        args = {"sid": sid(key, cad), "action": action}
        if action == "edit":
            args["amount_cents"] = 15000
        run(apply(ctx, "alice", args))
    after = run(read_subs.subscriptions_view(store, "alice", txs, today))
    assert before == after and any(i["name"] for i in after["items"])             # the same B4 answer, field for field: strict subscriptions stay listed
    assert [i.state for i in run(store.items("alice")) if i.sid in (sid("VEHICLET", "annual"), sid("TAXINSTD", "semiannual"))] == ["candidate", "candidate"]
    q = run(CR.queue(store, "alice", txs, today))
    assert {c["key"] for c in q["candidates"]} >= {"INSURANC", "STOREDEM"} and "VEHICLET" not in {c["key"] for c in q["candidates"]}   # ignored here, listed there


# ── the route and its flags ─────────────────────────────────────────────────

ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_RESERVES": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    from finance_agent.view import cashflow_routes
    st.native_store, st.plan_settings, st.plan_subs = MemoryStore(), MemorySettings(), MemorySubsStore()
    st.plan_settings_ready = st.plan_subs_ready = True
    txs, today, _info = plan_txs(CASES["real-and-decoys"])
    other = [PlanTx(f"o{k}", date(2024 + k, 5, 9), -77700, "cur", "FACTURE CARTE DU 010126 MARKERBOB PARIS CARTE 4000XXXX") for k in range(3)]

    async def facts(request, who):
        return today, txs + (other if who.user == "bob" else [])
    monkeypatch.setattr(cashflow_routes, "_recurring_facts", facts)
    from finance_agent import cashflow

    async def loader(self, person, days=400):                                    # what `prepare` and `execute` read, with a fixed clock
        return [cashflow.Tx(t.day, t.cents / 100, t.account, t.desc, "src", cashflow.merchant(t.desc), "", "uscita" if t.cents < 0 else "entrata") for t in txs] \
            if person == "alice" else []
    monkeypatch.setattr(Ctx, "txs", loader)
    monkeypatch.setattr(ops_cashflow, "_today", lambda ctx: today)
    yield client, st
    for k in ("native_store", "plan_settings", "plan_subs", "plan_settings_ready", "plan_subs_ready"):
        setattr(st, k, None)


def test_the_recurring_route_is_hidden_until_the_reserves_part_the_person_and_the_cash_flow_switch_are_on(cf, monkeypatch):
    c, st = cf
    assert c.get(P + "/cashflow/recurring").status_code == 404                                  # the person's plan switch is off
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/cashflow/recurring").status_code == 404                                  # the cash-flow switch is off
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_RESERVES")
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ROLES", "1")                                      # another part does not open it
    body = {"operation": "recurring_set", "args": {"sid": sid("INSURANC", "annual"), "action": "ignore"}}
    assert c.get(P + "/cashflow/recurring").status_code == 404 and c.post(P + "/native/plan/prepare", json=body).status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_RESERVES", "1")
    assert c.get(P + "/cashflow/recurring").status_code == 200


def test_the_route_end_to_end_one_person_never_sees_another_and_nothing_is_counted(cf):
    c, st = cf
    bob = {"X-Brain-User": "bob"}
    for h in ({}, bob):
        assert c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True}, headers=h).status_code == 200
    d = c.get(P + "/cashflow/recurring").json()
    assert d["capability"] == "cashflow" and d["engine"] == "python" and {"INSURANC", "VEHICLET"} <= {x["key"] for x in d["candidates"]}
    assert "tx_ids" not in json.dumps(d) and "MARKERBO" not in json.dumps(d)
    assert "MARKERBO" in c.get(P + "/cashflow/recurring", headers=bob).text                    # they are bob's own
    assert not [k for k in d if k in ("reserve", "spendable", "reserves")]                      # a candidate moves no number
    sid_ = next(x["sid"] for x in d["candidates"] if x["key"] == "INSURANC")
    p = c.post(P + "/native/plan/prepare", json={"operation": "recurring_set", "args": {"sid": sid_, "action": "accept"}})
    assert p.status_code == 200 and "no reserve is created" in p.json()["preview"]
    w = c.post(P + "/native/plan/write", json={"operation": "recurring_set", "args": {"sid": sid_, "action": "accept", "rev": p.json()["rev"]}})
    assert w.status_code == 200
    assert next(x for x in c.get(P + "/cashflow/recurring").json()["candidates"] if x["sid"] == sid_)["accepted"] is True
    assert c.post(P + "/native/plan/write", json={"operation": "recurring_set", "args": {"sid": "ffffffffffff", "action": "accept"}}).status_code == 422


def test_the_flag_is_in_the_operator_guide_and_the_routes_are_not_in_the_public_schema(client, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    assert not [p for p in client.get("/openapi.json").json()["paths"] if "cashflow" in p]
    guide = (Path(__file__).resolve().parents[4] / "docs" / "operate" / "finance-plan.md").read_text()
    assert "FINANCE_PLAN_CASHFLOW_RESERVES" in guide and "annual_mode" in guide
    assert flags.cashflow_part("RESERVES", {}) is False


def test_every_regularity_profile_carries_a_name_even_for_a_monthly_stream():
    """A monthly stream is a strict one: it is in neither `candidates` nor `irregular`, but its regularity profile is listed, and the screen needs its name."""
    from datetime import timedelta
    today = date(2026, 12, 20)
    txs = [PlanTx(f"m{i}", date(2026, 12, 3) - timedelta(days=30 * i), -1299, "cur", "STREAMBOX MONTHLY") for i in range(8)]
    q = run(CR.queue(MemorySubsStore(), "alice", txs, today))
    assert q["regularity"], "the monthly stream has a profile"
    assert all(r.get("label") for r in q["regularity"])
    assert "STREAMBOX" in q["regularity"][0]["label"].upper()
