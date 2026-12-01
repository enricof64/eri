# SPDX-License-Identifier: AGPL-3.0-only
"""Per-project LLM budget (SPEC §106.3): recording, limits, alerts, overrides."""
import json
import time

import httpx
import pytest

import spaces_golden as g
from assist import spaces, work_budget

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "w-7k2m9q4z"
AG = "w-7k2m9q4z-agents"
PID = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
BASE = f"mem0/v1/internal/spaces/{WS}"
H = {"Authorization": "Bearer sbmcp_alice", "X-Brain-Space": WS}


def _ctx(user):
    if user != "alice":
        return httpx.Response(404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
    return httpx.Response(200, json={
        "personal": False, "role": "owner", "project_scope": "all", "projects": [],
        "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                  "instructions": "", "status": "active"},
        "readable": [SC, AG], "writable": [SC, AG], "code": True, "code_project_ids": [PID]})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    g.setup_world(fake, monkeypatch, tmp_path)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("WORK_BUDGET_STORE", str(tmp_path / "work_budget.sqlite"))
    spaces.reset_cache()
    box = {"calls": []}

    def rec(req):
        box["calls"].append((req.method, req.url.path))
        return None

    def ok(payload):
        def h(req):
            rec(req)
            return httpx.Response(200, json=payload(req) if callable(payload) else payload)
        return h

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: _ctx(r.url.params.get("as_user"))
    fake.routes[f"GET {BASE}/projects"] = ok({"projects": [
        {"id": PID, "slug": "acme-care", "key": "ACME", "name": "Acme Care", "status": "active",
         "links": [], "has_repo": True}]})

    return box, fake


def test_record_local(world):
    """Record local model usage: tokens only, no cost."""
    _, _ = world
    work_budget.record(WS, PID, "code", "session-1", "gemma", 100, 50)
    view = work_budget.summary(WS, PID)
    assert view["usage"]["tokens"] == 150
    assert view["usage"]["amount"] == 0.0
    assert view["by_source"]["code"] == 150


def test_record_paid(world, monkeypatch):
    """Record paid model usage: tokens + cost."""
    _, _ = world

    # Mock a paid model
    def fake_model(mid):
        if mid == "test-paid":
            return {
                "id": "test-paid",
                "provider_id": "p1",
                "cost": json.dumps({"input_per_mtok": 1.0, "output_per_mtok": 2.0, "currency": "USD"}),
                "currency": "USD",
            }
        return None

    monkeypatch.setattr("assist.paid_models.model", fake_model)

    work_budget.record(WS, PID, "code", "session-1", "test-paid", 100, 50)
    view = work_budget.summary(WS, PID)
    assert view["usage"]["tokens"] == 150
    # Cost: (100 * 1.0 + 50 * 2.0) / 1e6 = 0.0002
    assert view["usage"]["amount"] == pytest.approx(0.0002, abs=0.00001)


def test_record_code_run_delta(world):
    """Code run records only deltas from cumulative counters."""
    _, _ = world
    session_id = "sid-1"

    # First call: input 100, output 50
    work_budget.record_code_run(
        {"id": session_id, "space_id": WS, "project_id": PID},
        {"gemma": {"input": 100, "output": 50}},
        elapsed_s=10.0
    )
    view = work_budget.summary(WS, PID)
    assert view["usage"]["tokens"] == 150

    # Second call: cumulative is now 200, 100 (delta: 100, 50)
    work_budget.record_code_run(
        {"id": session_id, "space_id": WS, "project_id": PID},
        {"gemma": {"input": 200, "output": 100}},
        elapsed_s=20.0
    )
    view = work_budget.summary(WS, PID)
    # Total: first 150 + second delta 150 = 300
    assert view["usage"]["tokens"] == 300


def test_blocked_no_limit(world):
    """blocked() returns None when no limit is set."""
    _, _ = world
    assert work_budget.blocked(WS, PID) is None


def test_blocked_hard_stop(world):
    """blocked() returns reason when hard stop active and no override."""
    _, _ = world
    # Set a limit
    c = work_budget._db()
    try:
        with c:
            c.execute(
                "INSERT INTO project_budget (space_id, project_id, monthly_tokens, hard_stop, "
                "currency, updated) VALUES (?,?,?,?,?,?)",
                (WS, PID, 1000, 1, "USD", time.time())
            )
    finally:
        c.close()
    # under the limit: the hard stop does not hold the project yet
    assert work_budget.blocked(WS, PID) is None
    work_budget.record(WS, PID, "code", "s1", "local-model", 900, 200)

    reason = work_budget.blocked(WS, PID)
    assert reason is not None
    assert "Budget" in reason


def test_blocked_override_active(world):
    """blocked() returns None when override is active for current month."""
    _, _ = world
    month_now = work_budget._current_month_str()

    c = work_budget._db()
    try:
        with c:
            c.execute(
                "INSERT INTO project_budget (space_id, project_id, hard_stop, override_month, currency, updated) "
                "VALUES (?,?,?,?,?,?)",
                (WS, PID, 1, month_now, "USD", time.time())
            )
    finally:
        c.close()

    assert work_budget.blocked(WS, PID) is None


def test_ensure_runnable_ok(world):
    """ensure_runnable() raises nothing when not blocked."""
    _, _ = world
    # Should not raise
    work_budget.ensure_runnable(WS, PID)


def test_ensure_runnable_paused(world):
    """ensure_runnable() raises 402 when project is paused."""
    _, _ = world
    c = work_budget._db()
    try:
        with c:
            c.execute(
                "INSERT INTO project_budget (space_id, project_id, monthly_tokens, hard_stop, "
                "currency, updated) VALUES (?,?,?,?,?,?)",
                (WS, PID, 1000, 1, "USD", time.time())
            )
    finally:
        c.close()
    # under the limit: the hard stop does not hold the project yet
    assert work_budget.blocked(WS, PID) is None
    work_budget.record(WS, PID, "code", "s1", "local-model", 900, 200)

    from assist.errors import ApiError
    with pytest.raises(ApiError) as exc:
        work_budget.ensure_runnable(WS, PID)
    assert exc.value.status_code == 402
    assert exc.value.code == "budget.project_paused"


def test_summary_alert_state(world):
    """summary() shows alert state when approaching limit."""
    _, _ = world
    # Set a monthly token limit
    c = work_budget._db()
    try:
        with c:
            c.execute(
                "INSERT INTO project_budget (space_id, project_id, monthly_tokens, alert_pct, currency, updated) "
                "VALUES (?,?,?,?,?,?)",
                (WS, PID, 1000, 80, "USD", time.time())
            )
    finally:
        c.close()

    # Record usage at 90% of limit
    work_budget.record(WS, PID, "code", "s1", "gemma", 800, 100)  # 900 tokens
    view = work_budget.summary(WS, PID)
    assert view["state"] == "alert"
    assert view["limits"]["monthly_tokens"] == 1000


def test_summary_over_state(world):
    """summary() shows over state when usage exceeds limit."""
    _, _ = world
    c = work_budget._db()
    try:
        with c:
            c.execute(
                "INSERT INTO project_budget (space_id, project_id, monthly_tokens, currency, updated) "
                "VALUES (?,?,?,?,?)",
                (WS, PID, 1000, "USD", time.time())
            )
    finally:
        c.close()

    work_budget.record(WS, PID, "code", "s1", "gemma", 600, 500)  # 1100 tokens
    view = work_budget.summary(WS, PID)
    assert view["state"] == "over"


def test_summary_paused_state(world):
    """summary() shows paused state when over limit with hard_stop and no override."""
    _, _ = world
    c = work_budget._db()
    try:
        with c:
            c.execute(
                "INSERT INTO project_budget (space_id, project_id, monthly_tokens, hard_stop, currency, updated) "
                "VALUES (?,?,?,?,?,?)",
                (WS, PID, 1000, 1, "USD", time.time())
            )
    finally:
        c.close()

    work_budget.record(WS, PID, "code", "s1", "gemma", 600, 500)
    view = work_budget.summary(WS, PID)
    assert view["state"] == "paused"
    assert view["override"] is False


def test_http_get_budget(client, world):
    """GET /v1/app/spaces/{sid}/projects/{pid}/budget returns summary."""
    _, fake = world
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/budget", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["space_id"] == WS
    assert d["project_id"] == PID
    assert "usage" in d
    assert "limits" in d


def test_http_put_budget(client, world):
    """PUT /v1/app/spaces/{sid}/projects/{pid}/budget sets limits (owner only)."""
    _, fake = world
    r = client.put(
        f"/v1/app/spaces/{WS}/projects/{PID}/budget",
        headers=H,
        json={"monthly_tokens": 5000, "alert_pct": 75}
    )
    assert r.status_code == 200
    d = r.json()
    assert d["limits"]["monthly_tokens"] == 5000
    assert d["limits"]["alert_pct"] == 75




def test_http_post_override(client, world):
    """POST /v1/app/spaces/{sid}/projects/{pid}/budget/override enables override."""
    _, fake = world
    # First set a hard limit
    client.put(
        f"/v1/app/spaces/{WS}/projects/{PID}/budget",
        headers=H,
        json={"monthly_tokens": 100, "hard_stop": True}
    )

    # Record usage over the limit
    work_budget.record(WS, PID, "code", "s1", "gemma", 60, 50)

    # Should be paused
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/budget", headers=H)
    assert r.json()["state"] == "paused"

    # Apply override
    r = client.post(
        f"/v1/app/spaces/{WS}/projects/{PID}/budget/override",
        headers=H
    )
    assert r.status_code == 200
    assert r.json()["override"] is True

    # Should no longer be paused
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/budget", headers=H)
    assert r.json()["state"] == "over"  # still over, but not paused


def test_http_put_budget_validation(client, world):
    """PUT /v1/app/spaces/{sid}/projects/{pid}/budget validates inputs."""
    _, fake = world

    # alert_pct out of range
    r = client.put(
        f"/v1/app/spaces/{WS}/projects/{PID}/budget",
        headers=H,
        json={"alert_pct": 150}
    )
    assert r.status_code == 422

    # currency wrong format
    r = client.put(
        f"/v1/app/spaces/{WS}/projects/{PID}/budget",
        headers=H,
        json={"currency": "USDA"}
    )
    assert r.status_code == 422
