# SPDX-License-Identifier: MPL-2.0
"""The audio upload routes are refused by size before the multipart form is read (outer wall)."""
import asyncio

from assist import bodylimit


def test_limits_table_and_slack():
    assert bodylimit.limit_for("POST", "/v1/app/transcribe") == 10 * 1024 * 1024 + bodylimit.SLACK
    assert bodylimit.limit_for("POST", "/v1/app/journal/audio/") == 25 * 1024 * 1024 + bodylimit.SLACK
    assert bodylimit.limit_for("GET", "/v1/app/transcribe") is None
    assert bodylimit.limit_for("POST", "/v1/app/other") is None


def test_calls_limit_follows_the_environment(monkeypatch):
    monkeypatch.setenv("CALLS_MAX_BYTES", "1000")
    assert bodylimit.limit_for("POST", "/v1/calls") == 1000 + bodylimit.SLACK


def _run(headers, chunks, path="/v1/app/transcribe", method="POST"):
    seen = {"read": 0, "start": None, "app_called": False}

    async def app(scope, receive, send):
        seen["app_called"] = True
        while True:
            m = await receive()
            seen["read"] += len(m.get("body") or b"")
            if not m.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    queue = [{"type": "http.request", "body": c, "more_body": i < len(chunks) - 1} for i, c in enumerate(chunks)]

    async def receive():
        return queue.pop(0) if queue else {"type": "http.disconnect"}

    out = []

    async def send(m):
        out.append(m)
        if m["type"] == "http.response.start":
            seen["start"] = m["status"]

    scope = {"type": "http", "method": method, "path": path,
             "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}
    asyncio.run(bodylimit.AudioBodyLimit(app)(scope, receive, send))
    return seen


def test_declared_length_over_the_limit_never_reaches_the_route():
    s = _run({"content-length": str(10 * 1024 * 1024 + bodylimit.SLACK + 1)}, [b"x"])
    assert s["start"] == 413 and not s["app_called"]


def test_chunked_upload_is_cut_at_the_limit(monkeypatch):
    monkeypatch.setitem(bodylimit.LIMITS, "/v1/app/transcribe", 100)
    bodylimit.SLACK = 0
    try:
        s = _run({}, [b"x" * 60, b"x" * 60])
    finally:
        bodylimit.SLACK = 1024 * 1024
    assert s["start"] == 413 and s["read"] <= 60


def test_a_normal_upload_and_other_routes_pass():
    assert _run({"content-length": "1000"}, [b"x" * 1000])["start"] == 200
    assert _run({"content-length": "999999999"}, [b"x"], path="/v1/other")["start"] == 200


def test_real_route_refuses_before_the_form(client, fake):
    fake.add_token("sbmcp_b", "erin", ["erin"], name="app-erin")
    r = client.post("/v1/app/transcribe", headers={"Authorization": "Bearer sbmcp_b", "Content-Length": str(99 * 1024 * 1024),
                                                   "Content-Type": "multipart/form-data; boundary=x"}, content=b"x")
    assert r.status_code == 413 and r.json()["error"]["code"] == "audio.too_large"
