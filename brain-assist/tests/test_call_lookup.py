# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §189.12: online lookup of unknown numbers for ERI Telefono (opt-in, contacts never searched)."""
import os

import httpx
import pytest

from conftest import bearer
from assist import call_lookup, calls

URL = "/v1/app/caller/lookup"
INDEX = {"entries": [{"contact_id": 123, "name": "Alice Example", "phone": "+33 6 39 98 00 01", "tags": []}]}


@pytest.fixture(autouse=True)
def _clean(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("CALL_LOOKUP_STORE", str(tmp_path / "lookup.json"))
    monkeypatch.setenv("APP_SETTINGS_STORE", str(tmp_path / "app_settings.json"))
    calls.reset_cache()
    fake.routes["GET mem0/v1/crm/phone-index"] = lambda r: httpx.Response(200, json=INDEX)
    yield
    calls.reset_cache()


def _tok(fake):
    fake.add_token("sbmcp_e", "erin", ["erin"])
    return bearer("sbmcp_e")


def _on(client, h):
    assert client.put("/v1/app/settings", json={"phone_spam_lookup": True}, headers=h).status_code == 200


def _searx(fake, rows, seen):
    def h(r):
        seen.append(r.url.params.get("q"))
        return httpx.Response(200, json={"results": rows})
    fake.routes["GET searx/search"] = h


def test_off_by_default(client, fake):
    r = client.get(URL, params={"number": "+33 6 39 98 00 09"}, headers=_tok(fake))
    assert r.status_code == 403 and "caller.lookup_off" in r.text


def test_contacts_are_never_searched(client, fake):
    h = _tok(fake); _on(client, h)
    seen = []
    _searx(fake, [], seen)
    d = client.get(URL, params={"number": "06 39 98 00 01"}, headers=h).json()
    assert d["verdict"] == "contact" and d["label"] == "Alice Example" and seen == []


def test_spam_verdict_and_cache(client, fake):
    h = _tok(fake); _on(client, h)
    seen = []
    rows = [{"title": "0639980009 - tellows", "url": "https://www.tellows.it/num/0639980009", "content": "Telemarketing molesto, 12 segnalazioni"},
            {"title": "Chi mi ha chiamato 06 39 98 00 09", "url": "https://example.com/a", "content": "truffa energia"}]
    _searx(fake, rows, seen)
    d = client.get(URL, params={"number": "06 39 98 00 09"}, headers=h).json()
    assert d["verdict"] == "spam" and d["reports"] == 1 and d["cached"] is False and len(d["sources"]) == 2
    # only the number is sent, in its usual forms
    assert seen and "+33639980009" in seen[0] and "0639980009" in seen[0]
    d2 = client.get(URL, params={"number": "+33639980009"}, headers=h).json()
    assert d2["cached"] is True and d2["verdict"] == "spam" and len(seen) == 1


def test_bad_number(client, fake):
    h = _tok(fake); _on(client, h)
    assert client.get(URL, params={"number": "abc"}, headers=h).status_code == 422


def test_classify_pure():
    forms = ["+33639980009", "0639980009", "06 39 98 00 09"]
    assert call_lookup.classify([], forms)["verdict"] == "unknown"
    biz = [{"title": "Acme Care SRL - contatti", "url": "https://acme.example.com", "content": "Servizio clienti 06 39 98 00 09"}]
    assert call_lookup.classify(biz, forms)["verdict"] == "business"
    # a page that does not name the number does not count
    other = [{"title": "spam spam", "url": "https://x.example.com", "content": "truffa 0700000000"}]
    assert call_lookup.classify(other, forms)["verdict"] == "unknown"
    one = [{"title": "0639980009", "url": "https://x.example.com", "content": "démarchage"}]
    assert call_lookup.classify(one, forms)["verdict"] == "likely_spam"
