# SPDX-License-Identifier: MPL-2.0
"""The Studio shows the real state (B1, B2, B7): agents made by hand before
the Studio are linked to their packaged preset (never duplicated by
«Install»), tool servers added before the `template` column count as added,
and the agent editor offers the composer's models.

Rows shaped like a real install made before the Studio; fictional people:
`alice` (owner), `bob`.
"""
import json

import pytest

from conftest import bearer

from assist import config, model_registry
from assist.agents import service as agents
from assist.agents import studio
from assist.mcp_client import store as mcp_store

from test_agent_studio import fam  # noqa: F401  (fixture)

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


def legacy_agent(owner, name, **kw):
    """An agent as created before the Studio: no source key, no hub ref, `meta={}`."""
    return agents.store().create(owner, {"name": name, "instructions": "x", "meta": {}, **kw})


def presets(client, h=A):
    return {p["id"]: p for p in client.get("/v1/agents/templates", headers=h).json()["presets"]}


# ── B1: agents made before the Studio ───────────────────────────────────────

def test_hand_made_agent_reads_as_installed_and_install_never_duplicates(client, fam):  # noqa: F811
    a = legacy_agent("alice", "ERI Chef")
    assert presets(client)["eri-chef"]["installed_id"] == a["id"]
    assert presets(client, B)["eri-chef"]["installed_id"] is None      # bob has no chef
    r = client.post("/v1/agents/presets/eri-chef/install", json={}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "agents.preset_installed"
    r = client.post("/v1/hub/install", headers=A, json={"hub": "bundled", "kind": "agent", "id": "eri-chef",
                                                        "tools": []})
    assert r.status_code == 409
    cat = client.get("/v1/hub/catalog?kind=agent", headers=A).json()["items"]
    assert next(i for i in cat if i["hub"] == "bundled" and i["id"] == "eri-chef")["installed_id"] == a["id"]
    assert [x["name"] for x in agents.store().list(["alice"])].count("ERI Chef") == 1


def test_reconcile_links_once_and_is_idempotent(fam, tarot_bundle):  # noqa: F811
    chef = legacy_agent("alice", "ERI Chef")
    health = legacy_agent("alice", "eri health ")               # case and spaces do not matter
    tarot = agents.store().create("alice", {"name": "ERI Tarot", "instructions": "x"},
                                  source_key="preset:eri-tarot")  # keyed, hub_ref missing
    other = legacy_agent("alice", "ERI media", visibility="private")
    archived = legacy_agent("bob", "ERI Finance", archived=True)
    done = studio.reconcile_presets()
    assert sorted((o, p) for o, _, p in done) == [("alice", "eri-chef"), ("alice", "eri-health"),
                                                 ("alice", "eri-tarot")]
    g = agents.store().get
    assert (g(chef["id"])["source_key"], g(chef["id"])["hub_ref"]) == ("preset:eri-chef", "bundled/eri-chef")
    assert g(health["id"])["source_key"] == "preset:eri-health"
    assert (g(tarot["id"])["source_key"], g(tarot["id"])["hub_ref"]) == ("preset:eri-tarot", "bundled/eri-tarot")
    assert g(chef["id"])["updated_at"] == chef["updated_at"] and g(chef["id"])["name"] == "ERI Chef"
    assert g(other["id"])["source_key"] is None and g(archived["id"])["source_key"] is None
    assert studio.reconcile_presets() == []                      # second start: nothing to do


def test_reconcile_never_guesses(fam):  # noqa: F811
    # two hand-made «ERI Agenda» of the same owner: ambiguous, left alone
    a1, a2 = legacy_agent("alice", "ERI Agenda"), legacy_agent("alice", "ERI Agenda")
    # bob already installed the chef preset: his hand-made one is not linked too
    inst = agents.store().create("bob", {"name": "My cook", "instructions": "x"}, source_key="preset:eri-chef")
    b = legacy_agent("bob", "ERI Chef")
    assert studio.reconcile_presets() == [("bob", inst["id"], "eri-chef")]   # only its hub_ref filled
    for x in (a1, a2, b):
        assert agents.store().get(x["id"])["source_key"] is None
    assert agents.store().get(inst["id"])["hub_ref"] == "bundled/eri-chef"


# ── B2: tool servers added before the `template` column ─────────────────────

def _server(slug, kind, template=None):
    return mcp_store.insert({"owner": "alice", "slug": slug, "name": slug.title(), "kind": kind,
                             "url": f"http://{slug}.example.com", "template": template})


def test_eri_servers_without_template_count_as_added_and_are_backfilled(client, fam, tarot_bundle):  # noqa: F811
    _server("chef", "openapi")
    _server("health", "openapi")
    _server("media", "openapi")                                # not a template: stays NULL
    _server("tarot", "mcp", "eri-tarot")
    _server("finance", "mcp")                                  # wrong kind: never guessed
    added = {t["id"]: t["added"] for t in client.get("/v1/mcp/templates", headers=A).json()["templates"]}
    assert added["eri-chef"] and added["eri-health"] and added["eri-tarot"]
    assert not added["eri-finance"] and not added["github"]
    assert sorted(mcp_store.backfill_templates()) == [("chef", "eri-chef"), ("health", "eri-health")]
    assert mcp_store.by_slug("chef")["template"] == "eri-chef"
    assert mcp_store.by_slug("media")["template"] is None and mcp_store.by_slug("finance")["template"] is None
    assert mcp_store.backfill_templates() == []


# ── B7: the agent editor's models are the composer's ────────────────────────

@pytest.fixture
def chat_models(monkeypatch):
    monkeypatch.setenv("ASSIST_CHAT_MODELS", json.dumps([{"id": "m-extra", "label": "Extra"}]))
    monkeypatch.setenv("ASSIST_MODELS_ALLOWED", "m-keyboard,m-legacy")
    config.reset()
    model_registry.reset()
    yield
    config.reset()
    model_registry.reset()


def test_editor_models_follow_the_registry(client, fam, chat_models):  # noqa: F811
    s = config.settings()
    got = client.get("/v1/agents/tools", headers=A).json()["models"]
    composer = client.get("/v1/models/registry?use=chat", headers=A).json()
    assert got[0]["id"] == s.model_default and got[0]["kind"] == "fast"
    assert got[0]["label"] == composer["default_model"]["label"]
    assert [m["id"] for m in got[1:]] == [m["id"] for m in composer["results"] if m["id"] != s.model_default]
    assert "m-extra" in [m["id"] for m in got] and next(m for m in got if m["id"] == "m-extra")["label"] == "Extra"
    ids = [m["id"] for m in got]
    assert "m-keyboard" not in ids and "m-legacy" not in ids and s.model_deep not in ids  # hidden aliases
    # a registry model can be pinned; an unknown one cannot; a legacy id still validates
    a = client.post("/v1/agents", json={"name": "X", "instructions": "y", "model": "m-extra"}, headers=A)
    assert a.status_code == 201 and a.json()["model"] == "m-extra"
    r = client.post("/v1/agents", json={"name": "X", "instructions": "y", "model": "nope"}, headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.model_invalid"
    assert client.post("/v1/agents", json={"name": "Z", "instructions": "y", "model": "m-legacy"},
                       headers=A).status_code == 201
