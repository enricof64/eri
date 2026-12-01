# SPDX-License-Identifier: AGPL-3.0-only
"""Finestra di contesto della chat (brain-assist SPEC §34):
/v1/settings/context (admin), /v1/internal/settings/context (service token).
Stored in brain_settings under key 'context'; mirrors test_instance_settings.py."""
import json

import pytest

from conftest import CALLERS, FAKE_DB


@pytest.fixture
def store():
    box = {"doc": None}

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT value FROM brain_settings WHERE key='context'"):
            return [(box["doc"],)] if box["doc"] is not None else []
        if s.startswith("INSERT INTO brain_settings(key,value) VALUES('context'"):
            box["doc"] = json.loads(params[0])
            return []
        return None

    FAKE_DB.handler = handler
    yield box
    FAKE_DB.handler = None


def test_get_defaults_when_unset(client, store):
    d = client.get("/v1/settings/context", headers=CALLERS["oidc-alice"]).json()
    assert d["max_tokens_cloud"] is None and d["condense_at_pct"] is None
    assert d["defaults"]["max_tokens_cloud"] == 262144 and d["defaults"]["condense_at_pct"] == 80
    assert d["limits"]["max_tokens_cloud"] == [1024, 1_000_000]


@pytest.mark.parametrize("who", ["oidc-bob", "bob-token", "alice-token", "service-all", "no-token"])
def test_admin_only(client, store, who):
    assert client.get("/v1/settings/context", headers=CALLERS[who]).status_code in (401, 403)
    r = client.patch("/v1/settings/context", json={"margin_pct": 5}, headers=CALLERS[who])
    assert r.status_code in (401, 403)
    assert store["doc"] is None


def test_patch_fields_independent_and_null_clears(client, store):
    h = CALLERS["oidc-alice"]
    assert client.patch("/v1/settings/context", json={"max_tokens_cloud": 1_000_000}, headers=h).status_code == 200
    assert client.patch("/v1/settings/context", json={"condense_at_pct": 85, "margin_pct": 10}, headers=h).status_code == 200
    assert store["doc"] == {"max_tokens_cloud": 1_000_000, "condense_at_pct": 85, "margin_pct": 10}
    client.patch("/v1/settings/context", json={"max_tokens_cloud": None}, headers=h)
    assert store["doc"] == {"condense_at_pct": 85, "margin_pct": 10}


@pytest.mark.parametrize("body", [
    {"max_tokens": 1023}, {"max_tokens_cloud": 1_000_001}, {"margin_pct": 51},
    {"margin_cloud_pct": -1}, {"condense_at_pct": 29}, {"condense_at_pct": 96},
])
def test_patch_rejects_out_of_range(client, store, body):
    assert client.patch("/v1/settings/context", json=body, headers=CALLERS["oidc-alice"]).status_code == 422
    assert store["doc"] is None


def test_internal_route_service_only_and_omits_unset(client, store):
    store["doc"] = {"max_tokens": 98304}
    for who in ("oidc-alice", "admin-token", "alice-token"):
        assert client.get("/v1/internal/settings/context", headers=CALLERS[who]).status_code == 403
    r = client.get("/v1/internal/settings/context", headers=CALLERS["service-all"])
    assert r.status_code == 200 and r.json() == {"max_tokens": 98304}
    store["doc"] = None
    assert client.get("/v1/internal/settings/context", headers=CALLERS["service-all"]).json() == {}
