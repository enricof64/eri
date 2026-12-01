# SPDX-License-Identifier: AGPL-3.0-only
"""Chats of every space at once (SPEC §78): ERI Chat's unified «Recenti» and
«Progetti». Each space is read with its own reach (`history.sees`): another
member's private chat, a space the person is not in, and anything asked from
inside a space never show. Fictional people: alice, bob, carol, dave."""
import httpx
import pytest

from test_spaces_stores import (WS, H, _folder, _ok, _project_chat, _turn,  # noqa: F401
                                world)

pytestmark = pytest.mark.usefixtures("world")

WS2 = "ws_01JABCDEFGHJKMNPQRSTVWXYZ9"


def _scopes(fake):
    fake.routes["GET mem0/v1/internal/space-scopes"] = lambda req: httpx.Response(200, json={"scopes": [
        {"space_id": WS, "scope_id": "w-7k2m9q4z", "name": "Lavoro"},
        {"space_id": WS2, "scope_id": "w-other", "name": "Altro cliente"}]})
    # nobody of these tests is a member of WS2
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/context"] = lambda req: httpx.Response(
        404, json={"detail": "space not found"})


def _everywhere(client, who, **params):
    return _ok(client.get("/v1/history/spaces/conversations", headers=H(who, False), params=params))


def test_recents_mix_spaces_with_their_chip(client, fake):
    _scopes(fake)
    personal = _ok(_turn(client, fake, H("alice", False), "domanda personale"))["conversation_id"]
    folder = _folder(client)
    shared = _project_chat(client, folder)
    private = _project_chat(client, folder, visibility="private")
    d = _everywhere(client, "alice")
    by = {r["id"]: r for r in d["results"]}
    assert set(by) >= {personal, shared["id"], private["id"]}
    assert "space_id" not in by[personal] and "space" not in by[personal]       # personal rows as in §16
    assert by[shared["id"]]["space"] == {"id": WS, "name": "Lavoro"}
    assert by[shared["id"]]["project"]["name"] == "Acme"
    assert d["spaces"] == [{"id": WS, "name": "Lavoro"}]                          # never WS2
    # newest first
    times = [r["updated_at"] for r in d["results"]]
    assert times == sorted(times, reverse=True)
    # filters: personal only, the work space only
    assert [r["id"] for r in _everywhere(client, "alice", space="personal")["results"]] == [personal]
    assert {r["id"] for r in _everywhere(client, "alice", space=WS)["results"]} == {shared["id"], private["id"]}


def test_no_leak_to_another_member_or_a_stranger(client, fake):
    _scopes(fake)
    personal = _ok(_turn(client, fake, H("alice", False), "solo mia"))["conversation_id"]
    folder = _folder(client)
    shared = _project_chat(client, folder)
    private = _project_chat(client, folder, visibility="private")
    bob = {r["id"] for r in _everywhere(client, "bob")["results"]}
    assert shared["id"] in bob
    assert private["id"] not in bob and personal not in bob
    dave = _everywhere(client, "dave")
    assert {r["id"] for r in dave["results"]} & {shared["id"], private["id"], personal} == set()
    assert dave["spaces"] == []


def test_project_scoped_member_and_folders(client, fake):
    _scopes(fake)
    f1, f2 = _folder(client), _folder(client, pid="pr_01JAAAAAAAAAAAAAAAAAAAAAA2", name="Beta")
    c1, c2 = _project_chat(client, f1), _project_chat(client, f2)
    carol = {r["id"] for r in _everywhere(client, "carol")["results"]}
    assert c1["id"] in carol and c2["id"] not in carol
    folders = _ok(client.get("/v1/history/spaces/projects", headers=H("carol", False)))["results"]
    work = [f for f in folders if f.get("space")]
    assert [f["id"] for f in work] == [f1["id"]]
    alice = _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))["results"]
    assert {f["id"] for f in alice if f.get("space")} == {f1["id"], f2["id"]}


def test_refused_inside_a_space_and_personal_without_spaces(client, fake, monkeypatch):
    _scopes(fake)
    r = client.get("/v1/history/spaces/conversations", headers=H("alice"))
    assert r.status_code == 422 and "history.personal_only" in r.text
    personal = _ok(_turn(client, fake, H("alice", False), "ciao"))["conversation_id"]
    monkeypatch.setenv("SPACES_ENABLED", "0")
    d = _everywhere(client, "alice")
    assert [r["id"] for r in d["results"]] == [personal] and d["spaces"] == []


def test_space_listing_unreachable_falls_back_to_personal(client, fake):
    fake.routes["GET mem0/v1/internal/space-scopes"] = lambda req: httpx.Response(503, json={"detail": "db"})
    personal = _ok(_turn(client, fake, H("alice", False), "ciao"))["conversation_id"]
    assert [r["id"] for r in _everywhere(client, "alice")["results"]] == [personal]


def test_a_chat_is_not_filed_in_a_folder_of_another_space(client, fake):
    """Moving a personal chat into a work folder (the picker used to list it) answered «project not found»,
    read as «deleted»; it is now its own 409, in both directions, and the chat stays where it was."""
    _scopes(fake)
    personal = _ok(_turn(client, fake, H("alice", False), "domanda personale"))["conversation_id"]
    folder = _folder(client)
    work = _project_chat(client, folder)
    url = "/v1/history/conversations/"
    r = client.patch(url + personal, headers=H("alice", False), json={"project_id": folder["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "history.project_other_space"
    mine = _ok(client.post("/v1/history/projects", headers=H("alice", False), json={"name": "Casa"}))
    r = client.patch(url + work["id"], headers=H("alice"), json={"project_id": mine["id"]})
    assert r.status_code in (404, 409)
    assert r.status_code == 409 or r.json()["error"]["code"] == "history.project_not_found"
    assert _ok(client.get(url + personal, headers=H("alice", False))).get("project_id") is None
    ok = client.patch(url + personal, headers=H("alice", False), json={"project_id": mine["id"]})
    assert _ok(ok)["project_id"] == mine["id"]
