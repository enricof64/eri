# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §53.7: a member invited without the full history reads only the project chats created
after the invitation (their own chats always). Fictional people: alice (owner), bob (invited)."""
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from test_spaces_stores import P1, P2, SC, AG, WS, H, _folder, _ids, _ok, _project_chat, world  # noqa: F401

pytestmark = pytest.mark.usefixtures("world")


def _bob_context(fake, history_from):
    def ctx(req):
        return httpx.Response(200, json={
            "personal": False, "role": "member", "project_scope": "all", "projects": [], "project_ids": [],
            "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                      "instructions": "", "status": "active"},
            "readable": [SC, AG], "writable": [SC, AG], "history_from": history_from})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda req: (
        ctx(req) if req.url.params.get("as_user") == "bob" else httpx.Response(200, json={
            "personal": False, "role": "owner", "project_scope": "all", "projects": [], "project_ids": [],
            "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                      "instructions": "", "status": "active"},
            "readable": [SC, AG], "writable": [SC, AG]}))


def _iso(delta):
    return (datetime.now(timezone.utc) + timedelta(seconds=delta)).isoformat()


def _listing(client, who):
    return set(_ids(client.get("/v1/history/conversations", headers=H(who))))


def test_after_only_hides_earlier_project_chats_but_not_the_members_own(client, fake):
    f1 = _folder(client)
    old = _project_chat(client, f1)
    _bob_context(fake, {"*": _iso(+3600)})                       # the invitation «happens» after the chat
    assert old["id"] not in _listing(client, "bob")
    assert client.get(f"/v1/history/conversations/{old['id']}", headers=H("bob")).status_code == 404
    mine = _project_chat(client, f1, who="bob")
    assert mine["id"] in _listing(client, "bob")                 # their own chat, whatever the date
    assert old["id"] in _listing(client, "alice")                # the owner is unaffected


def test_full_history_and_older_cutoff_show_everything(client, fake):
    old = _project_chat(client, _folder(client))
    _bob_context(fake, {})                                       # share_history: no cutoff
    assert old["id"] in _listing(client, "bob")
    _bob_context(fake, {"*": _iso(-3600)})                       # invited an hour BEFORE the chat existed
    assert old["id"] in _listing(client, "bob")


def test_cutoff_is_per_project(client, fake):
    f1, f2 = _folder(client), _folder(client, pid=P2, name="Beta")
    c1, c2 = _project_chat(client, f1), _project_chat(client, f2)
    _bob_context(fake, {P1: _iso(+3600)})                        # full history of Beta, after-only for Acme
    got = _listing(client, "bob")
    assert c1["id"] not in got and c2["id"] in got


def test_unreadable_cutoff_fails_closed(client, fake):
    old = _project_chat(client, _folder(client))
    _bob_context(fake, {"*": "not a date"})
    assert old["id"] not in _listing(client, "bob")
