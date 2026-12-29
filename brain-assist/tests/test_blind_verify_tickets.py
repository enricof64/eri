# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811
"""Blind verifier on ticket moves: a model verdict never closes a ticket; `on` only proposes, `shadow` changes nothing."""


from test_agent_gateway import _mem0, _token, world  # noqa: F401,F811  (fixtures of the ticket gateway tests)


def _closed(box):
    return [c[3] for c in _mem0(box, "PATCH") if (c[3] or {}).get("status") == "done"]


def test_ticket_move_to_done_is_only_ever_proposed_when_on(client, fake, world, monkeypatch):
    monkeypatch.delenv("AGENT_PROPOSED_DONE", raising=False)
    monkeypatch.setenv("CREW_BLIND_VERIFIER", "on")
    h = _token(fake, "sbmcp_agent")
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h,
                    json={"status": "done", "note": "fixed", "evidence": ["pr:12", "free text, not a ref"]})
    assert r.status_code == 202 and r.json()["state"] == "proposed_done" and not _closed(world)
    comment = [c for c in world["calls"] if c[0] == "POST" and c[1].endswith("/comments")][0][3]["body"]
    assert "pr:12" in comment and "free text" not in comment


def test_ticket_move_shadow_changes_nothing(client, fake, world, monkeypatch):
    monkeypatch.delenv("AGENT_PROPOSED_DONE", raising=False)
    monkeypatch.setenv("CREW_BLIND_VERIFIER", "shadow")
    h = _token(fake, "sbmcp_agent")
    r = client.post("/v1/work/agent/tickets/ACME-1/transition", headers=h, json={"status": "done"})
    assert r.status_code == 200 and r.json()["status"] == "approval_pending"        # today's behaviour
