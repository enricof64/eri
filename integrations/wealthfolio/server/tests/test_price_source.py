# SPDX-License-Identifier: AGPL-3.0-only
"""imposta_fonte_prezzo: binding an instrument to a Wealthfolio custom price provider (SPEC §873).

Mocked transport only: the call sequence mirrors what was verified on a throwaway Wealthfolio 3.13.1 (2026-12-11); the real
portfolio is never touched. Figures are invented.
"""
from conftest import BOB

from test_manual_bonds import FRA


def quote(code, close, day="2026-10-12", qid=None):
    return {"id": qid or f"q-{code}-{day}", "assetId": "x", "dataSource": f"CUSTOM_SCRAPER:{code}", "timestamp": f"{day}T00:00:00Z",
            "close": close}


def seed_bond(fake, mkt_value=39770.0, qty=40000):
    fake.holdings.append({"id": "hb", "accountId": "a-cto", "holdingType": "security", "quantity": qty,
                          "instrument": {"symbol": "XX0000000004", "name": "Bond", "currency": "EUR"},
                          "marketValue": {"local": mkt_value, "base": mkt_value}, "localCurrency": "EUR"})


def calls(fake, method, prefix):
    return [c for c in fake.calls if c[0] == method and c[1].startswith(prefix)]


def test_auto_picks_frac_for_a_bond_and_binds(client, fake, backend):
    fake.fetch[("ast-fra", "bf-isin-frac")] = quote("bf-isin-frac", 0.9943)
    seed_bond(fake, 39772.0)
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "xx0000000004"})
    assert r.text.startswith("Fatto"), r.text
    aid, put = fake.profile_puts[0]
    assert aid == "ast-fra" and put["providerConfig"] == {"preferred_provider": "CUSTOM_SCRAPER", "custom_provider_code": "bf-isin-frac"}
    for k in ("kind", "isActive", "instrumentSymbol", "instrumentKey", "exchangeName", "createdAt", "updatedAt",
              "valuationMarketPrice", "valuationMarketCurrency"):
        assert k not in put
    assert fake.synced == ["ast-fra"]
    if backend == "rest":
        assert calls(fake, "POST", "/market-data/sync")[0][2] == {"assetIds": ["ast-fra"], "refetchAll": True}
    assert "0,9943" in r.text and "39.772" in r.text and "ATTENZIONE" not in r.text


def test_funds_use_bf_isin(client, fake):
    fake.assets.append({"id": "ast-fund", "kind": "INVESTMENT", "displayCode": "XX0000000007", "instrumentSymbol": "XX0000000007",
                        "quoteMode": "MARKET", "quoteCcy": "EUR", "instrumentType": "EQUITY"})
    fake.fetch[("ast-fund", "bf-isin")] = quote("bf-isin", 11.47)
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000007"})
    assert r.text.startswith("Fatto") and fake.profile_puts[0][1]["providerConfig"]["custom_provider_code"] == "bf-isin"


def test_dry_run_writes_nothing(client, fake):
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004", "conferma": False})
    assert r.text.startswith("ANTEPRIMA") and "bf-isin-frac" in r.text
    assert not [c for c in fake.calls if c[0] in ("PUT", "DELETE") or c[1] == "/market-data/sync"]


def test_refuses_when_the_provider_is_missing_and_says_how(client, fake):
    fake.providers = [{"code": "bf-isin"}]
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004"})
    assert r.text.startswith("NON impostata") and "bf-isin-frac" in r.text and "install_providers.py" in r.text
    assert fake.profile_puts == [] and fake.synced == []


def test_unknown_instrument_and_bad_fonte_and_scope(client, fake):
    assert "non trovato" in client.post("/operazioni/fonte-prezzo", json={"simbolo": "ZZZ"}).text
    assert client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004", "fonte": "yahoo"}).status_code == 400
    assert client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004"}, headers=BOB).status_code == 401
    assert fake.profile_puts == []


def test_non_isin_symbol_without_isin_is_refused(client, fake):
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "WRLD"})
    assert r.text.startswith("NON impostata") and "ISIN" in r.text and fake.profile_puts == []


def test_stale_quote_of_another_source_today_is_deleted_before_sync(client, fake):
    fake.history["ast-fra"] = [{"id": "old-today", "dataSource": "BOERSE_FRANKFURT", "timestamp": "2026-10-12T00:00:00Z", "close": 99.0},
                               {"id": "old-week", "dataSource": "BOERSE_FRANKFURT", "timestamp": "2026-10-05T00:00:00Z", "close": 98.0}]
    fake.fetch[("ast-fra", "bf-isin-frac")] = quote("bf-isin-frac", 0.99)
    client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004"})
    assert fake.deleted_quotes == ["old-today"]            # only the one that blocks today's sync; history is kept


def test_manual_asset_goes_back_to_market_mode_first(client, fake, backend):
    fake.fetch[("ast-bond", "bf-isin-frac")] = quote("bf-isin-frac", 0.985)
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000001"})
    assert r.text.startswith("Fatto") and fake.mode_puts == [("ast-bond", {"quoteMode": "MARKET"})]
    if backend == "rest":
        order = [c[1] for c in fake.calls if c[0] == "PUT"]
        assert order.index("/assets/pricing-mode/ast-bond") < order.index("/assets/profile/ast-bond")


def test_manual_choice_sets_manual_mode_only(client, fake):
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004", "fonte": "manuale"})
    assert r.text.startswith("Fatto") and fake.mode_puts == [("ast-fra", {"quoteMode": "MANUAL"})] and fake.profile_puts == []


def test_no_quote_yet_is_said_honestly(client, fake, backend):
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004"})
    assert "nessuna quotazione" in r.text
    if backend == "rest":                  # REST binds anyway and finds out after the sync
        assert fake.synced == ["ast-fra"] and fake.profile_puts
    else:                                  # native: the provider is asked first and NOTHING is saved when it has no quote
        assert "nulla" in r.text.lower() and fake.profile_puts == [] and fake.synced == []


def test_loud_warning_when_the_bond_is_100x_too_high(client, fake):
    fake.fetch[("ast-fra", "bf-isin")] = quote("bf-isin", 99.43)
    seed_bond(fake, 3977200.0)                      # nominal 40.000 x 99,43: what a % quote on a nominal quantity does
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004", "fonte": "bf-isin"})
    assert "100 VOLTE TROPPO ALTO" in r.text and "bf-isin-frac" in r.text


def test_loud_warning_when_the_bond_is_100x_too_low(client, fake):
    fake.fetch[("ast-fra", "bf-isin-frac")] = quote("bf-isin-frac", 0.0099)
    r = client.post("/operazioni/fonte-prezzo", json={"simbolo": "XX0000000004"})
    assert "100 VOLTE TROPPO BASSO" in r.text


# ── registra_operazione ──────────────────────────────────────────────────────

def test_registra_binds_alone_when_no_price_arrived_and_says_what_to_call_if_none_comes(client, fake, backend):
    r = client.post("/operazioni/registra", json=FRA)
    assert r.text.startswith("Registrata") and "imposta_fonte_prezzo" in r.text and "NON usare aggiorna_prezzo_manuale" in r.text
    if backend == "rest":
        assert fake.profile_puts[0][1]["providerConfig"]["custom_provider_code"] == "bf-isin-frac"
    else:                                  # the activity IS recorded; the provider has no quote yet, so Wealthfolio binds nothing
        assert len(fake.imported) == 1 and fake.profile_puts == []


def test_registra_with_fonte_prezzo_binds_in_the_same_write(client, fake):
    fake.fetch[("ast-fra", "bf-isin-frac")] = quote("bf-isin-frac", 0.9944)
    r = client.post("/operazioni/registra", json=dict(FRA, fonte_prezzo="auto"))
    assert r.text.startswith("Registrata") and "legato alla fonte «bf-isin-frac»" in r.text and "0,9944" in r.text
    assert len(fake.imported) == 1 and fake.profile_puts[0][1]["providerConfig"]["custom_provider_code"] == "bf-isin-frac"


def test_registra_preview_announces_the_binding_and_writes_nothing(client, fake):
    r = client.post("/operazioni/registra", json=dict(FRA, fonte_prezzo="auto", conferma=False))
    assert r.text.startswith("ANTEPRIMA") and "bf-isin-frac" in r.text
    assert fake.imported == [] and fake.profile_puts == []


def test_registra_preview_warns_when_the_provider_is_missing(client, fake):
    fake.providers = []
    r = client.post("/operazioni/registra", json=dict(FRA, fonte_prezzo="auto", conferma=False))
    assert "non esiste" in r.text and "install_providers.py" in r.text


def test_registra_binding_failure_never_undoes_the_recorded_activity(client, fake):
    fake.providers = []
    r = client.post("/operazioni/registra", json=dict(FRA, fonte_prezzo="auto"))
    assert r.text.startswith("Registrata") and "NON impostata" in r.text and len(fake.imported) == 1


def test_registra_fonte_prezzo_is_validated_and_ignored_for_non_positions(client, fake):
    assert client.post("/operazioni/registra", json=dict(FRA, fonte_prezzo="manuale")).status_code == 400
    assert client.post("/operazioni/registra", json=dict(FRA, fonte_prezzo="yahoo")).status_code == 400
    from test_app import OP
    r = client.post("/operazioni/registra", json=dict(OP, fonte_prezzo="auto"))
    assert r.text.startswith("Registrata") and fake.profile_puts == []


# ── SPEC §874: the incident of 2026-12-11, the first rung accepts the ISIN so nothing used to bind ──────────────────────

ISIN2 = "XX0000000008"
FIRST_RUNG = dict(FRA, simbolo=ISIN2, tipo="TRANSFER_IN")


def first_rung_fake(fake):
    fake.known_symbols.add(ISIN2)                      # Wealthfolio accepts the ISIN as sent: rung 1 passes, no exchange, no manual
    fake.assets.append({"id": "ast-known", "kind": "INVESTMENT", "displayCode": ISIN2, "instrumentSymbol": ISIN2,
                        "quoteMode": "MARKET", "quoteCcy": "EUR", "instrumentType": "BOND"})
    seed = {"id": "hk", "accountId": "a-cto", "holdingType": "security", "quantity": 40000,
            "instrument": {"symbol": ISIN2, "name": "Bond", "currency": "EUR"},
            "marketValue": {"local": 39772.0, "base": 39772.0}, "localCurrency": "EUR"}
    fake.holdings.append(seed)


def test_first_rung_import_without_quote_binds_alone_in_the_same_write(client, fake):
    first_rung_fake(fake)
    fake.fetch[("ast-known", "bf-isin-frac")] = quote("bf-isin-frac", 0.9943)
    r = client.post("/operazioni/registra", json=FIRST_RUNG)
    assert r.text.startswith("Registrata"), r.text
    assert [c.get("exchangeMic") for c in [a for a in fake.imported]] == [None]          # really the first rung
    aid, put = fake.profile_puts[0]
    assert aid == "ast-known" and put["providerConfig"]["custom_provider_code"] == "bf-isin-frac"
    assert "legato alla fonte «bf-isin-frac»" in r.text and "0,9943" in r.text and "39.772" in r.text and "ATTENZIONE" not in r.text
    assert "aggiorna_prezzo_manuale" not in r.text.replace("NON usare aggiorna_prezzo_manuale", "")


def test_first_rung_with_a_quote_already_there_is_left_alone(client, fake):
    first_rung_fake(fake)
    fake.latest["ast-known"] = {"close": 0.99, "timestamp": "2026-10-02T00:00:00Z"}
    r = client.post("/operazioni/registra", json=FIRST_RUNG)
    assert "Prezzo automatico attivo" in r.text and fake.profile_puts == []


def test_first_rung_quote_arriving_with_the_sync_is_left_alone(client, fake, monkeypatch):
    from finance_agent import wealthfolio as wfmod
    first_rung_fake(fake)
    orig = wfmod.Wealthfolio.sync_asset

    async def sync(self, asset_id):
        await orig(self, asset_id)
        fake.latest[asset_id] = {"close": 0.99, "timestamp": "2026-10-02T00:00:00Z"}
    monkeypatch.setattr(wfmod.Wealthfolio, "sync_asset", sync)
    r = client.post("/operazioni/registra", json=FIRST_RUNG)
    assert "Prezzo automatico attivo" in r.text and fake.profile_puts == [] and fake.synced == ["ast-known"]


def test_first_rung_unpriceable_says_exactly_what_to_call(client, fake):
    first_rung_fake(fake)
    r = client.post("/operazioni/registra", json=FIRST_RUNG)                        # the provider delivers nothing
    assert r.text.startswith("Registrata") and f"imposta_fonte_prezzo (simbolo {ISIN2}, fonte auto)" in r.text
    fake.providers = []
    fake.calls.clear()
    fake.imported.clear()
    r = client.post("/operazioni/registra", json=dict(FIRST_RUNG, data="2026-10-02"))
    assert "NON impostata" in r.text and "install_providers.py" in r.text and "imposta_fonte_prezzo" in r.text and len(fake.imported) == 1


def test_fonte_nessuna_never_binds_and_manual_quotazione_is_respected(client, fake):
    first_rung_fake(fake)
    r = client.post("/operazioni/registra", json=dict(FIRST_RUNG, fonte_prezzo="nessuna"))
    assert r.text.startswith("Registrata") and fake.profile_puts == [] and fake.synced == []
    r = client.post("/operazioni/registra", json=dict(FIRST_RUNG, data="2026-10-03", quotazione="manuale"))
    assert r.text.startswith("Registrata") and fake.profile_puts == []


def test_first_rung_preview_announces_the_automatic_binding(client, fake):
    first_rung_fake(fake)
    r = client.post("/operazioni/registra", json=dict(FIRST_RUNG, conferma=False))
    assert r.text.startswith("ANTEPRIMA") and "bf-isin-frac" in r.text and "se nessun prezzo arriva" in r.text
    assert fake.imported == [] and fake.profile_puts == [] and fake.synced == []
    fake.providers = []
    r = client.post("/operazioni/registra", json=dict(FIRST_RUNG, conferma=False))
    assert "non esiste" in r.text and "install_providers.py" in r.text
    r = client.post("/operazioni/registra", json=dict(FIRST_RUNG, conferma=False, fonte_prezzo="nessuna"))
    assert "nessuna fonte di prezzo verrà collegata" in r.text


def test_quote_and_positions_are_unaffected(client, fake):
    first_rung_fake(fake)
    client.post("/operazioni/registra", json=dict(FIRST_RUNG, fonte_prezzo="nessuna"))
    assert client.get("/portafoglio/posizioni").status_code == 200 and fake.profile_puts == []
