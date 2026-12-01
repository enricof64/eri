# SPDX-License-Identifier: AGPL-3.0-only
from datetime import date

from conftest import SCOPES, TODAY, make_rows

from finance_agent import cashflow, scopes

RULES = cashflow.load_rules({})


def _norm(user="alice"):
    sc = scopes.parse(SCOPES)
    conti = {c.id: c for c in sc.per(user)}
    rows = [r for r in make_rows() if r["wealthfolio_account_id"] in conti]
    return cashflow.normalize(rows, conti, RULES, sc.nomi_di(user))


def test_merchant_extraction():
    assert cashflow.merchant("FACTURE CARTE DU 010126 EXEMPLEMART PARIS 99 CARTE 4000XXXXXXXX0000") == "EXEMPLEMART"
    assert cashflow.merchant("PRLV SEPA NETFLIX INTERNATIONAL MDT/ABC123") == "NETFLIX INTERNATIONAL"
    assert cashflow.merchant("VIR SEPA RECU /DE ACME CORP /MOTIF SALAIRE") == "ACME CORP"
    assert cashflow.merchant("Uber * Eats Pending") == "UBER EATS"
    assert cashflow.merchant("") == "(senza descrizione)"


def test_categories_respect_sign_and_word_boundaries():
    assert cashflow.categorize("VIR SEPA RECU /DE ACME /MOTIF SALAIRE", 3000, RULES)[0] == "Stipendio"
    assert cashflow.categorize("PRLV SEPA NETFLIX MDT/1", -13, RULES)[0] == "Abbonamenti digitali"
    assert cashflow.categorize("VIR SEPA RECU /DE AIRBNB PAYMENTS", 500, RULES)[0] == "Affitti percepiti"
    assert cashflow.categorize("FACTURE CARTE AIRBNB", -500, RULES)[0] == "Viaggi"
    # "BAR" must not match inside a word ("BARCLAYS" is not a bar)
    assert cashflow.categorize("PRLV BARCLAYS", -10, RULES)[0] == cashflow.ALTRO_OUT
    assert cashflow.categorize("ASSURANCES DU CREDIT", -10, RULES)[0] == "Assicurazioni"   # prefix rule
    assert cashflow.categorize("qualcosa", 10, RULES) == (cashflow.ALTRO_IN, "entrata")


def test_operator_rules_come_first(tmp_path):
    p = tmp_path / "mie.json"
    p.write_text('{"regole": [{"categoria": "Stipendio", "tipo": "entrata", "segno": "+", "parole": ["ACME"]}]}')
    rules = cashflow.load_rules({"FINANCE_CATEGORIES_FILE": str(p)})
    assert cashflow.categorize("VIR SEPA RECU /DE ACME CORP", 10, rules)[0] == "Stipendio"
    assert len(rules) == len(RULES) + 1


def test_sign_dedupe_and_trades():
    txs, stats = _norm()
    # backfill copy (positive WITHDRAWAL) and the re-link copy of the same grocery are dropped
    sept = [t for t in txs if t.date == date(2026, 9, 9) and t.merchant == "MONOPRIX"]
    assert len(sept) == 1 and sept[0].amount == -82.30
    assert stats["duplicati"] == 2
    assert stats["scartate"] == 1                       # the BUY row with amount 0
    assert all(t.amount != 0 for t in txs)


def test_two_identical_rows_from_one_source_are_kept():
    rows = [{"provider": "enable_banking", "src_uid": "u", "wealthfolio_account_id": "a", "transaction_id": str(i),
             "date": TODAY, "amount": -1.5, "description": "CAFE", "kind": "WITHDRAWAL"} for i in range(2)]
    out, dropped = cashflow.dedupe([dict(r, _amount=r["amount"]) for r in rows])
    assert len(out) == 2 and dropped == 0


def test_internal_transfers_are_neither_income_nor_expense():
    txs, stats = _norm()
    legs = [t for t in txs if abs(t.amount) == 600]
    assert legs and all(t.tipo == "trasferimento" for t in legs)
    bob_to_joint = [t for t in txs if "BIANCHI BOB" in t.desc]
    assert bob_to_joint and all(t.tipo == "trasferimento" for t in bob_to_joint)
    tot = cashflow.totals(txs)
    assert tot["entrate"] == 3000 * 13                  # salary only
    assert stats["trasferimenti_abbinati"] >= 1


def test_monthly_and_savings_rate():
    txs, _ = _norm()
    ms = cashflow.monthly(txs, "2026-01", "2026-01")
    m = ms[0]
    assert m["entrate"] == 3000
    assert round(m["uscite"], 2) == round(1200 + 13.49 + 82.30 + 45.10 + 95.0, 2)
    assert 0.5 < m["tasso_risparmio"] < 0.55


def test_recurring_detects_subscriptions_and_next_date():
    txs, _ = _norm()
    rec = {r["esercente"]: r for r in cashflow.recurring(txs, TODAY)}
    n = rec["NETFLIX INTERNATIONAL"]
    assert n["frequenza"] == "mensile" and n["fisso"] and n["attivo"]
    assert round(n["annuo"], 2) == round(13.49 * 12, 2)
    assert n["prossimo"] == date(2026, 11, 6) or n["prossimo"].month == 11
    assert "OCTOPUS ENERGY" in rec and rec["OCTOPUS ENERGY"]["cointestato"]
    assert "DARTY" not in rec


def test_anomalies_flag_the_big_one_only():
    txs, _ = _norm()
    an = cashflow.anomalies(txs, date(2026, 8, 15))
    assert [a["tx"].merchant for a in an] == ["DARTY"]


def test_scopes_fail_closed():
    sc = scopes.parse(SCOPES)
    assert {c.id for c in sc.per("alice")} == {"acc-alice", "acc-card", "acc-joint"}
    assert {c.id for c in sc.per("bob")} == {"acc-bob", "acc-joint"}
    assert sc.per("mallory") == [] and sc.per("") == []
    assert scopes.load({}).per("alice") == []
    assert scopes.load({"FINANCE_SCOPES": "not json"}).per("alice") == []
    assert sc.conti["acc-joint"].cointestato and not sc.conti["acc-alice"].cointestato
