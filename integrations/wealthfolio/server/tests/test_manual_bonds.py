# SPDX-License-Identifier: AGPL-3.0-only
"""Instruments no market-data provider covers (government bonds): manual quote mode, prices in % of nominal.

Shapes verified on a throwaway Wealthfolio 3.13.1 (2026-12-11); figures here are invented.
"""
from conftest import BOB

from test_app import OP

BOND = {"conto": "Broker CTO", "tipo": "BUY", "data": "2026-10-01", "simbolo": "XX0000000001", "quantita": 40000,
        "prezzo": 98.50, "commissioni": 10, "strumento": "BOND"}


def test_bond_price_is_a_percentage_of_nominal(client, fake):
    r = client.post("/operazioni/registra", json=BOND)
    assert r.text.startswith("Registrata"), r.text
    a = fake.imported[0]
    assert a["quantity"] == 40000 and a["unitPrice"] == 0.985 and a["amount"] == 39400.0    # not 40000 * 98.50
    assert a["quoteMode"] == "MANUAL" and a["instrumentType"] == "BOND"
    assert "nominale 40.000" in r.text and "98,5%" in r.text and "aggiorna_prezzo_manuale" in r.text


def test_dry_run_says_it_is_manually_priced_and_writes_nothing(client, fake):
    r = client.post("/operazioni/registra", json=dict(BOND, conferma=False))
    assert r.text.startswith("ANTEPRIMA") and "PREZZO MANUALE" in r.text and fake.imported == []


def test_isin_without_strumento_falls_back_but_is_not_typed_as_bond(client, fake):
    body = {k: v for k, v in BOND.items() if k != "strumento"}
    body["simbolo"] = "XX0000000003"
    r = client.post("/operazioni/registra", json=dict(body, prezzo=0.985))
    assert r.text.startswith("Registrata"), r.text
    a = fake.imported[0]
    assert a["quoteMode"] == "MANUAL" and "instrumentType" not in a and a["unitPrice"] == 0.985    # no % guess, no BOND guess


def test_explicit_manual_from_the_start_and_explicit_non_percentage(client, fake):
    body = dict(BOND, quotazione="manuale", prezzo_percentuale=False, prezzo=0.985)
    assert client.post("/operazioni/registra", json=body).text.startswith("Registrata")
    assert fake.imported[0]["unitPrice"] == 0.985 and fake.imported[0]["quoteMode"] == "MANUAL"
    assert [c for c in fake.calls if c[1] == "/activities/import/check"][-1][2]["activities"][0]["quoteMode"] == "MANUAL"


def test_no_silent_retry_for_a_plain_unknown_ticker(client, fake):
    r = client.post("/operazioni/registra", json=dict(OP, simbolo="NOPE"))
    assert "NON registrata" in r.text and fake.imported == []
    assert len([c for c in fake.calls if c[1] == "/activities/import/check"]) == 1


def test_no_manual_retry_when_something_else_is_wrong_too(client, fake):
    r = client.post("/operazioni/registra", json=dict(BOND, simbolo="XX0000000002"))
    assert "NON registrata" in r.text and "fee" in r.text and fake.imported == []
    assert len([c for c in fake.calls if c[1] == "/activities/import/check"]) == 1


def test_strumento_and_quotazione_are_validated(client, fake):
    assert client.post("/operazioni/registra", json=dict(BOND, strumento="WARRANT")).status_code == 400
    assert client.post("/operazioni/registra", json=dict(BOND, quotazione="boh")).status_code == 400


def test_listed_instrument_unchanged(client, fake):
    assert client.post("/operazioni/registra", json=OP).text.startswith("Registrata")
    a = fake.imported[0]
    assert a["unitPrice"] == 120.5 and "quoteMode" not in a


# ── aggiorna_prezzo_manuale ──────────────────────────────────────────────────

def test_manual_quote_for_a_bond_is_written_as_a_unit_price(client, fake, backend, mcp):
    r = client.post("/operazioni/prezzo-manuale", json={"simbolo": "xx0000000001", "prezzo": 99.44, "data": "2026-10-10"})
    assert r.text.startswith("Registrato"), r.text
    asset, q = fake.quotes[0]
    assert asset == "ast-bond"
    assert q["dataSource"] == "MANUAL" and q["assetId"] == "ast-bond"
    assert q["timestamp"] == "2026-10-10T00:00:00Z" and q["close"] == 0.9944 and q["currency"] == "EUR"
    if backend == "rest":                  # the web UI's wire shape
        assert q["id"] == "ast-bond_2026-10-10_MANUAL" and q["open"] == q["adjclose"] == 0.9944 and q["volume"] == 0
    else:                                  # one checked import of closing prices; the person asked for THIS price: overwrite
        assert [c["name"] for c in mcp.calls] == ["prepare_quote_import", "commit_quote_import"]
        assert mcp.calls[-1]["args"]["quotes"] == [{"assetId": "ast-bond", "date": "2026-10-10", "price": 0.9944, "currency": "EUR",
                                                    "overwrite": True}]


def test_manual_quote_dry_run_and_refusals(client, fake):
    r = client.post("/operazioni/prezzo-manuale", json={"simbolo": "XX0000000001", "prezzo": 99.44, "conferma": False})
    assert r.text.startswith("ANTEPRIMA") and fake.quotes == []
    assert "prezzi automatici" in client.post("/operazioni/prezzo-manuale", json={"simbolo": "WRLD", "prezzo": 100}).text
    assert "non trovato" in client.post("/operazioni/prezzo-manuale", json={"simbolo": "ZZZ", "prezzo": 1}).text
    assert client.post("/operazioni/prezzo-manuale", json={"simbolo": "XX0000000001", "prezzo": 99, "data": "2099-01-01"}).status_code == 400
    assert client.post("/operazioni/prezzo-manuale", json={"simbolo": "XX0000000001", "prezzo": 0}).status_code == 422
    assert fake.quotes == []


def test_manual_quote_is_scoped_to_the_caller(client, fake):
    assert client.post("/operazioni/prezzo-manuale", json={"simbolo": "XX0000000001", "prezzo": 99}, headers=BOB).status_code == 401
    assert fake.quotes == []


# ── ladder: usual providers -> Frankfurt by ISIN (auto-priced) -> manual ─────

FRA = {"conto": "Broker CTO", "tipo": "BUY", "data": "2026-10-01", "simbolo": "XX0000000004", "quantita": 40000,
       "prezzo": 98.50, "commissioni": 5, "strumento": "BOND"}


def _checks(fake):
    return [c[2]["activities"][0] for c in fake.calls if c[1] == "/activities/import/check"]


def test_isin_found_on_frankfurt_is_auto_priced_not_manual(client, fake):
    r = client.post("/operazioni/registra", json=dict(FRA, conferma=False))
    assert r.text.startswith("ANTEPRIMA") and "XFRA" in r.text and "PREZZO MANUALE" not in r.text and fake.imported == []
    fake.calls.clear()
    r = client.post("/operazioni/registra", json=FRA)
    assert r.text.startswith("Registrata"), r.text
    a = fake.imported[0]
    assert a["exchangeMic"] == "XFRA" and a["instrumentType"] == "BOND" and "quoteMode" not in a
    assert a["unitPrice"] == 0.985 and a["amount"] == 39400.0
    assert [c.get("exchangeMic") for c in _checks(fake)] == [None, "XFRA"]
    assert "lego da solo la fonte automatica" in r.text and "imposta_fonte_prezzo" in r.text   # no quote: bound alone, says what to call


def test_after_import_a_stored_quote_is_reported(client, fake):
    fake.latest["ast-fra"] = {"close": 0.9944, "timestamp": "2026-10-02T00:00:00Z"}
    r = client.post("/operazioni/registra", json=FRA)
    assert "Prezzo automatico attivo (XFRA)" in r.text and "0,9944" in r.text and "2026-10-02" in r.text


def test_borsa_can_be_chosen_and_is_validated(client, fake):
    assert client.post("/operazioni/registra", json=dict(FRA, borsa="xetr")).text.startswith("Registrata")
    assert fake.imported[0]["exchangeMic"] == "XETR"
    assert client.post("/operazioni/registra", json=dict(FRA, borsa="Frankfurt")).status_code == 400


def test_unknown_everywhere_goes_manual_after_trying_frankfurt(client, fake):
    r = client.post("/operazioni/registra", json=dict(BOND, simbolo="XX0000000009"))
    assert r.text.startswith("Registrata") and "Prezzo manuale" in r.text
    cs = _checks(fake)
    assert [c.get("exchangeMic") for c in cs] == [None, "XFRA", None] and cs[-1]["quoteMode"] == "MANUAL"
    assert "exchangeMic" not in fake.imported[0] and fake.imported[0]["instrumentType"] == "BOND"


def test_non_isin_symbol_never_tries_frankfurt(client, fake):
    r = client.post("/operazioni/registra", json=dict(OP, simbolo="NOPE"))
    assert "NON registrata" in r.text and all("exchangeMic" not in c for c in _checks(fake))
