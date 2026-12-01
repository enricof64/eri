# SPDX-License-Identifier: AGPL-3.0-only
"""memory-chain-flatten.py and memory-supersession-report.py against a FAKE mem0 API (urlopen replaced: no network,
no database). Fictional numbers only. Checks: dry-run by default and writes nothing; --apply is the only way to ask
the server to write; the report exits 1 past the threshold and notifies, 0 otherwise, and never writes."""
from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(file: str):
    spec = importlib.util.spec_from_file_location(file.replace("-", "_").removesuffix(".py"), ROOT / "scripts" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeApi:
    def __init__(self):
        self.calls = []
        self.report = {"since": "2026-11-09", "days": 7, "total": 3, "daily": [
            {"date": "2026-11-10", "total": 3, "with_fact_key": 2, "outdated_by_person": 0, "by_user": {"alice": 3}}],
            "alarm": {"threshold": 400, "days_over": [], "tripped": False}}

    def __call__(self, req, timeout=None, **kw):
        u = urlparse(req.full_url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.calls.append((req.get_method(), u.path, q))
        if u.path == "/v1/memories/supersession-report":
            return Resp(json.dumps(self.report).encode())
        if u.path == "/v1/memories/flatten-chains":
            dry = q["dry_run"] == "true"
            out = {"dry_run": dry, "user_id": q["user_id"], "superseded_direct": 5, "chained": 3, "hops": {"2": 2, "3": 1},
                   "max_hops": 3, "skipped": {"missing": 1, "cross_person": 0, "cycle": 0, "depth_cap": 0, "terminal_not_live": 0}}
            if not dry:
                out.update(applied=3, remaining=0)
            return Resp(json.dumps(out).encode())
        raise AssertionError(u.path)


@pytest.fixture
def api(monkeypatch):
    a = FakeApi()
    monkeypatch.setenv("BRAIN_ENV_FILE", "/nonexistent")
    monkeypatch.delenv("BRAIN_REST_TOKEN", raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", a)
    sent = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: sent.append(args))
    a.notified = sent
    return a


def test_flatten_is_a_dry_run_by_default(api, capsys):
    assert _load("memory-chain-flatten.py").main(["--user", "alice"]) == 0
    assert [(m, q["dry_run"]) for m, p, q in api.calls] == [("POST", "true")]
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "nothing written" in out and "chained" in out


def test_flatten_apply_is_explicit_and_capped(api, capsys):
    assert _load("memory-chain-flatten.py").main(["--user", "alice", "--apply", "--max-apply", "50"]) == 0
    (m, p, q), = api.calls
    assert q["dry_run"] == "false" and q["max_apply"] == "50" and q["user_id"] == "alice"
    assert "applied 3, remaining 0" in capsys.readouterr().out


def test_flatten_needs_one_person(api):
    with pytest.raises(SystemExit):
        _load("memory-chain-flatten.py").main([])
    assert api.calls == []


def test_report_is_read_only_and_exits_zero_under_threshold(api, capsys):
    assert _load("memory-supersession-report.py").main(["--days", "7"]) == 0
    assert all(m == "GET" for m, _, _ in api.calls) and api.notified == []
    assert "2026-11-10" in capsys.readouterr().out


def test_report_alarm_notifies_and_exits_one(api, capsys):
    api.report["alarm"] = {"threshold": 2, "days_over": ["2026-11-10"], "tripped": True}
    assert _load("memory-supersession-report.py").main(["--threshold", "2"]) == 1
    assert len(api.notified) == 1 and "ALARM" in capsys.readouterr().out
    assert api.calls[0][2]["threshold"] == "2"
