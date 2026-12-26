# SPDX-License-Identifier: MPL-2.0
"""ERI Tarot (SPEC §43): the packaged preset and the «Tool sources» template
for an existing Tarot install's MCP server (tarot-mcp, a separate project).

Fictional users only (`alice`, `bob`, `carol`, see test_agent_studio.py).
"""
import fnmatch
import json
from pathlib import Path

import pytest

import fake_mcp
from test_agent_studio import A, B, PACKAGED_KEYS, fam, mcp_url  # noqa: F401 - fixtures

from assist.agents import routing_eval
from assist.mcp_client import registry, templates

PRESET = json.loads((Path(__file__).resolve().parents[1] / "bundles" / "tarot" / "presets" / "eri-tarot.json")
                    .read_text(encoding="utf-8"))

# What the agent needs from tarot-mcp, and what it must never reach.
NEEDED = ["how_tarot_works", "reading_guide", "list_spreads", "get_spread", "list_cards", "get_card",
          "create_reading", "analyze_reading", "analysis_state", "wait_for_analysis", "get_analysis",
          "get_reading", "list_readings", "list_topics", "get_topic", "create_topic",
          "add_reading_to_topic", "add_note", "patch_reading"]
FORBIDDEN = ["delete_reading", "delete_expert_session", "create_expert_session", "unlink_topics",
             "create_daily_draw", "send_reading_chat_message", "send_topic_chat_message",
             "update_topic", "create_project", "holistic_expert_session"]


def _allowed(tool: str) -> bool:
    exposed = registry.exposed_name("tarot", tool)
    return registry.matches(PRESET["tools"], "tarot", tool, exposed)


def test_preset_has_the_packaged_format_and_english_instructions():
    assert list(PRESET) == PACKAGED_KEYS
    assert PRESET["name"] == "ERI Tarot" and PRESET["emoji"] == "🔮"
    assert PRESET["visibility"] == "private" and PRESET["model"] is None
    assert 1 <= len(PRESET["starters"]) <= 8
    text = PRESET["instructions"]
    # model-facing text is English; the Italian variant (i18n.it) keeps answering in Italian by default
    assert text.startswith("You are the ERI Tarot agent") and "(default Italian)" not in text
    assert "(default Italian)" in PRESET["i18n"]["it"]["instructions"]
    # the flow the owner asked for, step by step
    for must in ("list_spreads", "get_spread", "bottom_card", "create_reading", "analyze=true",
                 "wait_for_analysis", "link", "list_topics", "add_reading_to_topic", "ask_user",
                 "photo", "user_ids"):
        assert must in text, must


def test_preset_tools_reach_what_is_needed_and_nothing_destructive():
    for t in NEEDED:
        assert _allowed(t), t
    for t in FORBIDDEN:
        assert not _allowed(t), t
    # every server tool is a pattern: a literal would be dropped by an install
    # made before the server exists (agents.service._tools)
    assert all("*" in t for t in PRESET["tools"] if t.startswith("mcp__"))
    assert {t for t in PRESET["tools"] if not t.startswith("mcp__")} == {"ask_user"}
    assert all(fnmatch.fnmatchcase(t, "mcp__tarot__*") for t in PRESET["tools"] if t.startswith("mcp__"))


def test_template_builds_the_tarot_mcp_server(tarot_bundle):
    tp = templates.get("eri-tarot")
    assert tp["group"] == "eri" and tp["agent"]["preset"] == "eri-tarot"
    body = templates.build(tp, {"token": "sbmcp_fake"})
    assert body["url"] == "http://tarot-mcp:8766/mcp" and body["type"] == "mcp"
    assert body["slug"] == "tarot" and body["offer_to_eri"] is False
    assert body["auth"] == {"header": "Authorization", "value": "Bearer sbmcp_fake"}
    # wait_for_analysis waits up to ~100 s server side: the server timeout
    # must cover it and stay within ServerIn's limit (120)
    assert 100 < body["timeout_s"] <= 120
    custom = templates.build(tp, {"base": "http://tarot.example.test:8766/", "token": "t"})
    assert custom["url"] == "http://tarot.example.test:8766/mcp"
    with pytest.raises(Exception):
        templates.build(tp, {})                     # the server always wants a token
    pub = templates.public(tp, "it")
    assert "sbmcp" not in json.dumps(pub["fields"][0]) and pub["agent_preset"] == "eri-tarot"


def test_preset_is_on_the_shelf_and_installs_once_per_person(client, fam, tarot_bundle):  # noqa: F811
    d = client.get("/v1/agents/templates?lang=it", headers=A).json()
    tarot = next(p for p in d["presets"] if p["id"] == "eri-tarot")
    assert tarot["servers"] == ["tarot"] and tarot["missing_servers"] == ["tarot"]
    r = client.post("/v1/agents/presets/eri-tarot/install", json={}, headers=A)
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["name"] == "ERI Tarot" and a["visibility"] == "private"
    assert a["tools"] == PRESET["tools"]               # patterns survive without the server
    assert client.post("/v1/agents/presets/eri-tarot/install", json={}, headers=A).status_code == 409
    # bob gets his own copy, alice's stays hers
    rb = client.post("/v1/agents/presets/eri-tarot/install", json={}, headers=B)
    assert rb.status_code == 201 and rb.json()["id"] != a["id"]


def test_template_server_drafts_the_tarot_preset(client, fam, mcp_url, tarot_bundle):  # noqa: F811
    r = client.post("/v1/mcp/templates/eri-tarot",
                    json={"values": {"base": mcp_url, "token": "sbmcp_fake"}, "enabled": False}, headers=A)
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["slug"] == "tarot" and s["url"] == mcp_url + "/mcp" and s["auth"]["configured"] is True
    assert "sbmcp_fake" not in r.text
    d = client.get(f"/v1/mcp/servers/{s['id']}/agent-draft", headers=A).json()
    assert d["preset"] == "eri-tarot" and d["agent"]["name"] == "ERI Tarot"
    # only managers add servers
    assert client.post("/v1/mcp/templates/eri-tarot", json={"values": {"token": "x"}},
                       headers=B).status_code == 403
    fake_mcp.STATE.reset()


# ── the bundle is optional: nothing of it is loaded by default ──────────────

def test_nothing_of_the_bundle_is_loaded_by_default():
    from assist.agents import studio
    from assist.tools import subpacks
    assert templates.get("eri-tarot") is None
    assert "eri-tarot" not in {p["id"] for p in studio.packaged()}
    assert "mcp-tarot" not in subpacks.table()
    assert "ERI Tarot" not in {a["name"] for a in routing_eval.load()["agents"]}


def test_the_bundle_files_are_valid_and_consistent(tarot_bundle):
    from assist.eval import cases
    from assist.tools import subpacks
    root = Path(tarot_bundle)
    assert "mcp-tarot" in subpacks.table()
    frag = json.loads((root / "routing_cases.fragment.json").read_text(encoding="utf-8"))
    merged = routing_eval.load()
    merged["agents"] += frag["agents"]
    merged["cases"] += frag["cases"]
    assert routing_eval.offline(merged)["accuracy"] == 1.0           # the Tarot case routes, the others still do
    ev = cases.load(str(root / "eval" / "agent-packs-tarot.json"))
    assert ev["cases"] and {c["as_agent"] for c in ev["cases"]} == {"ERI Tarot"}


def test_a_bad_extra_templates_file_is_skipped(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps([{"id": "x"}, {"id": "chef-copy", "group": "nope"}]))
    n = len(templates.TEMPLATES)
    assert templates.load_extra(str(f)) == 0 and templates.load_extra(str(tmp_path / "missing.json")) == 0
    assert templates.load_extra("") == 0 and len(templates.TEMPLATES) == n
