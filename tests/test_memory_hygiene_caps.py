# SPDX-License-Identifier: AGPL-3.0-only
"""Monthly hygiene soft archive, the weekly consolidation cap and the nightly
starvation alarm, against a FAKE mem0 API (urlopen is replaced: no network, no
real data, no database). Fictional text only.

Checks: dry-run writes nothing; without HYGIENE_ARCHIVE nothing is archived
(report only); with it, memories are marked (never deleted) and restorable;
MAX_ARCHIVE caps the run; FULL_MAX_SUPERSEDED stops cleanly and says how much
is pending; the starvation alarm fires after N empty days, resets, and the
process exit code carries it.
"""
from __future__ import annotations

import importlib.util
import io
import json
import runpy
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "scripts", ROOT / "packages"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

OLD = (datetime.now(timezone.utc) - timedelta(days=400)).isoformat()
NEW = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()


def _load(file: str):
    spec = importlib.util.spec_from_file_location(file.replace("-", "_").removesuffix(".py"),
                                                  ROOT / "scripts" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeApi:
    """urlopen double: routes by method + path, records every request."""

    def __init__(self):
        self.memories = {}            # user -> list of memory dicts
        self.journal_in = {}          # (user, date) -> entries (consolidate input)
        self.calls = []               # (method, path, body)
        self.llm_answer = "NONE"
        self.fail_archive = False

    def __call__(self, req, timeout=None, **kw):
        url = req if isinstance(req, str) else req.full_url
        method = "GET" if isinstance(req, str) else req.get_method()
        raw = None if isinstance(req, str) else req.data
        body = json.loads(raw) if raw else None
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if "llm.example.test" in url:
            self.calls.append(("LLM", u.path, body))
            return Resp(json.dumps({"choices": [{"message": {"content": self.llm_answer}}]}).encode())
        if u.path.startswith("/metrics") or "9091" in url:
            return Resp(b"{}")
        self.calls.append((method, u.path, body))
        if u.path == "/v1/users/":
            return Resp(json.dumps({"results": [{"user_id": "alice", "kind": "human"}]}).encode())
        if u.path == "/v1/memories/" and method == "GET":
            return Resp(json.dumps({"results": self.memories.get(q.get("user_id"), [])}).encode())
        if u.path.endswith("/archive") and method == "POST":
            if self.fail_archive:
                raise urllib.error.HTTPError(url, 404, "nf", {}, None)
            return Resp(b"{}")
        if u.path.endswith("/unarchive") and method == "POST":
            return Resp(b"{}")
        if u.path == "/v1/journal/" and method == "POST":
            return Resp(b'{"id": "j"}')
        if u.path == "/v1/journal/" and method == "GET":
            return Resp(json.dumps({"results": self.journal_in.get((q.get("user_id"), q.get("date_from")), [])}).encode())
        if u.path == "/v1/sessions/":
            return Resp(b'{"results": []}')
        if u.path == "/v1/memories/" and method == "POST":
            return Resp(b'{"results": []}')
        raise urllib.error.HTTPError(url, 404, "not mocked", {}, None)

    def paths(self, suffix=None, method="POST"):
        return [p for m, p, b in self.calls if m == method and (suffix is None or p.endswith(suffix))]


@pytest.fixture
def api(monkeypatch):
    a = FakeApi()
    monkeypatch.setenv("BRAIN_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("LITELLM_KEY", "test-llm-key")
    monkeypatch.setenv("LLM_URL", "http://llm.example.test/v1/chat/completions")
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setattr(urllib.request, "urlopen", a)
    sent = []
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: sent.append(args))
    a.notified = sent
    yield a
    urllib.request.install_opener(None)


def _mems(n=4, age=OLD, extra=None):
    return [{"id": f"{i:08d}-0000-4000-8000-000000000000", "memory": f"fatto inventato {i}",
             "created_at": age, "metadata": dict(extra or {})} for i in range(n)]


def _hygiene(monkeypatch, api, **flags):
    mod = _load("memory-hygiene.py")
    monkeypatch.setattr(mod, "HYGIENE_ARCHIVE", flags.get("archive", False))
    monkeypatch.setattr(mod, "DRY_RUN", flags.get("dry", False))
    if "max" in flags:
        monkeypatch.setattr(mod, "MAX_ARCHIVE", flags["max"])
    api.memories["alice"] = flags.get("mems") or _mems()
    # the archive pass is asked about the first three; the review (>=5 memories) is not under test
    api.llm_answer = "\n".join(f"[{m['id'][:8]}]" for m in api.memories["alice"][:3])
    mod.main()
    return mod


def _journal(api):
    return [b for m, p, b in api.calls if m == "POST" and p == "/v1/journal/"]


# ── memory-hygiene: soft archive ───────────────────────────────────────────

def test_default_run_only_reports_and_never_archives_or_deletes(monkeypatch, api):
    _hygiene(monkeypatch, api)
    assert api.paths("/archive") == [] and api.paths(method="DELETE") == []
    notes = [b["text"] for b in _journal(api)]
    assert any("would archive 3" in t and "HYGIENE_ARCHIVE=1" in t for t in notes)
    msgs = [" ".join(a) for a in api.notified]
    assert any("3 memories would be archived" in m for m in msgs)    # visible even if the review is clean
    assert all("00000000-0000" not in m for m in msgs)               # counts only on the host
    assert all("fatto inventato" not in t for t in notes)        # ids and counts only


def test_flag_marks_instead_of_deleting(monkeypatch, api):
    _hygiene(monkeypatch, api, archive=True)
    assert len(api.paths("/archive")) == 3
    assert api.paths(method="DELETE") == []
    assert any(b["text"].startswith("Memory hygiene decay: archived 3") for b in _journal(api))
    assert all("fatto inventato" not in b["text"] for b in _journal(api))


def test_dry_run_writes_nothing_even_with_the_flag(monkeypatch, api, capsys):
    _hygiene(monkeypatch, api, archive=True, dry=True)
    assert api.paths("/archive") == [] and _journal(api) == [] and api.notified == []
    out = capsys.readouterr().out
    assert "would archive 3" in out and "fatto inventato" not in out


def test_max_archive_is_a_per_run_cap(monkeypatch, api):
    _hygiene(monkeypatch, api, archive=True, max=2)
    assert len(api.paths("/archive")) == 2


def test_recently_restored_and_young_memories_are_left_alone(monkeypatch, api):
    mems = _mems(3)
    mems[0]["metadata"] = {"unarchived_at": "2026-11-01T00:00:00+00:00"}
    mems[1]["metadata"] = {"tags": ["archived"]}
    mems[2]["created_at"] = NEW
    mod = _load("memory-hygiene.py")
    monkeypatch.setattr(mod, "HYGIENE_ARCHIVE", True)
    api.memories["alice"] = mems
    api.llm_answer = "\n".join(f"[{m['id'][:8]}]" for m in mems)
    mod.main()
    assert api.paths("/archive") == []                           # nothing eligible: LLM never asked


def test_old_api_without_the_route_does_not_crash_or_delete(monkeypatch, api):
    api.fail_archive = True
    _hygiene(monkeypatch, api, archive=True)
    assert api.paths(method="DELETE") == []


def test_unarchive_option_calls_the_route(monkeypatch, api, capsys):
    mod = _load("memory-hygiene.py")
    mod.unarchive(["abc"])
    assert api.paths("/abc/unarchive") == ["/v1/memories/abc/unarchive"]


# ── full-consolidation: cap ────────────────────────────────────────────────

def _fc_world(mod, monkeypatch, api, clusters=5):
    ids = [(f"{i:08d}-aaaa-4000-8000-000000000000") for i in range(clusters * 2)]
    marked = []

    def sql(q):
        if "FROM mem0_memories a JOIN" in q:
            return "".join(f"{ids[2*c]}\t{ids[2*c+1]}\t0.05\n" for c in range(clusters))
        if q.startswith("UPDATE"):
            marked.append(q)
            return ""
        return "".join(f"{i}\tfatto {n}\t2026-01-01\tpersonal\n" for n, i in enumerate(ids))

    monkeypatch.setattr(mod, "sql", sql)

    def llm(prompt, max_tokens=0):
        ids8 = [l[1:9] for l in prompt.splitlines() if l.startswith("[")]
        return json.dumps({"duplicate": True, "keep": ids8[0], "supersede": ids8[1:], "reason": "r"})

    monkeypatch.setattr(mod, "llm", llm)
    monkeypatch.setattr(mod, "fetch_scopes", lambda: ["alice"])
    return marked


def test_full_consolidation_cap_stops_cleanly_and_reports_pending(monkeypatch, api, capsys):
    mod = _load("full-consolidation.py")
    marked = _fc_world(mod, monkeypatch, api)
    monkeypatch.setattr(mod, "FULL_MAX_SUPERSEDED", 3)
    monkeypatch.setattr(mod, "DRY_RUN", False)
    mod.main()                                                   # returns normally: exit 0
    out = capsys.readouterr().out
    assert len(marked) == 3
    assert "CAP REACHED" in out and "2 pending" in out
    assert any("cap reached" in " ".join(a) for a in api.notified)
    assert any("cap reached" in b["text"] for b in _journal(api))


def test_full_consolidation_under_the_cap_is_unchanged(monkeypatch, api, capsys):
    mod = _load("full-consolidation.py")
    marked = _fc_world(mod, monkeypatch, api)
    monkeypatch.setattr(mod, "FULL_MAX_SUPERSEDED", 50)
    monkeypatch.setattr(mod, "DRY_RUN", False)
    mod.main()
    assert len(marked) == 5 and "CAP REACHED" not in capsys.readouterr().out


def test_full_consolidation_dry_run_counts_the_cap_but_writes_nothing(monkeypatch, api, capsys):
    mod = _load("full-consolidation.py")
    marked = _fc_world(mod, monkeypatch, api)
    monkeypatch.setattr(mod, "FULL_MAX_SUPERSEDED", 2)
    monkeypatch.setattr(mod, "DRY_RUN", True)
    mod.main()
    assert marked == [] and _journal(api) == [] and api.notified == []
    assert "3 pending" in capsys.readouterr().out


# ── consolidate: starvation alarm ──────────────────────────────────────────

class _Day:
    cur = date(2026, 12, 1)

    @classmethod
    def today(cls):
        return cls.cur


def _consolidate(monkeypatch, tmp_path, alarm_days=3):
    mod = _load("consolidate.py")
    monkeypatch.setattr(mod, "STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(mod, "EMPTY_ALARM_DAYS", alarm_days)
    monkeypatch.setattr(mod, "DRY_RUN", False)
    monkeypatch.setattr(mod, "date", _Day)
    return mod


def _empty_night(mod, day):
    _Day.cur = day
    return mod.main()


def test_alarm_fires_after_n_empty_days_then_resets_on_input(monkeypatch, api, tmp_path):
    mod = _consolidate(monkeypatch, tmp_path)
    d0 = date(2026, 12, 1)
    rcs = [_empty_night(mod, d0 + timedelta(days=i)) for i in range(5)]
    assert [bool(r) for r in rcs] == [False, False, False, True, True]     # fires beyond 3 days
    assert any("starved" in " ".join(a) for a in api.notified)
    # input arrives: counter resets, no alarm
    y = (d0 + timedelta(days=5) - timedelta(days=1)).isoformat()
    api.journal_in[("alice", y)] = [{"id": "j1", "memory": "giornata inventata", "metadata": {"tags": []}}]
    assert not _empty_night(mod, d0 + timedelta(days=5))
    assert json.load(open(tmp_path / "state.json"))["consecutive_empty"] == 0
    assert not _empty_night(mod, d0 + timedelta(days=6))                   # 1 empty day again


def test_same_day_rerun_counts_once_and_dry_run_never_touches_state(monkeypatch, api, tmp_path):
    mod = _consolidate(monkeypatch, tmp_path)
    for _ in range(4):
        _empty_night(mod, date(2026, 12, 1))
    assert json.load(open(tmp_path / "state.json"))["consecutive_empty"] == 1
    monkeypatch.setattr(mod, "DRY_RUN", True)
    _empty_night(mod, date(2026, 12, 9))
    assert json.load(open(tmp_path / "state.json"))["consecutive_empty"] == 1


def test_corrupt_state_counts_as_zero(monkeypatch, api, tmp_path):
    mod = _consolidate(monkeypatch, tmp_path)
    (tmp_path / "state.json").write_text("{not json")
    assert not _empty_night(mod, date(2026, 12, 1))
    assert json.load(open(tmp_path / "state.json"))["consecutive_empty"] == 1


def test_the_process_exit_code_carries_the_alarm(monkeypatch, api, tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"consecutive_empty": 99, "last_date": "2000-01-01"}))
    monkeypatch.setenv("CONSOLIDATE_STATE_FILE", str(state))
    monkeypatch.setenv("CONSOLIDATE_EMPTY_ALARM_DAYS", "7")
    with pytest.raises(SystemExit) as e:
        runpy.run_path(str(ROOT / "scripts" / "consolidate.py"), run_name="__main__")
    assert e.value.code == 1
