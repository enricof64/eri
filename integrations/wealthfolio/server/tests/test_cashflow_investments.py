# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §877: the analytics over the raw bank feed do not count a securities purchase as spending.

The feed (Postgres raw_transactions) is separate from Wealthfolio and the analytics have no Wealthfolio access: they work on
the row's `kind` (what Wealthfolio calls it when the row was backfilled from it) and on its description. Invented figures.
"""
import json
from datetime import date

from conftest import SCOPES

from finance_agent import cashflow, scopes

RULES = cashflow.load_rules({})
KINDS = {"-": "WITHDRAWAL", "+": "DEPOSIT"}


def _rows(*items):
    out = []
    for n, (d, amount, desc, kind) in enumerate(items):
        out.append({"provider": "wealthfolio_backfill", "src_uid": "", "wealthfolio_account_id": "acc-alice",
                    "transaction_id": f"i{n}", "date": d, "amount": abs(amount) if kind else amount, "currency": "EUR",
                    "description": desc, "kind": kind or KINDS["-" if amount < 0 else "+"]})
    return out


def _norm(rows, env=None):
    sc = scopes.parse(SCOPES)
    conti = {c.id: c for c in sc.per("alice")}
    return cashflow.normalize(rows, conti, RULES, sc.nomi_di("alice"), cashflow.securities_rx(env or {}))[0]


OCT = date(2026, 10, 14)


def test_a_securities_purchase_is_invested_not_spent():
    txs = _norm(_rows((OCT, -50000.0, "PURCHASE OF SECURITIES QTY 50,000 EXAMPLE BOND", "WITHDRAWAL"),
                      (OCT, -80.0, "FACTURE CARTE DU 141026 EXEMPLEMART", "WITHDRAWAL")))
    by = {t.amount: t for t in txs}
    assert by[-50000.0].tipo == "investimento" and by[-50000.0].categoria == cashflow.INVEST_CAT
    assert by[-80.0].tipo == "uscita"
    tot = cashflow.totals(txs)
    assert tot["uscite"] == 80.0 and tot["investito"] == 50000.0
    assert cashflow.by_category(txs) == {cashflow.ALTRO_OUT: 80.0} or sum(cashflow.by_category(txs).values()) == 80.0
    assert cashflow.top_merchants(txs) and all(m[1] < 1000 for m in cashflow.top_merchants(txs))
    assert cashflow.anomalies(txs, date(2026, 10, 1)) == []                 # a 50k purchase is not an anomaly of spending
    m = cashflow.monthly(txs, "2026-10", "2026-10")[0]
    assert m["uscite"] == 80.0 and m["investito"] == 50000.0


def test_a_row_wealthfolio_holds_as_transfer_out_is_never_spending():
    # reclassified in Wealthfolio, description carries the note: invested
    inv = _norm(_rows((OCT, -50000.0, "SEC DEBIT 77 [Classificata come trasferimento interno: titoli in ingresso in Broker CTO]",
                       "TRANSFER_OUT")))[0]
    assert inv.tipo == "investimento" and inv.amount == -50000.0
    # a plain TRANSFER_OUT between own accounts: a transfer, neither spending nor invested
    plain = _norm(_rows((OCT, -1500.0, "MOVEMENT TO OTHER ACCOUNT", "TRANSFER_OUT")))[0]
    assert plain.tipo == "trasferimento" and plain.categoria == cashflow.TRANSFER_CAT
    tot = cashflow.totals([inv, plain])
    assert tot["uscite"] == 0 and tot["investito"] == 50000.0 and tot["trasferimenti"] == -1500.0


def test_only_outflows_with_a_securities_description_and_no_other_rule():
    txs = _norm(_rows((OCT, -400.0, "SOUSCRIPTION ASSURANCE HABITATION", "WITHDRAWAL"),       # insurance, not securities
                      (OCT, -90.0, "ACHAT TITRES ABCD", "WITHDRAWAL"),
                      (OCT, 90.0, "ACHAT TITRES ABCD REMBOURSEMENT", "DEPOSIT")))               # an inflow is never reclassified
    by = {(t.amount): t for t in txs}
    assert by[-400.0].tipo == "uscita" and by[-90.0].tipo == "investimento" and by[90.0].tipo == "entrata"


def test_a_category_rule_wins_over_the_description_guess():
    rules = cashflow.parse_rules({"regole": [{"categoria": "Casa", "tipo": "uscita", "segno": "-", "parole": ["ACHAT TITRES"]}]})
    sc = scopes.parse(SCOPES)
    conti = {c.id: c for c in sc.per("alice")}
    t = cashflow.normalize(_rows((OCT, -90.0, "ACHAT TITRES ABCD", "WITHDRAWAL")), conti, rules, (), cashflow.securities_rx({}))[0][0]
    assert t.categoria == "Casa" and t.tipo == "uscita"


def test_operator_outflow_patterns_extend_the_defaults(tmp_path):
    f = tmp_path / "rules.json"
    f.write_text(json.dumps({"outflow_patterns": ["EXAMPLEBANK SEC DEBIT"]}))
    rows = _rows((OCT, -7000.0, "EXAMPLEBANK SEC DEBIT 12", "WITHDRAWAL"))
    assert _norm(rows)[0].tipo == "uscita"                                                    # unknown wording: still spending
    assert _norm(rows, {"FINANCE_LINK_RULES_FILE": str(f)})[0].tipo == "investimento"
    f.write_text("not json")
    assert cashflow.securities_rx({"FINANCE_LINK_RULES_FILE": str(f)}).search("ACHAT TITRES X")   # unreadable file: defaults
