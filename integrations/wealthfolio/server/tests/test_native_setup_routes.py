# SPDX-License-Identifier: MPL-2.0
"""SPEC §937: the setup checklist and the per-person data source. People, banks and secrets are invented canaries."""
import asyncio
import json
import os
import stat

import pytest
from native_fixtures import CAROL, seed

from finance_agent import scopes
from finance_agent.native import person_setting, providers
from finance_agent.native.budget import MemoryLedger
from finance_agent.native.model import Institution
from finance_agent.native.person_setting import MemorySettingStore
from finance_agent.native.providers import BankFeedProvider, ProviderError
from finance_agent.native.store import MemoryStore

P = "/app/view/v1/native"
from conftest import WF_URL, bundle  # noqa: E402

WRAP = {"X-Brain-User": "carol", "X-Brain-Connectors": bundle({"wealthfolio": {"url": WF_URL, "password": "pw"}})}
CANARY = "CANARY-8f31c0de"


def run(c):
    return asyncio.run(c)


class Fake(BankFeedProvider):
    id = "fake"
    calls = 0
    fail = False

    async def institutions(self, country):
        Fake.calls += 1
        if Fake.fail:
            raise ProviderError("the bank list is not available")
        return [Institution(id="XX:Example Bank", name="Example Bank", country=country, provider="fake")]

    async def start_consent(self, *a, **k):
        raise NotImplementedError

    async def complete_consent(self, *a, **k):
        raise NotImplementedError

    async def balances(self, *a, **k):
        return []

    async def transactions(self, *a, **k):
        return []


@pytest.fixture
def w(client, monkeypatch, tmp_path):
    from finance_agent import app as appmod
    person_setting.reset_cache()
    Fake.calls, Fake.fail = 0, False
    store = run(seed(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps({}))
    for k in ("FINANCE_NATIVE_USERS", "FINANCE_LEGACY_FEED", "FINANCE_BANK_PROVIDER", "FINANCE_HISTORY_BOUNDARIES_FILE"):
        monkeypatch.delenv(k, raising=False)
    appmod.app.state.native_store = store
    appmod.app.state.setting_store = MemorySettingStore()
    appmod.app.state.call_ledger = MemoryLedger()
    appmod.app.state.bank_providers = {"fake": Fake}
    yield client, store, appmod.app.state.setting_store, tmp_path, monkeypatch
    for k in ("native_store", "setting_store", "call_ledger", "bank_providers"):
        setattr(appmod.app.state, k, None)
    person_setting.reset_cache()
    scopes.bind({})


def walk(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)
    else:
        yield o


def test_source_bootstrap_then_a_stored_choice_wins_and_switches_back(w):
    c, store, ss, _, mp = w
    # carol has no Wealthfolio: bootstrap says native. Her wrapper switch is refused: nothing to switch to.
    v = c.get(P + "/source", headers=CAROL).json()
    assert v["current"] == "native" and v["stored"] is False and v["state"] == "bootstrap"
    assert v["can_switch"]["wrapper"]["ok"] is False and not ss.rows
    r = c.post(P + "/source", headers=CAROL, json={"source": "wrapper"})
    assert r.status_code == 409 and "switch_not_ready" in r.json()["detail"] and not ss.rows
    mp.setenv("FINANCE_NATIVE_USERS", "*")                                              # with a wrapper too, the bootstrap says native
    # with a wrapper she may flip; the row remembers where she came from; the native data is untouched
    n_before = len(run(store.accounts("carol")))
    r = c.post(P + "/source", headers=WRAP, json={"source": "wrapper"})
    assert r.status_code == 200 and r.json()["changed"] is True and r.json()["current"] == "wrapper"
    assert ss.rows["carol"]["previous_source"] == "native" and len(run(store.accounts("carol"))) == n_before
    person_setting.reset_cache()
    assert c.get("/app/view/v1/status", headers=WRAP).json()["mode"] == "wrapper"
    # idempotent, and the same call switches back
    assert c.post(P + "/source", headers=WRAP, json={"source": "wrapper"}).json()["changed"] is False
    back = c.post(P + "/source", headers=WRAP, json={"source": "native"})
    assert back.status_code == 200 and back.json()["current"] == "native" and ss.rows["carol"]["previous_source"] == "wrapper"
    person_setting.reset_cache()
    assert c.get("/app/view/v1/status", headers=WRAP).json()["mode"] == "native"


def test_a_stored_choice_beats_the_env_variable_and_native_needs_an_account(w):
    c, store, ss, _, mp = w
    mp.setenv("FINANCE_NATIVE_USERS", "*")
    assert c.get(P + "/source", headers=WRAP).json()["current"] == "native"          # bootstrap: listed
    assert c.post(P + "/source", headers=WRAP, json={"source": "wrapper"}).status_code == 200
    person_setting.reset_cache()
    assert c.get(P + "/source", headers=WRAP).json()["current"] == "wrapper"          # the variable no longer decides
    # a person with no native account cannot be switched to native
    run(store.save_account(next(a for a in run(store.accounts("carol")))))             # keep the store as is
    mp.setenv("FINANCE_NATIVE_USERS", "")
    r = c.post(P + "/source", headers={"X-Brain-User": "erin", "X-Brain-Connectors": WRAP["X-Brain-Connectors"]}, json={"source": "native"})
    assert r.status_code == 409 and "no native account" in r.json()["detail"] and "erin" not in ss.rows


def test_the_flag_off_means_wrapper_and_the_routes_are_not_there(w):
    c, _, ss, _, mp = w
    mp.delenv("FINANCE_NATIVE_ENABLED")
    assert c.post(P + "/source", headers=CAROL, json={"source": "native"}).status_code == 409
    assert not ss.rows
    from finance_agent.native import wiring
    assert wiring.mode_for("carol", False) == "wrapper"


def test_source_body_is_closed_and_the_identity_is_never_a_parameter(w):
    c, _, ss, _, _ = w
    assert c.post(P + "/source", headers=WRAP, json={"source": "native", "person": "bob"}).status_code == 422
    assert c.post(P + "/source", headers=WRAP, json={"source": "both"}).status_code == 422
    assert not ss.rows


def test_a_store_that_is_down_never_changes_the_answer_and_a_failed_write_keeps_the_old_source(w):
    c, _, ss, _, mp = w
    mp.setenv("FINANCE_NATIVE_USERS", "*")
    assert c.post(P + "/source", headers=WRAP, json={"source": "wrapper"}).status_code == 200
    person_setting.reset_cache()
    ss.down = True
    person_setting.reset_cache()
    assert c.get(P + "/source", headers=WRAP).json()["current"] == "native"            # bootstrap while the setting store is down
    r = c.post(P + "/source", headers=WRAP, json={"source": "wrapper"})
    assert r.status_code == 502 and "old source is still active" in r.json()["detail"]
    assert ss.rows["carol"]["source"] == "wrapper"


def test_setup_summary_for_a_person_has_no_host_detail(w):
    c, *_ = w
    d = c.get(P + "/setup", headers=CAROL).json()
    assert d["native_enabled"] and d["store_reachable"] and d["accounts"]["total"] == 4 and d["accounts"]["linked"] == 1
    assert [p["id"] for p in d["providers"] if p["configured"]] == ["fake"]
    assert "checks" not in d["providers"][0] and "boundary" not in d and "database" not in d
    con = d["connections"][0]
    assert con["provider"] == "fake" and con["accounts"] == 1 and con["budget"]["allowance_per_account_day"] >= 0
    assert Fake.calls == 0                                                              # a checklist makes no bank call by default


def test_setup_detail_reports_names_and_states_but_never_values_or_paths(w):
    c, _, _, tmp, mp = w
    key = tmp / "eb.key"
    key.write_text(CANARY)
    os.chmod(key, 0o644)
    mp.setenv("FINANCE_EB_KEY_FILE", str(key))
    mp.setenv("FINANCE_EB_APP_ID", CANARY + "-app")
    mp.setenv("FINANCE_POWENS_CLIENT_SECRET_FILE", str(tmp / "nope"))
    mp.setenv("FINANCE_LINK_REDIRECT_URL", "https://return.example/finance")
    mp.setenv("FINANCE_HISTORY_BOUNDARIES_FILE", str(tmp / "bounds.json"))
    (tmp / "bounds.json").write_text(json.dumps({"acc-main": "2026-10-01"}))
    d = c.get(P + "/setup?detail=1", headers=CAROL).json()
    eb = next(p for p in d["providers"] if p["id"] == "enable_banking")
    states = {x["name"]: x["state"] for x in eb["checks"]}
    assert states == {"FINANCE_EB_APP_ID": "ok", "FINANCE_EB_KEY_FILE": "loose_mode"}
    pw = next(p for p in d["providers"] if p["id"] == "powens")
    assert {x["name"]: x["state"] for x in pw["checks"]}["FINANCE_POWENS_CLIENT_SECRET"] == "missing"
    assert d["boundary"] == {"file_configured": True, "recorded_accounts": 1} and d["link"]["redirect_url_set"] is True
    os.chmod(key, stat.S_IRUSR | stat.S_IWUSR)
    eb = next(p for p in c.get(P + "/setup?detail=1", headers=CAROL).json()["providers"] if p["id"] == "enable_banking")
    assert {x["name"]: x["state"] for x in eb["checks"]}["FINANCE_EB_KEY_FILE"] == "ok"
    blob = json.dumps([c.get(P + "/setup?detail=1", headers=CAROL).json(), c.get(P + "/setup", headers=CAROL).json()])
    assert CANARY not in blob and str(tmp) not in blob and "bounds.json" not in blob


def test_probe_is_explicit_cached_and_says_why_it_failed(w):
    c, *_ = w
    d = c.get(P + "/setup?probe=1&provider=fake&country=xx", headers=CAROL).json()
    assert d["probe"] == {"reachable": True, "banks": 1, "cached": False} and Fake.calls == 1
    assert c.get(P + "/setup?probe=1&provider=fake&country=xx", headers=CAROL).json()["probe"]["cached"] is True and Fake.calls == 1
    Fake.fail = True
    from finance_agent.view import setup_routes
    setup_routes._PROBES.clear()
    d = c.get(P + "/setup?probe=1&provider=fake&country=FR", headers=CAROL).json()
    assert d["probe"]["reachable"] is False and d["probe"]["reason"] == "provider_error"
    d = c.get(P + "/setup?probe=1&provider=nope", headers=CAROL).json()
    assert d["probe"]["reachable"] is False and d["probe"]["reason"] == "not_configured"


def test_the_setup_and_source_routes_are_hidden_from_the_agent_openapi_document(w):
    from finance_agent.app import lean_openapi
    paths = json.dumps(lean_openapi().get("paths", {}))
    assert "/native/setup" not in paths and "/native/source" not in paths


def test_privacy_scan_of_every_answer(w):
    c, *_ = w
    blob = json.dumps([c.get(P + "/setup?detail=1", headers=CAROL).json(), c.get(P + "/source", headers=CAROL).json()])
    for bad in ("Main account", "2000", "Example Bank", "uid-main", "1234", "SALARY", "sess-1"):
        assert bad not in blob, bad
