# SPDX-License-Identifier: AGPL-3.0-only
"""mcp_token.py against a fake Wealthfolio session API (SPEC §878): login cookie, token create/list/patch/delete,
status and audit, mirroring what 3.13.1 answered on 2026-12-11. The tokens are invented. Nothing is printed that
could be a secret, the file is 0600, and an existing file is never replaced without --force."""
import importlib.util
import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "mcp_token.py"
PASSWORD = "pw-invented"
SESSION = "sess-1"


def load():
    spec = importlib.util.spec_from_file_location("mcp_token", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Fake(BaseHTTPRequestHandler):
    tokens: list = []
    log: list = []
    need_login = True

    def log_message(self, *a):
        pass

    def _send(self, code, body=None):
        data = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if self.path.endswith("/auth/login"):
            self.send_header("Set-Cookie", f"wf_session={SESSION}; Path=/; HttpOnly")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else None

    def _authed(self):
        return not Fake.need_login or f"wf_session={SESSION}" in (self.headers.get("Cookie") or "")

    def handle_any(self):
        body = self._body()
        Fake.log.append((self.command, self.path, body))
        p = self.path
        if p.endswith("/auth/login"):
            return self._send(200, {"authenticated": True}) if body == {"password": PASSWORD} else self._send(401, {"message": "bad"})
        if not self._authed():
            return self._send(401, {"code": 401, "message": "login required"})
        if p.endswith("/agent-access/status"):
            return self._send(200, {"mcpEnabled": True, "auditEnabled": True, "endpoint": "/mcp"})
        if p.endswith("/agent-access/audit"):
            return self._send(200, {"items": [{"createdAt": "2026-12-11T10:00:00Z", "tool": "get_net_worth",
                                               "outcome": "success", "actorFingerprint": "sha256:abc"}]})
        if p.endswith("/agent-access/tokens") and self.command == "GET":
            return self._send(200, [{k: v for k, v in t.items() if k != "token"} for t in Fake.tokens])
        if p.endswith("/agent-access/tokens") and self.command == "POST":
            scopes = body["scopes"]
            if "activities:write" in scopes and "activities:draft" not in scopes:
                return self._send(400, {"code": 400, "errorCode": "AGENT_SCOPE_DEPENDENCY",
                                        "message": "A write scope needs its matching read, draft or suggest scope."})
            t = {"id": f"id-{len(Fake.tokens) + 1}", "name": body["name"], "tokenPrefix": "prefix-0001",
                 "scopes": scopes, "expiresAt": body.get("expiresAt"), "lastUsedAt": None, "token": "invented-token-value"}
            Fake.tokens.append(t)
            return self._send(200, t)
        if "/agent-access/tokens/" in p:
            tid = p.rsplit("/", 1)[1]
            t = next((x for x in Fake.tokens if x["id"] == tid), None)
            if t is None:
                return self._send(404, {"message": "not found"})
            if self.command == "PATCH":
                t["scopes"] = body["scopes"]
                return self._send(200, {k: v for k, v in t.items() if k != "token"})
            if self.command == "DELETE":
                Fake.tokens.remove(t)
                return self._send(204)
        return self._send(404, {"message": "no route"})

    do_GET = do_POST = do_PATCH = do_DELETE = handle_any


@pytest.fixture
def server(monkeypatch, tmp_path):
    Fake.tokens, Fake.log, Fake.need_login = [], [], True
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    pwf = tmp_path / "pw"
    pwf.write_text(PASSWORD + "\n")
    monkeypatch.setenv("WF_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setenv("WF_PASSWORD_FILE", str(pwf))
    monkeypatch.delenv("WF_PASSWORD", raising=False)
    yield srv
    srv.shutdown()


def run(args, capsys):
    code = load().main(args)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_presets_are_the_three_use_cases(capsys):
    mod = load()
    assert mod.PRESETS["read"]["scopes"] == mod.READ and len(mod.READ) == 8 and all(s.endswith(":read") for s in mod.READ)
    assert set(mod.ADVISOR) - set(mod.READ) == {"activities:draft", "classification:suggest"}
    assert not [s for s in mod.ADVISOR if s.endswith(":write")]                # an advisor token cannot commit
    assert set(mod.BOOKKEEPER) - set(mod.ADVISOR) == {"activities:write", "classification:write", "market-data:write",
                                                      "spending:write", "budget:write"}
    assert len(mod.FULL) == len(set(mod.FULL)) == 17
    cat = json.loads((SCRIPT.parent.parent / "mcp" / "catalog.json").read_text(encoding="utf-8"))
    assert set(mod.FULL) == set(cat["scopes"])                                    # the same 17 scopes as the catalogue
    code, out, _ = run(["presets"], capsys)
    assert code == 0 and "bookkeeper" in out and "the safe default" in out


def test_create_writes_the_token_to_a_0600_file_and_prints_nothing_secret(server, tmp_path, capsys):
    out_file = tmp_path / "secrets" / "wf_mcp_read"
    code, out, err = run(["create", "--preset", "read", "--name", "eri-finance-read", "--out", str(out_file)], capsys)
    assert code == 0, err
    assert "invented-token-value" not in out + err and "prefix-0001" in out and "not shown again" in out
    assert out_file.read_text() == "invented-token-value\n"
    assert stat.S_IMODE(os.stat(out_file).st_mode) == 0o600
    posted = [b for m, p, b in Fake.log if m == "POST" and p.endswith("/tokens")][0]
    assert posted["scopes"] == load().READ and posted["name"] == "eri-finance-read" and "expiresAt" not in posted
    assert [m for m, p, b in Fake.log][0:2] == ["POST", "POST"] and Fake.log[0][1].endswith("/auth/login")   # login first
    assert not list(out_file.parent.glob("*.new*"))                                # no temp file left


def test_existing_file_is_kept_unless_forced_and_no_token_is_made_for_nothing(server, tmp_path, capsys):
    f = tmp_path / "tok"
    f.write_text("old\n")
    code, out, err = run(["create", "--preset", "read", "--name", "n", "--out", str(f)], capsys)
    assert code == 1 and "--force" in err and f.read_text() == "old\n"
    assert not Fake.tokens                                                          # refused BEFORE creating it on the server
    assert run(["create", "--preset", "advisor", "--name", "n", "--out", str(f), "--force"], capsys)[0] == 0
    assert f.read_text() == "invented-token-value\n" and stat.S_IMODE(os.stat(f).st_mode) == 0o600


def test_scopes_validation_is_local_and_the_server_error_is_shown(server, tmp_path, capsys):
    f = tmp_path / "t"
    code, _, err = run(["create", "--scopes", "activities:write", "--name", "x", "--out", str(f)], capsys)
    assert code == 1 and "needs activities:draft" in err and not Fake.tokens and not f.exists()
    assert run(["create", "--scopes", "nope:read", "--name", "x", "--out", str(f)], capsys)[0] == 1
    assert run(["create", "--name", "x", "--out", str(f)], capsys)[0] == 1                # neither preset nor scopes
    assert run(["create", "--preset", "read", "--scopes", "accounts:read", "--name", "x", "--out", str(f)], capsys)[0] == 1
    # a rule the script does not know is the server's to refuse, and its message comes through
    mod = load()
    mod.NEEDS.clear()
    assert mod.main(["create", "--scopes", "activities:write", "--name", "x", "--out", str(f)]) == 1
    assert "AGENT_SCOPE_DEPENDENCY" in capsys.readouterr().err


def test_expiry_list_scopes_revoke(server, tmp_path, capsys):
    f = tmp_path / "t"
    assert run(["create", "--preset", "read", "--name", "a", "--out", str(f), "--expires-days", "30"], capsys)[0] == 0
    assert Fake.tokens[0]["expiresAt"].endswith("Z")
    code, out, _ = run(["list"], capsys)
    assert code == 0 and "a  prefix=prefix-0001" in out and "wfpat_" not in out
    assert run(["scopes", "a", "--preset", "advisor"], capsys)[0] == 0 and "activities:draft" in Fake.tokens[0]["scopes"]
    assert run(["scopes", "nobody", "--preset", "read"], capsys)[0] == 1
    assert run(["revoke", "id-1"], capsys)[0] == 0 and not Fake.tokens
    assert run(["list"], capsys)[1].strip() == "no tokens"


def test_status_audit_and_a_wrong_password(server, monkeypatch, tmp_path, capsys):
    code, out, _ = run(["status"], capsys)
    assert code == 0 and json.loads(out)["mcpEnabled"] is True
    code, out, _ = run(["audit"], capsys)
    assert code == 0 and "get_net_worth  success  sha256:abc" in out
    bad = tmp_path / "bad"
    bad.write_text("wrong")
    monkeypatch.setenv("WF_PASSWORD_FILE", str(bad))
    code, _, err = run(["list"], capsys)
    assert code == 1 and "HTTP 401" in err and "wrong" not in err


def test_without_a_password_it_does_not_log_in(server, monkeypatch, capsys):
    Fake.need_login = False
    monkeypatch.delenv("WF_PASSWORD_FILE")
    assert run(["list"], capsys)[0] == 0
    assert not [1 for m, p, b in Fake.log if p.endswith("/auth/login")]
    monkeypatch.delenv("WF_URL")
    code, _, err = run(["list"], capsys)
    assert code == 1 and "WF_URL is required" in err
