# SPDX-License-Identifier: AGPL-3.0-only
"""register.py with Wealthfolio's native MCP (SPEC §878): off unless WF_MCP_URL is set, the token only from a
*_FILE, never trusted, and a dry run changes nothing."""
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "register.py"


@pytest.fixture
def reg(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("register_mod", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    tok = tmp_path / "eri-token"
    tok.write_text("sbmcp_invented\n")
    wf = tmp_path / "wf"
    wf.write_text("wfpat_invented\n")
    monkeypatch.setenv("ERI_URL", "http://eri.test")
    monkeypatch.setenv("ERI_TOKEN_FILE", str(tok))
    monkeypatch.setenv("FINANCE_URL", "http://finance-agent:8000")
    monkeypatch.setenv("WF_MCP_TOKEN_FILE", str(wf))
    monkeypatch.delenv("WF_MCP_URL", raising=False)
    calls = []

    def fake_api(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET" and path == "/v1/mcp/servers":
            return {"servers": []}
        if method == "GET" and path.startswith("/v1/agents"):
            return {"results": []}
        if method == "POST" and path == "/v1/mcp/servers":
            return {"id": "srv-" + body["slug"]}
        if method == "POST" and path.endswith("/test"):
            return {"ok": True, "tools_count": 46}
        return {"id": "agent-1"}

    monkeypatch.setattr(mod, "api", fake_api)
    return mod, calls


def test_off_unless_wf_mcp_url_is_set(reg, monkeypatch, capsys):
    mod, calls = reg
    monkeypatch.setattr("sys.argv", ["register.py", "--commit"])
    mod.main()
    assert not [c for c in calls if c[2] and c[2].get("slug") == "wealthfolio"]
    assert mod.native_server() == {}


def test_commit_registers_the_native_server_untrusted(reg, monkeypatch, capsys):
    mod, calls = reg
    monkeypatch.setenv("WF_MCP_URL", "http://wealthfolio:8088/")
    monkeypatch.setattr("sys.argv", ["register.py", "--commit"])
    mod.main()
    posts = [c for c in calls if c[0] == "POST" and c[1] == "/v1/mcp/servers"]
    native = next(c[2] for c in posts if c[2]["slug"] == "wealthfolio")
    assert native["type"] == "mcp" and native["url"] == "http://wealthfolio:8088/mcp"
    assert native["auth"] == {"header": "Authorization", "value": "Bearer wfpat_invented"}
    assert native["offer_to_eri"] is False and "tools" not in native               # nothing trusted, nothing preset
    assert "wfpat_invented" not in capsys.readouterr().out                          # the token is never printed


def test_dry_run_changes_nothing_and_needs_the_token(reg, monkeypatch, capsys):
    mod, calls = reg
    monkeypatch.setenv("WF_MCP_URL", "http://wealthfolio:8088")
    monkeypatch.setattr("sys.argv", ["register.py"])
    mod.main()
    assert not [c for c in calls if c[0] in ("POST", "PATCH")]
    out = capsys.readouterr().out
    assert "CREATE tool server 'wealthfolio' -> http://wealthfolio:8088/mcp" in out and "dry run" in out
    monkeypatch.delenv("WF_MCP_TOKEN_FILE")
    with pytest.raises(SystemExit):
        mod.native_server()
