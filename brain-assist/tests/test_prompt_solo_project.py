# SPDX-License-Identifier: AGPL-3.0-only
"""The work-space prompt follows the gate (SPEC §53.10). Fictional people only."""
import asyncio

import pytest

from assist import orchestrator  # noqa: F401
from assist import prompt, spaces
from assist.auth import Principal

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"


def _p(**extra):
    spaces.reset_cache()
    base = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    d = {"personal": False, "role": "owner", "project_scope": "all", "projects": [], "project_ids": [],
         "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Orto", "instructions": "",
                   "status": "active"}, "readable": [SC, AG], "writable": [SC, AG]}
    d.update(extra)
    return spaces.space_principal(base, d)


@pytest.fixture(autouse=True)
def _brain(monkeypatch):
    async def registry(*a, **k):
        return {"users": {"alice": {"display_name": "Alice", "kind": "human"}}}

    async def persona(u):
        return "[Persona - updated 2026-01-01] Alice likes short answers."
    monkeypatch.setattr(prompt.brain, "registry", registry)
    monkeypatch.setattr(prompt.brain, "persona", persona, raising=False)


def _prompt(p):
    return asyncio.run(prompt._work_prompt(p))


def test_flag_off_the_prompt_is_the_old_work_line(monkeypatch):
    out = _prompt(_p(shared=False))
    assert "You have no access to the private life" in out and "You MAY read" not in out
    assert "short answers" not in out


def test_shared_project_keeps_the_old_line_even_with_the_flag(monkeypatch):
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    for extra in ({"shared": True}, {}):
        out = _prompt(_p(**extra))
        assert "You have no access to the private life" in out and "short answers" not in out


def test_solo_project_says_what_the_gate_does_and_adds_the_persona(monkeypatch):
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    out = _prompt(_p(shared=False))
    assert "nobody else can read this project" in out and "You MAY read Alice's own calendar" in out
    assert "no longer save anything to the project" in out
    assert out.rstrip().endswith("Alice: Alice likes short answers.") or "short answers" in out.split("\n\n")[-1]
    assert "You have no access to the private life" not in out
