# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.7: invoices paired with payments (amount within tolerance, dates within a window, counterparty text overlapping)."""
from datetime import date

from finance_agent.assets import recon as R

D = lambda i, amt, day, title, due=None: R.DocRef(i, title, date.fromisoformat(day), amt, date.fromisoformat(due) if due else None)      # noqa: E731
T = lambda i, amt, day, text: R.PayTx(i, date.fromisoformat(day), amt, text)                                                            # noqa: E731


def test_a_pair_needs_amount_date_and_text():
    docs = [D("d1", 120.0, "2026-03-01", "Condominium spring invoice"), D("d2", 75.0, "2026-04-01", "Plumber invoice")]
    txs = [T("t1", 120.4, "2026-03-12", "SEPA CONDOMINIUM SPRING"), T("t2", 75.0, "2026-09-12", "PLUMBER"), T("t3", 75.0, "2026-04-10", "GROCERY MARKET")]
    pairs, unpaid, unmatched = R.pair(docs, txs)
    assert [(p["document_id"], p["transaction_id"]) for p in pairs] == [("d1", "t1")]
    assert unpaid == ["d2"] and set(unmatched) == {"t2", "t3"}


def test_tolerance_window_and_one_payment_per_document():
    docs = [D("d1", 100.0, "2026-03-01", "Insurance premium"), D("d2", 100.0, "2026-03-03", "Insurance premium")]
    txs = [T("t1", 100.5, "2026-03-05", "INSURANCE PREMIUM")]
    assert len(R.pair(docs, txs)[0]) == 1
    assert R.pair(docs, [T("t1", 102.0, "2026-03-05", "INSURANCE PREMIUM")])[0] == []                  # 2 percent apart
    assert len(R.pair(docs, [T("t1", 100.0, "2026-03-05", "INSURANCE PREMIUM")], tolerance=0.1)[0]) == 1
    assert R.pair(docs[:1], [T("t1", 100.0, "2026-06-05", "INSURANCE PREMIUM")], window_days=30)[0] == []


def test_confirmed_payments_are_skipped_and_documents_without_an_amount_are_never_unpaid():
    docs = [D("d1", 50.0, "2026-03-01", "Water bill"), R.DocRef("d9", "Deed")]
    txs = [T("t1", 50.0, "2026-03-04", "WATER BILL")]
    pairs, unpaid, unmatched = R.pair(docs, txs, {("d1", "t1")})
    assert pairs == [] and unpaid == [] and unmatched == []


def test_a_subject_names_an_asset_by_its_whole_name_two_words_or_one_long_word():
    names = {"a1": "Seaside flat", "a2": "Dive watch", "a3": "Mazda", "a4": "Old van", "a5": "Big blue boat"}
    m = R.name_matches
    assert m("Invoice for the Seaside flat roof", names) == ["a1"]
    assert m("Re: service of your dive and watch collection", names) == ["a2"]            # two of its words
    assert m("Mazda service invoice", names) == ["a3"]                                   # a one-word name of 5+ letters
    assert m("A van invoice", names) == [] and m("flat", names) == [] and m("", names) == []
    assert m("blue boat insurance", names) == ["a5"]
