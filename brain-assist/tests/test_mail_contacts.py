# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M9 slices 2-3: the sender card and the recipient suggestions. The address book is faked; invented data only."""
import asyncio

import pytest

from assist import brain
from assist.errors import ApiError
from assist.mailclient import contacts as K
from test_mail_client_routes import env, get  # noqa: F401

BOOK = {
    1: {"contact": {"id": 1, "complete_name": "Ada Example", "information": {"career": {"job": "Engineer", "company": "Example Org"}}},
        "fields": [{"content_type": {"name": "Email"}, "data": "Ada@example.org"}, {"content_type": {"name": "Phone"}, "data": "+33 1 00 00 00 00"}],
        "activities": [{"happened_at": "2026-10-01T10:00:00Z"}, {"happened_at": "2026-11-02T09:00:00Z"}], "notes": [{"id": 1}, {"id": 2}], "tags": [{"name": "work"}]},
    2: {"contact": {"id": 2, "complete_name": "Adam Nobody"}, "fields": [{"data": "adam@example.net"}]},
    3: {"contact": {"id": 3, "complete_name": "No Address"}, "fields": [{"data": "+33 1 00"}]},
}


@pytest.fixture
def book(monkeypatch):
    calls = []

    async def contacts(user, query="", limit=20):
        calls.append(("contacts", user, query))
        q = query.lower()
        return {"contacts": [{"id": i, "name": d["contact"]["complete_name"]} for i, d in BOOK.items()
                             if q in d["contact"]["complete_name"].lower() or q in str(d["fields"]).lower()][:limit]}

    async def contact(user, cid, include_sensitive=False):
        calls.append(("contact", user, cid, include_sensitive))
        return BOOK[int(cid)]
    monkeypatch.setattr(brain, "contacts", contacts)
    monkeypatch.setattr(brain, "contact", contact)
    monkeypatch.setenv("MAIL_CONTACTS_ENABLED", "1")
    return calls


def run(c):
    return asyncio.run(c)


def test_addresses_are_read_from_the_fields_only():
    assert K.addresses_of(BOOK[1]) == ["ada@example.org"]
    assert K.addresses_of({"fields": [{"data": "mailto:x@example.org, y@example.org"}], "notes": [{"body": "z@example.org"}]}) == ["x@example.org", "y@example.org"]
    assert K.addresses_of({}) == []


def test_the_card_says_known_only_for_an_exact_address_and_never_asks_for_sensitive_notes(book):
    c = run(K.sender_card("erin", "ADA@example.org", "people"))
    assert c["known"] is True and c["category"] == "people"
    assert c["contact"] == {"id": 1, "name": "Ada Example", "company": "Example Org", "job": "Engineer", "last_interaction": "2026-11-02", "notes": 2, "tags": ["work"]}
    assert all(x[3] is False for x in book if x[0] == "contact")
    assert run(K.sender_card("erin", "ada@example.net"))["known"] is False                       # a contact with a similar name is not this address
    assert run(K.sender_card("erin", "adam@example.org"))["known"] is False
    with pytest.raises(ApiError):
        run(K.sender_card("erin", "not an address"))


def test_an_address_book_that_does_not_answer_is_not_an_unknown_sender(monkeypatch):
    async def down(*a, **k):
        raise ApiError(503, "crm.down", "x")
    monkeypatch.setattr(brain, "contacts", down)
    assert run(K.sender_card("erin", "ada@example.org"))["known"] is None
    assert run(K.suggest("erin", "ada")) == []


def test_suggestions_come_only_from_contacts_with_an_address(book):
    r = run(K.suggest("erin", "ad"))
    assert [(x["name"], x["addresses"]) for x in r] == [("Ada Example", ["ada@example.org"]), ("Adam Nobody", ["adam@example.net"])]
    assert run(K.suggest("erin", "a")) == [] and run(K.suggest("erin", "  ")) == []
    assert run(K.suggest("erin", "no address")) == []                                             # no address, nothing to suggest


def test_the_routes_are_off_by_default_and_the_persons_own(client, env, book, monkeypatch):  # noqa: F811
    monkeypatch.delenv("MAIL_CONTACTS_ENABLED")
    r = get(client, "/senders/card", params={"address": "ada@example.org"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.contacts_disabled"
    monkeypatch.setenv("MAIL_CONTACTS_ENABLED", "1")
    c = get(client, "/senders/card", params={"address": "ada@example.org"})
    assert c.status_code == 200 and c.json()["known"] is True and c.json()["contact"]["name"] == "Ada Example"
    assert get(client, "/senders/card", params={"address": "nope"}).status_code == 400
    s = get(client, "/contacts/suggest", params={"q": "ada"})
    assert s.status_code == 200 and s.json()["contacts"][0]["addresses"] == ["ada@example.org"]
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_bot"):
        for path, params in (("/senders/card", {"address": "ada@example.org"}), ("/contacts/suggest", {"q": "ada"})):
            r = get(client, path, tok, params=params)
            assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", (tok, path)
