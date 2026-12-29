# SPDX-License-Identifier: MPL-2.0
"""`/v1/internal/finance/brief`: net worth and accounts for the ask layer of eri-brain-api, behind the internal token. Invented data."""
import httpx
import pytest
from test_finance_view import BASE, finance  # noqa: F401  (the registered finance service and its identity plumbing)

H = {"Authorization": "Bearer int-tok"}


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")


def _serve(fake, users):
    def nw(r):
        users.append(r.headers.get("x-brain-user"))
        return httpx.Response(200, json={
        "meta": {"as_of": "2026-10-12", "currency": "EUR", "warnings": ["1 account(s) have no value yet"]},
        "totals": [{"view": "total", "value": 40500.0}, {"view": "net", "value": 31500.5}]})
    fake.routes["GET finance/app/view/v1/net-worth"] = nw
    fake.routes["GET finance/app/view/v1/accounts"] = lambda r: httpx.Response(200, json={
        "meta": {}, "accounts": [{"id": "a1", "name": "Main account", "kind": "bank", "value": 2000.0, "as_of": "2026-10-12"},
                                 {"id": "a2", "name": "Old", "kind": "bank", "value": 0, "active": False}]})


def test_needs_the_internal_token(client, finance):
    assert client.get("/v1/internal/finance/brief?user_id=alice").status_code == 401


def test_brief_is_slim_and_for_that_person(client, finance, fake):
    users = []
    _serve(fake, users)
    d = client.get("/v1/internal/finance/brief?user_id=alice", headers=H).json()
    assert d["configured"] is True and d["net"] == 31500.5 and d["total"] == 40500.0 and d["as_of"] == "2026-10-12"
    assert [a["name"] for a in d["accounts"]] == ["Main account"]
    assert d["warnings"] == ["1 account(s) have no value yet"]
    assert users == ["alice"]                    # her identity, nobody else's


def test_a_finance_service_that_is_off_is_not_configured_not_an_error(client, finance, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert client.get("/v1/internal/finance/brief?user_id=alice", headers=H).json() == {"configured": False, "reason": "view_disabled"}
    assert finance == []


def test_an_unlinked_person_is_not_configured(client, finance, fake):
    fake.routes["GET finance/app/view/v1/net-worth"] = lambda r: httpx.Response(401, json={"detail": "Wealthfolio is not linked for this person: link it"})
    d = client.get("/v1/internal/finance/brief?user_id=bob", headers=H).json()
    assert d["configured"] is False and d["reason"] == "finance.not_linked"


def test_bad_user_id(client, finance):
    assert client.get("/v1/internal/finance/brief?user_id=Bad%20Name", headers=H).status_code == 422
