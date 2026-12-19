# SPDX-License-Identifier: MPL-2.0
"""Per-request timing log (assist/access_log.py) and the blocked-loop warning
(lifecycle.lag_warn): route TEMPLATE, status and duration in JSON, never the
path, the query, a header, a token or the identity."""
import asyncio
import json
import logging
import time

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from assist import access_log, lifecycle

SECRET = "sbmcp_supersecret_token_value"


def _lines(caplog):
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "brain-assist.access"]


@pytest.fixture
def mini():
    app = FastAPI()

    @app.get("/v1/things/{thing_id}")
    async def thing(thing_id: str):
        return {"ok": True}

    @app.get("/boom")
    async def boom():
        raise RuntimeError("x")

    @app.get("/denied")
    async def denied():
        raise HTTPException(403, "no")

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/inflight")
    async def now_running():
        return {"rows": access_log.inflight()}

    app.add_middleware(access_log.AccessLog)
    access_log.reset()
    return TestClient(app, raise_server_exceptions=False)


def test_one_line_with_the_template_never_the_path(mini, caplog):
    caplog.set_level(logging.INFO, logger="brain-assist.access")
    r = mini.get("/v1/things/c0ffee42?q=private+words", headers={"Authorization": f"Bearer {SECRET}"})
    assert r.status_code == 200
    [line] = _lines(caplog)
    assert line["event"] == "http" and line["method"] == "GET"
    assert line["route"] == "/v1/things/{thing_id}" and line["status"] == 200
    assert line["ms"] >= 0 and 0 <= line["ttfb_ms"] <= line["ms"] + 0.01
    raw = " ".join(r.getMessage() for r in caplog.records)
    for leaked in ("c0ffee42", "private", "q=", SECRET, "Bearer", "testserver"):
        assert leaked not in raw


def test_unmatched_errors_and_skipped_routes(mini, caplog):
    caplog.set_level(logging.INFO, logger="brain-assist.access")
    mini.get("/wp-admin/../../etc/passwd")
    mini.get("/boom")
    mini.get("/denied")
    mini.get("/health")
    lines = _lines(caplog)
    assert [(x["route"], x["status"]) for x in lines] == [
        (access_log.UNMATCHED, 404), ("/boom", 500), ("/denied", 403)]   # /health: skipped by default
    assert "passwd" not in " ".join(r.getMessage() for r in caplog.records)


def test_switch_off(mini, caplog, monkeypatch):
    monkeypatch.setenv("ACCESS_LOG", "0")
    caplog.set_level(logging.INFO, logger="brain-assist.access")
    mini.get("/v1/things/x")
    assert _lines(caplog) == []


def test_inflight_registry_names_the_running_route(mini):
    rows = mini.get("/inflight").json()["rows"]
    assert [(x["method"], x["route"]) for x in rows] == [("GET", "/inflight")]
    assert access_log.inflight() == []                    # gone once answered


def test_the_real_app_logs_route_templates(client, caplog):
    """The middleware is the OUTERMOST of the real app: the router's match is
    visible to it (scope["route"]), and an auth failure is logged too."""
    caplog.set_level(logging.INFO, logger="brain-assist.access")
    client.get("/v1/history/conversations/abc123/turn", headers={"Authorization": f"Bearer {SECRET}"})
    lines = [x for x in _lines(caplog) if x["route"].startswith("/v1/history/")]
    assert lines and lines[-1]["route"] == "/v1/history/conversations/{cid}/turn"
    assert lines[-1]["status"] == 401
    assert "abc123" not in " ".join(r.getMessage() for r in caplog.records if r.name == "brain-assist.access")


# ── the blocked-loop warning ────────────────────────────────────────────────

@pytest.fixture
def lag(monkeypatch):
    lifecycle.reset()
    access_log.reset()
    yield
    lifecycle.reset()
    access_log.reset()


def test_lag_warning_names_the_routes_in_flight_and_is_throttled(lag, caplog):
    caplog.set_level(logging.WARNING, logger="brain-assist.lifecycle")

    class R:
        path_format = "/v1/history/conversations/{cid}"

    access_log._INFLIGHT[1] = ({"method": "GET", "route": R(), "path": "/v1/history/conversations/c0ffee42"},
                               time.perf_counter() - 0.2)
    assert lifecycle.lag_warn(10.0) is False              # under 50 ms: nothing
    assert lifecycle.lag_warn(180.0) is True
    assert lifecycle.lag_warn(300.0) is False             # throttled, counted
    msgs = [r.getMessage() for r in caplog.records if r.name == "brain-assist.lifecycle"]
    assert len(msgs) == 1
    w = json.loads(msgs[0])
    assert w["event"] == "loop_blocked" and w["lag_ms"] == 180.0 and w["threshold_ms"] == 50.0
    assert w["inflight"] == [{"method": "GET", "route": "/v1/history/conversations/{cid}",
                              "age_ms": w["inflight"][0]["age_ms"]}]
    assert w["inflight"][0]["age_ms"] >= 200
    assert "c0ffee42" not in msgs[0]
    lifecycle._lag_warn_at -= lifecycle.LAG_WARN_EVERY_S + 1
    assert lifecycle.lag_warn(120.0) is True
    assert json.loads([r.getMessage() for r in caplog.records
                       if r.name == "brain-assist.lifecycle"][-1])["skipped"] == 1


def test_lag_warning_threshold_from_env(lag, monkeypatch, caplog):
    monkeypatch.setenv("LOOP_LAG_WARN_MS", "0")
    assert lifecycle.lag_warn(5000.0) is False             # 0 = never warn
    monkeypatch.setenv("LOOP_LAG_WARN_MS", "500")
    assert lifecycle.lag_warn(400.0) is False
    assert lifecycle.lag_warn(600.0) is True


def test_the_sampler_warns_on_a_blocked_loop(lag, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="brain-assist.lifecycle")
    monkeypatch.setenv("LOOP_LAG_WORKER", "1")
    monkeypatch.setattr(lifecycle, "LAG_INTERVAL_S", 0.05)

    async def go():
        lifecycle.start_lag_monitor()
        await asyncio.sleep(0.12)
        time.sleep(0.3)                                     # block the loop
        await asyncio.sleep(0.12)
        await lifecycle.stop_lag_monitor()

    asyncio.run(go())
    blocked = [json.loads(r.getMessage()) for r in caplog.records
               if r.name == "brain-assist.lifecycle" and "loop_blocked" in r.getMessage()]
    assert blocked and blocked[0]["lag_ms"] >= 200
