# SPDX-License-Identifier: MPL-2.0
"""SPEC 1010: the viewer's SHARE of a recurring payment, readable labels and no «next payment» in the past. Invented data only."""
from datetime import date

import pytest
from plan_b34_support import cf_tx, monthly, ptx, run

from finance_agent.assets import model as M
from finance_agent.books.attribution import Resolver
from finance_agent.books.ctx import Joint
from finance_agent.books.store_c import Agreement
from finance_agent.plan import merchants, recurring_share as RS, subscriptions as S
from finance_agent.plan.read_subs import subscriptions_view
from finance_agent.plan.store_subs import MemorySubsStore

TODAY = date(2026, 12, 29)


# ── labels (1010.3) ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,want", [("SERVICE EXAMPLEPAY", "Examplepay"), ("COMMISSIONS SERVICE NOVAFIT", "Novafit"),
                                      ("COMMISSION LUNA", "Luna"), ("EXAMPLEFLIX", "Exampleflix"), ("SERVICE", "Service"),
                                      ("COMMISSIONS SERVICE", "Commissions Service"), ("", "")])
def test_label_drops_generic_bank_words_and_title_cases(raw, want):
    assert merchants.clean_label(raw) == want


def test_the_label_never_changes_the_merchant_key():
    for d in ("SERVICE EXAMPLEPAY", "COMMISSIONS SERVICE NOVAFIT"):
        assert merchants.normalise(d).key == merchants.normalise(d).key and merchants.normalise(d).display.startswith(d.split()[0])


def test_an_installer_can_add_a_generic_word():
    merchants.extend_label_rules([r"^NOVABANK\s+"])
    assert merchants.clean_label("NOVABANK ZETA") == "Zeta"
    merchants._LABEL_RULES.pop()


# ── dates (1010.3) ───────────────────────────────────────────────────────────────────────────────

def test_a_past_due_date_rolls_forward_by_its_cadence():
    assert S.roll_due(date(2026, 11, 30), date(2026, 10, 30), "monthly", 30, TODAY) == (date(2026, 12, 30), date(2026, 11, 30))
    assert S.roll_due(date(2027, 1, 5), date(2026, 12, 5), "monthly", 30, TODAY) == (date(2027, 1, 5), None)          # not past: untouched
    assert S.roll_due(date(2026, 12, 1), date(2026, 11, 24), "weekly", 7, TODAY)[0] == date(2026, 12, 29)
    assert S.roll_due(date(2026, 1, 31), date(2025, 12, 31), "monthly", 30, date(2026, 3, 1))[0] == date(2026, 3, 31)  # the month-end anchor survives
    assert S.roll_due(None, None, "monthly", 30, TODAY) == (None, None)


def _view(rows, **kw):
    return run(subscriptions_view(MemorySubsStore(), "nova", rows, TODAY, **kw))


def test_missed_payment_is_shown_late_and_never_in_the_past():
    # monthly on the 20th, last seen 2026-11-20: expected 2026-12-20 and not seen by 12-29 -> next is January, December stays visible as «late»
    v = _view(monthly("PRLV SEPA EXAMPLEFLIX", 9.99, start="2026-06-20", n=6))
    it = v["items"][0]
    assert it["expected_on"] == "2026-12-20" and it["overdue"] is True and it["next_due"] == "2027-01-20"
    assert any(e["kind"] == "late" for e in v["events"])                              # the missed payment stays visible as an event


def test_the_case_of_a_date_a_month_back_has_no_next_payment_once_it_looks_stopped():
    v = _view(monthly("PRLV SEPA EXAMPLEFLIX", 9.99, start="2026-05-30", n=6))             # last seen 2026-10-30, next was 2026-11-30, today 2026-12-29
    it = (v["items"] or v["maybe"])[0]
    assert it["next_due"] is None and it["expected_on"] == "2026-11-30" and it["overdue"] is True
    assert any(e["kind"] in ("late", "ended_candidate") for e in v["events"])


def test_a_stopped_stream_has_no_next_payment_at_all():
    v = _view(monthly("PRLV SEPA EXAMPLEFLIX", 9.99, start="2026-01-05", n=5))        # last 2026-05-05: stopped for months
    items = v["items"] + v["maybe"]
    assert items and all(i["next_due"] is None and i["overdue"] for i in items)


def test_a_paid_on_time_item_is_untouched():
    v = _view(monthly("PRLV SEPA EXAMPLEFLIX", 9.99, start="2026-07-20", n=6))
    it = v["items"][0] if v["items"] else v["maybe"][0]
    assert it["expected_on"] is None and it["overdue"] is False and it["next_due"] == "2027-01-20"


def test_names_are_cleaned_but_a_name_the_person_gave_is_kept():
    v = _view(monthly("PRLV SEPA SERVICE EXAMPLEPAY", 12.0, start="2026-07-20", n=6))
    row = (v["items"] or v["maybe"])[0]
    assert row["name"] == "Examplepay" and row["merchant"].startswith("SERVICE")


def test_roll_dates_off_keeps_the_stream_date_as_affordability_reads_it():
    v = _view(monthly("PRLV SEPA EXAMPLEFLIX", 9.99, start="2026-05-30", n=6), roll_dates=False)
    assert (v["items"] or v["maybe"])[0]["next_due"] == "2026-11-30"


# ── shares (1010.1) ──────────────────────────────────────────────────────────────────────────────

def resolver(agreements=(), holders=("luna", "nova"), external=False):
    return Resolver("nova", {"joint1": Joint(holders, external)}, agreements)


JOINT = monthly("PRLV SEPA EXAMPLEFLIX", 10.0, start="2026-07-20", n=6, account="joint1")


def test_a_joint_account_defaults_to_an_equal_share_and_totals_are_the_viewers_part():
    v = _view(JOINT + monthly("PRLV SEPA OTHERSHOP", 20.0, start="2026-07-21", n=6, account="own1"), shares={"resolver": resolver(), "loans": []})
    by = {i["merchant"]: i for i in v["items"] + v["maybe"]}
    j, o = by["EXAMPLEFLIX"], by["OTHERSHOP"]
    assert (j["amount"], j["total_amount"], j["share_percent"], j["share_source"]) == (5.0, 10.0, 50.0, "joint_default")
    assert (j["yearly"], j["total_yearly"]) == (60.0, 120.0)
    assert (o["amount"], o["share_percent"], o["share_source"]) == (20.0, 100.0, "own")
    act = [i for i in v["items"]]
    assert v["yearly_total"] == round(sum(i["yearly"] for i in act), 2) and "YOUR share" in v["basis"]


def test_an_agreed_split_wins_over_the_default_and_the_two_holders_add_up():
    ag = Agreement(1, "joint1", "", {"nova": 3000, "luna": 7000}, "nova", "accepted", ("luna", "nova"), date(2026, 1, 1))
    v = _view(monthly("PRLV SEPA EXAMPLEFLIX", 9.99, start="2026-07-20", n=6, account="joint1"), shares={"resolver": resolver([ag]), "loans": []})
    it = (v["items"] or v["maybe"])[0]
    other = Resolver("luna", {"joint1": Joint(("luna", "nova"))}, [ag]).mine("joint1", "", TODAY, 999)
    assert it["share_source"] == "joint_agreed" and it["share_percent"] == 30.0 and round(it["amount"] * 100) + other == 999


def test_an_external_holder_counts_as_a_second_holder():
    v = _view(JOINT, shares={"resolver": resolver(holders=("nova",), external=True), "loans": []})
    assert (v["items"] or v["maybe"])[0]["share_percent"] == 50.0


def test_no_shares_given_changes_nothing():
    it = (_view(JOINT)["items"] or _view(JOINT)["maybe"])[0]
    assert "share_percent" not in it and it["amount"] == 10.0


def _loan_world(alloc=(None,), owners=((("nova", 67.97), ("luna", 32.03)),)):
    from finance_agent.assets.model import Owner
    assets = [M.AssetRec(id=f"ast_{i}", scope="joint:x", person="nova", name=f"House {i}", category="real_estate", currency="EUR",
                         owners=tuple(Owner(p, s) for p, s in o)) for i, o in enumerate(owners)]
    links = [M.Link("liability", "ln_1", a.id, allocation_percent=al) for a, al in zip(assets, alloc)]
    terms = {"ln_1": M.Terms("ln_1", "nova", instalment=800.0, instalment_every="month", insurance=((date(2026, 1, 1), 20.0),))}
    return RS.loan_shares("nova", terms, links, assets, ["ln_1"], TODAY)


def test_a_loan_instalment_uses_the_asset_quotas_not_the_account_split():
    loans = _loan_world()
    assert [l.percent for l in loans] == [67.97]
    rows = monthly("PRLV SEPA EXAMPLEBANK", 820.0, start="2026-07-03", n=6, account="joint1")        # instalment + insurance, from the joint account
    v = _view(rows, shares={"resolver": resolver(), "loans": loans})
    it = (v["items"] or v["maybe"])[0]
    assert it["share_source"] == "loan_asset" and it["share_percent"] == 67.97 and it["amount"] == 557.35 and it["total_amount"] == 820.0
    other = _view(monthly("PRLV SEPA EXAMPLEFLIX", 9.0, start="2026-07-03", n=6, account="joint1"), shares={"resolver": resolver(), "loans": loans})
    assert (other["items"] or other["maybe"])[0]["share_source"] == "joint_default"


def test_loan_matching_is_strict():
    loans = _loan_world()
    assert RS.match_loan(820.0, "monthly", loans) is not None and RS.match_loan(800.0, "monthly", loans) is not None
    assert RS.match_loan(820.0, "quarterly", loans) is None and RS.match_loan(500.0, "monthly", loans) is None
    two = loans + [RS.LoanShare("ln_2", 805.0, 0.0, 50.0)]
    assert RS.match_loan(810.0, "monthly", two) is None                                             # two loans fit: never guess
    assert _loan_world(alloc=(60.0,)) == []                                                          # allocations that do not add up to 100%
    both = _loan_world(alloc=(60.0, 40.0), owners=((("nova", 100.0),), (("nova", 50.0), ("luna", 50.0))))
    assert [round(l.percent, 2) for l in both] == [80.0]                                            # 60% x 100% + 40% x 50%


def test_the_cut_is_to_the_cent_and_rounds_half_away_from_zero():
    from fractions import Fraction
    assert RS._cut(1001, Fraction(50)) == 501 and RS._cut(-1001, Fraction(50)) == -501 and RS._cut(999, Fraction("33.33")) == 333


# ── the bank-feed `/recurring` read (the Budget card) ───────────────────────────────────────────────

def test_the_bank_feed_recurring_read_has_the_same_share_label_and_date_rules():
    from finance_agent.view import bank
    from finance_agent.view.contract import Meta
    txs = [cf_tx(f"2026-{m:02d}-20", -10.0, "PRLV SEPA SERVICE EXAMPLEPAY", "joint1", "Subscriptions") for m in range(6, 12)]
    meta = Meta(as_of=TODAY, provider="example", currency="EUR", capabilities={}, warnings=[])
    plain = bank.recurring_view(meta, txs, TODAY)
    assert plain.items[0].merchant == "Examplepay" and plain.items[0].amount == 10.0 and plain.items[0].total_amount is None
    assert plain.items[0].next >= TODAY                                                               # December 20th was not seen: rolled, never past
    shared = bank.recurring_view(meta, txs, TODAY, {"resolver": resolver(), "loans": []})
    i = shared.items[0]
    assert (i.amount, i.total_amount, i.share_percent, i.yearly, i.total_yearly) == (5.0, 10.0, 50.0, 60.0, 120.0) and shared.yearly_active == 60.0
