# SPDX-License-Identifier: AGPL-3.0-only
"""providers/install_providers.py: dry run by default, creates only what is missing; the shipped definitions are sane."""
import importlib.util
import json
from pathlib import Path

PROV = Path(__file__).resolve().parents[2] / "providers"
spec = importlib.util.spec_from_file_location("install_providers", PROV / "install_providers.py")
ip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ip)


def fake_call(state):
    def call(base, method, path, body=None, cookie=""):
        state["calls"].append((method, path, body))
        if path == "/auth/login":
            return 200, {"authenticated": True}, "wf_session=abc; Path=/; HttpOnly"
        if method == "GET" and path == "/custom-providers":
            key = state.get("list_key", "code")                      # 3.13.1 lists a custom provider by `id`
            return 200, [{key: c} for c in state["have"]], ""
        if method == "POST" and path == "/custom-providers":
            return state.get("post_status", 201), None, ""
        return 404, None, ""
    return call


def run(monkeypatch, have, apply, **extra):
    state = {"calls": [], "have": have, **extra}
    monkeypatch.setattr(ip, "call", fake_call(state))
    out = []
    rc = ip.run("http://wf.test", "pw", apply, out=out.append)
    return rc, out, state


def posts(state):
    return [c for c in state["calls"] if c[0] == "POST" and c[1] == "/custom-providers"]


def test_dry_run_writes_nothing(monkeypatch):
    rc, out, st = run(monkeypatch, [], False)
    assert rc == 0 and posts(st) == [] and all("would create" in o for o in out)


def test_apply_creates_only_the_missing_one(monkeypatch):
    rc, out, st = run(monkeypatch, ["bf-isin"], True)
    assert rc == 0 and [p[2]["code"] for p in posts(st)] == ["bf-isin-frac"]
    assert any("bf-isin: already there" in o for o in out)


def test_failure_is_reported(monkeypatch):
    rc, out, _ = run(monkeypatch, [], True, post_status=400)
    assert rc == 1 and any("FAILED" in o for o in out)


def test_definitions_are_what_the_tool_assumes():
    d = {x["code"]: x for x in ip.load_definitions()}
    assert set(d) == {"bf-isin", "bf-isin-frac"}
    assert "factor" not in d["bf-isin"]["sources"][0] and d["bf-isin-frac"]["sources"][0]["factor"] == 0.01
    for x in d.values():
        assert x["sources"][0]["url"].startswith("https://api.boerse-frankfurt.de/") and "{ISIN}" in x["sources"][0]["url"]
    text = json.dumps(d)
    assert "efcc" not in text and "192.168" not in text


def test_providers_listed_by_id_are_recognised_and_not_created_twice(monkeypatch):
    rc, out, st = run(monkeypatch, ["bf-isin", "bf-isin-frac"], True, list_key="id")
    assert rc == 0 and posts(st) == [] and all("already there" in o for o in out)
