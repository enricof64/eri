# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §53.12: the personal memory view of solo projects (labelled with the project, never copied) and the invitation
cutoff on project memories. Fictional people only."""
import asyncio

import pytest

from assist import orchestrator  # noqa: F401
from assist import spaces
from assist.auth import Principal
from assist.tools import brain_tools

WS, WS2 = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "ws_01JABCDEFGHJKMNPQRSTVWXYZ9"


def _wp(ws, scope, name, **extra):
    base = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    d = {"personal": False, "role": "owner", "project_scope": "all", "projects": [], "project_ids": [],
         "space": {"id": ws, "kind": "work", "scope_id": scope, "agent_scope": scope + "-agents", "name": name,
                   "instructions": "", "status": "active"}, "readable": [scope], "writable": [scope]}
    d.update(extra)
    return spaces.space_principal(base, d)


PERSON = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")


@pytest.fixture
def world(monkeypatch):
    spaces.reset_cache()
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    solo, shared = _wp(WS, "w-solo0001", "Orto", shared=False), _wp(WS2, "w-team0002", "Club", shared=True)

    async def reach(p):
        return [(None, p), ({"id": WS, "name": "Orto"}, solo), ({"id": WS2, "name": "Club"}, shared)]
    calls = []

    async def search(q, user_id, limit=6):
        calls.append(user_id)
        return [{"id": "m1", "memory": f"fact of {user_id}", "user_id": user_id}]
    monkeypatch.setattr(spaces, "reach_principals", reach)
    monkeypatch.setattr(spaces.brain if hasattr(spaces, "brain") else __import__("assist.brain", fromlist=["x"]),
                        "search_memories", search)
    return calls


def test_solo_projects_are_in_the_view_labelled_and_shared_ones_are_not(world):
    hits = asyncio.run(spaces.solo_project_hits(PERSON, "tomatoes"))
    assert [h["source_project"]["name"] for h in hits] == ["Orto"] and world == ["w-solo0001"]
    assert "fact of w-solo0001" in asyncio.run(brain_tools._solo_section(PERSON, "tomatoes"))
    assert "«Orto»" in asyncio.run(brain_tools._solo_section(PERSON, "tomatoes"))


def test_flag_off_or_a_work_turn_or_a_shared_account_gets_nothing(world, monkeypatch):
    work = _wp(WS, "w-solo0001", "Orto", shared=False)
    family = Principal(user_id="family", scopes=("family",), token_name="t", declared_scope="family", speaker="alice")
    assert asyncio.run(spaces.solo_project_hits(work, "q")) == []
    assert asyncio.run(spaces.solo_project_hits(family, "q")) == []
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "off")
    assert asyncio.run(spaces.solo_project_hits(PERSON, "q")) == [] and world == []


def test_a_project_that_becomes_shared_drops_out_at_once(world, monkeypatch):
    async def reach(p):
        return [(None, p), ({"id": WS, "name": "Orto"}, _wp(WS, "w-solo0001", "Orto", shared=True))]
    monkeypatch.setattr(spaces, "reach_principals", reach)
    assert asyncio.run(spaces.solo_project_hits(PERSON, "q")) == []


def test_unknown_sharing_is_not_in_the_view(world, monkeypatch):
    async def reach(p):
        return [(None, p), ({"id": WS, "name": "Orto"}, _wp(WS, "w-solo0001", "Orto"))]       # older mem0-api
    monkeypatch.setattr(spaces, "reach_principals", reach)
    assert asyncio.run(spaces.solo_project_hits(PERSON, "q")) == []


def test_invitation_cutoff_drops_what_predates_it_and_what_has_no_date():
    p = _wp(WS, "w-team0002", "Club", shared=True, history_from={"*": "2026-12-03T10:00:00+00:00"})
    rows = [{"id": "old", "date": "2026-12-01"}, {"id": "same-day", "date": "2026-12-03"},
            {"id": "new", "date": "2026-12-04"}, {"id": "nodate"}]
    assert [r["id"] for r in spaces.drop_before_cutoff(p, rows)] == ["new"]
    assert [r["id"] for r in spaces.drop_before_cutoff(p, [{"id": "n", "created_at": "2026-12-05T01:00:00Z"}],
                                                       key="created_at")] == ["n"]


def test_no_cutoff_leaves_rows_alone():
    rows = [{"id": "a", "date": ""}]
    assert spaces.drop_before_cutoff(_wp(WS, "w-team0002", "Club", shared=True), rows) == rows
    assert spaces.drop_before_cutoff(PERSON, rows) == rows
