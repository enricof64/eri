# SPDX-License-Identifier: AGPL-3.0-only
"""Hub store migrations (SPEC §42.12): additive migrations for agent and skill hub metadata.

Tests for agents.sqlite migration 5 (agent_hub) and skills.sqlite migration 5
(skills_hub), and their set_hub() methods.
"""
import os
import sqlite3
import tempfile
from typing import Any, Dict, List

import pytest

from assist.agents import service as agents_service
from assist.agents.store import MIGRATIONS as AGENT_MIGRATIONS, AgentStore, _decode
from assist.history import migrations as _runner
from assist import skills


# ── Agents hub migration ────────────────────────────────────────────────────────

def test_agent_hub_migration_additive(tmp_path):
    """Migration 5 adds hub columns without losing existing agent data."""
    db_path = str(tmp_path / "agents.sqlite")

    # Build at schema version 4 by running only MIGRATIONS[:4]
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _runner.migrate(conn, AGENT_MIGRATIONS[:4])
    conn.close()

    # Insert one agent row with raw SQL (no hub columns)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO agents (id, owner, name, description, tools, knowledge, starters, "
        "meta, archived, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("agent-1", "alice", "Chef", "cooking help", '["web_search"]', "[]", "[]",
         '{"source":"builtin"}', 0, 1000.0, 1000.0))
    conn.commit()
    conn.close()

    # Reset the migrated cache so AgentStore re-runs migrations
    AgentStore._migrated.clear()

    # Open with AgentStore and run the full migration list (including 5)
    store = AgentStore(db_path)
    a = store.get("agent-1")

    # Old row is intact (hub columns exist but are None)
    assert a is not None
    assert a["name"] == "Chef"
    assert a["tools"] == ["web_search"]
    assert a.get("hub_ref") is None
    assert a.get("hub_version") is None
    assert a.get("hub_sha256") is None
    assert a.get("hub_base") is None

    # PRAGMA table_info shows the new columns
    conn = sqlite3.connect(db_path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(agents)").fetchall()}
    assert "hub_ref" in columns
    assert "hub_version" in columns
    assert "hub_sha256" in columns
    assert "hub_base" in columns
    conn.close()


def test_agent_set_hub(tmp_path):
    """AgentStore.set_hub() sets hub metadata."""
    db_path = str(tmp_path / "agents.sqlite")
    store = AgentStore(db_path)

    # Create an agent
    a = store.create("alice", {"name": "Chef", "description": "cooking"})
    aid = a["id"]

    # Initially no hub
    a = store.get(aid)
    assert a.get("hub_ref") is None

    # set_hub updates the columns
    store.set_hub(aid, "github/alice/hub@main", "1.0.0", "abc123def456", 2)

    a = store.get(aid)
    assert a["hub_ref"] == "github/alice/hub@main"
    assert a["hub_version"] == "1.0.0"
    assert a["hub_sha256"] == "abc123def456"
    assert a["hub_base"] == 2


def test_agent_hub_not_updatable_via_patch(tmp_path):
    """Agent PATCH does not change hub fields (they are not in UPDATABLE)."""
    db_path = str(tmp_path / "agents.sqlite")
    store = AgentStore(db_path)

    a = store.create("alice", {"name": "Chef", "description": "cooking"})
    aid = a["id"]
    store.set_hub(aid, "github/alice/hub@main", "1.0.0", "abc123", 1)

    # Try to patch with hub fields (should be ignored because they are not in UPDATABLE)
    store.update(aid, {"name": "New Name", "hub_ref": "different/ref"})

    a = store.get(aid)
    assert a["name"] == "New Name"  # patched
    assert a["hub_ref"] == "github/alice/hub@main"  # unchanged


def test_service_public_includes_hub_when_present(tmp_path):
    """service.public() adds 'hub' dict only when hub_ref is present."""
    db_path = str(tmp_path / "agents.sqlite")
    store = AgentStore(db_path)

    a = store.create("alice", {"name": "Chef", "description": "cooking"})
    aid = a["id"]

    # Without hub
    a = store.get(aid)
    pub = agents_service.public(a)
    assert "hub" not in pub  # hub key is not present when hub_ref is None

    # With hub
    store.set_hub(aid, "bundled/chef", "1.0", "sha256abc", 5)
    a = store.get(aid)
    pub = agents_service.public(a)
    assert pub["hub"] == {"ref": "bundled/chef", "version": "1.0",
                          "sha256": "sha256abc", "base": 5}


def test_service_public_includes_consent_when_present(tmp_path):
    """service.public() adds 'consent' from meta if present."""
    db_path = str(tmp_path / "agents.sqlite")
    store = AgentStore(db_path)

    a = store.create("alice", {"name": "Chef", "description": "cooking",
                               "meta": {"consent": ["web_search", "read_url"]}})

    a = store.get(a["id"])
    pub = agents_service.public(a)
    assert pub.get("consent") == ["web_search", "read_url"]


# ── Skills hub migration ────────────────────────────────────────────────────────

def test_skills_hub_migration_additive(tmp_path, monkeypatch):
    """Migration 5 adds hub columns to skills without losing existing skill data."""
    db_path = str(tmp_path / "skills.sqlite")
    monkeypatch.setenv("SKILLS_STORE", db_path)

    # Build at schema version 4
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    _runner.migrate(conn, skills.MIGRATIONS[:4])
    conn.close()

    # Insert one skill row with raw SQL (no hub columns)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO skills (id, owner, name, description, body, mode, sha256, "
        "created_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("my-skill-1", "alice", "My Skill", "A test skill", "Do this", "on_request",
         "sha256xyz", "alice", 2000.0, 2000.0))
    conn.commit()
    conn.close()

    # Reset the migrated cache
    skills.Store._migrated.clear()

    # Open and run migration
    store = skills.Store(db_path)
    s = store.rows("SELECT * FROM skills WHERE id=?", ("my-skill-1",))[0]

    # Old row is intact
    assert s["name"] == "My Skill"
    assert s["body"] == "Do this"
    assert s.get("hub_ref") is None
    assert s.get("hub_version") is None
    assert s.get("base_sha256") is None
    assert s.get("base_body") is None

    # PRAGMA table_info shows the new columns
    conn = sqlite3.connect(db_path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(skills)").fetchall()}
    assert "hub_ref" in columns
    assert "hub_version" in columns
    assert "base_sha256" in columns
    assert "base_body" in columns
    conn.close()


def test_skills_set_hub(tmp_path, monkeypatch):
    """skills.set_hub() sets hub metadata on a skill."""
    db_path = str(tmp_path / "skills.sqlite")
    monkeypatch.setenv("SKILLS_STORE", db_path)

    s = skills.create("alice", "My Skill", "Test skill", "Do this", "on_request", "alice")
    sid = s.id

    # Initially no hub
    s = skills.stored(sid)
    assert s.hub_ref == ""

    # set_hub updates the columns
    skills.set_hub(sid, "github/alice/hub@main", "1.0.0", "abc123def", "Original body")

    s = skills.stored(sid)
    assert s.hub_ref == "github/alice/hub@main"
    assert s.hub_version == "1.0.0"
    assert s.base_sha256 == "abc123def"

    # Check base_body is stored
    store = skills.Store(db_path)
    row = store.rows("SELECT base_body FROM skills WHERE id=?", (sid,))[0]
    assert row["base_body"] == "Original body"


def test_skills_hub_not_updated_via_patch(tmp_path, monkeypatch):
    """skills.update() keeps hub fields unchanged (not in the allowed list)."""
    db_path = str(tmp_path / "skills.sqlite")
    monkeypatch.setenv("SKILLS_STORE", db_path)

    s = skills.create("alice", "My Skill", "Test", "Original body", "on_request", "alice")
    sid = s.id

    skills.set_hub(sid, "github/alice/hub@main", "1.0.0", "abc123", "Original body")

    # Patch the body (allowed)
    s = skills.update(sid, {"body": "New body"})

    # Body changed, hub_ref unchanged
    assert s.body == "New body"
    assert s.hub_ref == "github/alice/hub@main"

    # Stored skill also has hub_ref unchanged
    s = skills.stored(sid)
    assert s.hub_ref == "github/alice/hub@main"


def test_skills_dataclass_hub_defaults(tmp_path, monkeypatch):
    """Skill dataclass has hub fields with empty defaults."""
    db_path = str(tmp_path / "skills.sqlite")
    monkeypatch.setenv("SKILLS_STORE", db_path)

    s = skills.create("alice", "My Skill", "Test", "body", "on_request", "alice")
    assert s.hub_ref == ""
    assert s.hub_version == ""
    assert s.base_sha256 == ""


def test_skills_light_reads_include_hub_fields(tmp_path, monkeypatch):
    """_LIGHT reads include hub_ref, hub_version, base_sha256 but not base_body."""
    db_path = str(tmp_path / "skills.sqlite")
    monkeypatch.setenv("SKILLS_STORE", db_path)

    s = skills.create("alice", "My Skill", "Test", "long body text", "on_request", "alice")
    sid = s.id

    skills.set_hub(sid, "github/alice/hub@main", "2.0.0", "xyz789", "base here")

    # Light read (using _LIGHT query)
    store = skills.Store(db_path)
    row = store.rows(f"SELECT {skills._LIGHT} FROM skills WHERE id=?", (sid,))[0]

    # Hub fields are in the light read
    assert row["hub_ref"] == "github/alice/hub@main"
    assert row["hub_version"] == "2.0.0"
    assert row["base_sha256"] == "xyz789"

    # But base_body is not (it's not in _LIGHT)
    assert "base_body" not in row


def test_skills_view_includes_hub_when_present(tmp_path, monkeypatch):
    """skills.view() adds 'hub' dict only when hub_ref is present."""
    db_path = str(tmp_path / "skills.sqlite")
    monkeypatch.setenv("SKILLS_STORE", db_path)

    s = skills.create("alice", "My Skill", "Test", "body", "on_request", "alice")
    sid = s.id

    # Without hub
    s = skills.stored(sid)
    entry = skills.Entry(skill=s, enabled=True, mode="on_request", default_on=False,
                         default_mode="on_request")
    view = skills.view(entry, "alice", admin=False)
    assert "hub" not in view  # hub key is not present when hub_ref is empty

    # With hub
    skills.set_hub(sid, "bundled/skill", "1.0", "sha256", "base")
    s = skills.stored(sid)
    entry = skills.Entry(skill=s, enabled=True, mode="on_request", default_on=False,
                         default_mode="on_request")
    view = skills.view(entry, "alice", admin=False)
    assert view["hub"] == {"ref": "bundled/skill", "version": "1.0", "base_sha256": "sha256"}
