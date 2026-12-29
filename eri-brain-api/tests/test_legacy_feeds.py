# SPDX-License-Identifier: MPL-2.0
"""The finance and health feeds of the core API are legacy: served only while ERI_LEGACY_FEEDS says so.

Off (the default on a fresh install): 404 `feeds.legacy_off`, no upstream client built, an empty finance
layer in /v1/ask, and the pages that aggregate (/v1/today, /v1/stats) keep answering 200."""
import types

import pytest

from conftest import CALLERS, srv
from brain_api import ask, connector_guard as cg, feeds, legacy_feeds as lf

OLD_VARS = ("ERI_LEGACY_FEEDS", "WEALTHFOLIO_URL", "WEALTHFOLIO_PASSWORD", "WEALTHFOLIO_PASSWORD_FILE",
            "WEARABLES_URL", "WEARABLES_TOKEN")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in OLD_VARS:
        monkeypatch.delenv(k, raising=False)


# ── the switch itself ────────────────────────────────────────────────────────
def test_auto_is_off_without_old_variables():
    assert lf.mode({}) == "auto"
    assert not lf.enabled("finance", {}) and not lf.enabled("health", {})


def test_auto_follows_the_old_variables_of_each_feed():
    assert lf.enabled("finance", {"WEALTHFOLIO_URL": "http://wf.example.test"})
    assert not lf.enabled("health", {"WEALTHFOLIO_URL": "http://wf.example.test"})
    assert lf.enabled("health", {"WEARABLES_TOKEN": "t"})
    assert not lf.enabled("finance", {"WEARABLES_TOKEN": "t"})
    assert not lf.enabled("finance", {"WEALTHFOLIO_URL": "  "})


def test_on_off_override_the_variables():
    assert lf.enabled("finance", {"ERI_LEGACY_FEEDS": "on"}) and lf.enabled("health", {"ERI_LEGACY_FEEDS": "1"})
    assert not lf.enabled("finance", {"ERI_LEGACY_FEEDS": "off", "WEALTHFOLIO_URL": "http://x.test"})
    assert lf.mode({"ERI_LEGACY_FEEDS": "nonsense"}) == "auto"


def test_no_default_wealthfolio_url_from_a_user_name():
    from brain_api import config
    assert config.WEALTHFOLIO_URL == "" or not config.WEALTHFOLIO_URL.startswith("http://wealthfolio_")


# ── routes: off = 404 and nothing is called ─────────────────────────────────
@pytest.fixture
def boom(monkeypatch):
    seen = []

    class Boom:
        def __init__(self, *a, **k): seen.append("client")
    monkeypatch.setattr(feeds, "_wealthfolio_password_for", lambda u: "pw")
    monkeypatch.setattr(feeds, "_wearables_conf", lambda u: ("http://ow.example.test", "tok", "uid1"))
    monkeypatch.setattr(cg, "client", lambda *a, **k: (seen.append("client"), Boom())[1])
    return seen


@pytest.mark.parametrize("path", ["/v1/finance/overview", "/v1/health/wearables"])
def test_legacy_routes_answer_404_when_off(client, boom, path):
    r = client.get(path + "?user_id=alice", headers=CALLERS["oidc-alice"])
    assert r.status_code == 404
    assert r.headers.get("X-Error-Code") == "feeds.legacy_off"
    assert boom == []


def test_legacy_route_is_reached_when_on(client, boom, monkeypatch):
    monkeypatch.setenv("ERI_LEGACY_FEEDS", "on")
    client.get("/v1/finance/overview?user_id=alice", headers=CALLERS["oidc-alice"])
    assert boom                     # got as far as the upstream client


def test_about_lists_the_feeds_only_when_served(client, monkeypatch):
    eps = client.get("/v1/about", headers=CALLERS["oidc-alice"]).json()["endpoints"]
    assert "GET /v1/finance/overview" not in eps and "GET /v1/health/wearables" not in eps
    assert "GET /v1/location/current" in eps
    monkeypatch.setenv("WEARABLES_URL", "http://ow.example.test")
    eps = client.get("/v1/about", headers=CALLERS["oidc-alice"]).json()["endpoints"]
    assert "GET /v1/health/wearables" in eps and "GET /v1/finance/overview" not in eps


# ── /v1/ask, /v1/today, /v1/stats degrade cleanly ───────────────────────────
def _stub_fan_out(monkeypatch):
    launched = []

    async def spy(name, *a, **k):
        launched.append(name)
    monkeypatch.setattr(ask, "_monica_token_for", lambda u: "")
    monkeypatch.setattr(ask, "_wealthfolio_password_for", lambda u: "pw")
    monkeypatch.setattr(ask, "_collect_finance", lambda *a: spy("finance"))
    monkeypatch.setattr(ask, "_collect_rag", lambda *a: spy("rag"))
    monkeypatch.setattr(ask, "_caldav_creds_for", lambda u: ("", "", ""))
    return launched


def test_ask_has_no_finance_layer_when_off(client, monkeypatch):
    launched = _stub_fan_out(monkeypatch)
    r = client.post("/v1/ask", json={"query": "patrimonio netto", "user_id": "alice", "include_shared": False},
                    headers=CALLERS["oidc-alice"])
    assert r.status_code == 200, r.text[:200]
    assert "finance" not in launched and "rag" in launched
    assert not [x for x in r.json().get("results", []) if x.get("layer") == "finance"]


def test_ask_runs_the_finance_layer_when_on(client, monkeypatch):
    monkeypatch.setenv("WEALTHFOLIO_URL", "http://wf.example.test")
    launched = _stub_fan_out(monkeypatch)
    client.post("/v1/ask", json={"query": "patrimonio", "user_id": "alice", "include_shared": False},
                headers=CALLERS["oidc-alice"])
    assert "finance" in launched


def test_today_and_stats_answer_200_without_the_feeds(client, monkeypatch):
    import brain_api.overview as ov

    async def stats(user, scopes):          # the DB-backed aggregate is not what is under test
        return {"user_id": user}
    monkeypatch.setattr(ov, "_stats_compute", stats)
    h = CALLERS["oidc-alice"]
    assert client.get("/v1/today?user_id=alice", headers=h).status_code == 200
    assert client.get("/v1/stats?user_id=alice", headers=h).status_code == 200


# ── trigger words come from the connector, per language ──────────────────────
def test_trigger_words_are_the_connector_vocabulary():
    from brain_core.connectors import registry
    c = registry.connector("wealthfolio")
    assert c.ask_layer == "finance"
    assert set(c.ask_terms) >= {"it", "en"}
    old = {"patrimonio", "portafoglio", "soldi", "conto", "conti", "investimenti", "investimento", "finanze",
           "finanza", "risparmi", "risparmio", "borsa", "etf", "azioni", "netto", "valore", "banca", "liquidità",
           "wealthfolio", "worth", "portfolio", "spese", "spesa", "speso", "movimenti", "transazioni", "uscite",
           "entrate", "dividendi"}
    assert c.vocabulary() == old
    assert c.vocabulary(detail=True) == {"spese", "spesa", "speso", "movimenti", "transazioni", "uscite",
                                         "entrate", "dividendi", "pagato", "comprato"}


# ── FINANCE_WEALTHFOLIO_ENABLED=0 and the native finance layer ───────────────
def test_the_wrapper_switch_turns_the_finance_feed_off_whatever_the_mode():
    env = {"ERI_LEGACY_FEEDS": "on", "WEALTHFOLIO_URL": "http://wf.example.test", "FINANCE_WEALTHFOLIO_ENABLED": "0"}
    assert not lf.enabled("finance", env)
    assert lf.enabled("health", {**env, "WEARABLES_TOKEN": "t"})              # only the finance feed is concerned
    assert lf.enabled("finance", {**env, "FINANCE_WEALTHFOLIO_ENABLED": "1"})


def _brief(**kw):
    return {"configured": True, "as_of": "2026-10-12", "net": 31500.5, "accounts": [
        {"id": "a1", "name": "Main account", "value": 2000.0, "as_of": "2026-10-12"},
        {"id": "a2", "name": "Rainy day savings", "value": 5000.0}], "warnings": [], **kw}


def test_the_finance_layer_reads_eri_finance_and_never_calls_the_wrapper(monkeypatch, boom):
    monkeypatch.setattr(ask, "_assist_internal_token", lambda: "tok")
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    seen = []

    async def fake(method, path, user, **kw):
        seen.append((method, path, user, kw.get("base")))
        return _brief()
    monkeypatch.setattr(ask, "_assist_tasks", fake)
    layers = {"finance": []}
    import asyncio
    asyncio.run(ask._collect_finance("patrimonio e conto savings", layers, "alice"))
    assert seen == [("GET", "/brief", "alice", "/v1/internal/finance")]
    ids = [x["id"] for x in layers["finance"]]
    assert "finance-networth-latest" in ids and "finance-acct-a2" in ids and "finance-acct-a1" not in ids
    assert "ERI Finance" in layers["finance"][0]["text"] and boom == []          # no upstream client at all


def test_not_configured_falls_back_to_legacy_only_while_it_is_served(monkeypatch, boom):
    import asyncio
    monkeypatch.setattr(ask, "_assist_internal_token", lambda: "tok")

    async def none(*a, **k):
        return {"configured": False}
    monkeypatch.setattr(ask, "_assist_tasks", none)
    called = []

    async def legacy(*a):
        called.append("legacy")
    monkeypatch.setattr(ask, "_collect_finance_legacy", legacy)
    monkeypatch.setattr(ask, "_wealthfolio_password_for", lambda u: "pw")
    monkeypatch.setenv("WEALTHFOLIO_URL", "http://wf.example.test")
    asyncio.run(ask._collect_finance("patrimonio", {"finance": []}, "alice"))
    assert called == ["legacy"]
    called.clear()
    monkeypatch.setenv("FINANCE_WEALTHFOLIO_ENABLED", "0")
    asyncio.run(ask._collect_finance("patrimonio", {"finance": []}, "alice"))
    assert called == []
