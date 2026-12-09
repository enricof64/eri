# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §857: the person's safety settings: stored per person, validated server side, only from the person's own client,
audited without content, never below the shipped minimum, and used (new sessions, new crews, the human gate default)."""
import asyncio
import json

import pytest

from conftest import bearer
from assist import safety_settings as S
from assist.auth import Principal

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def world(fake, tmp_path, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.add_token("sbmcp_lan", "alice", ["alice"], name="lan:alice")
    fake.add_token("sbmcp_cli", "alice", ["alice"], name="eri-cli-alice-mac")
    monkeypatch.setenv("SAFETY_SETTINGS_STORE", str(tmp_path / "safety.json"))
    return tmp_path


def test_defaults_and_the_read_only_lists(client, world):
    v = client.get("/v1/app/settings/safety", headers=A).json()
    assert v["settings"] == S.DEFAULTS and v["stored"] == [] and v["defaults"] == S.DEFAULTS
    assert v["settings"]["relaxed"] is True and v["settings"]["default_autonomy"] == "classic" and v["settings"]["human_gate_default"] is True
    assert set(v["locked"]["hard_denies"]) == {"deny_list", "secret_scan", "protected_paths", "remote_machine_rules", "privacy_guard"}
    assert "host_read" in v["locked"]["guard_armed_by"] and "code_graph" in v["locked"]["guard_not_armed_by"]
    assert v["choices"]["default_autonomy"] == ["classic", "plan", "semi_auto", "full_auto"] and v["limits"]["max_hosts"] == 20
    # the CLI's own token may read (it asks at start), the lists are not editable
    assert client.get("/v1/app/settings/safety", headers=bearer("sbmcp_cli")).status_code == 200
    assert client.put("/v1/app/settings/safety", json={"locked": {}}, headers=A).status_code == 422


def test_put_validates_server_side_and_is_per_person(client, world):
    ok = client.put("/v1/app/settings/safety", json={"relaxed": False, "known_hosts_extra": ["Docs.Example.org"], "own_toolchain": ["pytest", "go"],
                                                     "default_autonomy": "plan", "human_gate_default": False}, headers=A)
    assert ok.status_code == 200, ok.text
    s = ok.json()["settings"]
    assert s == {"relaxed": False, "known_hosts_extra": ["docs.example.org"], "own_toolchain": ["pytest", "go"], "default_autonomy": "plan",
                 "human_gate_default": False}
    assert sorted(ok.json()["stored"]) == sorted(S.FIELDS)
    assert client.get("/v1/app/settings/safety", headers=B).json()["settings"] == S.DEFAULTS              # another person: untouched
    for bad, code in [({"x": 1}, "safety.unknown"), ({"known_hosts_extra": ["localhost"]}, "safety.known_hosts_extra"),
                      ({"known_hosts_extra": ["192.168.1.5"]}, "safety.known_hosts_extra"), ({"known_hosts_extra": ["nas.local"]}, "safety.known_hosts_extra"),
                      ({"known_hosts_extra": [f"h{i}.example.org" for i in range(21)]}, "safety.known_hosts_extra"),
                      ({"own_toolchain": ["rm"]}, "safety.own_toolchain"), ({"own_toolchain": "pytest"}, "safety.own_toolchain"),
                      ({"default_autonomy": "yolo"}, "safety.default_autonomy"), ({"relaxed": "no"}, "safety.relaxed"),
                      ({"human_gate_default": 0}, "safety.human_gate_default")]:
        r = client.put("/v1/app/settings/safety", json=bad, headers=A)
        assert r.status_code == 422 and r.json()["error"]["code"] == code, bad
    assert client.get("/v1/app/settings/safety", headers=A).json()["settings"] == s                         # a refusal changes nothing
    # a null leaves a field as it is; a partial put keeps the rest
    assert client.put("/v1/app/settings/safety", json={"relaxed": True, "default_autonomy": None}, headers=A).json()["settings"]["default_autonomy"] == "plan"


def test_only_the_persons_own_client_may_change_them(client, world):
    for tok in ("sbmcp_lan", "sbmcp_cli"):
        r = client.put("/v1/app/settings/safety", json={"relaxed": False}, headers=bearer(tok))
        assert r.status_code == 403 and r.json()["error"]["code"] == "safety.not_allowed", tok
    assert client.get("/v1/app/settings/safety", headers=A).json()["settings"]["relaxed"] is True
    assert client.put("/v1/app/settings/safety", json={"relaxed": False}, headers=A).status_code == 200


def test_changes_are_audited_without_content(client, world, caplog):
    import logging
    caplog.set_level(logging.INFO)
    client.put("/v1/app/settings/safety", json={"known_hosts_extra": ["secret-docs.example.org"], "relaxed": False}, headers=A)
    client.put("/v1/app/settings/safety", json={"relaxed": False}, headers=A)                  # no change: no row
    v = client.get("/v1/app/settings/safety", headers=A).json()
    assert [r["fields"] for r in v["audit"]] == [["known_hosts_extra", "relaxed"]] and v["audit"][0]["by"] == "app" and v["audit"][0]["at"]
    assert "secret-docs" not in json.dumps(v["audit"]) and "secret-docs" not in caplog.text
    assert "SAFETY changed" in caplog.text and "known_hosts_extra,relaxed" in caplog.text


def test_the_runner_gets_the_validated_values_and_a_stored_junk_value_is_ignored(world):
    asyncio.run(S.put("alice", {"known_hosts_extra": ["docs.example.org"], "own_toolchain": ["pytest"]}, "web"))
    assert S.runner_params("alice")["known_hosts_extra"] == ["docs.example.org"] and S.runner_params("alice")["own_toolchain"] == ["pytest"]
    assert S.runner_params("nobody") == S.DEFAULTS
    data = json.load(open(S._path()))
    data["alice"]["values"]["known_hosts_extra"] = ["localhost"]                                 # a hand-edited file
    json.dump(data, open(S._path(), "w"))
    assert S.effective("alice") == S.DEFAULTS


def test_a_new_crew_starts_at_the_persons_default_and_the_gate_default_is_honoured(client, world, monkeypatch, tmp_path):
    from assist.crews import model
    monkeypatch.setenv("CREWS", "1")
    monkeypatch.setenv("CREWS_STORE", str(tmp_path / "crews.sqlite"))
    from assist.agents import service as agents
    agents.store()._rows("DELETE FROM agents")
    ag = client.post("/v1/agents", json={"name": "A", "instructions": "x", "tools": []}, headers=A).json()["id"]
    body = {"name": "c", "lead": {"kind": "chat", "agent": ag}, "slots": [{"id": "a", "kind": "chat", "agent": ag}],
            "flow": {"type": "pipeline", "steps": ["a"]}}
    assert client.post("/v1/crews", json=body, headers=A).json()["autonomy"] == "classic"
    client.put("/v1/app/settings/safety", json={"default_autonomy": "plan"}, headers=A)
    assert client.post("/v1/crews", json=body, headers=A).json()["autonomy"] == "plan"
    assert client.post("/v1/crews", json={**body, "autonomy": "classic"}, headers=A).json()["autonomy"] == "classic"      # an explicit level wins
    crew = {"autonomy": "classic", "lead": {"id": "lead"}, "slots": [{"id": "w", "kind": "coding"}]}
    assert model.gated(crew, crew["slots"][0]) is True and model.gated(crew, crew["slots"][0], implied=False) is False
    assert model.gated(crew, {**crew["slots"][0], "human_gate": True}, implied=False) is True                          # the explicit flag always counts
