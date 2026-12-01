# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""SPEC §434: the agent's board link and the hand-off chip on ERI Task's Work rows.

Fictional people only. Flag off: the list and the roster are exactly as before; flag on: a row whose ticket was
handed to an agent carries `handoff` (agent, name, mode, status, board_url); rows without a record are unchanged;
an unreadable record never fails the list."""
import httpx
import pytest

from assist.agenda import work as agenda_work
from assist.tickets import handoff

# the fixtures of the work-brief suite (same fake mem0-api, same fictional people)
from test_work_brief import WS, WS2, WORK, _env, _tok  # noqa: F401

AG = "a" * 32
AG2 = "b" * 32


def _asg(n, ticket, assignee=AG, status="running", at="2026-11-20T10:00:00Z", **kw):
    return {"id": f"as_{n}", "ticket_id": ticket, "ticket": f"ACME-{n}", "assignee": assignee, "requester": "erin",
            "mode": "work", "status": status, "created_at": at, "updated_at": at, **kw}


def test_pick_prefers_live_then_newest_and_hides_cancelled():
    done = _asg(1, "tk_1", status="done", at="2026-11-21T10:00:00Z")
    live = _asg(2, "tk_1", assignee=AG2, status="blocked", at="2026-11-19T10:00:00Z")
    gone = _asg(3, "tk_1", status="cancelled", at="2026-11-22T10:00:00Z")
    assert agenda_work.pick_assignment([done, live, gone])["assignee"] == AG2
    assert agenda_work.pick_assignment([done, gone])["id"] == "as_1"
    assert agenda_work.pick_assignment([gone]) is None and agenda_work.pick_assignment([]) is None


def test_board_url_needs_flag_https_and_plain_ids(monkeypatch):
    monkeypatch.setenv("WEB_PUBLIC_URL", "https://eri.example.com/")
    monkeypatch.delenv("AGENT_HANDOFF_RECORD", raising=False)
    assert handoff.board_url(WS, AG) is None
    monkeypatch.setenv("AGENT_HANDOFF_RECORD", "1")
    assert handoff.board_url(WS, AG) == f"https://eri.example.com/?space={WS}&board={AG}"
    assert handoff.board_url(WS, "x&y") is None and handoff.board_url("", AG) is None
    monkeypatch.setenv("WEB_PUBLIC_URL", "http://eri.example.com")
    assert handoff.board_url(WS, AG) is None


def _enable(client, fake, monkeypatch, assignments):
    h = _tok(fake)
    client.put("/v1/tasks/work/settings", headers=h, json={"enabled": True})
    monkeypatch.setenv("AGENT_HANDOFF_RECORD", "1")
    monkeypatch.setenv("WEB_PUBLIC_URL", "https://eri.example.com")
    seen = []

    def lst(req):
        seen.append(req.url.path)
        return httpx.Response(200, json={"assignments": assignments.get(req.url.path, [])})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/assignments"] = lambda r: lst(r)
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/assignments"] = lambda r: lst(r)
    return h, seen


def test_work_list_gets_a_chip_only_for_handed_off_tickets(client, fake, _env, monkeypatch):
    rows = {f"/v1/internal/spaces/{WS}/assignments": [_asg(1, "tk_1", status="running")]}
    h, seen = _enable(client, fake, monkeypatch, rows)
    items = {i["key"]: i for i in client.get("/v1/tasks/work", headers=h).json()["items"]}
    chip = items["ACME-1"]["handoff"]
    assert chip["agent"] == AG and chip["status"] == "running" and chip["mode"] == "work"
    assert chip["board_url"] == f"https://eri.example.com/?space={WS}&board={AG}"
    assert "handoff" not in items["ACME-3"] and "handoff" not in items["ACME-20"]
    assert len(seen) == 2          # one read per space, not one per ticket


def test_flag_off_the_list_is_unchanged_and_the_record_is_not_asked(client, fake, _env, monkeypatch):
    h = _tok(fake)
    client.put("/v1/tasks/work/settings", headers=h, json={"enabled": True})
    monkeypatch.delenv("AGENT_HANDOFF_RECORD", raising=False)
    called = []
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/assignments"] = lambda r: (called.append(1), httpx.Response(200, json={}))[1]
    items = client.get("/v1/tasks/work", headers=h).json()["items"]
    assert called == [] and all("handoff" not in i for i in items)


def test_an_unreadable_record_never_fails_the_list(client, fake, _env, monkeypatch):
    h, _ = _enable(client, fake, monkeypatch, {})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/assignments"] = lambda r: httpx.Response(500, json={"detail": "x"})
    d = client.get("/v1/tasks/work", headers=h).json()
    assert d["available"] is True and len(d["items"]) == 4 and all("handoff" not in i for i in d["items"])


# ── the roster row: no board link outside a work space, none with the flag off ──
from test_agent_roster import HA, auto_agent, env, on  # noqa: E402,F401,F811


def test_roster_has_no_board_link_in_a_personal_space_or_with_the_flag_off(client, env, on, monkeypatch):
    auto_agent(client, "propose")
    monkeypatch.setenv("WEB_PUBLIC_URL", "https://eri.example.com")
    monkeypatch.delenv("AGENT_HANDOFF_RECORD", raising=False)
    row = client.get("/v1/agents/roster", headers=HA).json()["agents"][0]
    assert "board_url" not in row
    monkeypatch.setenv("AGENT_HANDOFF_RECORD", "1")
    row = client.get("/v1/agents/roster", headers=HA).json()["agents"][0]
    assert "board_url" not in row and "space_id" not in row      # a personal agent has no work-space board


def test_work_projects_lists_the_callers_projects_for_the_board(client, fake, _env):
    """SPEC §778.5: ERI Task's «Progetti» — off until the work list is on; archived ones out."""
    h = _tok(fake)
    assert client.get("/v1/tasks/work/projects", headers=h).json() == {"enabled": False, "spaces": [], "projects": []}
    client.put("/v1/tasks/work/settings", headers=h, json={"enabled": True})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = lambda r: httpx.Response(200, json={"projects": [
        {"id": "pr_1", "key": "ACME", "name": "Acme Care", "status": "active"},
        {"id": "pr_2", "key": "OLD", "name": "Vecchio", "status": "archived"}]})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS2}/projects"] = lambda r: httpx.Response(500, json={})
    d = client.get("/v1/tasks/work/projects", headers=h).json()
    assert d["available"] is True
    assert [(x["key"], x["space"]["id"]) for x in d["projects"]] == [("ACME", WS)]
