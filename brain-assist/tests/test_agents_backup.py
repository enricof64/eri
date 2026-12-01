# SPDX-License-Identifier: AGPL-3.0-only
"""Backups of a person's own agents (SPEC §186): the bundle export/import with
conflicts, the trash, the hub base kept from pruning, the automatic copy in
the person's own Nextcloud, and the three-way update of an agent installed
from a hub. Fictional users only (`alice`, `bob`, `carol`, shared `family`).
"""
import json

import httpx
import pytest

from conftest import bearer

from assist import docstores
from assist.agents import backup
from assist.agents import service as agents
from assist.agents import store as agents_store
from assist.hub import catalog, merge
from test_skills_catalog import _sha_bytes, multi, people, URL2  # noqa: F401

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def fam(fake, monkeypatch, tmp_path):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
         "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "family"], name="app-bob")
    monkeypatch.setenv("AGENTS_STORE", str(tmp_path / "agents.sqlite"))
    from assist import brain
    brain.reset_cache()
    return fake


def mk(client, h=A, **kw):
    body = {"name": "Cook", "instructions": "Answer like a chef.", **kw}
    r = client.post("/v1/agents", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


# ── bundle export / import ──────────────────────────────────────────────────

def test_export_all_is_a_versioned_bundle_without_personal_fields(client, fam):
    a = mk(client, tools=["web_search", "mcp__chef__*"], starters=["Hi"], summary="Cooks.")
    mk(client, name="Old", archived=True)
    mk(client, h=B, name="Bob's")
    r = client.get("/v1/agents/export", headers=A)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["format"] == "eri.agents-bundle" and b["version"] == 1 and b["exported_at"].endswith("Z")
    names = sorted(e["preset"]["name"] for e in b["agents"])
    assert names == ["Cook", "Old"]                      # archived too, never bob's
    e = next(x for x in b["agents"] if x["id"] == a["id"])
    assert e["relink"] == {"servers": ["chef"], "knowledge": 0}
    assert e["preset"]["summary"] == "Cooks."
    text = json.dumps(b)
    for k in ('"owner"', '"created_at"', '"consent"', "alice"):
        assert k not in text
    one = client.get(f"/v1/agents/export?ids={a['id']}", headers=A).json()
    assert [x["id"] for x in one["agents"]] == [a["id"]]


def test_import_dry_run_lists_conflicts_then_applies_decisions(client, fam):
    a = mk(client, tools=["web_search"])
    b = client.get("/v1/agents/export", headers=A).json()
    b["agents"][0]["preset"]["instructions"] = "Restored text."
    b["agents"].append({"preset": {"name": "Brand new", "instructions": "x", "tools": ["no_such_tool"]}})
    r = client.post("/v1/agents/import/bundle", headers=A, json={"bundle": b, "dry_run": True})
    assert r.status_code == 200, r.text
    res = r.json()["results"]
    assert res[0]["action"] == "copy" and res[0]["target"]["id"] == a["id"]
    assert res[1]["action"] == "create" and res[1]["unmapped_tools"] == ["no_such_tool"]
    assert len(client.get("/v1/agents?scope=mine", headers=A).json()["results"]) == 1   # nothing written
    # overwrite the first, create the second
    r = client.post("/v1/agents/import/bundle", headers=A,
                    json={"bundle": b, "on_conflict": "skip", "decisions": {"0": "overwrite"}})
    out = r.json()
    assert out["counts"]["overwrite"] == 1 and out["counts"]["create"] == 1
    cur = client.get(f"/v1/agents/{a['id']}", headers=A).json()
    assert cur["instructions"] == "Restored text."
    vs = client.get(f"/v1/agents/{a['id']}/versions", headers=A).json()["versions"]
    assert vs[0]["note"] == "import (overwrite)" and vs[1]["snapshot"]["instructions"] == "Answer like a chef."
    # a copy gets a free name, and is private
    r = client.post("/v1/agents/import/bundle", headers=A, json={"bundle": b, "on_conflict": "copy"})
    names = sorted(x["name"] for x in client.get("/v1/agents?scope=mine", headers=A).json()["results"])
    assert names == ["Brand new", "Brand new (2)", "Cook", "Cook (2)"]


def test_import_never_publishes_and_keeps_visibility_on_overwrite(client, fam):
    pub = mk(client, name="Shown", visibility="everyone")
    b = client.get("/v1/agents/export", headers=A).json()
    assert b["agents"][0]["preset"]["visibility"] == "everyone"
    # bob imports alice's public agent's file: his copy is private
    r = client.post("/v1/agents/import/bundle", headers=B, json={"bundle": b})
    new = client.get(f"/v1/agents/{r.json()['results'][0]['agent_id']}", headers=B).json()
    assert new["visibility"] == "private" and new["owner"] == "bob"
    # a private agent overwritten from a file saying «everyone» stays private
    priv = mk(client, name="Quiet")
    e = {"id": priv["id"], "preset": {"name": "Quiet", "instructions": "y", "visibility": "everyone"}}
    client.post("/v1/agents/import/bundle", headers=A,
                json={"bundle": {"format": "eri.agents-bundle", "version": 1, "agents": [e]},
                      "on_conflict": "overwrite"})
    assert client.get(f"/v1/agents/{priv['id']}", headers=A).json()["visibility"] == "private"
    assert client.get(f"/v1/agents/{pub['id']}", headers=A).json()["visibility"] == "everyone"


@pytest.mark.parametrize("raw,code", [
    ({"format": "other", "version": 1, "agents": []}, "agents.bundle_invalid"),
    ({"format": "eri.agents-bundle", "version": 9, "agents": [{"preset": {"name": "x"}}]}, "agents.bundle_version"),
    ({"format": "eri.agents-bundle", "version": 1, "agents": []}, "agents.bundle_empty"),
    (42, "agents.bundle_invalid"),
])
def test_bundle_validation(client, fam, raw, code):
    r = client.post("/v1/agents/import/bundle", headers=A, json={"bundle": raw})
    assert r.status_code in (413, 422) and r.json()["error"]["code"] == code


def test_one_bad_entry_does_not_stop_the_others_and_a_preset_file_works(client, fam):
    r = client.post("/v1/agents/import/bundle", headers=A,
                    json={"bundle": [{"name": ""}, {"name": "Ok", "color": "red"}, {"name": "Fine"}]})
    res = r.json()["results"]
    assert [x["action"] for x in res] == ["error", "error", "create"]
    assert res[0]["error"] == "agents.name_required" and res[1]["error"] == "agents.color_invalid"
    # the single-preset route points a bundle to the bundle route
    r = client.post("/v1/agents/import", headers=A,
                    json={"preset": {"format": "eri.agents-bundle", "version": 1, "agents": []}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.preset_is_bundle"


# ── trash ───────────────────────────────────────────────────────────────────

def test_delete_goes_to_the_trash_and_restore_brings_back_id_and_versions(client, fam):
    a = mk(client)
    client.patch(f"/v1/agents/{a['id']}", headers=A, json={"instructions": "Second."})
    r = client.delete(f"/v1/agents/{a['id']}", headers=A)
    assert r.status_code == 200 and r.json()["trash"] is True
    assert client.get(f"/v1/agents/{a['id']}", headers=A).status_code == 404
    t = client.get("/v1/agents/trash", headers=A).json()["results"]
    assert [x["id"] for x in t] == [a["id"]] and t[0]["purge_at"] > t[0]["deleted_at"]
    assert client.get("/v1/agents/trash", headers=B).json()["results"] == []      # not bob's
    assert client.post(f"/v1/agents/trash/{a['id']}/restore", headers=B).status_code == 404
    r = client.post(f"/v1/agents/trash/{a['id']}/restore", headers=A)
    assert r.status_code == 200 and r.json()["id"] == a["id"] and r.json()["instructions"] == "Second."
    notes = [v["note"] for v in client.get(f"/v1/agents/{a['id']}/versions", headers=A).json()["versions"]]
    assert notes == ["restore from trash", "edit", "create"]
    # purge = gone for good
    client.delete(f"/v1/agents/{a['id']}", headers=A)
    assert client.delete(f"/v1/agents/trash/{a['id']}", headers=A).status_code == 200
    assert client.get("/v1/agents/trash", headers=A).json()["results"] == []
    assert agents.store().versions(a["id"]) == []


def test_shared_account_agent_trash_is_visible_to_members(client, fam):
    a = mk(client, owner="family", name="Family cook")
    client.delete(f"/v1/agents/{a['id']}", headers=A)
    assert [x["id"] for x in client.get("/v1/agents/trash", headers=B).json()["results"]] == [a["id"]]


def test_trash_expires(client, fam):
    a = mk(client)
    client.delete(f"/v1/agents/{a['id']}", headers=A)
    agents.store()._rows("UPDATE agent_trash SET deleted_at=0")
    assert client.get("/v1/agents/trash", headers=A).json()["results"] == []
    assert agents.store().versions(a["id"]) == []


def test_the_hub_base_is_never_pruned(client, fam, monkeypatch):
    monkeypatch.setattr(agents_store, "MAX_VERSIONS", 3)
    a = mk(client)
    agents.store().set_hub(a["id"], "bundled/x", None, "s", 1)
    for i in range(6):
        client.patch(f"/v1/agents/{a['id']}", headers=A, json={"instructions": f"v{i}"})
    ns = [v["n"] for v in agents.store().versions(a["id"])]
    assert 1 in ns and len(ns) == 4


# ── automatic copy in the person's Nextcloud ────────────────────────────────

class FakeNC:
    def __init__(self):
        self.files, self.dirs = {}, []

    def install(self, monkeypatch, users=("alice",)):
        conf = docstores.NextcloudConf("https://nc.example", "u", "p")

        async def nconf(uid):
            return conf if uid in users else None

        async def resolve(c, folder):
            return docstores.FolderMatch(folder, folder.split("/"), [])

        async def mkdirs(c, base, missing):
            self.dirs.append(base)

        async def put(c, folder, name, data, mime):
            self.files[f"{folder}/{name}"] = json.loads(data)
            return name
        monkeypatch.setattr(docstores, "nextcloud_conf", nconf)
        monkeypatch.setattr(docstores, "resolve_folder", resolve)
        monkeypatch.setattr(docstores, "make_folders", mkdirs)
        monkeypatch.setattr(docstores, "put_replace", put)
        return self


def test_automatic_backup_to_nextcloud(client, fam, monkeypatch):
    nc = FakeNC().install(monkeypatch)
    mk(client)
    r = client.get("/v1/agents/backup", headers=A).json()
    assert r["enabled"] is False and r["nextcloud"] is True and r["folder"] == "ERI/Backup"
    assert client.put("/v1/agents/backup", headers=B, json={"enabled": True}).status_code == 409  # no NC
    assert client.put("/v1/agents/backup", headers=A, json={"folder": "../x"}).status_code == 422
    r = client.put("/v1/agents/backup", headers=A, json={"enabled": True, "folder": "Docs/Agents"})
    assert r.status_code == 200 and r.json()["folder"] == "Docs/Agents"
    import asyncio
    out = asyncio.run(backup.job({}))
    assert out["status"] == "ok" and out["results"] == {"alice": "ok"}
    f = nc.files["Docs/Agents/eri-agents.json"]
    assert f["format"] == "eri.agents-bundle" and [e["preset"]["name"] for e in f["agents"]] == ["Cook"]
    # unchanged: not written again
    nc.files.clear()
    assert asyncio.run(backup.job({}))["results"] == {"alice": "unchanged"} and nc.files == {}
    # «Esegui ora» always writes
    r = client.post("/v1/agents/backup/run", headers=A)
    assert r.status_code == 200 and r.json()["last_status"] == "ok" and r.json()["agents"] == 1
    assert r.json()["last_path"] == "/Docs/Agents/eri-agents.json"
    assert client.post("/v1/agents/backup/run", headers=B).status_code == 409


# ── three-way merge (pure) ──────────────────────────────────────────────────

def test_merge_fields_lists_and_text():
    base = {"name": "T", "description": "d", "instructions": "A\nB\nC\n", "tools": ["x", "y"],
            "starters": ["s1"]}
    new = {"name": "T2", "description": "d", "instructions": "A\nB\nC hub\n", "tools": ["x", "z"],
           "starters": ["s1", "s2"]}
    mine = {"name": "T", "description": "mine", "instructions": "A mine\nB\nC\n", "tools": ["x", "y", "w"],
            "starters": ["s1", "s3"]}
    m = merge.merge(base, new, mine, accepted=["z"])
    f = m["fields"]
    assert f["name"] == "T2" and f["description"] == "mine"
    assert f["instructions"] == "A mine\nB\nC hub\n"
    assert f["tools"] == ["x", "w", "z"] and m["new_tools"] == ["z"] and m["removed_tools"] == ["y"]
    assert f["starters"] == ["s1", "s3", "s2"] and m["conflicts"] == []
    # without consent the added tool stays off
    assert merge.merge(base, new, mine)["fields"]["tools"] == ["x", "w"]
    # the same line changed on both sides: mine is kept, reported
    c = merge.merge(base, {**new, "instructions": "A hub\nB\nC\n"}, mine)
    assert c["fields"]["instructions"] == "A mine\nB\nC\n" and c["conflicts"] == ["instructions"]
    # declined at install: never offered again
    assert merge.merge(base, {**new, "tools": ["x", "y", "q"]}, mine, declined=["q"])["new_tools"] == []


def test_replace_keeps_consent():
    base = {"name": "T", "tools": ["x"]}
    new = {"name": "T2", "tools": ["x", "q", "z"]}
    r = merge.replace(base, new, {"name": "Mine", "tools": ["x", "w"]}, declined=["q"], accepted=[])
    assert r["fields"]["name"] == "T2" and r["fields"]["tools"] == ["x"] and r["new_tools"] == ["z"]


# ── update from the hub (API) ───────────────────────────────────────────────

SCRIBE = {"name": "Scribe", "description": "Keeps notes.", "tools": ["ask_brain", "remember"],
          "starters": [], "instructions": "You are Scribe.\nBe brief.\n"}


@pytest.fixture
def hub(multi, monkeypatch, tmp_path):  # noqa: F811
    multi.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                   {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    multi.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.setenv("AGENTS_STORE", str(tmp_path / "agents.sqlite"))
    monkeypatch.setenv("SKILLS_HUB_URL", URL2)
    monkeypatch.setenv("HUB_ALLOW_UNVERIFIED_WRITES", "1")
    catalog.clear_cache()

    def publish(doc, version):
        text = json.dumps(doc, ensure_ascii=False)
        multi.routes["GET hub.example/v2/agents/scribe/agent.json"] = lambda r, t=text: httpx.Response(
            200, text=t, headers={"content-type": "text/plain"})
        idx = multi.state["index"]
        idx["agents"] = [x for x in idx["agents"] if x["id"] != "scribe"] + [{
            "id": "scribe", "name": "Scribe", "languages": ["en"], "sha256": _sha_bytes(text),
            "path": "agents/scribe/agent.json", "version": version, "licence": "MIT",
            "requires": {"eri_tools": doc["tools"], "connectors": [], "tool_servers": [], "device": False}}]
        catalog.clear_cache()
        return _sha_bytes(text)
    multi.publish = publish
    yield multi
    catalog.clear_cache()


def test_update_from_the_hub_keeps_my_edits(client, hub):
    sha1 = hub.publish(SCRIBE, "1")
    r = client.post("/v1/hub/install", headers=A, json={"hub": "default", "kind": "agent", "id": "scribe",
                                                         "sha256": sha1, "lang": "en", "tools": ["ask_brain"],
                                                         "confirm_unverified": True})
    assert r.status_code == 201, r.text
    aid = r.json()["agent"]["id"]
    # nothing new yet
    pv = client.get(f"/v1/agents/{aid}/hub-update", headers=A).json()
    assert pv["available"] is False and pv["can_merge"] is True
    # my edit: first line; the hub's: second line, a new tool, a new starter
    client.patch(f"/v1/agents/{aid}", headers=A, json={"instructions": "You are MY Scribe.\nBe brief.\n"})
    sha2 = hub.publish({**SCRIBE, "instructions": "You are Scribe.\nBe very brief.\n",
                        "tools": ["ask_brain", "remember", "web_search"], "starters": ["Note this"]}, "2")
    pv = client.get(f"/v1/agents/{aid}/hub-update", headers=A).json()
    assert pv["available"] is True and pv["latest"]["sha256"] == sha2 and pv["latest"]["version"] == "2"
    assert [t["tool"] for t in pv["new_tools"]] == ["web_search"]      # remember was declined at install
    fields = {c["field"]: c for c in pv["changes"]}
    assert fields["instructions"] == {"field": "instructions", "hub": True, "mine": True, "conflict": False}
    # wrong sha → look again
    r = client.post(f"/v1/agents/{aid}/hub-update", headers=A, json={"mode": "merge", "sha256": sha1})
    assert r.status_code == 409
    r = client.post(f"/v1/agents/{aid}/hub-update", headers=A,
                    json={"mode": "merge", "sha256": sha2, "accept_tools": ["web_search"],
                          "confirm_unverified": True})
    assert r.status_code == 200, r.text
    a = r.json()["agent"]
    assert a["instructions"] == "You are MY Scribe.\nBe very brief."
    assert a["tools"] == ["ask_brain", "web_search"] and a["starters"] == ["Note this"]
    assert a["hub"]["sha256"] == sha2 and a["hub"]["version"] == "2" and a["visibility"] == "private"
    assert "remember" in a["consent"]["declined"]
    vs = client.get(f"/v1/agents/{aid}/versions", headers=A).json()["versions"]
    assert [v["note"] for v in vs[:2]] == ["hub update (merge)", "hub 2"] and a["hub"]["base"] == vs[1]["n"]
    # up to date now
    assert client.get(f"/v1/agents/{aid}/hub-update", headers=A).json()["available"] is False


def test_update_replace_and_ignore(client, hub):
    sha1 = hub.publish(SCRIBE, "1")
    aid = client.post("/v1/hub/install", headers=A, json={"hub": "default", "kind": "agent", "id": "scribe",
                                                           "sha256": sha1, "lang": "en", "tools": ["ask_brain"],
                                                           "confirm_unverified": True}).json()["agent"]["id"]
    client.patch(f"/v1/agents/{aid}", headers=A, json={"description": "Mine."})
    sha2 = hub.publish({**SCRIBE, "description": "Hub's."}, "2")
    r = client.post(f"/v1/agents/{aid}/hub-update", headers=A, json={"mode": "ignore", "sha256": sha2})
    assert r.status_code == 200 and r.json()["agent"]["hub"]["ignored"] == sha2
    assert r.json()["agent"]["description"] == "Mine."
    pv = client.get(f"/v1/agents/{aid}/hub-update", headers=A).json()
    assert pv["available"] is True and pv["ignored"] is True
    assert pv["conflicts"] == ["description"]
    r = client.post(f"/v1/agents/{aid}/hub-update", headers=A, json={"mode": "replace", "sha256": sha2})
    a = r.json()["agent"]
    assert a["description"] == "Hub's." and a["tools"] == ["ask_brain"] and a["hub"].get("ignored") is None
    # mine is still in the versions
    snaps = [v["snapshot"]["description"] for v in client.get(f"/v1/agents/{aid}/versions",
                                                              headers=A).json()["versions"]]
    assert "Mine." in snaps
    assert client.post(f"/v1/agents/{aid}/hub-update", headers=A,
                       json={"mode": "bogus", "sha256": sha2}).status_code == 422


def test_agent_not_from_a_hub(client, hub):
    a = client.post("/v1/agents", headers=A, json={"name": "Mine"}).json()
    r = client.get(f"/v1/agents/{a['id']}/hub-update", headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.not_from_hub"


def test_bundle_keeps_the_hub_link_and_base(client, hub):
    sha1 = hub.publish(SCRIBE, "1")
    aid = client.post("/v1/hub/install", headers=A, json={"hub": "default", "kind": "agent", "id": "scribe",
                                                           "sha256": sha1, "lang": "en", "tools": ["ask_brain"],
                                                           "confirm_unverified": True}).json()["agent"]["id"]
    b = client.get("/v1/agents/export", headers=A).json()
    o = b["agents"][0]["origin"]
    assert o["hub_ref"] == "hub.example/scribe" and o["base"]["name"] == "Scribe"
    client.delete(f"/v1/agents/{aid}", headers=A)
    client.delete(f"/v1/agents/trash/{aid}", headers=A)
    r = client.post("/v1/agents/import/bundle", headers=A, json={"bundle": b})
    new = r.json()["results"][0]["agent_id"]
    hub.publish({**SCRIBE, "description": "v2"}, "2")
    pv = client.get(f"/v1/agents/{new}/hub-update", headers=A).json()
    assert pv["available"] is True and pv["can_merge"] is True
