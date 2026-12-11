# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §875: fees on a TRANSFER_IN/OUT are folded into the cost basis, never sent as `fee` (it would debit an account cash has no
leg to fund). Four cases modelled on the 2026-12-11 incident; every figure here is INVENTED."""
import pytest

CASES = [  # (symbol, nominal, quoted %, fees, outflow amount = nominal x % + fees + accrued)
    ("XX0000000071", 30000, 99.07, 40.00, 29721.00 + 40.00 + 20.00),
    ("XX0000000072", 20000, 101.20, 25.50, 20240.00 + 25.50 + 60.00),
    ("XX0000000073", 10000, 97.00, 15.00, 9700.00 + 15.00),
    ("XX0000000074", 5000, 100.00, 10.00, 5000.00 + 10.00 + 30.00),
]


def body(sym, nom, pct, fee, tipo="TRANSFER_IN"):
    return {"conto": "Broker CTO", "tipo": tipo, "data": "2026-10-01", "simbolo": sym, "quantita": nom, "prezzo": pct,
            "commissioni": fee, "strumento": "BOND", "nota": "Acme Bond"}


@pytest.mark.parametrize("sym,nom,pct,fee,out", CASES)
def test_fees_are_folded_and_fee_is_zero(client, fake, sym, nom, pct, fee, out):
    r = client.post("/operazioni/registra", json=body(sym, nom, pct, fee))
    assert r.text.startswith("Registrata"), r.text
    a = fake.imported[0]
    total = round(nom * pct / 100 + fee, 6)
    assert a["fee"] == 0 and a["amount"] == total
    assert a["unitPrice"] == round(total / nom, 8)
    assert abs(a["quantity"] * a["unitPrice"] - total) < 1e-3
    assert f"fees {str(fee).replace('.', ',')}" not in a["comment"] or "folded into the cost basis" in a["comment"]
    assert "quoted price" in a["comment"] and "folded into the cost basis" in a["comment"] and a["comment"].endswith("[ERI Finance]")


def test_preview_shows_folded_price_total_and_no_cash(client, fake):
    r = client.post("/operazioni/registra", json=dict(body(*CASES[0][:4]), conferma=False))
    assert r.text.startswith("ANTEPRIMA") and fake.imported == []
    assert "NON inviate come fee" in r.text and "nessun movimento di cassa" in r.text
    assert "29.761,00" in r.text and "0,992033" in r.text


def test_transfer_out_keeps_the_fee_and_warns(client, fake):
    b = body("XX000000075", 10000, 98.0, 12.0, "TRANSFER_OUT")
    r = client.post("/operazioni/registra", json=dict(b, conferma=False))
    assert "addebitate alla liquidità" in r.text
    assert client.post("/operazioni/registra", json=b).text.startswith("Registrata")
    assert fake.imported[0]["fee"] == 12.0 and fake.imported[0]["amount"] == 9800.0


def test_buy_keeps_the_fee_field(client, fake):
    assert client.post("/operazioni/registra", json=body("XX0000000076", 10000, 98.0, 12.0, "BUY")).text.startswith("Registrata")
    a = fake.imported[0]
    assert a["fee"] == 12.0 and a["amount"] == 9800.0 and a["unitPrice"] == 0.98


def test_equity_transfer_without_percentage(client, fake):
    b = {"conto": "Broker CTO", "tipo": "TRANSFER_IN", "data": "2026-10-01", "simbolo": "WRLD", "quantita": 10, "prezzo": 100, "commissioni": 5}
    assert client.post("/operazioni/registra", json=b).text.startswith("Registrata")
    a = fake.imported[0]
    assert a["fee"] == 0 and a["amount"] == 1005.0 and a["unitPrice"] == 100.5 and "quoted price 100, fees 5,00" in a["comment"]


def _row(fake, i="t1", fee="40", typ="TRANSFER_IN", comment="Acme [ERI Finance]"):
    fake.activities.append({"id": i + "000000-0000-0000", "accountId": "a-cto", "accountName": "Broker CTO", "activityType": typ,
                            "date": "2026-10-01T00:00:00+00:00", "amount": "29721", "quantity": "30000", "unitPrice": "0.9907",
                            "fee": fee, "currency": "EUR", "assetId": "asset-X", "assetSymbol": "XX0000000071", "comment": comment})


def test_edit_warns_on_existing_fee_and_offers_folding(client, fake):
    _row(fake)
    r = client.post("/operazioni/modifica", json={"id": "t1000000", "nota": "x", "conferma": False})
    assert "ATTENZIONE" in r.text and "ripiega_commissioni=true" in r.text


def test_edit_refuses_to_add_a_fee_to_a_transfer(client, fake):
    _row(fake, fee="0")
    r = client.post("/operazioni/modifica", json={"id": "t1000000", "commissioni": 30})
    assert r.text.startswith("NON modificata") and not fake.edited


def test_edit_folds_on_request(client, fake):
    _row(fake)
    r = client.post("/operazioni/modifica", json={"id": "t1000000", "ripiega_commissioni": True})
    assert r.text.startswith("Modificata") and "ripiegate" in r.text, r.text
    u = fake.edited[0]
    assert u["fee"] == 0 and u["amount"] == 29761.0 and u["unitPrice"] == round(29761 / 30000, 8)
    assert "folded into the cost basis" in u["comment"]


def test_controlla_cassa_lists_cause(client, fake):
    r = client.get("/conti/controlla-cassa")
    assert "Nessun conto" in r.text
    fake.cash_override = {"a-cto": (-177.26, 2000.0)}
    _row(fake)
    r = client.get("/conti/controlla-cassa")
    assert "Broker CTO" in r.text and "-177,26" in r.text and "senza gamba di cassa" in r.text and "ripiega_commissioni" in r.text
    assert "ATTENZIONE: liquidità negativa in Broker CTO" in client.get("/conti").text
