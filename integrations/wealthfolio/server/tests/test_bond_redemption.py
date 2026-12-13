# SPDX-License-Identifier: AGPL-3.0-only
"""A bond that reaches maturity: Wealthfolio never closes it, the user records the redemption (SPEC 871.3).

The recipe the finance agent follows, with the tools that exist: SELL of the NOMINAL at the redemption price in % of nominal (100 at
par), the last coupon as INTEREST and the withholding tax as TAX. Invented names and figures.
"""
from conftest import TODAY

from test_manual_bonds import BOND

SELL = dict(BOND, tipo="SELL", data=TODAY.isoformat(), quantita=40000, prezzo=100, commissioni=0, nota="Acme Bond 2027 redemption at par")


def test_redemption_at_par_is_a_sell_of_the_nominal_at_100_percent(client, fake):
    pre = client.post("/operazioni/registra", json=dict(SELL, conferma=False))
    assert pre.text.startswith("ANTEPRIMA") and "Vendita di nominale 40.000 XX0000000001 a 100% = 40.000,00 EUR" in pre.text, pre.text
    assert fake.imported == []                                            # a dry run writes nothing
    r = client.post("/operazioni/registra", json=SELL)
    assert r.text.startswith("Registrata"), r.text
    b = fake.imported[0]
    assert b["activityType"] == "SELL" and b["quantity"] == 40000 and b["unitPrice"] == 1.0 and b["amount"] == 40000.0
    assert b["comment"].endswith("[ERI Finance]")


def test_redemption_below_par_keeps_the_percentage_arithmetic(client, fake):
    r = client.post("/operazioni/registra", json=dict(SELL, prezzo=97.50))                # a call or a restructuring below par
    assert r.text.startswith("Registrata"), r.text
    b = fake.imported[0]
    assert b["unitPrice"] == 0.975 and b["amount"] == 39000.0


def test_last_coupon_and_withholding_tax_are_separate_rows_with_an_amount(client, fake):
    coupon = dict(conto="Broker CTO", tipo="INTEREST", data=TODAY.isoformat(), importo=1200.0, nota="Acme Bond 2027 last coupon")
    tax = dict(coupon, tipo="TAX", importo=156.0, nota="Acme Bond 2027 withholding tax")
    assert client.post("/operazioni/registra", json=coupon).text.startswith("Registrata")
    assert client.post("/operazioni/registra", json=tax).text.startswith("Registrata")
    kinds = [(a["activityType"], a["amount"]) for a in fake.imported]
    assert kinds == [("INTEREST", 1200.0), ("TAX", 156.0)]
    assert client.post("/operazioni/registra", json=dict(coupon, importo=None)).status_code in (400, 422)   # no amount, no row


def test_a_redemption_dated_in_the_future_is_refused(client, fake):
    r = client.post("/operazioni/registra", json=dict(SELL, data="2099-01-01"))
    assert r.status_code == 400 and fake.imported == []                    # recorded only once it has happened
