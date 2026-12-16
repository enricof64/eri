# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.8.2-3, 943.8.6: detector, tiers, events, optimisation flags. Invented data."""
from datetime import date, timedelta

import pytest
from plan_b34_support import monthly, ptx, vectors

from finance_agent.plan import subscriptions as S

V = vectors("golden_vectors_plan_b4.json")
D = date.fromisoformat


@pytest.mark.parametrize("c", V["cadence"], ids=lambda c: c["name"])
def test_golden_cadence(c):
    txs = [ptx(f"{c['name']}{i}", d, -a, c["desc"]) for i, (d, a) in enumerate(c["payments"])]
    mi = {"ACME GYM": S.MerchantInfo(1, "x", "subscription")} if c["name"] == "weekly" else {}
    out = S.detect(txs, D(c["today"]), mi)
    if c["cadence"] is None:
        assert out == []
        return
    assert len(out) == 1 and out[0].cadence == c["cadence"]
    if "tier" in c:
        assert out[0].tier == c["tier"]
    if "next_due" in c:
        assert out[0].next_due == D(c["next_due"])                                    # month-end clamping with a day-of-month anchor


def test_confidence_formula_and_tiers():
    txs = monthly("PRLV SEPA EXAMPLEFLIX", 9.99, n=6)
    s = S.detect(txs, D("2026-07-01"), {"EXAMPLEF": S.MerchantInfo(1, "ExampleFlix", "subscription")})[0]
    assert s.confidence == pytest.approx(0.35 + 0.25 + 0.20 + 0.20, abs=0.01) and s.tier == "active"
    unknown = S.detect(txs[:3], D("2026-04-01"))[0]                      # 3 occurrences, unknown merchant: 0.35+0.25+0.10+0 = 0.70
    assert unknown.tier == "maybe" and 0.5 <= unknown.confidence < 0.75


def test_one_processor_two_services_are_two_streams_and_a_price_step_is_one():
    a = monthly("PRLV SEPA ACMEPAY", 10.0, n=5, prefix="a")
    b = monthly("PRLV SEPA ACMEPAY", 25.0, start="2026-01-15", n=5, prefix="b")
    out = S.detect(a + b, D("2026-06-01"))
    assert sorted(round(s.median_amount) for s in out) == [10, 25]
    step = monthly("PRLV SEPA EXAMPLEFLIX", 9.0, n=4) + monthly("PRLV SEPA EXAMPLEFLIX", 12.0, start="2026-05-05", n=1, prefix="n")
    out = S.detect(step, D("2026-08-01"))
    assert len(out) == 1 and out[0].last_amount == 12.0
    ev = S.events(out, D("2026-08-01"))
    up = [e for e in ev if e.kind == "price_up"][0]
    assert up.data["from"] == 9.0 and up.data["to"] == 12.0 and up.data["per_year"] == 36.0


def test_same_day_debits_are_one_charge_and_transfers_are_skipped():
    dbl = monthly("PRLV SEPA EXAMPLEFLIX", 5.0, n=4) + monthly("PRLV SEPA EXAMPLEFLIX", 5.0, n=4, prefix="d")
    assert S.detect(dbl, D("2026-05-01")) == [] or S.detect(dbl, D("2026-05-01"))[0].last_amount == 10.0
    tr = [ptx(i, f"2026-0{i}-05", -50, "VIREMENT interne", tipo="trasferimento") for i in range(1, 5)]
    assert S.detect(tr, D("2026-05-01")) == []
    person = [ptx(i, f"2026-0{i}-05", -50, "VIR SEPA INST EMIS /MOTIF rent") for i in range(1, 5)]
    assert S.detect(person, D("2026-05-01")) == []                                  # a person is not a merchant


def test_late_ended_and_renewal_events():
    s = S.detect(monthly("PRLV SEPA EXAMPLEFLIX", 9.99, n=5), D("2026-06-01"), {"EXAMPLEF": S.MerchantInfo(1, "ExampleFlix", "subscription")})[0]
    assert [e.kind for e in S.events([s], D("2026-06-05"))] == []                    # within grace
    assert "late" in {e.kind for e in S.events([s], D("2026-06-20"))}
    assert "ended_candidate" in {e.kind for e in S.events([s], D("2026-09-01"))}
    ann = S.detect([ptx(1, "2025-03-20", -99, "PRLV SEPA ACME CLOUD"), ptx(2, "2026-03-20", -99, "PRLV SEPA ACME CLOUD")], D("2026-03-25"),
                   {"ACME CLOUD": S.MerchantInfo(2, "Acme Cloud", "subscription")})[0]
    assert ann.tier == "active"
    ev = S.events([ann], D("2027-03-10"))
    r = [e for e in ev if e.kind == "renewal"]
    assert r and r[0].data["days_left"] == 10 and "99" not in S.renewal_notice(ann.display, 10)
    assert not [e for e in S.events([ann], D("2027-02-01")) if e.kind == "renewal"]


def test_trial_to_paid_and_overlap_group():
    rows = [ptx("t0", "2026-01-01", -1.0, "PRLV SEPA EXAMPLEFLIX")] + monthly("PRLV SEPA EXAMPLEFLIX", 9.99, start="2026-01-20", n=4)
    s = S.detect(rows, D("2026-05-10"), {"EXAMPLEF": S.MerchantInfo(1, "ExampleFlix", "subscription")})
    assert len(s) == 1 and s[0].trial_from == D("2026-01-01")
    assert [e for e in S.events(s, D("2026-05-10")) if e.kind == "trial_to_paid"]
    a = S.detect(monthly("PRLV SEPA EXAMPLEFLIX", 9.99, n=5), D("2026-06-01"), {"EXAMPLEF": S.MerchantInfo(1, "A", "subscription", "music streaming")})
    b = S.detect(monthly("PRLV SEPA ACMETUNES", 11.0, n=5, prefix="z"), D("2026-06-01"), {"ACMETUNE": S.MerchantInfo(2, "B", "subscription", "music streaming")})
    ov = [e for e in S.events(a + b, D("2026-06-01")) if e.kind == "overlap"]
    assert len(ov) == 1 and ov[0].data["yearly_total"] == round(9.99 * 12 + 11 * 12, 2)
    assert "cancel" not in ov[0].basis.lower()


def test_recurring_income_is_detected_but_is_not_a_subscription():
    pay = [ptx(f"p{i}", f"2026-0{i}-28", 2500, "VIR SEPA RECU /DE ACME PAYROLL") for i in range(1, 5)]
    out = S.detect(pay, D("2026-05-01"))
    assert len(out) == 1 and out[0].direction == "in"
    assert S.optimisation(out, S.events(out, D("2026-05-01")))["ranking"] == []


def test_optimisation_flags_need_their_basis_and_cited_source():
    s = S.detect(monthly("PRLV SEPA EXAMPLEFLIX", 10.0, n=6), D("2026-07-01"), {"EXAMPLEF": S.MerchantInfo(1, "ExampleFlix", "subscription")})
    ev = S.events(s, D("2026-07-01"))
    none = S.optimisation(s, ev)
    assert none["yearly_total"] == 120.0 and none["ranking"][0]["flags"] == [] and none["ranking"][0]["options_to_look_at"] == []
    src = {"title": "Pricing page", "url": "https://example.com/pricing", "fetched_at": "2026-12-01"}
    got = S.optimisation(s, ev, {"EXAMPLEF": {"price": 99.0, "source": src}}, {"EXAMPLEF": [{"name": "Other", "price": 8, "source": src}, {"name": "NoSource", "price": 1}]})
    f = got["ranking"][0]["flags"][0]
    assert f["flag"] == "annual_cheaper" and f["saving"] == 21.0 and f["source"] == src
    assert [a["name"] for a in got["ranking"][0]["options_to_look_at"]] == ["Other"]
    nosrc = S.optimisation(s, ev, {"EXAMPLEF": {"price": 99.0}})
    assert nosrc["ranking"][0]["flags"] == []
    assert "unused" not in str(got)
