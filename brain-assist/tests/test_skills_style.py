# SPDX-License-Identifier: AGPL-3.0-only
"""«Response style» (SPEC §831): the built-in `adhd-focus` skill is OPT-IN, chosen per person, and the people
who had it on by default keep it (an explicit «on» is written for each of them). Fictional people only."""
import asyncio
import json
import sqlite3

import pytest

from assist import skills
from assist.history import migrations as runner
from assist.skills import style_pin
from conftest import bearer

HA, HB = bearer("sbmcp_alice"), bearer("sbmcp_bob")
ADHD = "adhd-focus"


@pytest.fixture
def people(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("SKILLS_STORE", str(tmp_path / "skills.sqlite"))
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    yield fake


def _body():
    return next(s for s in skills.builtins() if s.id == ADHD).body


def _system(client, fake, h):
    fake.llm_reply("ok")
    assert client.post("/v1/assist", headers=h, json={"text": "ciao"}).status_code == 200
    return fake.llm_requests[-1]["messages"][0]["content"]


def _enabled(client, h):
    return {s["id"]: s for s in client.get("/v1/skills", headers=h).json()["skills"]}[ADHD]["enabled"]


def _legacy_store(path, users=()):
    """A skills store as released before §831: schema version 7, tables filled in as they were."""
    c = sqlite3.connect(path)
    runner.migrate(c, skills.MIGRATIONS[:7])
    for u, en in users:
        c.execute("INSERT INTO skill_state (user_id, skill_id, enabled, updated_at) VALUES (?,?,?,0)", (u, ADHD, en))
    c.commit()
    c.close()


# ── new installs: off until somebody picks it ───────────────────────────────

def test_fresh_install_is_standard_until_the_person_picks_focus(client, people):
    assert not skills.style_pin_pending()
    assert _enabled(client, HA) is False
    off = _system(client, people, HA)
    assert _body() not in off and "Active skills" not in off
    r = client.put(f"/v1/skills/{ADHD}/state", json={"enabled": True}, headers=HA)       # the Settings / onboarding choice
    assert r.status_code == 200 and r.json()["enabled"] is True
    assert _body() in _system(client, people, HA)
    assert _body() not in _system(client, people, HB) and _enabled(client, HB) is False  # per person
    client.put(f"/v1/skills/{ADHD}/state", json={"enabled": False}, headers=HA)          # Standard again, explicit
    assert _system(client, people, HA) == off


def test_personal_prompt_with_the_style_off_is_unchanged(client, people):
    """Off = the prompt of an install that never had the skill: nothing of it is left in the text."""
    off = _system(client, people, HA)
    assert "Write for someone who struggles" not in off and "Skill" not in off


# ── upgrades: nobody's behaviour changes silently ───────────────────────────

def test_upgrade_keeps_the_old_default_until_everybody_is_pinned(client, people, tmp_path):
    _legacy_store(tmp_path / "skills.sqlite", users=[("bob", 0)])        # bob had switched it off himself
    assert skills.style_pin_pending()
    assert _enabled(client, HA) is True and _body() in _system(client, people, HA)     # alice never chose: still on
    assert _enabled(client, HB) is False                                  # bob's own choice stands
    n = skills.pin_style(["alice", "bob", "carol"])
    assert n == 2 and not skills.style_pin_pending()                      # alice and carol pinned; bob left as he was
    rows = {r["user_id"]: r["enabled"] for r in skills.store().rows("SELECT user_id, enabled FROM skill_state WHERE skill_id=?", (ADHD,))}
    assert rows == {"alice": 1, "bob": 0, "carol": 1}
    assert _enabled(client, HA) is True and _body() in _system(client, people, HA)     # same prompt after the pin
    assert _enabled(client, HB) is False
    assert skills.entries("dave")[[e.skill.id for e in skills.entries("dave")].index(ADHD)].enabled is False   # newcomers: opt-in


def test_pin_is_idempotent_and_respects_an_install_default_that_is_off(people, tmp_path):
    _legacy_store(tmp_path / "skills.sqlite")
    assert skills.pin_style(["alice"]) == 1 and skills.pin_style(["alice", "bob"]) == 0   # the second run does nothing
    _legacy_store(tmp_path / "off.sqlite")
    import os
    os.environ["SKILLS_STORE"] = str(tmp_path / "off.sqlite")
    try:
        skills.set_default(ADHD, "admin", default_on=False)               # an administrator had switched it off for all
        assert skills.style_pin_pending()
        assert skills.pin_style(["alice", "bob"]) == 0                    # they are off already: nothing to pin
        assert not skills.style_pin_pending()
    finally:
        os.environ["SKILLS_STORE"] = str(tmp_path / "skills.sqlite")


def test_pin_does_not_run_on_a_new_install(people):
    assert skills.pin_style(["alice"]) == 0
    assert skills.store().rows("SELECT * FROM skill_state") == []


def test_worker_pins_active_people_from_the_registry_and_retries_when_it_is_down(people, tmp_path, monkeypatch):
    _legacy_store(tmp_path / "skills.sqlite")
    from assist import brain

    async def down():
        return {"users": {}, "primary": ""}
    monkeypatch.setattr(brain, "registry", down)
    assert asyncio.run(style_pin.run_once()) is None and skills.style_pin_pending()       # mem0-api not up: try again

    async def up():
        return {"users": {"alice": {"kind": "human", "active": True}, "bob": {"kind": "human", "active": False},
                          "family": {"kind": "shared", "active": True}, "agent1": {"kind": "agent", "active": True}}}
    monkeypatch.setattr(brain, "registry", up)
    assert asyncio.run(style_pin.run_once()) == 1                          # only the active person
    assert not skills.style_pin_pending()
    assert asyncio.run(style_pin.run_once()) is None                       # done: a restart does nothing
    assert [r["user_id"] for r in skills.store().rows("SELECT user_id FROM skill_state")] == ["alice"]


def test_the_skill_text_points_at_settings_not_studio():
    body = _body()
    assert "Settings → Response style" in body and "Studio → Skill" not in body
    assert not any(ord(c) > 0x2FFF for c in body.replace("→", ""))         # English prompt text
