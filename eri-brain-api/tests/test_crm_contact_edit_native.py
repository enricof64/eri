# SPDX-License-Identifier: MPL-2.0
"""PATCH/POST /v1/crm/contacts with the native address book: the new fields (organisation, title, whole lists) reach eri-pim.
Invented data only."""
import httpx
import pytest

import conftest  # noqa: F401
from conftest import CALLERS
from test_pim_passthrough import Stand, SECRET, REAL_ASYNC  # noqa: F401  (the same signed stand-in for the service)
from brain_api import pim_client
import types


@pytest.fixture
def pim(monkeypatch):
    stand = Stand()
    shim = types.SimpleNamespace(URL=httpx.URL, HTTPError=httpx.HTTPError, Response=httpx.Response,
                                 AsyncClient=lambda **kw: REAL_ASYNC(transport=httpx.MockTransport(stand), **kw))
    monkeypatch.setattr(pim_client, "httpx", shim)
    monkeypatch.setenv("CRM_BACKEND", "pim")
    monkeypatch.setenv("ERI_PIM_ACTOR_SECRET", SECRET)
    monkeypatch.setenv("ERI_PIM_URL", "http://pim.test:8800")
    return stand


def test_patch_forwards_organisation_title_and_whole_lists(client, pim):
    pim.reply = lambda req: httpx.Response(200, json={"id": 5})
    body = {"organisation": "Acme Care", "title": "Nurse", "phones": ["+1 555 010 0111"], "emails": [],
            "addresses": [{"street": "1 Example Street", "city": "Exampleville", "country": "Exampleland"}], "nickname": ""}
    r = client.patch("/v1/crm/contacts/5", json=body, headers=CALLERS["bob-token"])
    assert r.status_code == 200, r.text
    (s,) = pim.seen
    sent = s["body"]
    assert sent["organisation"] == "Acme Care" and sent["title"] == "Nurse"
    assert sent["phones"] == ["+1 555 010 0111"] and sent["emails"] == [], "an empty list is kept: it clears the list"
    assert sent["addresses"] == [{"street": "1 Example Street", "city": "Exampleville", "country": "Exampleland"}], "unset parts are not sent"
    assert sent["nickname"] == "", "an emptied nickname clears it"


def test_a_field_that_is_not_sent_is_not_forwarded(client, pim):
    pim.reply = lambda req: httpx.Response(200, json={"id": 5})
    r = client.patch("/v1/crm/contacts/5", json={"nickname": "Nova"}, headers=CALLERS["bob-token"])
    assert r.status_code == 200
    assert set(pim.seen[0]["body"]) <= {"nickname", "user_id"}


def test_more_than_twenty_numbers_is_refused_before_it_leaves(client, pim):
    r = client.patch("/v1/crm/contacts/5", json={"phones": [f"+1 555 010 01{i:02d}" for i in range(21)]}, headers=CALLERS["bob-token"])
    assert r.status_code == 422
    assert pim.seen == []
