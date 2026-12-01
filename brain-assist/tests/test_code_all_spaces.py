# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Code's sessions of every space together (SPEC §191.5), the phone's way (§78): the personal view lists
the person's sessions of Personal and of every work space they belong to NOW, each work row carrying its
`space`. Each space is read with its own reach (`sees`): another member's private session, a space the person
left, and anything asked from inside a space never show. Fictional people: alice (owner), bob."""
import httpx
import pytest

from assist import spaces
from test_spaces_code import SC, WS, H, _new, _ok, world  # noqa: F401 (fixtures)

pytestmark = pytest.mark.usefixtures("world")


def _scopes(fake):
    fake.routes["GET mem0/v1/internal/space-scopes"] = lambda req: httpx.Response(200, json={"scopes": [
        {"space_id": WS, "scope_id": SC, "name": "Lavoro"}]})


def _all(client, who, **params):
    return _ok(client.get("/v1/code/sessions", headers=H(who, False), params={"all_spaces": "true", **params}))


def _personal(client, who="alice"):
    return _ok(client.post("/v1/code/sessions", headers=H(who, False),
                           json={"mode": "worktree", "path": "diary", "task": "Personal"}))


def test_the_personal_view_lists_every_space_with_its_chip(client, fake):
    _scopes(fake)
    work = _ok(_new(client, "alice"))
    mine = _personal(client)
    rows = _all(client, "alice")["results"]
    assert {r["id"] for r in rows} == {work["id"], mine["id"]}
    by = {r["id"]: r for r in rows}
    assert by[work["id"]]["space"] == {"id": WS, "name": "Lavoro"} and by[work["id"]]["space_id"] == WS
    assert "space" not in by[mine["id"]]
    # the default list is untouched: Personal only, the work space only inside it
    assert [r["id"] for r in _ok(client.get("/v1/code/sessions", headers=H("alice", False)))["results"]] == [mine["id"]]
    assert [r["id"] for r in _ok(client.get("/v1/code/sessions", headers=H("alice")))["results"]] == [work["id"]]


def test_each_space_keeps_its_own_reach(client, fake):
    _scopes(fake)
    shared = _ok(_new(client, "alice"))
    private = _ok(_new(client, "alice", visibility="private"))
    seen = {r["id"] for r in _all(client, "bob")["results"]}
    assert shared["id"] in seen and private["id"] not in seen       # a private session is its author's
    assert {r["id"] for r in _all(client, "alice")["results"]} >= {shared["id"], private["id"]}


def test_a_member_with_code_only_in_the_space_lists_that_one(client, fake):
    _scopes(fake)
    shared = _ok(_new(client, "alice"))
    # bob has ERI Code in the work space only (Personal's Code is the owner's): the space's rows, no refusal
    assert {r["id"] for r in _all(client, "bob")["results"]} == {shared["id"]}


def test_no_eri_code_anywhere_is_the_usual_refusal(client, fake):
    _scopes(fake)
    _ok(_new(client, "alice"))
    # erin is in no space and not an owner; dave is in the space without the code flag
    for who in ("erin", "dave"):
        r = client.get("/v1/code/sessions", headers=H(who, False), params={"all_spaces": "true"})
        assert r.status_code == 403, (who, r.text)


def test_asked_from_inside_a_space_is_refused(client, fake):
    _scopes(fake)
    r = client.get("/v1/code/sessions", headers=H("alice"), params={"all_spaces": "true"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "space.personal_only"


def test_spaces_unreachable_is_the_personal_list(client, fake):
    fake.routes["GET mem0/v1/internal/space-scopes"] = lambda req: httpx.Response(503, json={"detail": "db"})
    _ok(_new(client, "alice"))
    mine = _personal(client)
    assert [r["id"] for r in _all(client, "alice")["results"]] == [mine["id"]]


def test_listing_every_space_never_poisons_the_person_header(client, fake):
    """The 2026-11-14 outage: a person learnt as a work scope. Listing every space narrows the principal
    per space (`apply`); nothing about the person may carry a work space's header afterwards."""
    _scopes(fake)
    _ok(_new(client, "alice"))
    _all(client, "alice")
    assert spaces.header_for("alice") == {}
    assert spaces.header_for(["alice", "bob"]) == {}
