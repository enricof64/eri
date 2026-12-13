# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §904: statement files (CSV, OFX, QIF) as a bank feed; stable fingerprints, no double counting."""
import asyncio
from datetime import date

import pytest

from finance_agent.native import importer
from finance_agent.native.importer import CsvMapping, ImportError_
from finance_agent.native.model import fingerprint
from finance_agent.native.service import add_manual_account, import_statement
from finance_agent.native.store import MemoryStore, StoreError


def run(c):
    return asyncio.run(c)


CSV_EU = ("Date;Description;Debit;Credit;Balance\n"
          "02/10/2026;CARD CAFE;12,50;;1 000,00\n"
          "03.10.2026;SALARY ACME;;3.000,00;4 000,00\n"
          "\n"
          "99/99/2026;BROKEN;1,00;;\n"
          "05/10/2026;NO AMOUNT;;;\n")


def eu_map(**kw):
    return CsvMapping(date="Date", debit="Debit", credit="Credit", description=("Description",), decimal=",", **kw)


def test_csv_with_debit_credit_columns_decimal_comma_and_two_date_styles():
    r = importer.parse(CSV_EU, "acc-1", "csv", eu_map())
    assert [(t.booked_at, t.amount, t.description) for t in r.rows] == [
        (date(2026, 10, 2), -12.5, "CARD CAFE"), (date(2026, 10, 3), 3000.0, "SALARY ACME")]
    assert len(r.errors) == 2 and "line 5" in r.errors[0] and "line 6" in r.errors[1]       # the file is imported, bad lines listed
    assert all(t.fingerprint for t in r.rows)


def test_csv_with_one_signed_column_a_comma_delimiter_and_an_inverted_card_export():
    text = "when,what,amt,cur\n2026-10-02,SHOP,40.00,GBP\n2026-10-03,REFUND,-10.00,GBP\n"
    m = CsvMapping(date="when", amount="amt", description=("what",), currency="cur", invert_sign=True)
    r = importer.parse(text.encode(), "a", "csv", m)
    assert [(t.amount, t.currency) for t in r.rows] == [(-40.0, "GBP"), (10.0, "GBP")]


def test_csv_without_header_uses_column_numbers_and_skips_preamble_lines():
    text = "Account statement\n\n2026-10-02;SHOP;-9,99\n"
    m = CsvMapping(date="0", amount="2", description=("1",), decimal=",", has_header=False, skip_lines=2)
    assert importer.parse(text, "a", "csv", m).rows[0].amount == -9.99


def test_a_csv_needs_a_mapping_and_a_size_limit_applies():
    with pytest.raises(ImportError_):
        importer.parse("a,b\n1,2\n", "a", "csv")
    with pytest.raises(ImportError_):
        importer.decode(b"x" * (importer.MAX_BYTES + 1))
    assert importer.decode("é".encode("cp1252")) == "é"          # a Windows export is read, not refused


OFX_SGML = """OFXHEADER:100
DATA:OFXSGML
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>EUR
<BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261002120000<TRNAMT>-12.50<FITID>f1<NAME>CAFE<MEMO>CARD 1
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261003<TRNAMT>3000.00<FITID>f2<NAME>ACME
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>bad<TRNAMT>1.00<FITID>f3
</BANKTRANLIST>
<LEDGERBAL><BALAMT>1234.56<DTASOF>20261011</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"""


def test_ofx_sgml_without_closing_tags_reads_movements_ids_and_the_closing_balance():
    r = importer.parse(OFX_SGML, "acc-1")
    assert r.format == "ofx"
    assert [(t.booked_at, t.amount, t.uid, t.description) for t in r.rows] == [
        (date(2026, 10, 2), -12.5, "f1", "CAFE CARD 1"), (date(2026, 10, 3), 3000.0, "f2", "ACME")]
    assert r.balance.amount == 1234.56 and r.balance.as_of == date(2026, 10, 11) and len(r.errors) == 1


def test_ofx_xml_with_closing_tags():
    x = ("<OFX><CURDEF>USD</CURDEF><STMTTRN><DTPOSTED>20261002</DTPOSTED><TRNAMT>-5.00</TRNAMT><FITID>a</FITID>"
         "<NAME>SHOP</NAME></STMTTRN></OFX>")
    r = importer.parse(x, "a")
    assert r.rows[0].currency == "USD" and r.rows[0].amount == -5.0


QIF = "!Type:Bank\nD02/10/2026\nT-12.50\nPCAFE\nMCARD\n^\nD3/10'26\nT3,000.00\nPACME\n^\nDxx\nT1\n^\n"


def test_qif_day_first_by_default_and_the_apostrophe_year():
    r = importer.parse(QIF, "a")
    assert r.format == "qif" and [(t.booked_at, t.amount) for t in r.rows] == [
        (date(2026, 10, 2), -12.5), (date(2026, 10, 3), 3000.0)] and len(r.errors) == 1
    us = importer.parse("D10/02/2026\nT-1.00\nPX\n^\n", "a", "qif", dayfirst=False)
    assert us.rows[0].booked_at == date(2026, 10, 2)


def test_format_is_detected_and_unknown_formats_are_refused():
    assert importer.detect(OFX_SGML) == "ofx" and importer.detect(QIF) == "qif" and importer.detect(CSV_EU) == "csv"
    with pytest.raises(ImportError_):
        importer.parse("x", "a", "pdf")


def test_two_identical_movements_in_a_file_get_two_fingerprints_and_a_reimport_gives_the_same_ones():
    text = "d,t,a\n2026-10-02,COFFEE,-3.00\n2026-10-02,COFFEE,-3.00\n"
    m = CsvMapping(date="d", amount="a", description=("t",))
    a, b = importer.parse(text, "acc", "csv", m).rows, importer.parse(text, "acc", "csv", m).rows
    assert a[0].fingerprint != a[1].fingerprint and [x.fingerprint for x in a] == [x.fingerprint for x in b]
    assert a[0].fingerprint == fingerprint("acc", date(2026, 10, 2), -3.0, "coffee", 0)       # case-insensitive text


def test_importing_the_same_file_twice_or_two_overlapping_files_never_counts_a_movement_twice():
    async def go():
        st = MemoryStore()
        acc = await add_manual_account(st, "carol", "Statement account")
        m = {"date": "d", "amount": "a", "description": ["t"]}
        one = "d,t,a\n2026-10-01,A,-1.00\n2026-10-02,COFFEE,-3.00\n2026-10-02,COFFEE,-3.00\n"
        two = "d,t,a\n2026-10-02,COFFEE,-3.00\n2026-10-02,COFFEE,-3.00\n2026-10-03,B,-2.00\n"
        r1 = await import_statement(st, "carol", acc.id, one, "csv", m)
        r1b = await import_statement(st, "carol", acc.id, one, "csv", m)
        r2 = await import_statement(st, "carol", acc.id, two, "csv", m)
        rows = await st.transactions([acc.id], date(2026, 1, 1), date(2026, 12, 31))
        return r1, r1b, r2, rows
    r1, r1b, r2, rows = run(go())
    assert (r1["inserted"], r1b["inserted"], r1b["already_there"], r2["inserted"], r2["already_there"]) == (3, 0, 3, 1, 2)
    assert [r["amount"] for r in rows] == [-1.0, -3.0, -3.0, -2.0] and all(r["provider"] == "import:csv" for r in rows)


def test_an_import_updates_the_balance_from_an_ofx_and_refuses_somebody_elses_account():
    async def go():
        st = MemoryStore()
        acc = await add_manual_account(st, "carol", "Statement account")
        res = await import_statement(st, "carol", acc.id, OFX_SGML, today=date(2026, 10, 12))
        a = (await st.accounts("carol"))[0]
        with pytest.raises(StoreError):
            await import_statement(st, "mallory", acc.id, OFX_SGML)
        return res, a
    res, a = run(go())
    assert res["format"] == "ofx" and res["balance_updated"] and a.balance == 1234.56 and a.manual
