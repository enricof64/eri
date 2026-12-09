# SPDX-License-Identifier: AGPL-3.0-only
"""Hub API tests (SPEC 42.12): one catalogue of bundled presets and
configured hubs, with consent before installation. Fictional data: alice=admin, bob."""
import json

import httpx
import pytest

from assist.hub import catalog, permissions
from assist.skills import collection
from conftest import bearer
from test_skills_catalog import _sha_bytes, multi, people, URL2  # noqa: F401

HA = bearer("sbmcp_alice")
HB = bearer("sbmcp_bob")


@pytest.fixture(autouse=True)
def _clear_state_between_tests(monkeypatch, tmp_path):
    """A fresh agents store, no cached index, no hub env, for each test."""
    catalog.clear_cache()
    monkeypatch.setenv("AGENTS_STORE", str(tmp_path / "agents.sqlite"))
    monkeypatch.delenv("HUB_EXTRA_URLS", raising=False)
    monkeypatch.delenv("HUB_ALLOW_UNVERIFIED_WRITES", raising=False)
    monkeypatch.delenv("SKILLS_HUB_URL", raising=False)
    yield


@pytest.fixture
def hubenv(multi, monkeypatch):  # noqa: F811
    """Add second hub with Scribe agent for testing unverified writes."""
    multi.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                   {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    multi.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    multi.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")

    monkeypatch.setenv("SKILLS_HUB_URL", URL2)

    WRITER = json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False)

    base = "hub.example/v2"
    multi.routes[f"GET {base}/agents/scribe/agent.json"] = lambda r: httpx.Response(
        200, text=WRITER, headers={"content-type": "text/plain"})

    scribe_sha = _sha_bytes(WRITER)
    multi.state["index"]["agents"].append({
        "id": "scribe",
        "name": "Scribe",
        "languages": ["en"],
        "sha256": scribe_sha,
        "path": "agents/scribe/agent.json",
        "version": "2",
        "licence": "MIT",
        "requires": {
            "eri_tools": ["ask_brain", "remember"],
            "connectors": [],
            "tool_servers": [],
            "device": False
        }
    })

    yield multi


def test_catalog_bundled_and_hubs(client, people):  # noqa: F811
    """GET /v1/hub/catalog lists bundled items."""
    r = client.get("/v1/hub/catalog", headers=HA)
    assert r.status_code == 200, r.text
    data = r.json()

    hub_ids = {h["id"] for h in data["hubs"]}
    assert "bundled" in hub_ids

    items = data["items"]
    bundled_items = {i["id"]: i for i in items if i["hub"] == "bundled"}
    assert "eri-chef" in bundled_items
    assert bundled_items["eri-chef"]["kind"] == "agent"
    assert bundled_items["eri-chef"]["badge"] == "bundled"
    assert bundled_items["eri-chef"]["verified"] is True

    assert "adhd-focus" in bundled_items
    assert bundled_items["adhd-focus"]["kind"] == "skill"


def test_catalog_with_hub(client, hubenv):
    """GET /v1/hub/catalog includes configured hub items."""
    r = client.get("/v1/hub/catalog", headers=HA)
    assert r.status_code == 200, r.text
    data = r.json()

    hub_ids = {h["id"] for h in data["hubs"]}
    assert "bundled" in hub_ids
    assert "default" in hub_ids

    items = data["items"]
    hub_items = {i["id"]: i for i in items if i["hub"] == "default"}
    assert "tutor" in hub_items
    assert "scribe" in hub_items
    assert "focus" in hub_items
    assert hub_items["focus"]["kind"] == "skill"


def test_catalog_filter_by_kind(client, hubenv):
    """GET /v1/hub/catalog?kind=skill filters items."""
    r = client.get("/v1/hub/catalog?kind=skill&lang=en", headers=HA)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert all(i["kind"] == "skill" for i in items)


def test_catalog_invalid_kind(client, hubenv):
    """GET /v1/hub/catalog?kind=invalid returns 422."""
    r = client.get("/v1/hub/catalog?kind=invalid", headers=HA)
    assert r.status_code == 422, r.text
    assert "hub.kind" in r.text


def test_permissions_unverified_agent(client, hubenv):
    """GET /v1/hub/items/default/agent/tutor/permissions lists tools."""
    r = client.get("/v1/hub/items/default/agent/tutor/permissions?lang=en", headers=HA)
    assert r.status_code == 200, r.text
    data = r.json()

    item = data["item"]
    assert item["id"] == "tutor"
    assert item["verified"] is False
    assert item["badge"] == "other"

    perms = data["permissions"]
    tools = {e["tool"] for e in perms["entries"]}
    assert "ask_brain" in tools
    assert perms["connectors"] == ["mealie"]
    assert data["blocked"] is None


def test_permissions_scribe_unverified_writes(client, hubenv):
    """Scribe writes, unverified, so blocked."""
    r = client.get("/v1/hub/items/default/agent/scribe/permissions?lang=en", headers=HA)
    assert r.status_code == 200, r.text
    data = r.json()

    perms = data["permissions"]
    assert "remember" in perms["tools_write"]
    assert data["blocked"] == "hub.unverified_writes"


def test_install_scribe_no_tools_fails(client, hubenv):
    """POST /v1/hub/install without tools -> 422 hub.consent_required."""
    scribe_sha = _sha_bytes(json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False))

    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en"
    })
    assert r.status_code == 422, r.text
    assert "hub.consent_required" in r.text


def test_install_scribe_unknown_tool_fails(client, hubenv):
    """POST /v1/hub/install with unknown tool -> 422."""
    scribe_sha = _sha_bytes(json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False))

    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en",
        "tools": ["nope"]
    })
    assert r.status_code == 422, r.text
    assert "hub.consent_unknown" in r.text


def test_install_scribe_unverified_no_confirm_fails(client, hubenv):
    """POST /v1/hub/install unverified without confirm -> 422."""
    scribe_sha = _sha_bytes(json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False))

    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en",
        "tools": ["ask_brain"]
    })
    assert r.status_code == 422, r.text
    assert "hub.confirm_unverified" in r.text


def test_install_scribe_unverified_writes_fails(client, hubenv):
    """POST /v1/hub/install unverified + writes -> 403."""
    scribe_sha = _sha_bytes(json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False))

    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en",
        "tools": ["ask_brain", "remember"],
        "confirm_unverified": True
    })
    assert r.status_code == 403, r.text
    assert "hub.unverified_writes" in r.text


def test_install_scribe_read_only_succeeds(client, hubenv):
    """POST /v1/hub/install unverified but read-only -> 201."""
    scribe_sha = _sha_bytes(json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False))

    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en",
        "tools": ["ask_brain"],
        "confirm_unverified": True
    })
    assert r.status_code == 201, r.text
    agent = r.json()["agent"]
    assert agent["tools"] == ["ask_brain"]
    assert agent["consent"]["tools"] == ["ask_brain"]
    assert agent["consent"]["declined"] == ["remember"]


def test_install_scribe_wrong_sha_fails(client, hubenv):
    """POST /v1/hub/install with wrong sha256 -> 409."""
    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": "0" * 64,
        "lang": "en",
        "tools": ["ask_brain"],
        "confirm_unverified": True
    })
    assert r.status_code == 409, r.text
    assert "agents.hub_changed" in r.text


def test_install_missing_sha_fails(client, hubenv):
    """POST /v1/hub/install without sha256 -> 422."""
    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "lang": "en",
        "tools": ["ask_brain"],
        "confirm_unverified": True
    })
    assert r.status_code == 422, r.text
    assert "hub.sha256_required" in r.text


def test_install_duplicate_fails(client, hubenv):
    """Installing same agent twice -> 409."""
    scribe_sha = _sha_bytes(json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False))

    r1 = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en",
        "tools": ["ask_brain"],
        "confirm_unverified": True
    })
    assert r1.status_code == 201, r1.text

    r2 = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en",
        "tools": ["ask_brain"],
        "confirm_unverified": True
    })
    assert r2.status_code == 409, r2.text
    assert "agents.preset_installed" in r2.text


def test_allow_unverified_writes_env(client, hubenv, monkeypatch):
    """With HUB_ALLOW_UNVERIFIED_WRITES=1, unverified writes allowed."""
    monkeypatch.setenv("HUB_ALLOW_UNVERIFIED_WRITES", "1")
    catalog.clear_cache()

    scribe_sha = _sha_bytes(json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False))

    r = client.post("/v1/hub/install", headers=HB, json={
        "hub": "default",
        "kind": "agent",
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en",
        "tools": ["ask_brain", "remember"],
        "confirm_unverified": True
    })
    assert r.status_code == 201, r.text
    agent = r.json()["agent"]
    assert set(agent["tools"]) == {"ask_brain", "remember"}

    r = client.get("/v1/hub/catalog", headers=HB)
    assert r.status_code == 200
    assert r.json()["unverified_writes_allowed"] is True


def test_multiuser_installed_id(client, hubenv):
    """After alice installs tutor, bob's catalog shows different."""
    r = client.get("/v1/hub/items/default/agent/tutor/permissions?lang=en", headers=HA)
    tutor_sha = r.json()["sha256"]

    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "agent",
        "id": "tutor",
        "sha256": tutor_sha,
        "lang": "en",
        "tools": ["ask_brain"],
        "confirm_unverified": True
    })
    assert r.status_code == 201, r.text
    alice_id = r.json()["agent"]["id"]

    r = client.get("/v1/hub/catalog", headers=HA)
    alice_items = {i["id"]: i for i in r.json()["items"] if i["id"] == "tutor"}
    assert alice_items["tutor"]["installed_id"] == alice_id

    r = client.get("/v1/hub/catalog", headers=HB)
    bob_items = {i["id"]: i for i in r.json()["items"] if i["id"] == "tutor"}
    assert bob_items["tutor"]["installed_id"] is None


def test_legacy_hub_install_admin_only(client, hubenv, monkeypatch):
    """POST /v1/agents/hub/install with unconfigured URL -> 403."""
    monkeypatch.delenv("SKILLS_HUB_URL", raising=False)
    catalog.clear_cache()

    scribe_sha = _sha_bytes(json.dumps({
        "name": "Scribe",
        "description": "Keeps notes.",
        "tools": ["ask_brain", "remember"],
        "starters": [],
        "instructions": "You are Scribe."
    }, ensure_ascii=False))

    r = client.post("/v1/agents/hub/install", headers=HB, json={
        "url": URL2,
        "id": "scribe",
        "sha256": scribe_sha,
        "lang": "en"
    })
    assert r.status_code == 403, r.text
    assert "hub.admin_only" in r.text


def test_install_bundled_chef(client, hubenv):
    """POST /v1/hub/install bundled agent."""
    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "bundled",
        "kind": "agent",
        "id": "eri-chef",
        "tools": ["ask_brain", "web_search"]
    })
    assert r.status_code == 201, r.text
    agent = r.json()["agent"]
    assert set(agent["tools"]) == {"ask_brain", "web_search"}
    assert agent["hub"]["ref"] == "bundled/eri-chef"


def test_trusted_not_assigned_in_source():
    """Hub code never assigns to 'trusted' field from hub data."""
    import os
    import re

    hub_dir = os.path.join(os.path.dirname(__file__), "..", "assist", "hub")

    # This pattern looks for lines that assign trusted FROM the hub/index
    # but entry["trusted"] = False is OK (initializing the entry)
    bad_patterns = [
        r'\["trusted"\]\s*=\s*.*\[.*"trusted"',  # e.g., entry["trusted"] = e["trusted"]
        r'\.trusted\s*=\s*.*\.trusted',  # e.g., item.trusted = data.trusted
    ]

    for fname in ["routes.py", "catalog.py", "permissions.py"]:
        fpath = os.path.join(hub_dir, fname)
        with open(fpath) as f:
            lines = f.readlines()
        for i, line in enumerate(lines, 1):
            if line.strip().startswith("#"):
                continue
            for pattern in bad_patterns:
                if re.search(pattern, line):
                    pytest.fail(f"{fname}:{i} reads 'trusted' from hub: {line.strip()}")


def test_skill_permissions(client, hubenv):
    """GET /v1/hub/items/default/skill/focus/permissions returns body."""
    r = client.get("/v1/hub/items/default/skill/focus/permissions?lang=en", headers=HA)
    assert r.status_code == 200, r.text
    data = r.json()

    item = data["item"]
    assert item["id"] == "focus"
    assert "One thing" in item["body"]

    perms = data["permissions"]
    assert perms["writes"] is False


def test_install_skill_unverified_needs_confirm(client, hubenv):
    """POST /v1/hub/install skill unverified -> 422."""
    r = client.get("/v1/hub/items/default/skill/focus/permissions?lang=en", headers=HA)
    focus_sha = r.json()["sha256"]

    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "default",
        "kind": "skill",
        "id": "focus",
        "sha256": focus_sha,
        "lang": "en"
    })
    assert r.status_code == 422, r.text
    assert "hub.confirm_unverified" in r.text


def test_install_bundled_skill_fails(client, hubenv):
    """POST /v1/hub/install bundled skill -> 409."""
    r = client.post("/v1/hub/install", headers=HA, json={
        "hub": "bundled",
        "kind": "skill",
        "id": "adhd-focus"
    })
    assert r.status_code == 409, r.text
    assert "skills.already_installed" in r.text


def test_canonical_repo():
    """canonical_repo maps legacy names."""
    assert catalog.canonical_repo("EnricoFerrero64/second-brain-hub") == catalog.OFFICIAL_REPO
    assert catalog.canonical_repo("enricof64/eri-hub") == "enricof64/eri-hub"
    assert catalog.canonical_repo("acme/hub") == "acme/hub"


def test_is_official():
    """is_official recognizes official hub URLs."""
    assert catalog.is_official("https://github.com/enricof64/eri-hub") is True
    assert catalog.is_official("https://github.com/EnricoFerrero64/second-brain-hub/tree/main") is True
    assert catalog.is_official("https://raw.githubusercontent.com/enricof64/eri-hub/main/index.json") is True
    assert catalog.is_official("https://hub.example/index.json") is False
    assert catalog.is_official("https://github.com/acme/eri-hub") is False


def test_parse_index_canonical_repo():
    """parse_index canonicalizes the repo name."""
    index_text = json.dumps({
        "format": "second-brain-hub/index",
        "version": 1,
        "repo": "EnricoFerrero64/second-brain-hub",
        "skills": []
    })
    parsed = collection.parse_index(index_text)
    assert parsed["homepage"] == "https://github.com/enricof64/eri-hub"


# ── what an install records, the legacy routes, a second person ─────────────

SCRIBE = json.dumps({"name": "Scribe", "description": "Keeps notes.", "tools": ["ask_brain", "remember"],
                     "starters": [], "instructions": "You are Scribe."}, ensure_ascii=False)


def test_install_records_the_hub_and_its_base(client, hubenv):
    body = {"hub": "default", "kind": "agent", "id": "scribe", "sha256": _sha_bytes(SCRIBE), "lang": "en",
            "tools": ["ask_brain"], "confirm_unverified": True}
    r = client.post("/v1/hub/install", headers=HA, json=body)
    assert r.status_code == 201, r.text
    a = r.json()["agent"]
    assert a["hub"]["ref"] == "hub.example/scribe" and a["hub"]["version"] == "2"
    assert a["hub"]["sha256"] == _sha_bytes(SCRIBE)
    ns = [v["n"] for v in client.get(f"/v1/agents/{a['id']}/versions", headers=HA).json()["versions"]]
    assert a["hub"]["base"] in ns
    # an edit keeps where it came from (PATCH cannot touch the hub fields)
    r = client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"instructions": "Mine now."})
    assert r.status_code == 200 and r.json()["hub"] == a["hub"]
    # bob installs his own copy from the same hub; alice's stays hers
    r = client.post("/v1/hub/install", headers=HB, json=body)
    assert r.status_code == 201 and r.json()["agent"]["owner"] == "bob"


def test_legacy_hub_install_for_an_admin_follows_the_same_rules(client, hubenv, monkeypatch):
    monkeypatch.delenv("SKILLS_HUB_URL", raising=False)
    body = {"url": URL2, "id": "scribe", "sha256": _sha_bytes(SCRIBE), "lang": "en"}
    r = client.post("/v1/agents/hub/install", headers=HA, json=body)       # writes, unverified
    assert r.status_code == 403 and "hub.unverified_writes" in r.text, r.text
    r = client.post("/v1/agents/hub/install", headers=HA, json={**body, "tools": ["ask_brain"]})
    assert r.status_code == 201, r.text
    a = r.json()["agent"]
    assert a["tools"] == ["ask_brain"] and a["consent"]["tools"] == ["ask_brain"]
    assert a["hub"]["ref"] == "hub.example/scribe"


def test_legacy_preset_install_records_a_full_consent(client, hubenv):
    perms = client.get("/v1/hub/items/bundled/agent/eri-chef/permissions", headers=HB).json()
    assert perms["verified"] and perms["badge"] == "bundled" and perms["blocked"] is None
    r = client.post("/v1/agents/presets/eri-chef/install", headers=HB, json={})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["hub"]["ref"] == "bundled/eri-chef" and a["hub"]["sha256"] == perms["sha256"]
    assert a["consent"]["tools"] == [e["tool"] for e in perms["permissions"]["entries"]]
    # a consent with fewer tools installs fewer tools
    r = client.post("/v1/agents/presets/eri-chef/install", headers=HA, json={"tools": ["ask_brain"]})
    assert r.status_code == 201 and r.json()["tools"] == ["ask_brain"]
    assert client.post("/v1/agents/presets/eri-chef/install", headers=HA,
                       json={"tools": ["mail_send"]}).status_code == 409     # already installed
    r = client.post("/v1/agents/presets/eri-agenda/install", headers=HA, json={"tools": ["nope"]})
    assert r.status_code == 422 and "hub.consent_unknown" in r.text


def test_hub_skill_install_records_its_base(client, hubenv):
    pv = client.get("/v1/hub/items/default/skill/focus/permissions?lang=en", headers=HA).json()
    assert pv["permissions"]["writes"] is False and "One thing" in pv["item"]["body"]
    body = {"hub": "default", "kind": "skill", "id": "focus", "sha256": pv["sha256"], "lang": "en",
            "confirm_unverified": True}
    r = client.post("/v1/hub/install", headers=HA, json={**body, "sha256": "0" * 64})
    assert r.status_code == 409 and "skills.import_changed" in r.text
    r = client.post("/v1/hub/install", headers=HA, json=body)
    assert r.status_code == 201, r.text
    sid = r.json()["skill"]["id"]
    s = next(x for x in client.get("/v1/skills", headers=HA).json()["skills"] if x["id"] == sid)
    assert s["enabled"] and s["hub"]["ref"] == "hub.example/focus" and s["hub"]["base_sha256"] == s["sha256"]
    items = {i["key"]: i for i in client.get("/v1/hub/catalog?kind=skill&lang=en", headers=HA).json()["items"]}
    assert items["default:skill:focus"]["installed_id"] == sid
    bob = {i["key"]: i for i in client.get("/v1/hub/catalog?kind=skill&lang=en", headers=HB).json()["items"]}
    assert bob["default:skill:focus"]["installed_id"] is None
    # editing the text keeps the base
    r = client.patch(f"/v1/skills/{sid}", headers=HA, json={"body": "My own version."})
    assert r.status_code == 200, r.text
    s2 = next(x for x in client.get("/v1/skills", headers=HA).json()["skills"] if x["id"] == sid)
    assert s2["hub"] == s["hub"] and s2["sha256"] != s["sha256"]


def test_one_tap_catalog_install_records_the_hub(client, hubenv):
    r = client.post("/v1/skills/catalog/install", headers=HB, json={"hub_id": "focus", "lang": "en"})
    assert r.status_code == 201, r.text
    s = next(x for x in client.get("/v1/skills", headers=HB).json()["skills"] if x["id"] == r.json()["id"])
    assert s["hub"]["ref"] == "hub.example/focus"


def test_unknown_hub_and_item(client, hubenv):
    assert client.get("/v1/hub/items/xdeadbeef00/agent/scribe/permissions", headers=HA).status_code == 404
    assert client.get("/v1/hub/items/default/agent/nope/permissions", headers=HA).status_code == 404
    assert client.get("/v1/hub/items/bundled/skill/nope/permissions", headers=HA).status_code == 404
    r = client.get("/v1/hub/items/default/agent/scribe/permissions?commit=main", headers=HA)
    assert r.status_code == 422


def test_extra_hub_that_cannot_be_read(client, hubenv, monkeypatch):
    monkeypatch.setenv("HUB_EXTRA_URLS", "https://broken.example/index.json")
    d = client.get("/v1/hub/catalog", headers=HA).json()
    bad = [h for h in d["hubs"] if h["url"] == "https://broken.example/index.json"]
    assert len(bad) == 1 and bad[0]["error"] and bad[0]["id"].startswith("x")
    assert any(i["id"] == "scribe" for i in d["items"])            # the rest is still listed


def test_official_badge_needs_the_github_host():
    assert catalog.is_official("https://github.com/enricof64/eri-hub.git")
    assert not catalog.is_official("https://evil.example/github.com/enricof64/eri-hub/index.json")
    assert not catalog.is_official("http://github.com/enricof64/eri-hub")


# ── a hub split into part indexes (`more`, SPEC §852) ────────────────────────

def _part_skill(sid, tags=("collection:cmds", "command")):
    return {"id": sid, "name": sid, "description": f"The {sid} command.", "languages": ["en"], "mode": "on_request",
            "version": "1", "licence": "MIT", "tags": list(tags), "sha256": "a" * 64,
            "path": f"skills/{sid}/SKILL.md", "variants": {}, "source": {"kind": "original"}}


def _with_part(world, part, more=None):
    world.state["index"]["more"] = more or [{"path": "index-cmds.json", "collection": "cmds", "skills": len(part["skills"]),
                                              "agents": 0}]
    world.routes["GET hub.example/v2/index-cmds.json"] = lambda r: httpx.Response(
        200, text=json.dumps(part), headers={"content-type": "application/json"})


def test_a_part_index_adds_its_items_to_the_hub(client, multi):  # noqa: F811
    part = {"format": "second-brain-hub/index", "version": 1, "repo": "x/y",
            "skills": [_part_skill("cmd-aside"), _part_skill("cmd-plan")], "agents": []}
    _with_part(multi, part)
    ids = [s["path"] for s in client.post("/v1/skills/collection/preview", headers=HA,
                                           json={"url": URL2, "lang": "en"}).json()["skills"]]
    assert "focus" in ids and "cmd-aside" in ids and "cmd-plan" in ids


def test_an_index_without_more_reads_exactly_as_before(client, multi):  # noqa: F811
    ids = [s["path"] for s in client.post("/v1/skills/collection/preview", headers=HA,
                                           json={"url": URL2, "lang": "en"}).json()["skills"]]
    assert ids == ["focus"]


def test_a_missing_or_unsafe_part_is_skipped_not_fatal(client, multi):  # noqa: F811
    part = {"format": "second-brain-hub/index", "version": 1, "repo": "x/y", "skills": [_part_skill("cmd-aside")], "agents": []}
    more = [{"path": "index-gone.json"}, {"path": "../index-cmds.json"}, {"path": "https://evil.example/index-x.json"},
            {"path": "skills/focus/SKILL.md"}, {"path": "index-cmds.json"}, "index-cmds.json", 7]
    _with_part(multi, part, more=more)
    multi.routes["GET hub.example/v2/index-gone.json"] = lambda r: httpx.Response(404, text="not found")
    ids = [s["path"] for s in client.post("/v1/skills/collection/preview", headers=HA,
                                           json={"url": URL2, "lang": "en"}).json()["skills"]]
    assert ids == ["focus", "cmd-aside"]


def test_parts_cannot_chain_and_an_id_is_never_replaced(client, multi):  # noqa: F811
    clash = _part_skill("focus")
    clash["name"] = "impostor"
    part = {"format": "second-brain-hub/index", "version": 1, "repo": "x/y",
            "skills": [clash, _part_skill("cmd-aside")], "agents": [],
            "more": [{"path": "index-deeper.json"}]}
    _with_part(multi, part)
    multi.routes["GET hub.example/v2/index-deeper.json"] = lambda r: (_ for _ in ()).throw(AssertionError("a part's `more` was followed"))
    d = client.post("/v1/skills/collection/preview", headers=HA, json={"url": URL2, "lang": "en"}).json()
    names = {s["path"]: s["name"] for s in d["skills"]}
    assert names["focus"] == "focus" and "cmd-aside" in names and len(d["skills"]) == 2
