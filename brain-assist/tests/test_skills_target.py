# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Skills target (SPEC §42.11): a skill is for ERI's chat, for ERI Code or
both; the chat only reads `chat`/`both`, a code session only gets
`code`/`both`; the catalog lists installed skills plus the install's hub,
filtered by target, and installs a hub skill in one tap. No network: the HTTP
fake. Fictional people (alice = administrator, bob)."""
import json
import sqlite3

import httpx
import pytest

from assist import skills
from assist.history import migrations as runner
from assist.skills import routes as skill_routes
from test_skills_catalog import HA, HB, _hub_index, _mine, _new, _turn, people  # noqa: F401

HUB_URL = "https://hub.example/v1/index.json"
HUB_A = "---\nname: focus-timer\ndescription: Pomodoro coach.\n---\nOne task, 25 minutes.\n"
HUB_B = "---\nname: diagram-lite\ndescription: Small diagrams.\n---\nUse plain SVG.\n"


@pytest.fixture
def hub(people, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SKILLS_HUB_URL", HUB_URL)
    skill_routes._HUB_CACHE.clear()
    idx = _hub_index()
    idx["skills"].append({"id": "ponytail", "path": "skills/ponytail/SKILL.md", "tags": ["code"],
                          "sha256": skills.sha256("Smallest change.")})
    people.routes["GET hub.example/v1/index.json"] = lambda r: httpx.Response(
        200, text=json.dumps(idx), headers={"content-type": "application/json"})
    people.routes["GET hub.example/v1/skills/focus-timer/SKILL.md"] = lambda r: httpx.Response(
        200, text=HUB_A, headers={"content-type": "text/markdown"})
    people.routes["GET hub.example/v1/skills/ponytail/SKILL.md"] = lambda r: httpx.Response(
        200, text="---\nname: ponytail\ndescription: Lazy senior dev.\n---\nSmallest change.\n",
        headers={"content-type": "text/markdown"})
    people.routes["GET cdn.hub.example/diagram-lite/SKILL.md"] = lambda r: httpx.Response(
        200, text=HUB_B, headers={"content-type": "text/plain"})
    yield people
    skill_routes._HUB_CACHE.clear()


def test_targets_are_read_and_inferred():
    assert skills.norm_target(["chat", "code"]) == "both" and skills.norm_target("eri-code") == "code"
    assert skills.norm_target("ERI") == "chat" and skills.norm_target("nonsense") is None
    assert skills.infer_target("ponytail-review") == "code"
    assert skills.infer_target("x", tags=["style", "code"]) == "code"
    assert skills.infer_target("caveman") == "both"
    assert skills.infer_target("ponytail", declared="chat") == "chat"   # what it declares wins
    assert next(s for s in skills.builtins() if s.id == "adhd-focus").target == "both"


def test_migration_gives_existing_rows_a_target(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    c = sqlite3.connect(path)
    runner.migrate(c, skills.MIGRATIONS[:3])
    for i, (name, col) in enumerate([("ponytail", None), ("Ponytail-Audit", None), ("caveman-commit", None),
                                     ("caveman", None), ("whatever", "github.com/acme/ponytail")]):
        c.execute("INSERT INTO skills (id, owner, name, body, sha256, created_at, updated_at, collection) "
                  "VALUES (?,?,?,?,?,?,?,?)", (f"s{i}", "alice", name, "b", "x", i, i, col))
    c.commit()
    c.close()
    monkeypatch.setenv("SKILLS_STORE", str(path))
    got = {r["name"]: r["target"] for r in skills.store().rows("SELECT name, target FROM skills")}
    assert got == {"ponytail": "code", "Ponytail-Audit": "code", "caveman-commit": "code",
                   "caveman": "both", "whatever": "code"}


def test_chat_and_code_each_read_only_their_skills(client, people):  # noqa: F811
    chat = client.post("/v1/skills", headers=HA, json={"name": "Solo chat", "body": "CHAT-ONLY",
                                                      "mode": "always", "target": "chat"}).json()["id"]
    code = client.post("/v1/skills", headers=HA, json={"name": "Solo code", "body": "CODE-ONLY",
                                                      "mode": "always", "target": "code"}).json()["id"]
    both = _new(client, HA, "Tutti e due", "BOTH-TEXT", mode="always")
    prompt, _ = _turn(client, people, HA)
    assert "CHAT-ONLY" in prompt and "BOTH-TEXT" in prompt and "CODE-ONLY" not in prompt
    got = {x["id"]: x for x in skills.for_code("alice")}
    assert set(got) == {"adhd-focus", code, both}                    # built-in adhd-focus is `both`
    assert got[code]["mode"] == "always" and got[code]["body"] == "CODE-ONLY"
    v = _mine(client, HA)
    assert v[chat]["target"] == "chat" and v[code]["in_prompt"] is None and v[both]["in_prompt"] == "always"
    # the person moves a skill: code → both reaches the chat too
    r = client.put(f"/v1/skills/{code}/state", headers=HA, json={"target": "both"})
    assert r.json()["target"] == "both" and r.json()["custom_target"]
    assert "CODE-ONLY" in _turn(client, people, HA)[0]
    assert client.put(f"/v1/skills/{code}/state", headers=HA, json={"target": "bad"}).status_code == 422
    # bob sees none of alice's
    assert {x["id"] for x in skills.for_code("bob")} == {"adhd-focus"}


def test_switch_one_side_keeps_the_other(client, people):  # noqa: F811
    sid = client.post("/v1/skills", headers=HA, json={"name": "p", "body": "b", "target": "code"}).json()["id"]

    def put(**kw):
        r = client.put(f"/v1/skills/{sid}/state", headers=HA, json=kw)
        assert r.status_code == 200, r.text
        return r.json()["enabled"], r.json()["target"]

    assert put(enabled=True, where="chat") == (True, "both")
    assert put(enabled=False, where="code") == (True, "chat")
    assert put(enabled=False, where="chat") == (False, "chat")
    assert put(enabled=True, where="code") == (True, "code")
    assert put(reset=True) == (True, "code")
    assert client.put(f"/v1/skills/{sid}/state", headers=HA,
                      json={"enabled": True, "where": "both"}).status_code == 422


def test_catalog_lists_installed_and_hub_filtered_by_target(client, hub):
    d = client.get("/v1/skills/catalog", headers=HA).json()
    assert d["hub"] == {"configured": True, "name": "acme/hub", "error": None, "count": 3}
    by = {(x["id"] or x["hub_id"]): x for x in d["skills"]}
    assert by["adhd-focus"]["installed"] and by["adhd-focus"]["target"] == "both"
    assert not by["focus-timer"]["installed"] and by["focus-timer"]["target"] == "chat"
    assert by["diagram-lite"]["target"] == "code" and by["ponytail"]["target"] == "code"
    code = {(x["id"] or x["hub_id"]) for x in client.get("/v1/skills/catalog?target=code", headers=HA).json()["skills"]}
    assert code == {"adhd-focus", "diagram-lite", "ponytail"}
    chat = {(x["id"] or x["hub_id"]) for x in client.get("/v1/skills/catalog?target=chat", headers=HA).json()["skills"]}
    assert chat == {"adhd-focus", "focus-timer"}
    assert client.get("/v1/skills/catalog?target=x", headers=HA).status_code == 422


def test_catalog_install_in_one_tap_for_the_caller_only(client, hub):
    r = client.post("/v1/skills/catalog/install", headers=HA, json={"hub_id": "ponytail", "where": "code"})
    assert r.status_code == 201, r.text
    it = r.json()
    assert it["installed"] and it["enabled"] and it["target"] == "code" and it["hub_id"] == "ponytail"
    assert it["mode"] == "on_request"                    # the hub says catalog: listed in ERI Code instead
    assert [x["body"] for x in skills.for_code("alice") if x["id"] == it["id"]] == ["Smallest change."]
    # listed once, as installed; again = no second copy
    d = client.get("/v1/skills/catalog?target=code", headers=HA).json()["skills"]
    assert [x["id"] for x in d if x["hub_id"] == "ponytail"] == [it["id"]]
    again = client.post("/v1/skills/catalog/install", headers=HA, json={"hub_id": "ponytail"}).json()
    assert again["id"] == it["id"] and skills.count_owned("alice") == 1
    # bob: still to install, his own copy
    b = client.get("/v1/skills/catalog?target=code", headers=HB).json()["skills"]
    assert [x["installed"] for x in b if x["hub_id"] == "ponytail"] == [False]
    assert client.post("/v1/skills/catalog/install", headers=HA, json={"hub_id": "nope"}).status_code == 404


def test_catalog_install_refuses_a_text_that_is_not_the_indexed_one(client, hub):
    hub.routes["GET hub.example/v1/skills/focus-timer/SKILL.md"] = lambda r: httpx.Response(
        200, text="---\nname: focus-timer\n---\nSomething else.\n", headers={"content-type": "text/markdown"})
    r = client.post("/v1/skills/catalog/install", headers=HA, json={"hub_id": "focus-timer"})
    assert r.status_code == 409 and "skills.import_changed" in r.text
    assert skills.count_owned("alice") == 0


def test_catalog_without_a_hub(client, people, monkeypatch):  # noqa: F811
    monkeypatch.delenv("SKILLS_HUB_URL", raising=False)
    d = client.get("/v1/skills/catalog", headers=HB).json()
    assert d["hub"]["configured"] is False and [x["id"] for x in d["skills"]] == ["adhd-focus"]
    r = client.post("/v1/skills/catalog/install", headers=HB, json={"hub_id": "ponytail"})
    assert r.status_code == 404 and "skills.no_hub" in r.text
