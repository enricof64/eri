# SPDX-License-Identifier: MPL-2.0
"""Access log: path, status and duration are kept; the query string never reaches a log line (amounts, search terms, account ids)."""
import logging
import re
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from finance_agent import accesslog
from finance_agent.app import app

SECRET_URL = "/health?q=SECRET&amount=123&conto=acc-private"


class _Grab(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def grab():
    h = _Grab()
    loggers = [logging.getLogger(n) for n in ("uvicorn.access", "uvicorn", accesslog.ACCESS, "finance_agent", "")]
    for lg in loggers:
        lg.addHandler(h)
    yield h
    for lg in loggers:
        lg.removeHandler(h)


def test_in_process_request_logs_path_status_duration_and_no_query(client, grab):
    r = client.get(SECRET_URL, headers={"X-Probe": "SECRET"})
    assert r.status_code == 200
    mine = [ln for ln in grab.lines if "/health" in ln]
    assert len(mine) == 1 and re.search(r"GET /health 200 \d+\.\dms$", mine[0]), mine
    text = "\n".join(grab.lines)
    assert "SECRET" not in text and "amount=123" not in text and "acc-private" not in text and "?" not in "".join(mine)


def test_view_routes_that_take_q_and_amount_log_neither(client, grab, monkeypatch):
    """The routes the audit worried about: the handlers themselves must not log the values either."""
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    for path in ("/app/view/v1/accounts/acc-alice/bank", "/app/view/v1/affordability", "/app/view/v1/budget"):
        client.get(path, params={"q": "SECRET", "amount": "123", "conto": "acc-private"})
    assert any("/app/view/v1/accounts/{account_id}/bank" in ln for ln in grab.lines)   # the route template, never the account id
    text = "\n".join(grab.lines)
    assert "SECRET" not in text and "amount=123" not in text and "acc-private" not in text and "acc-alice" not in text and "q=" not in text


def test_body_is_never_logged(client, grab):
    client.post("/health", content=b'{"amount": 987654, "note": "SECRET"}')
    text = "\n".join(grab.lines)
    assert "SECRET" not in text and "987654" not in text


def test_a_failing_request_is_logged_with_its_status_and_no_query(client, grab):
    r = client.get("/no-such-route?q=SECRET&amount=123")
    assert r.status_code == 404
    mine = [ln for ln in grab.lines if "(no route)" in ln]          # no route matched: no template, and the typed path is not echoed
    assert len(mine) == 1 and " 404 " in mine[0]
    assert "no-such-route" not in "\n".join(grab.lines) and "SECRET" not in "\n".join(grab.lines) and "?" not in mine[0]


def test_real_uvicorn_prints_no_query_in_its_access_line(grab, capfd):
    """The production path: uvicorn's own default logging config, a real socket."""
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off"))   # default log_config, access log ON
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        for _ in range(2):
            r = httpx.get(f"http://127.0.0.1:{port}{SECRET_URL}")
            assert r.status_code == 200
    finally:
        server.should_exit = True
        t.join(10)
    out = capfd.readouterr()
    everything = "\n".join(grab.lines) + out.out + out.err
    assert "/health" in everything and " 200 " in everything and "ms" in everything     # path, status, duration are kept
    assert "SECRET" not in everything and "amount=123" not in everything and "q=" not in everything and "acc-private" not in everything
    assert "?" not in "".join(ln for ln in everything.splitlines() if "/health" in ln)
