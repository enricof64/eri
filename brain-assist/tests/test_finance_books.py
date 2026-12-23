# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `world` fixture is imported from test_finance_writes and used as an argument)
"""The books proxy (docs/dev/eri-finance-settings.md section 11): explicit method and path per route, the operation named and allowed at
the proxy, always «screen» and the caller's own identity, reads only on the listed paths. The finance service is mocked; invented data."""
import json

import httpx
import pytest
from conftest import bearer
from test_finance_writes import world  # noqa: F401

from assist.finance import view as finance_view, writes as finance_writes

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
BASE = "finance/app/view/v1/books"


@pytest.fixture
def svc(world, fake):
    seen, _ = world

    def both(r):
        b = json.loads(r.content)
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "body": b})
        return httpx.Response(200, json={"ok": True, "rev": "r1", "preview": "Add the account.", "message": "The account is added."})
    fake.routes[f"POST {BASE}/prepare"] = both
    fake.routes[f"POST {BASE}/write"] = both
    return seen


def test_screens_direct_routes_forward_as_the_person(svc, client):
    seen = svc
    r = client.post("/v1/finance/view/books/prepare", headers=A, json={"operation": "account_create", "args": {"name": "Holiday"}})
    assert r.status_code == 200 and r.json()["rev"] == "r1"
    assert seen[-1]["path"] == "/app/view/v1/books/prepare" and seen[-1]["body"]["via"] == "screen" and seen[-1]["user"] == "alice"
    r = client.post("/v1/finance/view/books/write", headers=A, json={"operation": "security_link", "args": {"activity_id": "a", "out_tx": "aaaaaaaaaaaa", "rev": "r1"}})
    assert r.status_code == 200 and seen[-1]["path"] == "/app/view/v1/books/write" and seen[-1]["body"]["via"] == "screen"
    client.post("/v1/finance/view/books/write", headers=B, json={"operation": "account_archive", "args": {"account_id": "x"}})
    assert seen[-1]["user"] == "bob"                                                          # the caller's own identity, never the body's


def test_unknown_operations_and_extra_fields_never_reach_the_service(svc, client):
    seen = svc
    n = len(seen)
    for op in ("nope", "transfer_link", "category_set", "plan_setting_set", "rule_add", "category_apply_batch", "classify"):
        assert client.post("/v1/finance/view/books/prepare", headers=A, json={"operation": op, "args": {}}).status_code == 422
        assert client.post("/v1/finance/view/books/write", headers=A, json={"operation": op, "args": {}}).status_code == 422
    assert client.post("/v1/finance/view/books/write", headers=A, json={"operation": "account_create", "args": {}, "via": "card"}).status_code == 422
    assert client.post("/v1/finance/view/books/prepare", headers=A, json={"operation": "account_create", "args": {}, "person": "bob"}).status_code == 422
    assert len(seen) == n


def test_the_books_reads_are_explicit_paths():
    for p in ("books/accounts", "books/securities", "books/security-links", "books/sale-matches", "books/categories", "books/classification", "books/attribution"):
        assert finance_view.PATH_RX.match(p), p
    for p in ("books/prepare", "books/write", "books", "books/", "books/accounts/x", "books/attribution/../x", "books/other"):
        assert not finance_view.PATH_RX.match(p), p


def test_the_sale_match_ops_are_screen_ops_that_reach_the_service(svc, client):
    seen = svc
    for op in ("sale_match", "sale_unmatch"):
        assert client.post("/v1/finance/view/books/write", headers=A, json={"operation": op, "args": {}}).status_code == 200
        assert seen[-1]["body"]["operation"] == op and seen[-1]["body"]["via"] == "screen" and seen[-1]["user"] == "alice"


def test_every_books_op_is_a_screen_op_not_a_card_op():
    assert set(finance_writes.BOOKS_OPS).isdisjoint(set(finance_writes.PLAN_OPS))


def test_slice_b_operations_reach_the_service_as_screen_calls(svc, client):
    seen = svc
    for op in ("category_create", "category_move", "category_archive", "classify_run", "suggestion_accept", "suggestion_reject", "attribution_set", "attribution_reset", "attribution_propose", "attribution_respond", "attribution_revoke"):
        assert client.post("/v1/finance/view/books/write", headers=A, json={"operation": op, "args": {}}).status_code == 200
        assert seen[-1]["body"]["operation"] == op and seen[-1]["body"]["via"] == "screen" and seen[-1]["user"] == "alice"
