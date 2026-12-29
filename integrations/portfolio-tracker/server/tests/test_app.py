# SPDX-License-Identifier: MPL-2.0
import base64
import hashlib
import json
import time
import uuid

import pytest
from conftest import ALICE, BOB, WF_URL, bundle

from finance_agent import app as appmod

OP = {"conto": "Broker PEA", "tipo": "BUY", "data": "2026-10-01", "simbolo": "WRLD", "quantita": 10,
      "prezzo": 120.5, "commissioni": 2}


# ── identity and credentials ─────────────────────────────────────────────────

def test_unsigned_identity_refused_without_jwks(client, monkeypatch):
    # Without FINANCE_BROKER_JWKS set, unsigned headers should be refused (503)
    # unless FINANCE_ALLOW_UNSIGNED_IDENTITY is explicitly enabled (for local development).
    monkeypatch.delenv("FINANCE_BROKER_JWKS", raising=False)
    monkeypatch.delenv("FINANCE_ALLOW_UNSIGNED_IDENTITY", raising=False)
    appmod.reset_caches()

    # Without the opt-in, should refuse with 503
    assert client.get("/conti", headers=ALICE).status_code == 503

    # With the opt-in enabled, should NOT refuse
    monkeypatch.setenv("FINANCE_ALLOW_UNSIGNED_IDENTITY", "1")
    appmod.reset_caches()
    assert client.get("/conti", headers=ALICE).status_code != 503


def test_health_and_openapi_need_no_identity(client):
    assert client.get("/health", headers={"X-Brain-User": ""}).status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_every_operation_needs_a_person(client):
    r = client.get("/flussi/mensile", headers={"X-Brain-User": ""})
    assert r.status_code == 401
    r = client.get("/scenari/pac?mensile=1&anni=1&rendimento=1", headers={"X-Brain-User": "Not Valid!"})
    assert r.status_code == 401


def test_service_key(client, monkeypatch):
    monkeypatch.setenv("FINANCE_API_KEY", "k3y")
    assert client.get("/patrimonio").status_code == 401
    assert client.get("/patrimonio", headers={"Authorization": "Bearer k3y"}).status_code == 200


def test_wealthfolio_comes_from_the_callers_connector(client, fake):
    r = client.get("/patrimonio")
    assert r.status_code == 200, r.text
    assert "229.000 €" in r.text and "Mortgage" in r.text and "valutazione vecchia" in r.text
    login = [c for c in fake.calls if c[1] == "/auth/login"]
    assert login and login[0][2] == {"password": "pw-alice"}
    # the session cookie is reused: a second call does not log in again
    client.get("/conti")
    assert len([c for c in fake.calls if c[1] == "/auth/login"]) == 1


def test_person_without_connector_gets_a_clear_refusal(client, fake):
    r = client.get("/patrimonio", headers=BOB)
    assert r.status_code == 401 and "Wealthfolio non collegato per bob" in r.json()["detail"]
    assert fake.calls == []


def test_env_fallback_only_for_the_primary_user(client, fake, monkeypatch):
    monkeypatch.setenv("FINANCE_PRIMARY_USER", "alice")
    monkeypatch.setenv("WEALTHFOLIO_PASSWORD", "pw-alice")
    assert client.get("/conti", headers={"X-Brain-User": "alice", "X-Brain-Connectors": ""}).status_code == 200
    r = client.get("/conti", headers=BOB)
    assert r.status_code == 401


def test_connector_url_must_be_allowed(client, fake):
    h = {"X-Brain-User": "alice",
         "X-Brain-Connectors": bundle({"wealthfolio": {"url": "http://evil.example", "password": "pw-alice"}})}
    r = client.get("/patrimonio", headers=h)
    assert r.status_code == 400 and fake.calls == []


def test_wrong_password_is_reported_not_leaked(client):
    h = {"X-Brain-User": "alice", "X-Brain-Connectors": bundle({"wealthfolio": {"url": WF_URL, "password": "nope"}})}
    r = client.get("/patrimonio", headers=h)
    assert r.status_code == 401 and "nope" not in r.text


def test_signed_broker_identity(client, monkeypatch):
    crypto = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives import serialization
    priv = crypto.Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    monkeypatch.setenv("FINANCE_BROKER_JWKS", json.dumps(
        {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": b64(pub), "kid": "k1"}]}))
    monkeypatch.setenv("FINANCE_BROKER_AUDIENCE", "http://finance-agent:8000")
    appmod.reset_caches()
    bnd = ALICE["X-Brain-Connectors"]

    def token(sub="alice", aud="http://finance-agent:8000", cred=None):
        now = int(time.time())
        claims = {"iss": "second-brain", "sub": sub, "aud": aud, "iat": now, "exp": now + 120,
                  "jti": uuid.uuid4().hex, "conns": ["wealthfolio"],
                  "cred": cred or b64(hashlib.sha256(bnd.encode()).digest())}
        head = {"alg": "EdDSA", "typ": "sb-broker+jwt", "kid": "k1"}
        seg = b64(json.dumps(head).encode()) + "." + b64(json.dumps(claims).encode())
        return seg + "." + b64(priv.sign(seg.encode()))

    ok = dict(ALICE, **{"X-Brain-Identity": token()})
    assert client.get("/conti", headers=ok).status_code == 200
    assert client.get("/conti").status_code == 401                         # unsigned: refused
    bad_aud = dict(ALICE, **{"X-Brain-Identity": token(aud="http://other:8000")})
    assert client.get("/conti", headers=bad_aud).status_code == 401
    spoof = dict(ALICE, **{"X-Brain-Identity": token(), "X-Brain-User": "bob"})
    assert client.get("/conti", headers=spoof).status_code == 401
    swapped = dict(ok, **{"X-Brain-Connectors": bundle({"wealthfolio": {"url": WF_URL, "password": "x"}})})
    assert client.get("/conti", headers=swapped).status_code == 401


def test_identity_token_is_good_for_one_request(client, monkeypatch):
    """V3-H2: the broker's `jti` is one-time. A captured X-Brain-Identity (it
    travels in clear on the Docker network) cannot be replayed within its TTL."""
    crypto = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives import serialization
    priv = crypto.Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    monkeypatch.setenv("FINANCE_BROKER_JWKS", json.dumps(
        {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": b64(pub), "kid": "k1"}]}))
    monkeypatch.setenv("FINANCE_BROKER_AUDIENCE", "http://finance-agent:8000")
    appmod.reset_caches()
    bnd = ALICE["X-Brain-Connectors"]

    def token():
        now = int(time.time())
        claims = {"iss": "second-brain", "sub": "alice", "aud": "http://finance-agent:8000", "iat": now,
                  "exp": now + 120, "jti": uuid.uuid4().hex, "conns": ["wealthfolio"],
                  "cred": b64(hashlib.sha256(bnd.encode()).digest())}
        head = {"alg": "EdDSA", "typ": "sb-broker+jwt", "kid": "k1"}
        seg = b64(json.dumps(head).encode()) + "." + b64(json.dumps(claims).encode())
        return seg + "." + b64(priv.sign(seg.encode()))

    h = dict(ALICE, **{"X-Brain-Identity": token()})
    assert client.get("/conti", headers=h).status_code == 200
    r = client.get("/conti", headers=h)                           # the same token again
    assert r.status_code == 401 and "replay" in r.json()["detail"]
    for _ in range(3):                                            # fresh tokens, as brain-assist mints per call
        assert client.get("/conti", headers=dict(ALICE, **{"X-Brain-Identity": token()})).status_code == 200
    appmod.reset_caches()


# ── portfolio tools ──────────────────────────────────────────────────────────

def test_positions_concentration_and_stale_prices(client):
    r = client.get("/portafoglio/posizioni")
    assert r.status_code == 200, r.text
    t = r.text
    assert "WRLD" in t and "LUX" in t and "TECH" in t
    assert "3 posizioni" in t and "Prezzi non aggiornati" in t
    assert "prima posizione 60,0%" in t


def test_allocation_has_currencies_and_wrappers(client):
    t = client.get("/portafoglio/allocazione").text
    assert "North America" in t and "**Valute**" in t and "USD" in t
    assert "PEA" in t and "CTO / conto titoli" in t
    assert client.get("/portafoglio/allocazione?dimensione=boh").status_code == 400


def test_returns_use_wealthfolio_then_xirr(client):
    t = client.get("/portafoglio/rendimento").text
    pea = next(line for line in t.splitlines() if line.startswith("| Broker PEA"))
    assert "+7,0%" in pea and "+6,5%" in pea and "Wealthfolio" in pea
    cto = next(line for line in t.splitlines() if line.startswith("| Broker CTO"))
    assert "XIRR" in cto
    assert "valuation history is incomplete" in t


def test_income_costs_goals_activities(client):
    assert "120,00 €" in client.get("/portafoglio/redditi?anni=3").text
    c = client.get("/portafoglio/costi?anni=3").text
    assert "12,00 €" in c and "TER" in c
    assert "Emergency fund" in client.get("/obiettivi").text
    t = client.get("/operazioni?tipo=BUY").text
    assert "WRLD" in t and "DEPOSIT" not in t
    h = client.get("/patrimonio/storico?dal=2026-01-01&passo=trimestre").text
    assert "2026-T1" in h and "Crescita" not in h


# ── the one write: one call, dry run, refusals ───────────────────────────

def test_register_dry_run_writes_nothing(client, fake):
    r = client.post("/operazioni/registra", json=dict(OP, conferma=False))
    assert r.status_code == 200 and r.text.startswith("ANTEPRIMA")
    assert "Acquisto di 10 WRLD" in r.text and fake.imported == []
    assert not any(c[1] == "/activities/import" for c in fake.calls)


def test_register_in_one_call(client, fake):
    r = client.post("/operazioni/registra", json=OP)
    assert r.status_code == 200 and r.text.startswith("Registrata"), r.text
    (act,) = fake.imported
    assert act["accountId"] == "a-pea" and act["activityType"] == "BUY" and act["quantity"] == 10
    assert act["amount"] == 1205.0 and act["fee"] == 2 and act["currency"] == "EUR"


def test_register_refusals(client, fake):
    r = client.post("/operazioni/registra", json=dict(OP, simbolo="NOPE"))
    assert "NON registrata" in r.text and fake.imported == []
    dup = {"conto": "Broker PEA", "tipo": "DEPOSIT", "data": "2024-01-02", "importo": 15000}
    assert "DOPPIONE" in client.post("/operazioni/registra", json=dup).text and fake.imported == []
    assert client.post("/operazioni/registra", json=dict(OP, data="2099-01-01")).status_code == 400
    assert client.post("/operazioni/registra", json=dict(OP, tipo="SHORT")).status_code == 400
    assert client.post("/operazioni/registra", json=dict(OP, conto="nessuno")).status_code == 400
    assert client.post("/operazioni/registra", json={k: v for k, v in OP.items() if k != "prezzo"}).status_code == 400
    assert client.post("/operazioni/registra", json=OP, headers=BOB).status_code == 401


# ── cash flow: scoping ───────────────────────────────────────────────────────

def test_cash_flow_is_scoped_to_the_callers_accounts(client, source):
    r = client.get("/flussi/movimenti?testo=SECRET&dal=2025-01")
    assert r.status_code == 200 and "Nessun movimento" in r.text
    asked = [a for a in source.asked if a[0] == "transactions"]
    assert set(asked[-1][1]) == {"acc-alice", "acc-card", "acc-joint"}       # never acc-bob
    r = client.get("/flussi/movimenti?testo=SECRET&dal=2025-01", headers=BOB)
    assert "SECRET" in r.text
    assert set([a for a in source.asked if a[0] == "transactions"][-1][1]) == {"acc-bob", "acc-joint"}


def test_unknown_person_sees_nothing(client, source):
    r = client.get("/flussi/mensile", headers={"X-Brain-User": "mallory"})
    assert r.status_code == 403 and source.asked == []


def test_monthly_cash_flow(client):
    r = client.get("/flussi/mensile?dal=2026-01&al=2026-09")
    assert r.status_code == 200, r.text
    t = r.text
    assert "| 2026-01 | 3.000 €" in t and "Media sui 9 mesi completi" in t
    assert "doppioni" in t and "giroconti" in t
    personal = client.get("/flussi/mensile?dal=2026-01&al=2026-01&ambito=personale").text
    joint = client.get("/flussi/mensile?dal=2026-01&al=2026-01&ambito=cointestato").text
    assert "| 2026-01 | 0 € | 95 €" in joint and "| 2026-01 | 3.000 €" in personal
    assert client.get("/flussi/mensile?ambito=tutto").status_code == 400
    assert client.get("/flussi/mensile?dal=2026-13").status_code == 400


def test_categories_merchants_recurring_anomalies(client):
    c = client.get("/flussi/categorie?dal=2026-07&al=2026-09").text
    assert "Mutuo e prestiti" in c and "Shopping" in c
    m = client.get("/flussi/esercenti").text
    assert "MONOPRIX" in m
    assert "ACME CORP" in client.get("/flussi/esercenti?entrate=true").text
    r = client.get("/flussi/ricorrenti").text
    assert "NETFLIX INTERNATIONAL" in r and "mensile" in r and "comune" in r
    a = client.get("/flussi/anomalie?giorni=60").text
    assert "DARTY" in a and "MONOPRIX" not in a


def test_bank_accounts_freshness(client):
    t = client.get("/flussi/conti").text
    assert "Alice Conto" in t and "Conto Comune" in t and "Bob Conto" not in t
    assert "cointestato" in t


def test_emergency_fund_uses_spending_and_wealthfolio_cash(client):
    t = client.get("/scenari/fondo-emergenza").text
    assert "9.000 €" in t and "mesi" in t
    t = client.get("/scenari/fondo-emergenza?liquidita=1000", headers=BOB).text
    assert "1.000 €" in t


def test_scenarios(client):
    t = client.get("/scenari/pac?mensile=500&anni=20&rendimento=6&costi=0.2&inflazione=2").text
    assert "| 20 |" in t and "costi 0,20%" in t
    assert "anni" in client.get("/scenari/fire?patrimonio=100000&risparmio_annuo=20000&spesa_annua=30000").text
    t = client.get("/scenari/ribilanciamento?target=Equity=60,Cash=40").text
    assert "Wealthfolio" in t and "Equity" in t
    assert client.get("/scenari/ribilanciamento?target=60").status_code == 400
    assert client.get("/scenari/ribilanciamento?target=Equity=60", headers=BOB).status_code == 400
    assert client.get("/scenari/ribilanciamento?target=Equity=60&attuale=Equity=10,Cash=5",
                      headers=BOB).status_code == 200


def test_scenario_notes_are_generic_unless_the_install_sets_its_own(client, monkeypatch):
    fire = "/scenari/fire?patrimonio=100000&risparmio_annuo=20000&spesa_annua=30000"
    assert "country of residence" in client.get(fire).text
    assert "tax-advantaged wrappers" in client.get("/scenari/ribilanciamento?target=Equity=60,Cash=40").text
    monkeypatch.setenv("FINANCE_FIRE_NOTE", "Nota locale FIRE.")
    monkeypatch.setenv("FINANCE_REBALANCE_NOTE", "Nota locale ribilanciamento.")
    assert client.get(fire).text.endswith("Nota locale FIRE.")
    assert client.get("/scenari/ribilanciamento?target=Equity=60,Cash=40").text.endswith("Nota locale ribilanciamento.")


# ── the OpenAPI document as ERI reads it ─────────────────────────────────────

def test_openapi_shape():
    doc = appmod.lean_openapi()
    assert doc["x-second-brain"] == {"connectors": ["wealthfolio"]}
    ops = {op["operationId"]: (m, op) for p in doc["paths"].values() for m, op in p.items()}
    posts = {k for k, (m, _) in ops.items() if m == "post"}
    assert posts == {"registra_operazione", "aggiorna_prezzo_manuale", "modifica_operazione", "elimina_operazione", "imposta_fonte_prezzo", "riclassifica_trasferimento"}   # the only writes → approval in ERI
    optional = {k for k, (_, op) in ops.items() if op.get("x-second-brain") == {"connector": "optional"}}
    wf = {"patrimonio", "storico_patrimonio", "conti", "posizioni", "allocazione", "rendimento",
          "redditi_da_investimenti", "costi_e_commissioni", "obiettivi", "cerca_operazioni", "registra_operazione", "aggiorna_prezzo_manuale", "modifica_operazione",
          "elimina_operazione", "cerca_uscita_collegata", "imposta_fonte_prezzo", "controlla_cassa", "riclassifica_trasferimento", "cerca_trasferimenti_mancanti",
          # market/advisory tools that read the caller's holdings (finance_agent/market/api.py)
          "risk_metrics", "portfolio_stress", "benchmark_comparison", "dividend_calendar", "earnings_calendar",
          "news_for_holdings"}
    from finance_agent.native import legacy_ops
    # the ten reads that have a native twin (answered without the wrapper when its source is off) stay callable without the connector
    assert optional == (set(ops) - wf) | set(legacy_ops.NATIVE_TWINS)
    assert "title" not in json.dumps(doc["paths"])
