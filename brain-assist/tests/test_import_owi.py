# SPDX-License-Identifier: AGPL-3.0-only
"""Open WebUI import (SPEC §17.5): models -> agents, chats -> conversations.
Fictional data only."""
import json

import pytest

from conftest import bearer

from assist.agents import service as agents
from assist.history import service as history
from assist.importers import owi

A = bearer("sbmcp_alice")


@pytest.fixture
def alice(fake):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    return fake


def owi_model(**kw):
    m = {"id": "garden-helper", "base_model_id": "eri-high", "name": "Garden helper",
         "meta": json.dumps({"description": "Plants and seasons",
                             "toolIds": ["server:mcp:notes-memory", "server:plant-db"],
                             "capabilities": {"web_search": True, "vision": True,
                                              "code_interpreter": True, "citations": True},
                             "suggestion_prompts": [{"content": "When do I prune roses?"}],
                             "knowledge": [{"id": "k1", "name": "Seed catalogue"}]}),
         "params": json.dumps({"system": "You are a gardening assistant."})}
    m.update(kw)
    return m


def owi_chat(cid="c1", updated=1_700_000_500, model="garden-helper"):
    """Root question with two answers (a regeneration), then a follow-up on the
    second; one answer carries reasoning and tool-call blocks; one empty
    answer (an error) is skipped."""
    msgs = {
        "u1": {"id": "u1", "parentId": None, "role": "user", "content": "How deep do I plant tulips?",
               "timestamp": 1_700_000_000, "files": [{"type": "image", "name": "bed.jpg"}]},
        "a1": {"id": "a1", "parentId": "u1", "role": "assistant", "model": model,
               "content": "<details type=\"reasoning\" done=\"true\">\nthinking…\n</details>\n"
                          "<details type=\"tool_calls\" done=\"true\" name=\"search_web\" "
                          "arguments=\"{}\">\n…\n</details>\nAbout 15 cm.",
               "timestamp": 1_700_000_010},
        "a2": {"id": "a2", "parentId": "u1", "role": "assistant", "model": model, "content": "",
               "output": [{"type": "function_call", "name": "plant_lookup"},
                          {"type": "message", "content": [{"type": "output_text",
                                                           "text": "Three times the bulb height."}]}],
               "timestamp": 1_700_000_020},
        "u2": {"id": "u2", "parentId": "a2", "role": "user", "content": "And when?",
               "timestamp": 1_700_000_030},
        "a3": {"id": "a3", "parentId": "u2", "role": "assistant", "model": model, "content": "",
               "error": {"content": "timeout"}, "timestamp": 1_700_000_040},
        "u3": {"id": "u3", "parentId": "a3", "role": "user", "content": "Hello?",
               "timestamp": 1_700_000_050},
        "a4": {"id": "a4", "parentId": "u3", "role": "assistant", "model": model,
               "content": "In autumn.", "timestamp": 1_700_000_060},
    }
    return {"id": cid, "title": "Tulips", "archived": 0, "pinned": 1,
            "created_at": 1_700_000_000, "updated_at": updated,
            "chat": {"id": cid, "title": "Tulips", "models": [model],
                     "history": {"currentId": "a4", "messages": msgs}}}


def test_convert_model_maps_tools_and_reports_unmapped():
    mapping = owi.tool_map({"server:mcp:notes-memory": ["ask_brain", "remember", "journal_note"]})
    fields, unmapped = owi.convert_model(owi_model(), ["ask_brain", "remember", "journal_note",
                                                       "web_search", "read_url", "weather"], mapping)
    assert fields["tools"] == ["ask_brain", "remember", "journal_note", "web_search", "read_url"]
    assert fields["model"] == "eri-high" and fields["instructions"].startswith("You are")
    assert fields["starters"] == ["When do I prune roses?"]
    assert unmapped == ["server:plant-db", "capability:code_interpreter", "knowledge:Seed catalogue"]
    # without the installation-specific map the brain server is unmapped
    _, unmapped = owi.convert_model(owi_model(), ["ask_brain", "web_search", "read_url"], owi.tool_map())
    assert "server:mcp:notes-memory" in unmapped


def test_tool_map_from_environment(monkeypatch):
    monkeypatch.setenv("OWI_TOOL_MAP", '{"server:notes": ["remember"], "bad": "x"}')
    m = owi.tool_map({"server:other": ["weather"]})
    assert m["server:notes"] == ["remember"] and m["server:other"] == ["weather"] and "bad" not in m


def test_convert_chat_branches_cleaning_and_skips():
    c = owi.convert_chat(owi_chat())
    real = [m for m in c["messages"] if not m.get("skip")]
    by = {m["id"]: m for m in real}
    assert by["a1"]["content"] == "About 15 cm." and by["a1"]["tools"] == ["search_web"]
    assert by["a2"]["content"] == "Three times the bulb height." and by["a2"]["tools"] == ["plant_lookup"]
    assert "a3" not in by and c["skipped"] == 1 and c["branched"] is True
    assert by["u1"]["attachments"] == [{"name": "bed.jpg", "mime": "", "size": None, "kind": "image"}]
    order = [m["id"] for m in c["messages"]]
    assert order.index("u1") < order.index("a1") < order.index("a2") < order.index("u2")


def test_models_import_dry_run_then_idempotent(client, alice):
    body = {"models": [owi_model(), owi_model(id="plain-connection", base_model_id=None)],
            "tool_map": {"server:mcp:notes-memory": ["ask_brain", "remember"]}}
    r = client.post("/v1/agents/import/openwebui", json={**body, "dry_run": True}, headers=A).json()
    assert [a["status"] for a in r["agents"]] == ["would_create"]
    assert client.get("/v1/agents", headers=A).json()["results"] == []
    r = client.post("/v1/agents/import/openwebui", json=body, headers=A).json()
    assert r["agents"][0]["status"] == "created"
    got = client.get("/v1/agents", headers=A).json()["results"]
    assert len(got) == 1 and got[0]["source"] == "openwebui"
    assert "server:plant-db" in got[0]["unmapped_tools"]
    again = client.post("/v1/agents/import/openwebui", json=body, headers=A).json()
    assert again["agents"][0]["status"] == "exists"
    assert len(client.get("/v1/agents", headers=A).json()["results"]) == 1


def test_chats_import_dry_run_real_rerun_and_update(client, alice):
    client.post("/v1/agents/import/openwebui", json={"models": [owi_model()]}, headers=A)
    url = "/v1/history/import/openwebui"
    dry = client.post(url, json={"chats": [owi_chat()], "dry_run": True}, headers=A).json()
    assert dry["imported"] == 1 and dry["messages"] == 6 and dry["with_agent"] == 1
    assert client.get("/v1/history/conversations?category=imported", headers=A).json()["results"] == []
    assert client.get("/v1/history/projects", headers=A).json()["results"] == []

    rep = client.post(url, json=[owi_chat()], headers=A).json()      # Open WebUI's own export file
    assert rep["imported"] == 1 and rep["messages"] == 6
    convs = client.get("/v1/history/conversations?category=imported", headers=A).json()["results"]
    assert len(convs) == 1
    cv = convs[0]
    assert cv["title"] == "Tulips" and cv["pinned"] is True and cv["channel"] == "openwebui"
    assert cv["created_at"] == 1_700_000_000 and cv["updated_at"] == 1_700_000_500
    assert cv["agent_id"] == client.get("/v1/agents", headers=A).json()["results"][0]["id"]
    proj = client.get("/v1/history/projects", headers=A).json()["results"]
    assert [p["name"] for p in proj] == ["Open WebUI"] and cv["project_id"] == proj[0]["id"]
    page = client.get(f"/v1/history/conversations/{cv['id']}", headers=A).json()
    assert [m["content"] for m in page["messages"]] == [
        "How deep do I plant tulips?", "Three times the bulb height.", "And when?", "Hello?",
        "In autumn."]
    assert page["messages"][1]["siblings"]["index"] == 1          # the regeneration is kept
    assert page["messages"][0]["attachments"][0]["name"] == "bed.jpg"

    again = client.post(url, json={"chats": [owi_chat()]}, headers=A).json()
    assert again["imported"] == 0 and again["skipped_existing"] == 1
    upd = client.post(url, json={"chats": [owi_chat(updated=1_700_009_999)], "update": True},
                      headers=A).json()
    assert upd["updated"] == 1
    assert len(client.get("/v1/history/conversations?category=imported", headers=A).json()["results"]) == 1
    assert len(client.get("/v1/history/projects", headers=A).json()["results"]) == 1


def test_update_never_overwrites_a_chat_continued_here(client, alice):
    url = "/v1/history/import/openwebui"
    client.post(url, json={"chats": [owi_chat(model="other")]}, headers=A)
    cid = client.get("/v1/history/conversations?category=imported", headers=A).json()["results"][0]["id"]
    alice.llm_reply("Sure.")
    r = client.post("/v1/assist", json={"text": "continue", "conversation_id": cid}, headers=A)
    assert r.status_code == 200, r.text
    upd = client.post(url, json={"chats": [owi_chat(updated=1_700_009_999, model="other")],
                                 "update": True}, headers=A).json()
    assert upd["skipped_modified_here"] == 1
    assert history.store().get_conversation(cid) is not None


def test_import_validation(client, alice):
    url = "/v1/history/import/openwebui"
    assert client.post(url, json={"chats": [], "category": "secretary"}, headers=A).status_code == 422
    assert client.post(url, content=b"nope", headers={**A, "Content-Type": "application/json"}
                       ).status_code == 422
    too_many = {"chats": [{"id": str(i)} for i in range(owi.MAX_CHATS + 1)]}
    assert client.post(url, json=too_many, headers=A).status_code == 413
