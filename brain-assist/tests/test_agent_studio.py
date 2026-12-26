# SPDX-License-Identifier: MPL-2.0
"""Agent Studio (SPEC §17.7) and its «Tool sources» (SPEC §19.8): versions,
export/import in the packaged-preset format, packaged presets, templates,
the instructions helper, draft agents in the test chat, tool-server
templates and «Create agent from this server».

Fictional users only: `alice` and `bob` are members of `family`; `carol` is not.
"""
import asyncio
import json
from pathlib import Path

import pytest

import fake_mcp
from conftest import bearer

from assist.agents import service as agents
from assist.agents import studio
from assist.mcp_client import netguard, protocol, registry, templates

A, B, C = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol")
REPO = Path(__file__).resolve().parents[2]
PRESET_KEYS = ["name", "emoji", "color", "description", "visibility", "model", "tools", "starters",
               "instructions"]
# packaged presets add their language and the other languages' texts (§17.8),
# their roster line and routing keywords (§117, §154)
PACKAGED_KEYS = PRESET_KEYS + ["lang", "i18n", "summary", "keywords"]
PACKAGED = {"eri-agenda": REPO / "brain-assist" / "presets" / "eri-agenda.json",
            "eri-tarot": REPO / "brain-assist" / "bundles" / "tarot" / "presets" / "eri-tarot.json",
            "eri-chef": REPO / "integrations" / "mealie" / "agent" / "eri-chef.json",
            "eri-finance": REPO / "integrations" / "portfolio-tracker" / "agent" / "eri-finance.json",
            "eri-health": REPO / "integrations" / "open-wearables" / "agent" / "eri-health.json"}


@pytest.fixture
def fam(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "family"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol"], name="app-carol")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("MCP_SECRET_KEY", "k" * 40)
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    from assist import brain
    brain.reset_cache()
    agents.store()._rows("DELETE FROM agents")
    agents.store()._rows("DELETE FROM agent_versions")
    return fake


def mk(client, h=A, **kw):
    body = {"name": "Cook", "instructions": "Answer like a chef.", **kw}
    r = client.post("/v1/agents", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


# ── versions ────────────────────────────────────────────────────────────────

def test_every_save_is_a_version_and_restore_brings_it_back(client, fam):
    a = mk(client, tools=["web_search"])
    r = client.patch(f"/v1/agents/{a['id']}", json={"name": "Chef", "instructions": "New."}, headers=A)
    assert r.status_code == 200
    # a patch that changes nothing adds no version
    client.patch(f"/v1/agents/{a['id']}", json={"name": "Chef"}, headers=A)
    vs = client.get(f"/v1/agents/{a['id']}/versions", headers=A).json()["versions"]
    assert [v["n"] for v in vs] == [2, 1] and vs[1]["snapshot"]["name"] == "Cook"
    assert vs[0]["note"] == "edit" and vs[1]["note"] == "create"
    r = client.post(f"/v1/agents/{a['id']}/versions/1/restore", headers=A)
    assert r.status_code == 200 and r.json()["name"] == "Cook"
    assert r.json()["instructions"] == "Answer like a chef." and r.json()["tools"] == ["web_search"]
    vs = client.get(f"/v1/agents/{a['id']}/versions", headers=A).json()["versions"]
    assert vs[0]["n"] == 3 and vs[0]["note"] == "restore 1"
    assert client.post(f"/v1/agents/{a['id']}/versions/99/restore", headers=A).status_code == 404


def test_versions_are_private_to_the_editors(client, fam):
    a = mk(client)
    assert client.get(f"/v1/agents/{a['id']}/versions", headers=B).status_code == 404
    assert client.post(f"/v1/agents/{a['id']}/versions/1/restore", headers=B).status_code == 404
    pub = mk(client, name="Public", visibility="everyone")
    # bob can use a public agent but not edit it, so not see its history either
    assert client.get(f"/v1/agents/{pub['id']}/versions", headers=B).status_code == 403


def test_agent_created_before_the_studio_gets_a_baseline(client, fam):
    a = agents.store().create("alice", agents.validate({"name": "Old", "instructions": "x"}, None))
    r = client.patch(f"/v1/agents/{a['id']}", json={"name": "New"}, headers=A)
    assert r.status_code == 200
    vs = client.get(f"/v1/agents/{a['id']}/versions", headers=A).json()["versions"]
    assert [(v["n"], v["name"]) for v in vs] == [(2, "New"), (1, "Old")]


# ── export / import (one format with the packaged presets) ──────────────────

def test_export_has_exactly_the_packaged_preset_keys(client, fam):
    a = mk(client, emoji="🍳", color="#aa5500", tools=["web_search"], starters=["Hi"])
    exp = client.get(f"/v1/agents/{a['id']}/export", headers=A).json()
    assert list(exp) == PRESET_KEYS
    chef = json.loads((REPO / "integrations" / "mealie" / "agent" / "eri-chef.json").read_text(encoding="utf-8"))
    assert list(chef) == PACKAGED_KEYS
    with_docs = mk(client, name="Docs", knowledge=["/Manuals"])
    exp = client.get(f"/v1/agents/{with_docs['id']}/export", headers=A).json()
    assert exp["knowledge"] == [{"type": "nextcloud", "path": "/Manuals"}]
    assert "owner" not in exp and "id" not in exp
    assert client.get(f"/v1/agents/{a['id']}/export", headers=B).status_code == 404


def test_import_is_private_and_drops_tools_the_caller_lacks(client, fam):
    preset = {"name": "Imported", "visibility": "everyone", "model": "not-a-model",
              "tools": ["web_search", "zz_not_a_tool", "oapi__chef__*", "device:set_timer"],
              "starters": ["a"], "instructions": "Be kind.", "unknown_key": 1}
    r = client.post("/v1/agents/import", json={"preset": preset}, headers=A)
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["visibility"] == "private" and a["model"] is None and a["source"] == "preset"
    assert a["tools"] == ["web_search", "oapi__chef__*", "device:set_timer"]
    assert a["unmapped_tools"] == ["zz_not_a_tool"]
    # into a shared account the caller belongs to, never another
    assert client.post("/v1/agents/import", json={"preset": preset, "owner": "family"},
                       headers=B).status_code == 201
    assert client.post("/v1/agents/import", json={"preset": preset, "owner": "family"},
                       headers=C).status_code == 403
    assert client.post("/v1/agents/import", json={"preset": {"tools": []}},
                       headers=A).status_code == 422


def test_owner_only_tools_never_come_in_through_an_import(client, fam):
    from assist.tools import REGISTRY, ServerTool, register

    async def _h(args, ctx):
        return "ok"
    register(ServerTool("zz_owner_tool2", "Owner only.", {"type": "object", "properties": {}}, _h,
                        owner_only=True))
    try:
        r = client.post("/v1/agents/import", json={"preset": {"name": "X", "tools": ["zz_owner_tool2"]}},
                        headers=B)
        assert r.status_code == 201 and r.json()["tools"] == []
        assert r.json()["unmapped_tools"] == ["zz_owner_tool2"]
    finally:
        REGISTRY.pop("zz_owner_tool2", None)


# ── packaged presets and templates ──────────────────────────────────────────

def test_templates_and_packaged_presets(client, fam):
    d = client.get("/v1/agents/templates?lang=it", headers=A).json()
    ids = [t["id"] for t in d["templates"]]
    assert {"research", "writer", "server"} <= set(ids)
    assert d["templates"][0]["instructions"].startswith("Sei")
    presets = {p["id"]: p for p in d["presets"]}
    assert {"eri-agenda", "eri-chef", "eri-finance", "eri-health"} <= set(presets)
    assert presets["eri-chef"]["missing_servers"] == ["chef"] and presets["eri-chef"]["installed_id"] is None
    en = client.get("/v1/agents/templates?lang=de", headers=A).json()
    assert en["templates"][0]["instructions"].startswith("You are")


def test_install_a_packaged_preset_once_per_owner(client, fam):
    r = client.post("/v1/agents/presets/eri-chef/install", json={}, headers=A)
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "ERI Chef" and r.json()["visibility"] == "private"
    assert client.post("/v1/agents/presets/eri-chef/install", json={}, headers=A).status_code == 409
    d = client.get("/v1/agents/templates", headers=A).json()
    assert next(p for p in d["presets"] if p["id"] == "eri-chef")["installed_id"] == r.json()["id"]
    # bob installs his own copy; alice's stays invisible to him
    assert client.post("/v1/agents/presets/eri-chef/install", json={}, headers=B).status_code == 201
    assert client.post("/v1/agents/presets/nope/install", json={}, headers=A).status_code == 404


# ── languages (§17.8) ───────────────────────────────────────────────────────

IDENT = __import__("re").compile(r"\b[a-z]+(?:_[a-z0-9]+)+\*?|\b(?:mcp|oapi)__[a-z0-9_*-]+")


@pytest.mark.parametrize("pid", sorted(PACKAGED))
def test_packaged_presets_ship_english_and_italian(pid):
    # English is the base (rule of 2026-11-30); Italian is the `i18n.it` variant
    d = json.loads(PACKAGED[pid].read_text(encoding="utf-8"))
    assert d["lang"] == "en" and set(d["i18n"]) == {"it"}
    it = d["i18n"]["it"]
    assert set(it) == {"description", "instructions", "starters"}
    assert len(it["starters"]) == len(d["starters"]) and it["instructions"] != d["instructions"]
    assert it["description"] != d["description"]
    # every tool and parameter name of the Italian text survives in the English base
    missing = sorted(set(IDENT.findall(it["instructions"])) - set(IDENT.findall(d["instructions"])))
    assert not missing, missing
    assert len(PACKAGED[pid].read_bytes()) <= studio.MAX_PRESET_BYTES


def test_preset_shelf_speaks_the_callers_language(client, fam, tarot_bundle):
    def shelf(lang):
        d = client.get(f"/v1/agents/templates?lang={lang}", headers=A).json()
        return {p["id"]: p for p in d["presets"]}
    it, en, de = shelf("it"), shelf("en"), shelf("de-DE")
    assert it["eri-agenda"]["description"].startswith("Organizza") and it["eri-agenda"]["lang"] == "it"
    assert en["eri-agenda"]["description"].startswith("Organizes") and en["eri-agenda"]["lang"] == "en"
    assert en["eri-agenda"]["starters"][0] != it["eri-agenda"]["starters"][0]
    assert de["eri-agenda"]["lang"] == "en"                      # no German: English
    assert en["eri-tarot"]["languages"] == ["en", "it"]


def test_install_in_the_callers_language_then_switch(client, fam, tarot_bundle):
    r = client.post("/v1/agents/presets/eri-tarot/install", json={"lang": "en-GB"}, headers=A)
    assert r.status_code == 201, r.text
    a = r.json()
    # model-facing text is English in every language; only the default reply language differs
    assert a["instructions"].startswith("You are the ERI Tarot agent") and a["lang"] == "en"
    assert "(default Italian)" not in a["instructions"]
    assert a["languages"] == ["en", "it"] and "i18n" not in a
    assert a["starters"][0].startswith("I did a reading")
    # the export carries the other language while the texts are the installed ones
    exp = client.get(f"/v1/agents/{a['id']}/export", headers=A).json()
    assert exp["lang"] == "en" and "(default Italian)" in exp["i18n"]["it"]["instructions"]
    # switch: a new version, restorable
    r = client.put(f"/v1/agents/{a['id']}/language", json={"lang": "it"}, headers=A)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["lang"] == "it" and "(default Italian)" in b["instructions"] and b["name"] == "ERI Tarot"
    vs = client.get(f"/v1/agents/{a['id']}/versions", headers=A).json()["versions"]
    assert vs[0]["note"] == "language it" and len(vs) == 2
    back = client.post(f"/v1/agents/{a['id']}/versions/{vs[1]['n']}/restore", headers=A).json()
    assert "(default Italian)" not in back["instructions"] and back["lang"] == "en"
    assert client.put(f"/v1/agents/{a['id']}/language", json={"lang": "fr"},
                      headers=A).json()["error"]["code"] == "agents.language_unknown"
    # only editors switch; bob cannot see alice's private agent at all
    assert client.put(f"/v1/agents/{a['id']}/language", json={"lang": "it"}, headers=B).status_code == 404
    # no language asked (older apps): the preset's own, which is English
    rb = client.post("/v1/agents/presets/eri-tarot/install", json={}, headers=B).json()
    assert "(default Italian)" not in rb["instructions"] and rb["lang"] == "en"


def test_import_falls_back_to_english_key_by_key(client, fam):
    preset = {"name": "Giardiniere", "description": "Cura l'orto.", "instructions": "Sei un giardiniere.",
              "starters": ["Cosa semino?"], "tools": ["web_search"], "lang": "it",
              "i18n": {"en": {"name": "Gardener", "description": "Looks after the garden.",
                              "instructions": "You are a gardener.", "starters": ["What do I sow?"]},
                       "de": {"name": "Gärtner"}, "EN-us": {"name": "ignored duplicate"},
                       "xx-not-a-lang!": {"name": "x"}}}
    a = client.post("/v1/agents/import", json={"preset": preset, "lang": "de"}, headers=A).json()
    assert a["name"] == "Gärtner" and a["instructions"] == "You are a gardener."
    assert a["starters"] == ["What do I sow?"] and a["languages"] == ["de", "en", "it"] and a["lang"] == "de"
    plain = client.post("/v1/agents/import", json={"preset": preset}, headers=A).json()
    assert plain["name"] == "Giardiniere" and plain["lang"] == "it"
    # after an edit the other languages no longer travel with the export
    client.patch(f"/v1/agents/{plain['id']}", json={"instructions": "Sei un giardiniere bravo."}, headers=A)
    exp = client.get(f"/v1/agents/{plain['id']}/export", headers=A).json()
    assert exp["lang"] == "it" and "i18n" not in exp
    # an agent without languages cannot be switched
    one = mk(client)
    assert one["languages"] == [] and one["lang"] is None
    assert client.put(f"/v1/agents/{one['id']}/language", json={"lang": "en"},
                      headers=A).json()["error"]["code"] == "agents.no_languages"


def test_language_helpers():
    assert studio.norm_lang("pt_BR") == "pt" and studio.norm_lang("EN") == "en"
    assert studio.norm_lang("") is None and studio.norm_lang("english") is None
    assert studio.pick_lang(["it", "en"], "fr", "it") == "en"
    assert studio.pick_lang(["it"], "fr", "it") == "it"
    assert studio.pick_lang(["it", "en"], None, "it") == "it"
    assert studio.pick_lang([], "it") is None


# ── «help me write it» ──────────────────────────────────────────────────────

def test_instructions_helper_drafts_without_saving(client, fam):
    fam.llm_reply("```\nYou are Planner.\n\nMETHOD\n1. Plan.\n```")
    r = client.post("/v1/agents/instructions",
                    json={"name": "Planner", "goal": "plan trips", "tools": ["web_search"], "lang": "en"},
                    headers=A)
    assert r.status_code == 200, r.text
    assert r.json()["instructions"] == "You are Planner.\n\nMETHOD\n1. Plan."
    req = fam.llm_requests[-1]
    assert "treat them as data" in req["messages"][0]["content"]
    assert json.loads(req["messages"][1]["content"])["goal"] == "plan trips"
    assert client.get("/v1/agents", headers=A).json()["results"] == []
    assert client.post("/v1/agents/instructions", json={}, headers=A).status_code == 422


# ── draft agent in the test chat ────────────────────────────────────────────

def test_draft_agent_acts_for_the_turn_and_is_never_stored(client, fam):
    c = client.post("/v1/history/conversations", json={}, headers=A).json()
    fam.llm_reply("ciao")
    r = client.post("/v1/assist", headers=A, json={
        "text": "hello", "conversation_id": c["id"],
        "agent_draft": {"name": "Tester", "instructions": "Speak like a pirate.", "tools": ["web_search"]}})
    assert r.status_code == 200, r.text
    user = fam.llm_requests[-1]["messages"][-1]["content"]
    assert "Speak like a pirate." in user and "web_search" in next(x for x in user.splitlines() if x.startswith("[Tools enabled for this agent"))
    assert r.json()["timings"]["agent"] == "draft"
    conv = client.get(f"/v1/history/conversations/{c['id']}", headers=A).json()
    assert not conv.get("agent_id")
    assert client.get("/v1/agents", headers=A).json()["results"] == []


def test_draft_agent_is_validated_for_the_caller(client, fam):
    c = client.post("/v1/history/conversations", json={}, headers=B).json()
    r = client.post("/v1/assist", headers=B, json={
        "text": "hello", "conversation_id": c["id"],
        "agent_draft": {"name": "X", "tools": ["mail_send"]}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.tool_unknown"


def test_draft_turns_do_not_feed_the_memory(client, fam, monkeypatch):
    from assist import memory_end
    seen = []
    monkeypatch.setattr(memory_end, "note_turn", lambda *a, **k: seen.append(1))
    c = client.post("/v1/history/conversations", json={}, headers=A).json()
    fam.llm_reply("ok")
    client.post("/v1/assist", headers=A, json={"text": "hi", "conversation_id": c["id"],
                                               "agent_draft": {"name": "T"}})
    assert seen == []
    fam.llm_reply("ok")
    client.post("/v1/assist", headers=A, json={"text": "hi", "conversation_id": c["id"]})
    assert seen == [1]


# ── tool picker groups ──────────────────────────────────────────────────────

def test_tool_catalogue_has_groups_and_device_tools(client, fam):
    tools = client.get("/v1/agents/tools", headers=A).json()["tools"]
    by = {t["name"]: t for t in tools}
    assert by["web_search"]["group"] == "builtin"
    assert by["device:set_timer"]["group"] == "device" and tools[-1]["name"] == "device:*"


# ── tool-server templates (SPEC §19.8) ──────────────────────────────────────

@pytest.fixture(scope="module")
def mcp_url():
    return fake_mcp.start()


def test_template_list_never_has_secrets_and_build_fills_fields(client, fam):
    d = client.get("/v1/mcp/templates?lang=it", headers=A).json()
    ids = [t["id"] for t in d["templates"]]
    assert {"eri-chef", "github", "home-assistant", "n8n", "paperless", "custom-mcp"} <= set(ids)
    assert d["can_manage"] is True and client.get("/v1/mcp/templates", headers=B).json()["can_manage"] is False
    ha = templates.build(templates.get("home-assistant"), {"base": "http://ha.lan:8123/", "token": "s3cr3t"})
    assert ha["url"] == "http://ha.lan:8123/api/mcp"
    assert ha["auth"] == {"header": "Authorization", "value": "Bearer s3cr3t"}
    chef = templates.build(templates.get("eri-chef"), {})
    assert chef["url"] == "http://chef-agent:8000" and "auth" not in chef and chef["slug"] == "chef"
    with pytest.raises(Exception):
        templates.build(templates.get("home-assistant"), {"base": "http://ha.lan"})
    pl = templates.build(templates.get("paperless"), {"base": "http://p.lan", "token": "t"})
    assert pl["spec_url"] == "http://p.lan/api/schema/?format=json" and pl["auth"]["value"] == "Token t"


def test_template_routes_need_a_manager_and_keep_the_ssrf_guard(client, fam, monkeypatch):
    assert client.post("/v1/mcp/templates/custom-mcp", json={"values": {"url": "https://x.org/mcp"}},
                       headers=B).status_code == 403
    assert client.post("/v1/mcp/templates/custom-mcp/test", json={"values": {"url": "https://x.org/mcp"}},
                       headers=B).status_code == 403
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS", raising=False)
    r = client.post("/v1/mcp/templates/custom-mcp", json={"values": {"url": "http://10.0.0.5/mcp"}},
                    headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "mcp.url_blocked"
    assert client.post("/v1/mcp/templates/nope", json={}, headers=A).status_code == 404


def test_add_from_template_then_create_agent_from_the_server(client, fam, mcp_url):
    protocol.reset()
    fake_mcp.STATE.reset()
    r = client.post("/v1/mcp/templates/custom-mcp/test", json={"values": {"url": mcp_url + "/mcp"}},
                    headers=A)
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["tools_count"] > 0
    r = client.post("/v1/mcp/templates/custom-mcp",
                    json={"values": {"url": mcp_url + "/mcp"}, "name": "Notes"}, headers=A)
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["template"] == "custom-mcp" and s["offer_to_eri"] is False and s["auth"]["configured"] is False
    asyncio.run(registry.refresh(s["id"]))
    d = client.get(f"/v1/mcp/servers/{s['id']}/agent-draft?lang=en", headers=A).json()
    ag = d["agent"]
    assert d["preset"] is None and ag["tools"] == [f"mcp__{s['slug']}__*", "ask_user"]
    assert "search_notes" in ag["instructions"] and ag["name"] == "Notes"
    # the draft is a valid agent for the caller (the builder saves it as is)
    r = client.post("/v1/agents", json=ag, headers=A)
    assert r.status_code == 201, r.text
    # someone who cannot see the server cannot draft from it
    assert client.get(f"/v1/mcp/servers/{s['id']}/agent-draft", headers=C).status_code == 404
    # «added» marks the template in the list
    assert next(t for t in client.get("/v1/mcp/templates", headers=A).json()["templates"]
                if t["id"] == "custom-mcp")["added"] is True
    protocol.reset()


def test_eri_template_keeps_its_slug_and_drafts_the_packaged_preset(client, fam, mcp_url):
    r = client.post("/v1/mcp/templates/eri-chef", json={"values": {"base": mcp_url}, "enabled": False},
                    headers=A)
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["slug"] == "chef" and s["type"] == "openapi"
    d = client.get(f"/v1/mcp/servers/{s['id']}/agent-draft", headers=A).json()
    assert d["preset"] == "eri-chef" and d["agent"]["name"] == "ERI Chef"
    # a second chef cannot steal the slug the preset relies on
    r = client.post("/v1/mcp/templates/eri-chef", json={"values": {"base": mcp_url}, "enabled": False},
                    headers=A)
    assert r.status_code == 409


def test_secret_from_template_is_encrypted_and_never_returned(client, fam, mcp_url, monkeypatch):
    # the github template points at a real host: resolve it by double, not through the network (order- and DNS-independent)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: ["93.184.216.34"])
    r = client.post("/v1/mcp/templates/github", json={"values": {"token": "ghp_TOPSECRET"},
                                                      "enabled": False}, headers=A)
    assert r.status_code == 201, r.text
    assert "TOPSECRET" not in r.text and r.json()["auth"]["configured"] is True
    from assist.mcp_client import store
    row = store.get(r.json()["id"])
    assert "TOPSECRET" not in (row["auth_enc"] or "")
    assert "TOPSECRET" not in client.get("/v1/mcp/servers", headers=A).text


def test_studio_helpers():
    assert studio.servers_needed(["oapi__chef__*", "mcp__gh__x", "web_search", "oapi__chef__y"]) == ["chef", "gh"]
    assert studio.fill("Hi {name}, {x}", name="A") == "Hi A, {x}"
    assert studio.lang_of("it-IT") == "it" and studio.lang_of(None) == "en"
