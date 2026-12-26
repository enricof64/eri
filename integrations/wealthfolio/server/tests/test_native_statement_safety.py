# SPDX-License-Identifier: MPL-2.0
"""Statement parsing stays linear, and a CSV export never hands a spreadsheet a formula. Invented data only."""
import csv
import io
import time
from datetime import date

import pytest

from finance_agent.native import importer, wfexport
from finance_agent.native.service import drop_feed_overlap
from finance_agent.native.model import FeedTransaction

GOOD = """OFXHEADER:100
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR
<BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261001<TRNAMT>-12.50<FITID>f1<NAME>Corner Shop<MEMO>snacks</STMTTRN>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261002<TRNAMT>100.00<FITID>f2<NAME>Example Employer
</BANKTRANLIST>
<LEDGERBAL><BALAMT>1234.56<DTASOF>20261003</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"""


def test_a_normal_ofx_still_parses_transactions_currency_and_balance():
    res = importer.parse_ofx(GOOD, "u1")
    assert [(r.booked_at, r.amount, r.uid, r.counterparty) for r in res.rows] == [(date(2026, 10, 1), -12.5, "f1", "Corner Shop"), (date(2026, 10, 2), 100.0, "f2", "Example Employer")]
    assert res.balance.amount == 1234.56 and res.balance.as_of == date(2026, 10, 3) and res.balance.currency == "EUR"
    assert importer.parse_ofx(GOOD.replace("<DTASOF>20261003", ""), "u1").balance is None            # a balance with no date is not taken


def test_a_block_ends_at_its_closing_tag_the_next_block_or_the_end_of_the_list():
    t = "<STMTTRN><DTPOSTED>20261001<TRNAMT>-1.00</STMTTRN><STMTTRN><DTPOSTED>20261002<TRNAMT>-2.00<STMTTRN><DTPOSTED>20261003<TRNAMT>-3.00</BANKTRANLIST>trailing<DTPOSTED>20990101"
    assert [r.amount for r in importer.parse_ofx(t, "u").rows] == [-1.0, -2.0, -3.0]


@pytest.mark.parametrize("size", [16 * 1024, 200 * 1024])
def test_a_worst_case_ofx_is_parsed_in_well_under_a_second(size):
    # repeated opening tags with no closers and a balance block that never gets a date: what made the old balance pattern cubic
    unit = "<LEDGERBAL><BALAMT>1<STMTTRN><DTPOSTED>2026"
    text = unit * (size // len(unit))
    t0 = time.perf_counter()
    res = importer.parse_ofx(text, "u")
    assert time.perf_counter() - t0 < 1.0 and res.balance is None
    t0 = time.perf_counter()
    importer.parse(text.encode(), "u", "")
    assert time.perf_counter() - t0 < 1.0


def test_too_many_blocks_are_refused_before_anything_is_built():
    with pytest.raises(importer.ImportError_):
        importer.parse_ofx("<STMTTRN>" * (importer.MAX_ROWS + 1), "u")


def test_the_csv_export_neutralises_text_that_a_spreadsheet_would_read_as_a_formula():
    rows = [{"provider": "bank", "enable_banking_acct_id": "u1", "wealthfolio_account_id": "w1", "transaction_id": "t1", "date": "2026-10-01", "amount": "-12.50",
             "currency": "EUR", "description": d, "imported_at": ""} for d in ("=SUM(A1:A2)", "+call", "-cmd", "@lookup", "\tTabbed", "\rReturn", "Plain coffee", "-12.50", "")]
    out = list(csv.DictReader(io.StringIO(wfexport.to_csv(rows))))
    assert [r["description"] for r in out] == ["'=SUM(A1:A2)", "'+call", "'-cmd", "'@lookup", "'\tTabbed", "'\rReturn", "Plain coffee", "-12.50", ""]
    assert all(r["amount"] == "-12.50" for r in out)                                       # amounts stay numbers


def ft(day, amount, cp="", desc=""):
    return FeedTransaction(account_uid="u", booked_at=date(2026, 10, day), amount=amount, counterparty=cp, description=desc)


def test_feed_overlap_matches_amount_date_window_and_a_shared_word_once_each():
    feed = [{"date": date(2026, 10, 8), "amount": -82.3, "description": "GROCERY MARKET PARIS"}, {"date": date(2026, 10, 20), "amount": -9.99, "description": "STREAMING"}]
    rows = [ft(9, -82.3, desc="Grocery Market"), ft(9, -82.3, desc="Grocery Market"),     # one feed movement absorbs one row only
            ft(20, -9.99, desc="Something else"),                                         # same amount and day but no shared word: a different payment
            ft(16, -82.3, desc="Grocery Market")]                                         # outside the window
    kept, dropped = drop_feed_overlap(rows, feed)
    assert dropped == 1 and [(r.booked_at.day, r.description) for r in kept] == [(9, "Grocery Market"), (20, "Something else"), (16, "Grocery Market")]
