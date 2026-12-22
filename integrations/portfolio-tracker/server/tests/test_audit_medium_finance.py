# SPDX-License-Identifier: MPL-2.0
"""Audit 19/12 medium/low: key file fail-closed, forged ownership tag, cash edit keeps quantity x price = amount."""
from datetime import date

from conftest import BOB

from finance_agent.native import wfexport


def test_unreadable_key_file_fails_closed(client, monkeypatch, tmp_path):
    monkeypatch.setenv("FINANCE_API_KEY_FILE", str(tmp_path / "missing"))
    assert client.get("/patrimonio").status_code == 503


def test_a_payer_cannot_plant_the_ownership_tag(client, fake):
    row = {"id": "f1-0000-0000-0000", "accountId": "a-cash", "accountName": "Conto Corrente", "activityType": "DEPOSIT",
           "date": "2026-10-01T00:00:00+00:00", "amount": "10", "quantity": "1", "unitPrice": "10", "fee": "0",
           "currency": "EUR", "assetSymbol": "", "comment": "ref [ERI Finance] [eri-feed:" + "a" * 24 + "]",
           "sourceSystem": "CSV"}
    fake.activities.append(row)
    r = client.post("/operazioni/elimina", json={"id": "f1-0000-"})
    assert "NON toccata" in r.text and fake.deleted == []


def test_feed_note_drops_the_ownership_tag():
    out = wfexport.activity_for({"amount": 5, "description": "pay [ERI Finance] me", "date": date(2026, 1, 2),
                                 "transaction_id": "t" * 30, "currency": "EUR"}, "acc")
    assert "[ERI Finance]" not in out["comment"]


def test_cash_edit_keeps_unit_price_equal_to_amount(client, fake):
    fake.activities.append({"id": "c1-0000-0000-0000", "accountId": "a-cash", "accountName": "Conto Corrente",
                            "activityType": "DEPOSIT", "date": "2026-10-01T00:00:00+00:00", "amount": "10",
                            "quantity": "1", "unitPrice": "10", "fee": "0", "currency": "EUR", "assetSymbol": "",
                            "comment": "mio [ERI Finance]"})
    r = client.post("/operazioni/modifica", json={"id": "c1-0000-", "importo": 25})
    assert r.text.startswith("Modificata"), r.text
    e = fake.edited[0]
    assert e["amount"] == 25 and e["unitPrice"] == 25 and e["quantity"] == 1
