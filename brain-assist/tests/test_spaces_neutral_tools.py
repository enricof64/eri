# SPDX-License-Identifier: AGPL-3.0-only
"""Neutral tools in work spaces (SPEC §133, branch `feat/spaces-neutral-tools`).

* the owner-approved neutral tools (offline wiki, weather, routing, nearby
  places, github_repo, consult_agent, piano_lavoro, mostra_ui, the document
  list/count tools) are allowed in a work-space turn;
* every personal-data tool (mail, calendar, contacts, home, location, personal
  memories) stays refused there — SPACE_TOOLS was not weakened for them;
* a project-scoped member still cannot run the space-wide document tools
  (SELECTED_DENIED), same reason as ask_brain/remember/journal_note;
* the weather and nearby_places guards: in a work turn, with no explicit
  place, they refuse instead of falling back to the person's position.
Fictional people only (alice, bob)."""
import asyncio

import pytest

from assist import spaces
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"


def _ctx_doc(role="owner", selected=False):
    return {
        "personal": False, "role": role,
        "project_scope": "selected" if selected else "all",
        "projects": [], "project_ids": ["pr_1"] if selected else [],
        "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                  "instructions": "", "status": "active"},
        "readable": [SC, AG], "writable": [SC, AG]}


def _work_principal(selected=False):
    spaces.reset_cache()
    base = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    return spaces.space_principal(base, _ctx_doc(selected=selected))


NEUTRAL_ADDED = ["cerca_wiki", "leggi_wiki", "weather", "percorso", "isocrona",
                 "nearby_places", "github_repo", "consult_agent", "piano_lavoro",
                 "mostra_ui", "elenca_documenti", "conta_documenti"]
PERSONAL_TOOLS = ["mail_search", "calendar_list", "contact_info", "home_state",
                  "home_control", "location"]


@pytest.mark.parametrize("name", NEUTRAL_ADDED)
def test_neutral_tool_allowed_in_work_space(name):
    p = _work_principal()
    assert spaces.tool_allowed(p, name) is True


@pytest.mark.parametrize("name", PERSONAL_TOOLS)
def test_personal_tool_still_denied_in_work_space(name):
    p = _work_principal()
    assert spaces.tool_allowed(p, name) is False


@pytest.mark.parametrize("name", ["elenca_documenti", "conta_documenti"])
def test_document_tools_denied_for_project_scoped_member(name):
    """Same fence as ask_brain/remember/journal_note (SPEC §54.4): the
    space-wide document index is not filtered by project."""
    p = _work_principal(selected=True)
    assert spaces.tool_allowed(p, name) is False


def test_other_neutral_tools_still_allowed_for_project_scoped_member():
    p = _work_principal(selected=True)
    for name in ("cerca_wiki", "leggi_wiki", "weather", "percorso", "isocrona",
                 "nearby_places", "piano_lavoro", "mostra_ui"):
        assert spaces.tool_allowed(p, name) is True


def test_consult_agent_roster_is_empty_for_project_scoped_member():
    """`consultable` itself fences a project-scoped member to plain ERI
    (SPEC §53), on top of the tool_allowed check above."""
    from assist.agents import consult
    p = _work_principal(selected=True)
    assert consult.consultable(p) == []


# ── weather / nearby_places: no default to the person's position ───────────

def run(coro):
    return asyncio.run(coro)


def _tool_ctx(p):
    return ToolContext(principal=p, session=None)


def test_weather_refuses_the_persons_position_in_a_work_space():
    p = _work_principal()
    out = run(REGISTRY["weather"].handler(_tool_ctx(p), {}))
    assert "explicit city" in out or "explicit" in out
    assert "position" in out.lower() or "home" in out.lower()


def test_weather_refuses_casa_in_a_work_space():
    p = _work_principal()
    out = run(REGISTRY["weather"].handler(_tool_ctx(p), {"location": "casa"}))
    assert "position" in out.lower() or "home" in out.lower()


def test_nearby_places_refuses_the_persons_position_in_a_work_space():
    p = _work_principal()
    out = run(REGISTRY["nearby_places"].handler(_tool_ctx(p), {"category": "restaurant"}))
    assert "explicit place" in out or "position" in out.lower()


def test_weather_personal_turn_unaffected(monkeypatch):
    """Outside a space (personal turn): no guard, behavior unchanged — an
    empty location with no position and no configured default still gets the
    ORIGINAL message, not the work-space refusal."""
    import assist.tools.weather as weather_mod

    async def fake_here(ctx, prefer_home=False):
        return None

    monkeypatch.delenv("WEATHER_DEFAULT_LOCATION", raising=False)
    monkeypatch.delenv("WEATHER_HOME_NAME", raising=False)
    orig = weather_mod.here_mod.here
    weather_mod.here_mod.here = fake_here
    try:
        p = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
        out = run(REGISTRY["weather"].handler(_tool_ctx(p), {}))
        assert "ask the user which city" in out
    finally:
        weather_mod.here_mod.here = orig


def test_github_repo_in_a_work_space_never_uses_a_linked_personal_connection(monkeypatch):
    """A member's personal connection linked to the space (§54.7) carries their
    token: github_repo in a work chat reads only the space's own connections."""
    from assist.code import forges
    from assist.tools import github_repo
    rows = [{"id": "own", "provider": "forgejo", "base_url": "http://forge.test", "linked_from": None},
            {"id": "lnk", "provider": "forgejo", "base_url": "http://forge.test", "linked_from": "p1",
             "linked_by": "alice"}]
    monkeypatch.setattr(forges, "space_rows", lambda sid: rows)
    assert [r["id"] for r in github_repo._space_own_rows("ws_x")] == ["own"]
