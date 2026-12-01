# SPDX-License-Identifier: AGPL-3.0-only
"""install/calendar_provision.py: who needs a calendar, and linking one (calendar profile).

Two throwaway HTTP servers stand in for mem0-api and the CalDAV proxy; nothing
else is touched. The script is the one install.sh passes to `python -c`."""
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "install" / "calendar_provision.py"


class _Srv:
    def __init__(self, handler):
        self.srv = HTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def servers():
    seen = {"api": [], "dav": [], "mkcol_status": 201}

    class Api(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _send(self, obj, code=200):
            b = json.dumps(obj).encode()
            self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            seen["api"].append(("GET", self.path, self.headers.get("X-Admin-Token")))
            self._send({"results": [
                {"user_id": "alice", "kind": "human", "active": True, "services": []},
                {"user_id": "bob", "kind": "human", "active": True, "services": ["nextcloud"]},
                {"user_id": "carol", "kind": "human", "active": True, "services": ["caldav", "immich"]},
                {"user_id": "family", "kind": "shared", "active": True, "services": []},
                {"user_id": "bot", "kind": "agent", "active": True, "services": []},
                {"user_id": "dan", "kind": "human", "active": False, "services": []},
            ]})

        def do_PUT(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen["api"].append(("PUT", self.path, body))
            self._send({"status": "saved"})

    class Dav(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_MKCOL(self):
            n = int(self.headers.get("Content-Length") or 0)
            seen["dav"].append((self.path, self.headers.get("Authorization"), self.rfile.read(n).decode()))
            self.send_response(seen["mkcol_status"]); self.send_header("Content-Length", "0"); self.end_headers()

    api, dav = _Srv(Api), _Srv(Dav)
    yield seen, api, dav
    api.close(); dav.close()


def _run(monkeypatch, capsys, api, dav, args, stdin=""):
    monkeypatch.setattr("sys.argv", ["-c", *args])
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    monkeypatch.setenv("BRAIN_ADMIN_TOKEN", "adm-token")
    monkeypatch.setenv("CALDAV_BUNDLED_URL", dav.url + "/dav")
    src = SCRIPT.read_text().replace('API = "http://127.0.0.1:8050"', f'API = "{api.url}"')
    try:
        exec(compile(src, "calendar_provision", "exec"), {"__name__": "__main__"})
        code = 0
    except SystemExit as e:
        code = e.code or 0
    out = capsys.readouterr()
    return code, out.out, out.err


def test_pending_lists_only_active_humans_without_a_calendar(servers, monkeypatch, capsys):
    seen, api, dav = servers
    code, out, _ = _run(monkeypatch, capsys, api, dav, ["pending"])
    assert code == 0 and out.split() == ["alice"]
    assert seen["api"][0][2] == "adm-token"


def test_link_creates_the_calendar_and_saves_the_connection(servers, monkeypatch, capsys):
    seen, api, dav = servers
    code, out, err = _run(monkeypatch, capsys, api, dav, ["link", "alice"], stdin="s3cret-pw\n")
    assert code == 0 and out.strip() == "ok alice"
    path, auth, body = seen["dav"][0]
    assert path == "/dav/alice/personal/" and auth.startswith("Basic ")
    assert "VEVENT" in body and "VTODO" in body
    put = [x for x in seen["api"] if x[0] == "PUT"][0]
    assert put[1] == "/v1/users/alice/services/caldav"
    assert put[2] == {"config": {"url": dav.url + "/dav/alice", "user": "alice", "password": "s3cret-pw"}}
    assert "s3cret-pw" not in out + err


def test_an_existing_calendar_is_fine_and_a_server_error_is_not(servers, monkeypatch, capsys):
    seen, api, dav = servers
    seen["mkcol_status"] = 405
    assert _run(monkeypatch, capsys, api, dav, ["link", "alice"], stdin="pw")[0] == 0
    seen["mkcol_status"] = 500
    code, _, err = _run(monkeypatch, capsys, api, dav, ["link", "alice"], stdin="pw-xyz")
    assert code == 1 and "HTTP 500" in err and "pw-xyz" not in err


def test_no_password_and_bad_usage_fail_cleanly(servers, monkeypatch, capsys):
    _, api, dav = servers
    assert _run(monkeypatch, capsys, api, dav, ["link", "alice"], stdin="")[0] == 1
    assert _run(monkeypatch, capsys, api, dav, ["nope"])[0] == 1
