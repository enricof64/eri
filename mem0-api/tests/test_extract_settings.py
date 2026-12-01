# SPDX-License-Identifier: AGPL-3.0-only
"""Limiti dell'estrazione dai documenti (brain-assist SPEC §120):
/v1/settings/extract (admin), /v1/internal/settings/extract (service token).
Stored in brain_settings under key 'extract'; mirrors test_instance_settings.py."""
import json

import pytest

from conftest import CALLERS, FAKE_DB


@pytest.fixture
def store():
    box = {"doc": None}

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT value FROM brain_settings WHERE key='extract'"):
            return [(box["doc"],)] if box["doc"] is not None else []
        if s.startswith("INSERT INTO brain_settings(key,value) VALUES('extract'"):
            box["doc"] = json.loads(params[0])
            return []
        return None

    FAKE_DB.handler = handler
    yield box
    FAKE_DB.handler = None


def test_get_defaults_when_unset(client, store):
    r = client.get("/v1/settings/extract", headers=CALLERS["oidc-alice"])
    assert r.status_code == 200
    d = r.json()
    assert d["max_docs"] is None and d["max_tokens_doc"] is None
    assert d["defaults"] == {"max_docs": 200, "max_tokens_doc": 24_000}


@pytest.mark.parametrize("who", ["oidc-bob", "bob-token", "alice-token", "service-all", "no-token"])
def test_admin_only(client, store, who):
    r = client.get("/v1/settings/extract", headers=CALLERS[who])
    assert r.status_code in (401, 403)
    r = client.patch("/v1/settings/extract", json={"max_docs": 50}, headers=CALLERS[who])
    assert r.status_code in (401, 403)
    assert store["doc"] is None


def test_patch_sets_one_field_independently(client, store):
    h = CALLERS["oidc-alice"]
    r = client.patch("/v1/settings/extract", json={"max_docs": 50}, headers=h)
    assert r.status_code == 200, r.text
    assert store["doc"] == {"max_docs": 50}
    r = client.patch("/v1/settings/extract", json={"max_tokens_doc": 8000}, headers=h)
    assert r.status_code == 200
    assert store["doc"] == {"max_docs": 50, "max_tokens_doc": 8000}
    d = client.get("/v1/settings/extract", headers=h).json()
    assert d["max_docs"] == 50 and d["max_tokens_doc"] == 8000


def test_patch_null_clears_back_to_default(client, store):
    h = CALLERS["oidc-alice"]
    store["doc"] = {"max_docs": 50, "max_tokens_doc": 8000}
    r = client.patch("/v1/settings/extract", json={"max_docs": None}, headers=h)
    assert r.status_code == 200
    assert store["doc"] == {"max_tokens_doc": 8000}
    d = client.get("/v1/settings/extract", headers=h).json()
    assert d["max_docs"] is None and d["max_tokens_doc"] == 8000


@pytest.mark.parametrize("body", [
    {"max_docs": 0}, {"max_docs": 501}, {"max_docs": -1},
    {"max_tokens_doc": 999}, {"max_tokens_doc": 100_001},
])
def test_patch_rejects_out_of_range(client, store, body):
    r = client.patch("/v1/settings/extract", json=body, headers=CALLERS["oidc-alice"])
    assert r.status_code == 422
    assert store["doc"] is None


def test_internal_route_service_only(client, store):
    store["doc"] = {"max_docs": 50}
    for who in ("oidc-alice", "admin-token", "alice-token"):
        assert client.get("/v1/internal/settings/extract", headers=CALLERS[who]).status_code == 403
    r = client.get("/v1/internal/settings/extract", headers=CALLERS["service-all"])
    assert r.status_code == 200
    assert r.json() == {"max_docs": 50}


def test_internal_route_omits_unset_keys(client, store):
    """Contract with brain-assist/assist/extract_limits.py: missing keys mean
    'use env/default', so an unset value must be ABSENT, not null."""
    store["doc"] = None
    r = client.get("/v1/internal/settings/extract", headers=CALLERS["service-all"])
    assert r.status_code == 200
    assert r.json() == {}
