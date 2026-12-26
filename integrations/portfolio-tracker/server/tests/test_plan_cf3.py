# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer slice CF3 (docs/dev/eri-finance-cashflow.md 7, 8, 19): the occurrence states of the recurring items (paid, changed, early, late, missing,
duplicate, skipped, manual paid, suggested), the person's decisions, the regularity read from the states, and the flags. Invented data only; the shared golden
file (`expected_match` cases) holds the Rust port to the same answers."""
import asyncio
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from finance_agent import app as appmod
from finance_agent.plan import cashflow_expected as CE, cashflow_match, cashflow_occurrence as CO, flags, ops_cashflow, read_subs  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_occ import Decision, MemoryOcc
from finance_agent.plan.store_subs import Item, MemorySubsStore
from finance_agent.plan.types import PlanTx

GOLDEN = Path(__file__).resolve().parents[4] / "shared" / "finance-match-golden" / "cases.jsonl"
P = "/app/view/v1"
TODAY = date(2026, 12, 20)


def run(c):
    return asyncio.run(c)


CASES = {c["name"]: c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "expected_match"}


def states(name):
    e = CASES[name]["expect"]
    return {m["occ"]: m["state"] for m in e["matches"]} | {u["occ"]: u["state"] for u in e["unmatched_occurrences"]}


def tx(i, day, cents, desc="STREAMCO PARIS", acc="cur", **k):
    return PlanTx(i, date.fromisoformat(day), cents, acc, desc, **k)


# ── the matcher: every state of 8.3 is reached by a golden case ─────────────

def test_every_state_of_the_table_is_reached_and_a_tie_is_settled_by_id():
    assert states("paid-changed-early") == {"a": "paid", "b": "changed", "c": "early"}
    assert states("duplicate-charge") == {"a": "duplicate"}
    assert states("late-missing-expected") == {"a": "missing", "b": "late", "c": "expected", "d": "expected"}
    assert states("annual-missing-after-45-days") == {"a": "missing", "b": "expected"}                    # annual: due + 45 days, not 1.6 cadences
    assert states("skipped-and-manual-paid") == {"a": "skipped", "b": "manual_paid", "c": "late"}        # a manual payment expires after grace + 7 days
    assert states("suggested-when-auto-is-off") == {"a": "suggested"} and CASES["suggested-when-auto-is-off"]["expect"]["matches"][0]["would_be"] == "paid"
    assert states("review-band-and-out-of-reach")["a"] == "review"
    assert states("tie-goes-by-id") == {"a": "paid", "b": "late"}


def test_the_exact_assignment_beats_the_greedy_one_and_a_confirmed_or_refused_movement_is_honoured():
    m = {x["occ"]: x["tx"] for x in CASES["the-exact-assignment-beats-the-greedy-one"]["expect"]["matches"]}
    assert m == {"a": "t2", "b": "t1"}                                      # greedy would take (a, t1) at 10000 and leave b without a movement
    m = {x["occ"]: x for x in CASES["confirmed-and-rejected"]["expect"]["matches"]}
    assert m["a"]["tx"] == "t2" and m["a"]["state"] == "changed" and m["a"]["auto"] is True      # confirmed by the person, whatever the score
    assert m["b"]["tx"] == "t4"                                              # t3 was refused for this occurrence


def test_a_paired_own_transfer_a_pending_row_and_a_wrong_sign_never_match():
    assert states("internal-transfer-decoys-never-match") == {"a": "late", "b": "late", "c": "late"}
    assert states("review-band-and-out-of-reach")["b"] == "late" and states("review-band-and-out-of-reach")["c"] == "late"
    assert states("income-occurrence") == {"a": "paid"}


def test_bad_input_is_a_value_error_and_the_door_uses_rust_when_it_answers():
    with pytest.raises(ValueError):
        CE.clean({"occurrences": [dict(CASES["paid-changed-early"]["request"]["occurrences"][0], low_cents=9999999)]})
    with pytest.raises(ValueError):
        CE.clean({"occurrences": [], "params": {"grace_days": 99}})
    occs = CASES["paid-changed-early"]["request"]["occurrences"][:1]
    txs = [tx("t1", "2026-12-12", -4200)]
    seen = []

    def ok(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json={"v": 1, "op": "expected_match", "result": {"matches": [], "unmatched_occurrences": [], "unmatched_txs": []}})
    env = {"FINANCE_MATCH_URL": "http://127.0.0.1:8798"}
    got = run(cashflow_match.expected_match(occs, txs, TODAY, env=env, transport=httpx.MockTransport(ok)))
    assert got["engine"] == "rust" and seen[0]["op"] == "expected_match" and seen[0]["params"]["auto"] is False
    down = run(cashflow_match.expected_match(occs, txs, TODAY, auto=True, env=env, transport=httpx.MockTransport(lambda r: httpx.Response(500, json={}))))
    assert down["engine"] == "python" and down["matches"][0]["state"] == "paid"
    assert run(cashflow_match.expected_match(occs, txs, TODAY, env={"FINANCE_MATCH_URL": "http://match.example.com:1"}, auto=True))["engine"] == "python"


# ── the occurrences of the active items ─────────────────────────────────────

def item(sid="aaaaaaaaaaaa", cadence="monthly", cents=42.0, state="active", **k):
    d = dict(sid=sid, person="alice", key="STREAMCO", account="cur", cadence=cadence, direction="out", state=state, user_label="Streaming", last_amount=cents,
             first_seen="2026-06-12", last_seen="2026-11-12", next_due="2026-12-12")
    d.update(k)
    return Item(**d)


def test_only_active_dated_items_have_occurrences_and_none_before_the_item_existed():
    occ = CO.derive([item(), item("bbbbbbbbbbbb", state="candidate"), item("cccccccccccc", cadence="irregular"), item("dddddddddddd", next_due="", last_seen="")], [], TODAY)
    dues = [o["due"] for o in occ]
    assert dues[0] == "2026-11-12" and dues[-1] == "2027-04-12" and len(dues) == 6 and {o["item"] for o in occ} == {"aaaaaaaaaaaa"}
    young = CO.derive([item(first_seen="2026-12-01")], [], TODAY)
    assert [o["due"] for o in young][0] == "2026-12-12"                      # nothing is «late» before the item had its first payment
    o = occ[0]
    assert (o["from"], o["to"], o["low_cents"], o["expected_cents"], o["high_cents"], o["cadence_days"]) == ("2026-11-10", "2026-11-14", 4200, 4200, 4200, 30)
    yr = CO.derive([item(cadence="annual", cents=610.0, next_due="2027-01-20", flags={"planned_cents": 70000})], [], TODAY)
    assert (yr[0]["from"], yr[0]["to"], yr[0]["low_cents"], yr[0]["high_cents"]) == ("2027-01-10", "2027-01-30", 51850, 70150)


def read(items, rows, decisions=(), auto=True, today=TODAY):
    s, o = MemorySubsStore(), MemoryOcc()
    for it in items:
        run(s.put_item("alice", it))
    for d in decisions:
        run(o.put("alice", d))
    return run(CO.read(s, o, "alice", rows, today, auto=auto))


def by_due(got):
    return {r["due"]: r for r in got["occurrences"]}


def test_a_month_of_payments_late_and_changed_and_a_paired_transfer_leg_does_not_pay_a_bill():
    rows = [tx("p1", "2026-11-12", -4200), tx("p2", "2026-12-13", -4200, "OWN TRANSFER", tipo="trasferimento")]
    got = read([item()], rows)
    d = by_due(got)
    assert d["2026-11-12"]["state"] == "paid" and d["2026-11-12"]["tx"] == "p1" and d["2026-11-12"]["confirmed"] is True
    assert d["2026-12-12"]["state"] == "late" and d["2027-01-12"]["state"] == "expected" and got["counts"] == {"paid": 1, "late": 1, "expected": 4} and got["engine"] == "python"
    ch = by_due(read([item()], [tx("p1", "2026-11-12", -4500)]))["2026-11-12"]
    assert ch["state"] == "changed" and ch["delta"] == 3.0
    off = by_due(read([item()], [tx("p1", "2026-11-12", -4200)], auto=False))["2026-11-12"]
    assert off["state"] == "suggested" and off["would_be"] == "paid" and off["confirmed"] is False


def test_decisions_skip_mark_paid_confirm_and_reject():
    day = date(2026, 12, 12)
    got = read([item()], [], [Decision("aaaaaaaaaaaa", day, "skipped", decided_on=TODAY)])
    assert by_due(got)["2026-12-12"]["state"] == "skipped"
    got = read([item()], [], [Decision("aaaaaaaaaaaa", day, "manual_paid", amount_cents=4200, decided_on=date(2026, 12, 18))])
    r = by_due(got)["2026-12-12"]
    assert r["state"] == "manual_paid" and r["manual_paid_amount"] == 42.0
    got = read([item()], [], [Decision("aaaaaaaaaaaa", day, "manual_paid", decided_on=date(2026, 12, 1))])          # expired: back to late, never silently unpaid
    assert by_due(got)["2026-12-12"]["state"] == "late"
    booked = read([item()], [tx("p1", "2026-12-12", -4200)], [Decision("aaaaaaaaaaaa", day, "manual_paid", decided_on=date(2026, 12, 18))])
    assert by_due(booked)["2026-12-12"]["state"] == "paid"                                                           # superseded by the booked payment
    rows = [tx("p1", "2026-12-12", -3000)]
    assert by_due(read([item()], rows))["2026-12-12"]["state"] == "review"
    assert by_due(read([item()], rows, [Decision("aaaaaaaaaaaa", day, "confirmed", "p1", decided_on=TODAY)]))["2026-12-12"]["state"] == "changed"
    assert by_due(read([item()], rows, [Decision("aaaaaaaaaaaa", day, "rejected", "p1", decided_on=TODAY)]))["2026-12-12"]["state"] == "late"


# ── the regularity read from the states ─────────────────────────────────────

def profile(**k):
    p = {"sid": "s", "n": 6, "date_spread_cd": 0, "date_spread_days": 0.0, "amount_cv_bp": 0, "amount_cv": 0.0, "drift_bp": 0, "rises": 0, "late_n": 0, "missing_n": 0,
         "class": "regular"}
    p.update(k)
    return p


def test_trailing_cycles_with_no_payment_are_added_to_what_the_dates_show():
    rows = [{"sid": "s", "due": "2026-12-12", "state": "late"}, {"sid": "s", "due": "2026-11-12", "state": "paid"}]
    got = CO.states_into_regularity(profile(), "monthly", rows)
    assert (got["late_n"], got["missing_n"], got["class"], got["states"]) == (1, 0, "at_risk", {"late": 1, "missing": 0})
    got = CO.states_into_regularity(profile(), "monthly", [{"sid": "s", "due": "2026-11-12", "state": "paid"}, {"sid": "s", "due": "2026-12-12", "state": "missing"}])
    assert (got["late_n"], got["missing_n"], got["class"]) == (0, 1, "at_risk")
    gap = [{"sid": "s", "due": "2026-10-12", "state": "late"}, {"sid": "s", "due": "2026-11-12", "state": "paid"}]
    same = CO.states_into_regularity(profile(), "monthly", gap)                                     # a cycle before the last booked payment keeps the date-derived count
    assert {k: same[k] for k in ("late_n", "missing_n", "class")} == {"late_n": 0, "missing_n": 0, "class": "regular"}
    for cls in ("stopped", "new"):
        assert CO.states_into_regularity(profile(**{"class": cls}), "monthly", rows)["class"] == cls
    three = CO.states_into_regularity(profile(late_n=2, **{"class": "irregular_timing"}), "monthly", [rows[0]])
    assert three["late_n"] == 3 and three["class"] == "at_risk"


# ── the reach of the derived occurrences: missing and late must be REACHABLE (8.1 deviation), the edit, the range, paid_on ──

def test_a_monthly_item_unpaid_for_fifty_days_is_missing_and_a_cycle_that_was_paid_is_not():
    rows = [tx("p1", "2026-10-12", -4200), tx("p2", "2026-11-12", -4200)]
    got = by_due(read([item(first_seen="2026-06-12", last_seen="2026-11-12", next_due="2026-11-12")], rows, today=date(2027, 2, 1)))
    assert got["2026-12-12"]["state"] == "missing"                     # 8 days late is only `late`; 51 days with nothing is `missing`
    assert "2026-10-12" not in got                                      # a payment before the last one keeps the 45 days of 8.1
    assert by_due(read([item()], rows, today=date(2026, 12, 20)))["2026-12-12"]["state"] == "late"


def test_an_annual_item_goes_to_missing_at_due_plus_45_days_and_never_shows_late_first():
    it = item(cadence="annual", cents=610.0, first_seen="2024-01-20", last_seen="2026-01-20", next_due="2027-01-20")
    assert by_due(read([it], [], today=date(2027, 3, 11)))["2027-01-20"]["state"] == "missing"               # due + 50
    assert by_due(read([it], [], today=date(2027, 3, 1)))["2027-01-20"]["state"] == "expected"               # due + 40: window end + 36 days of grace is not over
    # window end + grace = due + 46 and missing = due + 45: by the arithmetic of 8.3 an annual item has no `late` day; recorded in 19.2


def test_a_semiannual_payment_made_200_days_ago_is_still_paid_inside_the_loaded_window():
    it = item(cadence="semiannual", cents=300.0, first_seen="2025-05-01", last_seen="2025-12-01", next_due="2026-06-01")      # accepted before the June payment
    paid = by_due(read([it], [tx("p1", "2026-06-02", -30000)], today=date(2026, 12, 20)))
    assert paid["2026-06-01"]["state"] == "paid" and paid["2026-12-01"]["state"] in ("expected", "late") and CO.HISTORY_DAYS >= 330
    assert by_due(read([it], [], today=date(2026, 12, 20)))["2026-06-01"]["state"] == "late"                  # 202 days: past the grace, not yet 1.6 cadences (291)
    assert by_due(read([it], [], today=date(2027, 3, 25)))["2026-06-01"]["state"] == "missing"


def test_the_persons_edited_month_and_day_move_the_anchor():
    it = item(cadence="annual", cents=610.0, first_seen="2024-01-20", last_seen="2026-01-20", next_due="2027-01-20", flags={"edit": {"month": 3, "day": 5}})
    assert [o["due"] for o in CO.derive([it], [], date(2026, 12, 20))] == ["2027-03-05"]
    monthly = CO.derive([item(flags={"edit": {"day": 20, "month": 3}})], [], TODAY)
    assert [o["due"][8:] for o in monthly] == ["20"] * len(monthly) and {o["due"][5:7] for o in monthly} != {"03"}      # a month edit does not apply to a monthly item
    assert CO.derive([item(flags={"edit": {"amount_cents": 5000}})], [], TODAY)[0]["expected_cents"] == 5000


def test_a_monthly_range_is_min_to_max_of_the_last_six_booked_amounts_when_they_vary():
    rows = [tx(f"p{i}", f"2026-{m:02d}-12", -c) for i, (m, c) in enumerate(((7, 4000), (8, 4300), (9, 4100), (10, 4200), (11, 4200)))]
    got = CO.derive([item()], [], TODAY, CO._history(rows))[0]
    assert (got["low_cents"], got["expected_cents"], got["high_cents"]) == (4000, 4200, 4300)
    flat = CO.derive([item()], [], TODAY, CO._history([tx("a", "2026-10-12", -4200), tx("b", "2026-11-12", -4200)]))[0]
    assert (flat["low_cents"], flat["high_cents"]) == (4200, 4200)
    assert by_due(read([item()], rows[:4] + [tx("p9", "2026-11-12", -4250)]))["2026-11-12"]["state"] == "paid"      # inside the range: not a «changed» alarm


def test_paid_on_is_kept_apart_from_the_day_of_the_action_so_an_old_payment_does_not_expire_at_once():
    ctx, occ = make_ctx([])
    run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "mark_paid", "paid_on": "2026-12-01"}))
    d = run(occ.decisions("alice"))[0]
    assert (d.decided_on, d.paid_on) == (TODAY, date(2026, 12, 1))
    row = by_due(run(CO.read(run(ctx.get("subs")), occ, "alice", [], TODAY)))["2026-12-12"]
    assert row["state"] == "manual_paid" and row["manual_paid_on"] == "2026-12-01"


# ── against what the detectors really store, and the real own-transfer overlay ──────────────────────────

def test_the_accepted_cf2_candidates_and_a_strict_subscription_have_paid_occurrences_in_the_past():
    from finance_agent import cashflow
    from finance_agent.plan import cashflow_recurring as CR, subscriptions as S
    cases = {c["name"]: c for c in map(json.loads, GOLDEN.read_text().splitlines()) if c["kind"] == "subs_drift"}
    r = cases["real-and-decoys"]["request"]
    rows = [PlanTx(t["id"], date.fromisoformat(t["date"]), t["cents"], t["account"], t["desc"], tipo=t.get("tipo", "")) for t in r["txs"]]
    store = MemorySubsStore()
    for k, v in r["merchants"].items():
        pid = run(store.add_profile("alice", {"name": v.get("name", k), "kind": v.get("kind", "other"), "service_group": v.get("service_group", "")}))
        run(store.add_alias("alice", k, {}, pid))

    async def loader(person, days=400):
        return [cashflow.Tx(t.day, t.cents / 100, t.account, t.desc, "src", cashflow.merchant(t.desc), "", "uscita" if t.cents < 0 else "entrata") for t in rows]
    ctx = Ctx({"subs": store, "occ": MemoryOcc(), "settings": MemorySettings()}, tx_loader=loader)
    today = date(2026, 4, 20)
    ctx.today = today
    for key, cad in (("INSURANC", "annual"), ("VEHICLET", "annual")):
        run(OPS["recurring_set"].execute(ctx, "alice", OPS["recurring_set"].validate({"sid": S.sid_of(key, "cur", "out", cad), "action": "accept"})))
    got = run(CO.read(store, MemoryOcc(), "alice", [t for t in rows if t.day <= today], today, auto=True))
    mine = {o["label"]: o for o in got["occurrences"] if o["state"] != "expected"}
    assert any(o["state"] == "paid" and o["due"] == "2026-04-14" for o in got["occurrences"]), got["occurrences"]
    assert mine and all(o["state"] in ("paid", "changed", "early") for o in mine.values())          # the stored anchor, key and range agree with the booked payments


def test_a_pair_the_real_overlay_retags_never_pays_a_bill():
    from finance_agent import cashflow
    from finance_agent.plan import cashflow_pairs
    from finance_agent.plan.store_links import MemoryLinks
    from finance_agent.plan.store_roles import MemoryRoles
    from finance_agent.plan.types import PlanAccount, to_plan_txs
    raw = [cashflow.Tx(date(2026, 12, 12), -42.0, "cur", "VIR TO OWN", "src", "", "", "uscita"), cashflow.Tx(date(2026, 12, 12), 42.0, "spend", "VIR FROM OWN", "src", "", "", "entrata")]
    accts = {"cur": PlanAccount("cur", "Salary"), "spend": PlanAccount("spend", "Everyday")}
    anonymous = item(key="")                                                                      # a standing order with no merchant: matched by its account
    plain = by_due(read([anonymous], to_plan_txs(raw), today=date(2026, 12, 20)))["2026-12-12"]
    assert plain["state"] == "paid"                                                               # without the overlay the own transfer WOULD pay it
    over = run(cashflow_pairs.overlay(MemoryLinks(), MemoryRoles(), "alice", raw, accts, date(2026, 12, 20)))
    assert by_due(read([anonymous], to_plan_txs(over), today=date(2026, 12, 20)))["2026-12-12"]["state"] == "late"


# ── the approved write ──────────────────────────────────────────────────────

def make_ctx(rows, items=None):
    s, o = MemorySubsStore(), MemoryOcc()
    for it in items or [item()]:
        run(s.put_item("alice", it))
    from finance_agent import cashflow

    async def loader(person, days=400):
        return [cashflow.Tx(t.day, t.cents / 100, t.account, t.desc, "src", cashflow.merchant(t.desc), "", "uscita" if t.cents < 0 else "entrata") for t in rows] \
            if person == "alice" else []
    ctx = Ctx({"subs": s, "occ": o, "settings": MemorySettings()}, tx_loader=loader)
    ctx.today = TODAY
    return ctx, o


async def apply(ctx, args):
    op = OPS["occurrence_set"]
    a = op.validate(args)
    p = await op.prepare(ctx, "alice", a)
    return p.preview, await op.execute(ctx, "alice", {**a, "rev": p.rev})


SID = "aaaaaaaaaaaa"


def test_mark_paid_skip_undo_and_the_validation():
    ctx, occ = make_ctx([])
    prev, done = run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "mark_paid", "amount_cents": 4200}))
    assert "stops being late" in prev and "Nothing is paid" in prev and "Done" in done
    assert run(occ.decisions("alice"))[0].decision == "manual_paid" and run(occ.decisions("alice"))[0].amount_cents == 4200
    assert "already" in run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "mark_paid", "amount_cents": 4200}))[1]
    assert "Done" in run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "skip"}))[1]
    assert [d.decision for d in run(occ.decisions("alice"))] == ["skipped"]                           # one «state» decision per occurrence
    assert "Done" in run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "undo"}))[1] and run(occ.decisions("alice")) == []
    assert "nothing" in run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "undo"}))[1].lower()
    for bad in ({}, {"sid": SID}, {"sid": SID, "due": "2026-12-12"}, {"sid": SID, "due": "12/12/2026", "action": "skip"}, {"sid": SID, "due": "2026-13-12", "action": "skip"},
                {"sid": SID, "due": "2026-12-12", "action": "paid"}, {"sid": SID, "due": "2026-12-12", "action": "skip", "tx": "t1"},
                {"sid": SID, "due": "2026-12-12", "action": "skip", "amount_cents": 5}, {"sid": SID, "due": "2026-12-12", "action": "confirm"},
                {"sid": SID, "due": "2026-12-12", "action": "mark_paid", "amount_cents": True}, {"sid": SID, "due": "2026-12-12", "action": "mark_paid", "x": 1}, {"sid": "nope", "due": "2026-12-12", "action": "skip"}):
        with pytest.raises(OpError):
            OPS["occurrence_set"].validate(bad)
    with pytest.raises(OpError):                                                                       # not an occurrence of an active item
        run(OPS["occurrence_set"].prepare(ctx, "alice", OPS["occurrence_set"].validate({"sid": SID, "due": "2026-12-13", "action": "skip"})))
    assert "occurrence_set:skip" in [x[2] for x in run(ctx.get("settings")).audits]


def test_confirm_and_reject_need_the_movement_that_is_proposed_and_a_moved_state_is_stale():
    rows = [tx("p1", "2026-12-12", -3000)]
    ctx, occ = make_ctx(rows)
    got = run(CO.read(run(ctx.get("subs")), occ, "alice", run(_plan_rows(ctx)), TODAY))
    proposed = next(r for r in got["occurrences"] if r["due"] == "2026-12-12")
    pid = proposed["tx"]                                                                              # the id the screens use (a digest), not the fixture's
    assert proposed["state"] == "review" and pid != "p1"
    with pytest.raises(OpError):
        run(OPS["occurrence_set"].prepare(ctx, "alice", OPS["occurrence_set"].validate({"sid": SID, "due": "2026-12-12", "action": "confirm", "tx": "other"})))
    a = OPS["occurrence_set"].validate({"sid": SID, "due": "2026-12-12", "action": "confirm", "tx": pid})
    p = run(OPS["occurrence_set"].prepare(ctx, "alice", a))
    run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "skip"}))                               # the state moved between the card and the approval
    with pytest.raises(StaleRequest):
        run(OPS["occurrence_set"].execute(ctx, "alice", {**a, "rev": p.rev}))
    run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "undo"}))
    assert "Done" in run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "confirm", "tx": pid}))[1]
    assert [(d.decision, d.tx_id) for d in run(occ.decisions("alice"))] == [("confirmed", pid)]
    assert "Done" in run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "undo"}))[1]
    assert "Done" in run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "reject", "tx": pid}))[1]
    assert by_due(run(CO.read(run(ctx.get("subs")), occ, "alice", run(_plan_rows(ctx)), TODAY)))["2026-12-12"]["state"] == "late"        # refused: not proposed again


async def _plan_rows(ctx):
    from finance_agent.plan.types import to_plan_txs
    return to_plan_txs(await ctx.txs("alice", 400))


def test_one_person_never_sees_anothers_decisions_and_no_b4_number_moves():
    ctx, occ = make_ctx([])
    run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "skip"}))
    assert run(occ.decisions("bob")) == []
    s = run(ctx.get("subs"))
    txs = [tx("p1", "2026-11-12", -4200)]
    before = run(read_subs.subscriptions_view(s, "alice", txs, TODAY))
    run(apply(ctx, {"sid": SID, "due": "2026-12-12", "action": "mark_paid"}))
    assert run(read_subs.subscriptions_view(s, "alice", txs, TODAY)) == before


# ── the route and its flags ─────────────────────────────────────────────────

ALL = {"FINANCE_PLAN_ENABLED": "1", "FINANCE_NATIVE_ENABLED": "1", "FINANCE_VIEW_ENABLED": "1", "FINANCE_PLAN_CASHFLOW": "1", "FINANCE_PLAN_CASHFLOW_RESERVES": "1"}


@pytest.fixture
def cf(client, monkeypatch):
    for k, v in ALL.items():
        monkeypatch.setenv(k, v)
    st = appmod.app.state
    from finance_agent.native.store import MemoryStore
    st.native_store, st.plan_settings, st.plan_subs, st.plan_occ = MemoryStore(), MemorySettings(), MemorySubsStore(), MemoryOcc()
    st.plan_settings_ready = st.plan_subs_ready = st.plan_occ_ready = True
    run(st.plan_subs.put_item("alice", item()))
    run(st.plan_subs.put_item("bob", item("bbbbbbbbbbbb", key="MARKERBOB")))
    rows = [tx("p1", "2026-11-12", -4200)]

    async def facts(request, who):
        return TODAY, rows
    from finance_agent.view import cashflow_routes
    monkeypatch.setattr(cashflow_routes, "_occurrence_facts", facts)
    yield client, st
    for k in ("native_store", "plan_settings", "plan_subs", "plan_occ", "plan_settings_ready", "plan_subs_ready", "plan_occ_ready"):
        setattr(st, k, None)


def test_the_route_is_hidden_until_the_reserves_part_the_person_and_the_cash_flow_switch_are_on(cf, monkeypatch):
    c, st = cf
    assert c.get(P + "/cashflow/occurrences").status_code == 404
    c.put(P + "/native/plan/setting", json={"enabled": True})
    assert c.get(P + "/cashflow/occurrences").status_code == 404
    c.put(P + "/native/plan/setting", json={"cashflow_enabled": True})
    monkeypatch.delenv("FINANCE_PLAN_CASHFLOW_RESERVES")
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_ROLES", "1")
    assert c.get(P + "/cashflow/occurrences").status_code == 404
    monkeypatch.setenv("FINANCE_PLAN_CASHFLOW_RESERVES", "1")
    assert c.get(P + "/cashflow/occurrences").status_code == 200
    assert not [p for p in c.get("/openapi.json").json()["paths"] if "cashflow" in p]


def test_the_route_end_to_end_states_the_automatic_switch_and_one_person_never_sees_another(cf):
    c, st = cf
    c.put(P + "/native/plan/setting", json={"enabled": True, "cashflow_enabled": True})
    d = c.get(P + "/cashflow/occurrences").json()
    r = {x["due"]: x for x in d["occurrences"]}
    assert d["capability"] == "cashflow" and d["auto"] is False and r["2026-11-12"]["state"] == "suggested" and r["2026-12-12"]["state"] == "late"
    assert "MARKERBO" not in json.dumps(d) and "tx_id" not in json.dumps(d)
    c.put(P + "/native/plan/setting", json={"transfers_auto": True})
    assert {x["due"]: x for x in c.get(P + "/cashflow/occurrences").json()["occurrences"]}["2026-11-12"]["state"] == "paid"
    body = {"operation": "occurrence_set", "args": {"sid": SID, "due": "2026-12-12", "action": "skip"}}
    p = c.post(P + "/native/plan/prepare", json=body)
    assert p.status_code == 200 and "Skip" in p.json()["preview"]
    w = c.post(P + "/native/plan/write", json={"operation": "occurrence_set", "args": {**body["args"], "rev": p.json()["rev"]}})
    assert w.status_code == 200
    assert {x["due"]: x for x in c.get(P + "/cashflow/occurrences").json()["occurrences"]}["2026-12-12"]["state"] == "skipped"
    assert c.post(P + "/native/plan/write", json={"operation": "occurrence_set", "args": {"sid": "ffffffffffff", "due": "2026-12-12", "action": "skip"}}).status_code == 422


def test_the_schema_is_additive_with_a_rollback_and_the_guide_names_it():
    base = Path(__file__).resolve().parents[1] / "finance_agent" / "native"
    sql, back = (base / "schema_plan_cf3.sql").read_text(), (base / "schema_plan_cf3_rollback.sql").read_text()
    assert "CREATE TABLE IF NOT EXISTS finance.expected_occurrence" in sql and "DROP TABLE IF EXISTS finance.expected_occurrence" in back
    assert not any(w in sql.upper().replace("CREATE TABLE IF NOT EXISTS", "") for w in ("DROP ", "DELETE ", "TRUNCATE"))
    guide = (Path(__file__).resolve().parents[4] / "docs" / "operate" / "finance-plan.md").read_text()
    assert "occurrence_set" in guide and flags.cashflow_part("RESERVES", {}) is False
