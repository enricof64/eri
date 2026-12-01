# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §810.6: the agentmemory migration reads a synthetic export, read-only, dry run by default."""
import importlib.util
import json
import pytest
import os

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "scripts", "agentmemory-migrate.py")
spec = importlib.util.spec_from_file_location("agentmemory_migrate", SCRIPT)
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)

SECRET = "sk" + "-" + "Qq7w" * 6


def _write(path, obj, trailer=b"\x00\x00 trailer"):
    with open(path, "wb") as f:
        f.write(json.dumps(obj).encode() + trailer)


def _source(tmp_path):
    d = tmp_path / "state_store.db"
    d.mkdir()
    _write(d / "mem%3Asessions.bin", {
        "s1": {"id": "s1", "project": "/work/demo-app", "firstPrompt": f"build a spool {SECRET}", "startedAt": "2026-09-12T10:00:00Z"},
        "s2": {"id": "s2", "project": "/work/demo-app"},                    # no obs, no prompt: skipped
        "s3": {"id": "s3", "cwd": "/work/other"}})                          # no startedAt
    _write(d / "mem%3Aobs%3As1.bin", {"o1": {"narrative": "added spool.py", "importance": 8, "files": ["src/spool.py", "/abs/x"]},
                                      "o2": {"narrative": "tests", "importance": 3}})
    _write(d / "mem%3Aobs%3As3.bin", {"o3": {"narrative": "a note", "importance": 5}})
    _write(d / "mem%3Amemories.bin", {
        "m1": {"id": "m1", "isLatest": True, "title": "Spool", "content": "append only", "sessionIds": ["s1"]},
        "m2": {"id": "m2", "isLatest": False, "content": "old", "sessionIds": []}})
    return d


def test_plan_reads_tolerates_trailers_and_redacts(tmp_path):
    d = _source(tmp_path)
    before = {p.name: p.read_bytes() for p in d.iterdir()}
    p = mig.plan(str(d))
    ids = {s[0] for s in p["sessions"]}
    assert ids == {"s1", "s3"}
    s1 = [s for s in p["sessions"] if s[0] == "s1"][0]
    assert s1[1] == "demo-app" and SECRET not in s1[2]["summary"] and "added spool.py" in s1[2]["summary"]
    assert s1[2]["files_changed"] == ["src/spool.py"]
    assert p["lessons"] == {"demo-app": ["Spool: append only"]}
    assert {p.name: p.read_bytes() for p in d.iterdir()} == before          # source untouched


def test_dry_run_is_the_default_and_sends_nothing(tmp_path, capsys, monkeypatch):
    d = _source(tmp_path)
    monkeypatch.setattr(mig, "_req", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network in a dry run")))
    assert mig.main(["--source", str(d)]) == 0
    assert "dry run" in capsys.readouterr().out


def test_apply_skips_existing_sessions(tmp_path, monkeypatch):
    d = _source(tmp_path)
    tok = tmp_path / "t"; tok.write_text("svc")
    sent = []

    def fake(url, token, path, body=None, params=None):
        if body is None:
            return {"results": [{"metadata": {"session_id": "s1"}}]}
        sent.append(body)
        return {}
    monkeypatch.setattr(mig, "_req", fake)
    assert mig.main(["--source", str(d), "--apply", "--url", "https://x.test", "--token-file", str(tok), "--user", "erin"]) == 0
    ids = [b["session_id"] for b in sent]
    assert "s1" not in ids and "s3" in ids and "agentmemory-lessons-demo-app-1" in ids


def test_user_in_the_body_lessons_in_groups_of_50_and_https_only(tmp_path, monkeypatch):
    d = _source(tmp_path)
    mem = json.loads((d / "mem%3Amemories.bin").read_bytes().split(b"\x00")[0])
    for i in range(120):
        mem[f"x{i}"] = {"id": f"x{i}", "isLatest": True, "title": f"T{i}", "content": f"lesson {i}", "sessionIds": ["s1"]}
    _write(d / "mem%3Amemories.bin", mem)
    tok = tmp_path / "t"; tok.write_text("svc")
    sent = []
    monkeypatch.setattr(mig, "_req", lambda url, token, path, body=None, params=None:
                        ({"results": []} if body is None else sent.append(body) or {}))
    assert mig.main(["--source", str(d), "--apply", "--url", "http://127.0.0.1:1", "--token-file", str(tok), "--user", "erin"]) == 0
    assert all(b["user_id"] == "erin" for b in sent)
    lesson_calls = [b for b in sent if b["session_id"].startswith("agentmemory-lessons-")]
    assert [len(b["lessons"]) for b in lesson_calls] == [50, 50, 21]
    assert mig.main(["--source", str(d), "--apply", "--url", "http://public.example.org", "--token-file", str(tok)]) == 2


def test_apply_needs_a_user_aborts_on_a_cut_list_and_knows_namespaced_ids(tmp_path, monkeypatch):
    d = _source(tmp_path)
    tok = tmp_path / "t"; tok.write_text("svc")
    args = ["--source", str(d), "--apply", "--url", "https://x.test", "--token-file", str(tok)]
    assert mig.main(args) == 2                                           # --user is required
    monkeypatch.setattr(mig, "_req", lambda *a, **k: {"results": [{"metadata": {"session_id": f"s{i}"}} for i in range(mig.LIST_LIMIT)]})
    with pytest.raises(SystemExit):                                      # a truncated list proves nothing
        mig.main(args + ["--user", "erin"])
    sent = []
    monkeypatch.setattr(mig, "_req", lambda url, token, path, body=None, params=None:
                        ({"results": [{"metadata": {"session_id": "agentmemory:s1"}}]} if body is None else sent.append(body) or {}))
    assert mig.main(args + ["--user", "erin"]) == 0
    assert "s1" not in [b["session_id"] for b in sent]
