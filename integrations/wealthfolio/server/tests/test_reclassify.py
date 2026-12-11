# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §877: securities bought with cash that sits in ANOTHER account.

Canonical model (verified on a throwaway Wealthfolio 3.13.1, 2026-12-11): the bank outflow becomes a LINKED internal cash transfer to the
investment account (convert-to-transfer: Wealthfolio creates the TRANSFER_IN cash leg), then a BUY whose fee closes the gap to the outflow
(cash 0, cost = outflow). An unlinked TRANSFER_OUT stays «spending» in the Spending view, so it is never used. Invented names and figures.
"""
from conftest import BOB

from test_link_and_edit import TI, outflow

BUY = dict(TI, tipo="BUY", commissioni=5, uscita_collegata="auto")       # 40.000 nominal at 98,50 = 39.400, declared fees 5, bank outflow 39.450


def _calls(fake):
    keep = ("/activities/import", "/utilities/database/backup", "/activities/convert-to-transfer", "/activities/unlink")
    return [(m, p) for m, p, _ in fake.calls if p in keep or (m in ("PUT", "DELETE") and p.startswith("/activities"))]


def _row(fake, i):
    return next(a for a in fake.activities if a["id"].startswith(i))


def _legacy(fake, outflow_id="w1-0000-", acc="a-cto"):
    """What the first version recorded: securities TRANSFER_IN whose comment points at the outflow, folded unit price."""
    fake.activities.append({"id": "t1-0000-0000-0000", "accountId": acc, "accountName": "Broker CTO", "activityType": "TRANSFER_IN",
                            "date": "2026-10-01T00:00:00+00:00", "amount": "39405", "quantity": "40000", "unitPrice": "0.985125", "fee": "0",
                            "currency": "EUR", "assetSymbol": "XX0000000001", "assetId": "ast-bond",
                            "comment": f"Collegata all'uscita Conto Corrente del 2026-09-30 di 39.450,00 (id {outflow_id}). [ERI Finance]"})


# ── registra_operazione: BUY + uscita_collegata ──────────────────────────────

def test_buy_paid_from_another_account_converts_the_outflow_and_closes_the_gap_with_the_fee(client, fake):
    outflow(fake, amount=39450.0)
    pre = client.post("/operazioni/registra", json=dict(BUY, conferma=False))
    assert pre.text.startswith("ANTEPRIMA") and "la converto in trasferimento interno collegato verso «Broker CTO»" in pre.text
    assert "non conta più come spesa" in pre.text and "commissioni totali 50,00 = dichiarate 5,00 + rateo di interessi e arrotondamenti 45,00" in pre.text
    assert _calls(fake) == [] and fake.imported == []
    fake.calls.clear()
    r = client.post("/operazioni/registra", json=BUY)
    assert r.text.startswith("Registrata") and "Uscita convertita in trasferimento interno collegato" in r.text and "backup-test.db" in r.text, r.text
    assert [p for _, p in _calls(fake)] == ["/utilities/database/backup", "/activities/import", "/activities/convert-to-transfer"]
    b = fake.imported[0]
    assert b["activityType"] == "BUY" and b["accountId"] == "a-cto" and b["quantity"] == 40000 and b["unitPrice"] == 0.985
    assert b["fee"] == 50.0 and round(b["quantity"] * b["unitPrice"] + b["fee"], 2) == 39450.0          # cost = what left the bank, cash 0
    assert "Pagato con l'uscita Conto Corrente 2026-09-30 39.450,00" in b["comment"] and b["comment"].endswith("[ERI Finance]")
    assert fake.converted == [{"activityId": "w1-0000-0000-0000", "counterpartAccountId": "a-cto"}]
    out = _row(fake, "w1")
    assert out["activityType"] == "TRANSFER_OUT" and out["sourceGroupId"] and out["amount"] == "39450.0" and out["comment"].startswith("PURCHASE")
    leg = _row(fake, "leg-w1")
    assert leg["accountId"] == "a-cto" and leg["activityType"] == "TRANSFER_IN" and leg["sourceGroupId"] == out["sourceGroupId"]
    assert fake.edited == []                                                                           # no PUT on the bank row
    # the bank row is no longer a spending candidate: the same purchase finds nothing left
    assert "NON registrata" in client.post("/operazioni/registra", json=dict(BUY, data="2026-10-02", quantita=40001)).text


def test_ambiguous_or_missing_outflow_refuses_without_writing(client, fake):
    r = client.post("/operazioni/registra", json=BUY)
    assert r.text.startswith("NON registrata") and "nessuna uscita" in r.text and fake.imported == []
    outflow(fake, amount=39450.0, i="w1")
    outflow(fake, amount=39440.0, day="2026-10-01", i="w2")
    r = client.post("/operazioni/registra", json=BUY)
    assert r.text.startswith("NON registrata") and "2 uscite compatibili" in r.text and "uscita_collegata=<id>" in r.text
    assert fake.imported == [] and _calls(fake) == []
    r = client.post("/operazioni/registra", json=dict(BUY, uscita_collegata="w2-0000-"))                 # the user picks one
    assert r.text.startswith("Registrata") and fake.converted[0]["activityId"].startswith("w2-")


def test_explicit_outflow_is_validated(client, fake):
    outflow(fake, amount=39450.0, i="w1")
    outflow(fake, amount=39450.0, acc="a-cto", i="w2")                                                  # same account as the BUY
    outflow(fake, amount=45000.0, i="w3")                                                               # far above the cost
    outflow(fake, amount=39000.0, i="w4")                                                               # smaller than the cost: cash would be negative
    for uc, word in (("w2-0000-", "stesso conto"), ("w3-0000-", "differiscono"), ("w4-0000-", "inferiore"), ("zzzzzzzz", "non trovata")):
        r = client.post("/operazioni/registra", json=dict(BUY, uscita_collegata=uc))
        assert r.text.startswith("NON registrata") and word in r.text, (uc, r.text)
    assert fake.imported == [] and _calls(fake) == []
    assert client.post("/operazioni/registra", json=dict(BUY, tipo="DEPOSIT", importo=5)).status_code == 400


def test_backup_failure_writes_nothing_and_convert_failure_removes_the_buy(client, fake):
    outflow(fake, amount=39450.0)
    fake.backup_fails = True
    r = client.post("/operazioni/registra", json=BUY)
    assert r.text.startswith("NON registrata") and "copia di sicurezza" in r.text and fake.imported == []
    fake.backup_fails, fake.convert_fails = False, True
    r = client.post("/operazioni/registra", json=BUY)
    assert r.status_code == 200 and r.text.startswith("NON registrata") and "L'acquisto appena registrato è stato annullato" in r.text, r.text
    assert len(fake.deleted) == 1 and fake.deleted[0].startswith("imp-")
    assert not any(a.get("assetSymbol") == "XX0000000001" for a in fake.activities) and _row(fake, "w1")["activityType"] == "WITHDRAWAL"


def test_outflow_with_category_splits_is_not_converted_by_the_tool(client, fake):
    outflow(fake, amount=39450.0)
    fake.removed_splits = 2
    r = client.post("/operazioni/registra", json=BUY)
    assert r.text.startswith("NON registrata") and "suddivisioni di categoria" in r.text
    assert not any(a.get("assetSymbol") == "XX0000000001" for a in fake.activities) and getattr(fake, "converted", []) == []


# ── riclassifica_trasferimento: OLD purchases ────────────────────────────────

def test_tool_migrates_a_legacy_transfer_in_into_pair_plus_buy(client, fake):
    outflow(fake, amount=39450.0, i="w1")
    _legacy(fake)
    pre = client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "conferma": False})
    assert pre.text.startswith("ANTEPRIMA") and "copia di sicurezza" in pre.text and "collegato verso «Broker CTO»" in pre.text
    assert "BUY che sostituisce" in pre.text and "commissioni 45,00" in pre.text and "lo strumento e la sua fonte di prezzo restano" in pre.text
    assert _calls(fake) == [] and fake.imported == []
    fake.calls.clear()
    r = client.post("/operazioni/riclassifica", json={"id": "w1-0000-"})
    assert r.text.startswith("Fatto"), r.text
    order = [p for _, p in _calls(fake)]
    assert order.index("/utilities/database/backup") < order.index("/activities/import") < order.index("/activities/t1-0000-0000-0000") \
        < order.index("/activities/convert-to-transfer")
    b = fake.imported[0]
    assert b["activityType"] == "BUY" and b["symbol"] == "XX0000000001" and b["quantity"] == 40000 and b["unitPrice"] == 0.985125
    assert b["fee"] == 45.0 and round(b["quantity"] * b["unitPrice"] + b["fee"], 2) == 39450.0          # cost = outflow
    assert fake.deleted == ["t1-0000-0000-0000"] and fake.converted == [{"activityId": "w1-0000-0000-0000", "counterpartAccountId": "a-cto"}]
    assert _row(fake, "w1")["activityType"] == "TRANSFER_OUT" and not any(a["id"] == "t1-0000-0000-0000" for a in fake.activities)


def test_tool_without_a_matching_purchase_needs_the_account_and_warns_about_parked_cash(client, fake):
    outflow(fake, amount=12345.0, i="w1")
    r = client.post("/operazioni/riclassifica", json={"id": "w1-0000-"})
    assert r.text.startswith("NON toccata") and "conto_titoli" in r.text and not hasattr(fake, "converted")
    pre = client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "conto_titoli": "Broker CTO", "conferma": False})
    assert "resta ferma finché un BUY non la usa" in pre.text and fake.imported == []
    r = client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "conto_titoli": "Broker CTO"})
    assert r.text.startswith("Fatto") and fake.imported == [] and fake.converted[0]["counterpartAccountId"] == "a-cto"


def test_tool_undo_restores_the_withdrawal_and_removes_the_leg(client, fake):
    outflow(fake, amount=39450.0, i="w1")
    client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "conto_titoli": "Broker CTO"})
    pre = client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "verso": "WITHDRAWAL", "conferma": False})
    assert pre.text.startswith("ANTEPRIMA") and "conta di nuovo come spesa" in pre.text
    r = client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "verso": "withdrawal"})
    assert r.text.startswith("Annullato"), r.text
    row = _row(fake, "w1")
    assert row["activityType"] == "WITHDRAWAL" and not row.get("sourceGroupId") and not any(a["id"].startswith("leg-") for a in fake.activities)
    assert fake.edited[-1]["activityType"] == "WITHDRAWAL" and fake.edited[-1]["amount"] == 39450.0 and fake.edited[-1]["activityDate"] == "2026-09-30"
    assert "NON toccata" in client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "verso": "WITHDRAWAL"}).text      # no longer a transfer


def test_tool_refuses_what_it_should(client, fake):
    outflow(fake, i="w1")
    assert "non trovata" in client.post("/operazioni/riclassifica", json={"id": "zzzzzzzz"}).text
    assert client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "verso": "BUY"}).status_code == 400
    fake.activities.append({"id": "d1-0000-0000-0000", "accountId": "a-cash", "accountName": "Conto Corrente", "activityType": "DEPOSIT",
                            "date": "2026-09-01T00:00:00+00:00", "amount": "10", "quantity": "1", "unitPrice": "10", "fee": "0",
                            "currency": "EUR", "assetSymbol": "", "comment": ""})
    assert "NON toccata" in client.post("/operazioni/riclassifica", json={"id": "d1-0000-", "conto_titoli": "Broker CTO"}).text
    assert "NON toccata" in client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "conto_titoli": "Conto Corrente"}).text      # same account
    assert client.post("/operazioni/riclassifica", json={"id": "w1-0000-"}, headers=BOB).status_code == 401
    assert fake.imported == [] and fake.edited == []


# ── cerca_trasferimenti_mancanti ─────────────────────────────────────────────

def test_scan_uses_the_spending_view_and_is_read_only(client, fake, tmp_path, monkeypatch):
    import json
    outflow(fake, amount=12000.0, day="2026-08-10", comment="ACHAT TITRES ABCD 000", i="w1")          # generic pattern
    outflow(fake, amount=5000.0, day="2026-08-12", comment="EXAMPLEBANK SEC DEBIT 77", i="w2")        # operator pattern
    outflow(fake, amount=300.0, day="2026-08-14", comment="PRLV SEPA GYM", i="w3")                    # plain spending
    outflow(fake, amount=7000.0, day="2026-08-16", comment="MYSTERY DEBIT", i="w4")                   # no pattern, but an investment names it
    outflow(fake, amount=9000.0, day="2026-08-18", comment="ACHAT TITRES DONE", i="w5")               # already converted: linked, not spending
    fake.activities[-1].update(activityType="TRANSFER_OUT", sourceGroupId="g-done")
    fake.activities.append({"id": "t4-0000-0000-0000", "accountId": "a-cto", "accountName": "Broker CTO", "activityType": "TRANSFER_IN",
                            "date": "2026-08-17T00:00:00+00:00", "amount": "7001", "quantity": "7000", "unitPrice": "1", "fee": "0",
                            "currency": "EUR", "assetSymbol": "XX0000000001", "comment": "Collegata all'uscita X del 2026-08-16 (id w4-0000-). [ERI Finance]"})
    f = tmp_path / "rules.json"
    f.write_text(json.dumps({"outflow_patterns": ["EXAMPLEBANK SEC"]}))
    monkeypatch.setenv("FINANCE_LINK_RULES_FILE", str(f))
    fake.calls.clear()
    r = client.get("/operazioni/trasferimenti-mancanti", params={"dal": "2026-01-01"})
    assert r.status_code == 200
    t = r.text
    assert "w1-0000-" in t and "w2-0000-" in t and "w4-0000-" in t and "w3-0000-" not in t and "w5-0000-" not in t
    assert "t4-0000-" in t.split("w4-0000-")[1].split("\n")[0] and "sostituisce il trasferimento di titoli" in t
    assert {p for _, p, _b in fake.calls} <= {"/auth/login", "/spending/cash-activities/search", "/accounts", "/activities/search"}, fake.calls
    assert fake.edited == [] and fake.imported == [] and getattr(fake, "converted", []) == []
    assert "Nessuna uscita" in client.get("/operazioni/trasferimenti-mancanti", params={"dal": "2025-01-01", "al": "2025-02-01"}).text
    assert client.get("/operazioni/trasferimenti-mancanti", headers=BOB).status_code == 401


def test_scan_skips_what_was_just_converted(client, fake):
    outflow(fake, amount=12000.0, comment="ACHAT TITRES ABCD 000", i="w1")
    client.post("/operazioni/riclassifica", json={"id": "w1-0000-", "conto_titoli": "Broker CTO"})
    assert "Nessuna uscita" in client.get("/operazioni/trasferimenti-mancanti", params={"dal": "2026-01-01"}).text
