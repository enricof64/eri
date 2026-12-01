# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""SPEC §423: the proposals inbox. The summary counts what waits for THIS person in THIS space; a non-owner and a
weak token cannot decide; a decided proposal cannot be decided twice; one push per run; flags off = nothing new.
Fictional people only (alice, carol)."""
import asyncio

import pytest

from assist import notify
from assist.agents import autonomy, proposals_inbox
from assist.agents import service as agents_svc
from test_agent_autonomy import HA, HC, connect, env, new_agent, run_once, writes  # noqa: F401


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("AGENT_PROPOSALS_INBOX", "1")
    proposals_inbox.reset()


def _propose(client, fake, env, n=1):
    connect(client, env)
    a = new_agent(client, tools=["mcp__notes__*"])
    client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "propose"})
    run_once(client, fake, a["id"], [("", [("mcp__notes__create_note", {"text": f"n{i}"}) for i in range(n)]), "ok"])
    return a


def test_flags_off_nothing_new(client, fake, env):
    a = _propose(client, fake, env)
    assert client.get("/v1/agents/proposals/summary", headers=HA).status_code == 404
    row = client.get("/v1/agents/proposals", headers=HA).json()["results"][0]
    assert "age_s" not in row and row["agent_name"] == a["name"]
    assert "proposals_inbox" not in client.get("/v1/agents/tools", headers=HA).json()["autonomy"]
    assert env["notify"].sent == [] or not any("proposal" in str(x).lower() for x in env["notify"].sent)


def test_summary_counts_per_person_and_agent(client, fake, env, on):
    a = _propose(client, fake, env, n=2)
    d = client.get("/v1/agents/proposals/summary", headers=HA).json()
    assert d["pending"] == 2 and d["by_agent"][0]["agent_id"] == a["id"] and d["by_agent"][0]["name"] == a["name"]
    assert d["by_agent"][0]["pending"] == 2 and isinstance(d["by_agent"][0]["oldest"], int)
    # another person sees nothing of it
    assert client.get("/v1/agents/proposals/summary", headers=HC).json() == {"pending": 0, "by_agent": []}
    row = client.get("/v1/agents/proposals", headers=HA).json()["results"][0]
    assert row["age_s"] >= 0 and row["label"] and row["agent_name"] == a["name"]
    assert client.get("/v1/agents/tools", headers=HA).json()["autonomy"]["proposals_inbox"] is True
    # a decided one leaves the count
    pid = row["id"]
    assert client.post(f"/v1/agents/proposals/{pid}/reject", headers=HA).status_code == 200
    assert client.get("/v1/agents/proposals/summary", headers=HA).json()["pending"] == 1


def test_non_owner_and_weak_token_cannot_decide_and_stale_cannot_repeat(client, fake, env, on, monkeypatch):
    _propose(client, fake, env)
    pid = client.get("/v1/agents/proposals", headers=HA).json()["results"][0]["id"]
    assert client.post(f"/v1/agents/proposals/{pid}/approve", headers=HC).status_code == 404   # not theirs
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")                                              # weak token
    assert client.post(f"/v1/agents/proposals/{pid}/approve", headers=HA).status_code == 403
    assert not writes()
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    assert client.post(f"/v1/agents/proposals/{pid}/approve", headers=HA).json()["status"] == "executed"
    assert client.post(f"/v1/agents/proposals/{pid}/approve", headers=HA).status_code == 409   # stale
    assert client.post(f"/v1/agents/proposals/{pid}/reject", headers=HA).status_code == 409
    assert len(writes()) == 1


def test_summary_unit_orders_and_ignores_unknown_agents():
    rows = [{"agent_id": "a", "created": 30.5}, {"agent_id": "b", "created": 5}, {"agent_id": "b", "created": 9}]
    d = proposals_inbox.summary(rows, {"b": "Beta"})
    assert d["pending"] == 3 and [g["agent_id"] for g in d["by_agent"]] == ["b", "a"]
    assert d["by_agent"][0]["oldest"] == 5 and d["by_agent"][1]["name"] == ""


def test_push_once_per_run_and_quiet_hours(monkeypatch):
    sent = []

    async def fake_notify(uid, payload, *a, **k):
        sent.append((uid, payload))
        return notify.DeliveryResult(user_id=uid, category="job", requested="push", delivered=True,
                                     notification_id="n")
    monkeypatch.setattr(notify, "notify", fake_notify)
    proposals_inbox.reset()
    assert asyncio.run(proposals_inbox.push_once_per_run("alice", "Bot", "r1")) is False      # flag off
    monkeypatch.setenv("AGENT_PROPOSALS_PUSH", "1")
    monkeypatch.setattr(proposals_inbox, "_in_quiet", lambda u, n: False)
    assert asyncio.run(proposals_inbox.push_once_per_run("alice", "Bot", "r1")) is True
    assert asyncio.run(proposals_inbox.push_once_per_run("alice", "Bot", "r1")) is False      # same run
    monkeypatch.setattr(proposals_inbox, "_in_quiet", lambda u, n: True)
    assert asyncio.run(proposals_inbox.push_once_per_run("alice", "Bot", "r2")) is False      # quiet hours
    assert len(sent) == 1 and "Bot" in sent[0][1]["body"]


def test_a_run_that_proposes_pushes_once(client, fake, env, monkeypatch):
    monkeypatch.setenv("AGENT_PROPOSALS_PUSH", "1")
    monkeypatch.setattr(proposals_inbox, "_in_quiet", lambda u, n: False)
    proposals_inbox.reset()
    _propose(client, fake, env, n=2)
    mine = [x for x in env["notify"].sent if "proposal" in str(x).lower()]
    assert len(mine) == 1


def test_digest_line_exists_for_waiting_proposals(client, fake, env):
    a = _propose(client, fake, env)
    lines = autonomy.digest_lines(agents_svc.store(), "alice")
    assert lines and lines[0].startswith(a["name"])      # the store outlives a test: others may follow


def test_no_model_callable_tool_touches_proposals():
    from assist.tools import REGISTRY
    assert not [n for n in REGISTRY if "proposal" in n.lower()]


def test_summary_counts_per_space(client, fake, env, on):
    a = new_agent(client)
    st = agents_svc.store()
    assert autonomy.add_proposal(st, a["id"], "alice", None, "alice", "s", "t", {"i": 1}, "personal", "r")
    assert autonomy.add_proposal(st, a["id"], "alice", "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "alice", "s", "t", {"i": 2},
                                 "work", "r")
    assert autonomy.add_proposal(st, a["id"], "alice", None, "carol", "s", "t", {"i": 3}, "for-carol", "r")
    d = client.get("/v1/agents/proposals/summary", headers=HA).json()
    mine = [g for g in d["by_agent"] if g["agent_id"] == a["id"]]
    assert len(mine) == 1 and mine[0]["pending"] == 1          # only the personal one, for alice


def test_add_proposal_outside_a_loop_never_fails_with_the_push_on(monkeypatch):
    monkeypatch.setenv("AGENT_PROPOSALS_PUSH", "1")

    class S:
        def proposals(self, **k):
            return []

        def add_proposal(self, f):
            return f

        def get(self, aid):
            return {"name": "Bot"}
    assert autonomy.add_proposal(S(), "a", "alice", None, "alice", "s", "t", {}, "l", "run1")["tool"] == "t"
