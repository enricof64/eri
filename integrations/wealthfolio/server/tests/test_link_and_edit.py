# SPDX-License-Identifier: AGPL-3.0-only
"""Securities bought with cash that already left another account (TRANSFER_IN), linking to that outflow, editing and deleting.

Generic by design: the bank description patterns of one bank live in FINANCE_LINK_RULES_FILE, never in the repo. All names and
figures here are invented; shapes verified on a throwaway Wealthfolio 3.13.1 (2026-12-11).
"""
import json

from conftest import BOB

from test_manual_bonds import BOND

TI = dict(BOND, tipo="TRANSFER_IN", commissioni=5, nota="Acme Bond 2027")      # 40.000 nominal at 98,50 -> 39.400 + 5 fees


def outflow(fake, amount=39450.0, day="2026-09-30", comment="PURCHASE OF SECURITIES QTY: 40,000 ACME BOND 2027", acc="a-cash", i="w1"):
    fake.activities.append({"id": i + "-0000-0000-0000", "accountId": acc, "accountName": "Conto Corrente", "activityType": "WITHDRAWAL",
                            "date": day + "T00:00:00+00:00", "amount": str(amount), "quantity": "1", "unitPrice": str(amount),
                            "fee": "0", "currency": "EUR", "assetSymbol": "", "comment": comment, "sourceSystem": "CSV"})


def _write_rules(tmp_path, monkeypatch, **rules):
    f = tmp_path / "link-rules.json"
    f.write_text(json.dumps(rules))
    monkeypatch.setenv("FINANCE_LINK_RULES_FILE", str(f))


def test_transfer_in_has_no_cash_leg_and_links_the_outflow(client, fake):
    outflow(fake, amount=39450.0)                                  # 39.400 + 5 fees + accrued interest 45 = within 1%
    r = client.post("/operazioni/registra", json=dict(TI, conferma=False))
    assert r.text.startswith("ANTEPRIMA") and "Titoli in ingresso" in r.text and "Uscita collegata" in r.text and "(id w1-0000-" in r.text
    r = client.post("/operazioni/registra", json=TI)
    assert r.text.startswith("Registrata"), r.text
    a = fake.imported[0]
    assert a["activityType"] == "TRANSFER_IN" and a["accountId"] == "a-cto" and a["quantity"] == 40000 and a["unitPrice"] == 0.985125 and a["fee"] == 0 and a["amount"] == 39405.0   # 5 fees folded (§875)
    assert a["comment"].startswith("Collegata all'uscita Conto Corrente del 2026-09-30 di 39.450,00 (id w1-0000-)")
    assert a["comment"].endswith("[ERI Finance]")
    assert [x for x in fake.activities if x["id"].startswith("w1")][0]["comment"].startswith("PURCHASE")   # the bank row is untouched


def test_no_matching_outflow_is_said_and_does_not_block(client, fake):
    outflow(fake, amount=20000.0)                                  # far from the amount
    r = client.post("/operazioni/registra", json=dict(TI, conferma=False))
    assert "nessuna uscita corrispondente" in r.text
    assert client.post("/operazioni/registra", json=TI).text.startswith("Registrata")
    assert "Collegata" not in fake.imported[0]["comment"]


def test_outflow_must_be_in_another_account_and_in_the_date_window(client, fake):
    outflow(fake, acc="a-cto", i="w1")                             # same account as the investment: not an outflow of its own
    outflow(fake, day="2026-08-01", i="w2")                        # too early
    assert "nessuna uscita corrispondente" in client.post("/operazioni/registra", json=dict(TI, conferma=False)).text


def test_buy_is_not_linked(client, fake):
    outflow(fake)
    assert client.post("/operazioni/registra", json=dict(BOND)).text.startswith("Registrata")
    assert "Collegata" not in fake.imported[0]["comment"]


def test_rules_file_restricts_outflows_and_adds_name_and_quantity_patterns(client, fake, tmp_path, monkeypatch):
    outflow(fake, amount=39400.0, comment="BUY SEC | other text", i="w1")
    outflow(fake, amount=39420.0, comment="SEC PURCHASE QTY 40.000 FOR ISIN", i="w2")
    _write_rules(tmp_path, monkeypatch, outflow_patterns=["SEC PURCHASE"], quantity_patterns=[r"QTY\s*([\d.,]+)"],
                 amount_tolerance_pct=0.5, days_window=5)
    r = client.post("/operazioni/registra", json=TI)
    assert "(id w2-0000-)" in fake.imported[0]["comment"], r.text                  # only the description the operator declared
    _write_rules(tmp_path, monkeypatch, outflow_patterns=["["])                    # an invalid regex is ignored: generic defaults
    fake.imported.clear()
    r = client.post("/operazioni/registra", json=dict(TI, data="2026-10-02", quantita=40000))
    assert r.text.startswith(("Registrata", "NON registrata"))                     # no crash


def test_cerca_uscita_collegata_lists_candidates_across_accounts(client, fake):
    outflow(fake, amount=39450.0, i="w1")
    outflow(fake, amount=39600.0, comment="something else", i="w2")
    r = client.get("/operazioni/uscita-collegata", params={"importo": 39400, "data": "2026-10-01", "nome": "acme"})
    assert r.status_code == 200 and "w1-0000-" in r.text and "w2-0000-" in r.text
    assert r.text.index("w1-0000-") < r.text.index("w2-0000-")                     # the name match ranks first
    assert "Nessuna uscita" in client.get("/operazioni/uscita-collegata", params={"importo": 100, "data": "2026-10-01"}).text
    assert client.get("/operazioni/uscita-collegata", params={"importo": 39400, "data": "boh"}).status_code == 400
    assert client.get("/operazioni/uscita-collegata", params={"importo": 39400, "data": "2026-10-01"}, headers=BOB).status_code == 401


# ── modifica_operazione / elimina_operazione ─────────────────────────────────

def _own_row(client, fake):
    client.post("/operazioni/registra", json=TI)
    row = fake.activities[-1]
    row.update(assetId="ast-bond", assetSymbol="XX0000000001", accountName="Broker CTO")
    return row


def test_edit_shows_before_after_backs_up_first_and_sends_the_verified_payload(client, fake):
    row = _own_row(client, fake)
    r = client.post("/operazioni/modifica", json={"id": row["id"][:8], "prezzo": 98.7, "prezzo_percentuale": True, "conferma": False})
    assert r.text.startswith("ANTEPRIMA") and "Prima:" in r.text and "Dopo:" in r.text and fake.edited == []
    fake.calls.clear()
    r = client.post("/operazioni/modifica", json={"id": row["id"][:8], "prezzo": 98.7, "prezzo_percentuale": True, "nota": "corretto"})
    assert r.text.startswith("Modificata") and "backup-test.db" in r.text, r.text
    paths = [(m, p) for m, p, _ in fake.calls if m in ("POST", "PUT") and p in ("/utilities/database/backup", "/activities")]
    assert paths == [("POST", "/utilities/database/backup"), ("PUT", "/activities")]          # backup BEFORE the write
    e = fake.edited[0]
    assert e["id"] == row["id"] and e["activityDate"] == "2026-10-01" and "date" not in e
    assert e["symbol"] == {"id": "ast-bond"} and e["unitPrice"] == 0.987 and e["amount"] == 39480.0 and e["quantity"] == 40000
    assert e["comment"] == "corretto [ERI Finance]" and e["isDraft"] is False and e["activityType"] == "TRANSFER_IN"


def test_bank_imported_rows_are_refused_unless_explicit(client, fake):
    outflow(fake, i="w1")
    r = client.post("/operazioni/modifica", json={"id": "w1-0000-", "commissioni": 1})
    assert "NON toccata" in r.text and fake.edited == [] and all(c[1] != "/utilities/database/backup" for c in fake.calls)
    assert "NON toccata" in client.post("/operazioni/elimina", json={"id": "w1-0000-"}).text and fake.deleted == []
    r = client.post("/operazioni/elimina", json={"id": "w1-0000-", "riga_non_mia": True})
    assert r.text.startswith("Eliminata") and fake.deleted == ["w1-0000-0000-0000"]


def test_delete_own_row_dry_run_then_real_with_backup(client, fake):
    row = _own_row(client, fake)
    r = client.post("/operazioni/elimina", json={"id": row["id"], "conferma": False})
    assert r.text.startswith("ANTEPRIMA") and fake.deleted == []
    fake.calls.clear()
    r = client.post("/operazioni/elimina", json={"id": row["id"]})
    assert r.text.startswith("Eliminata") and fake.deleted == [row["id"]] and "backup-test.db" in r.text
    assert [c[1] for c in fake.calls if c[1] == "/utilities/database/backup" or c[0] == "DELETE"] == ["/utilities/database/backup", f"/activities/{row['id']}"]


def test_unknown_or_short_id_and_scope(client, fake):
    assert "non trovata" in client.post("/operazioni/elimina", json={"id": "zzzzzzzz"}).text
    assert "non trovata" in client.post("/operazioni/modifica", json={"id": "abc"}).text
    assert client.post("/operazioni/elimina", json={"id": "x1xxxxxx"}, headers=BOB).status_code == 401
    assert fake.deleted == [] and fake.edited == []


def test_edit_rejects_a_future_date(client, fake):
    row = _own_row(client, fake)
    assert client.post("/operazioni/modifica", json={"id": row["id"], "data": "2099-01-01"}).status_code == 400
