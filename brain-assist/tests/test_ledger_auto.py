# SPDX-License-Identifier: MPL-2.0
"""Automatic agent-ledger recording from machine signals (assist/ledger_auto.py): off by default, best effort,
structured data only, the same owner and scope as the coding journal. The brain is a recorder; invented data."""
import asyncio

import pytest

from assist import brain, ledger_auto


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def fake_req(method, url, **kw):
        calls.append((method, url.rsplit("/v1/", 1)[-1], kw.get("json")))
        return {"recorded": 1}
    monkeypatch.setattr(brain, "_req", fake_req)
    monkeypatch.delenv("LEDGER_AUTO_RECORD", raising=False)
    return calls


SESSION = {"id": "s1abc", "owner": "alice", "path": "projects/Nova", "check": "pytest -q"}
CHECK = {"type": "check", "seq": 41, "rc": 1, "ok": False, "output": "SECRET OUTPUT MUST NOT LEAVE", "command": "pytest -q",
         "files": [{"path": "src/app/db.py", "fp": "ab12cd34ef56ab12"}]}


def run(coro=None):
    async def go():
        if coro is not None:
            await coro
        await ledger_auto.drain()
    asyncio.run(go())


def test_off_by_default_sends_nothing(sent):
    async def go():
        ledger_auto.on_check(SESSION, CHECK)
        ledger_auto.on_pr(SESSION, "merged", 12)
        await ledger_auto.drain()
    asyncio.run(go())
    assert sent == []


def test_a_check_event_becomes_a_structured_signal_without_the_output(sent, monkeypatch):
    monkeypatch.setenv("LEDGER_AUTO_RECORD", "1")

    async def go():
        ledger_auto.on_check(SESSION, CHECK)
        await ledger_auto.drain()
    asyncio.run(go())
    (method, path, body), = sent
    assert (method, path) == ("POST", "ledger/machine")
    assert body["user_id"] == "alice" and body["project"] == "nova"
    sig = body["signal"]
    assert sig == {"kind": "check", "rc": 1, "command": "pytest -q", "ref": "s1abc-41",
                   "files": [{"path": "src/app/db.py", "fp": "ab12cd34ef56ab12"}]}
    assert "SECRET" not in repr(body)


def test_a_check_that_did_not_run_sends_nothing(sent, monkeypatch):
    monkeypatch.setenv("LEDGER_AUTO_RECORD", "1")

    async def go():
        ledger_auto.on_check(SESSION, {**CHECK, "rc": None})
        await ledger_auto.drain()
    asyncio.run(go())
    assert sent == []


def test_a_private_work_session_records_nothing_and_a_work_one_uses_its_project(sent, monkeypatch):
    monkeypatch.setenv("LEDGER_AUTO_RECORD", "1")
    work = {**SESSION, "space_id": "sp1", "project_slug": "luna", "owner": "space:sp1"}

    async def go():
        ledger_auto.on_check({**work, "visibility": "private"}, CHECK)
        ledger_auto.on_check({**work, "visibility": "project"}, CHECK)
        await ledger_auto.drain()
    asyncio.run(go())
    assert len(sent) == 1 and sent[0][2]["project"] == "luna" and sent[0][2]["user_id"] == "space:sp1"


def test_pr_and_ci_signals_are_ids_and_conclusions_only(sent, monkeypatch):
    monkeypatch.setenv("LEDGER_AUTO_RECORD", "1")

    async def go():
        ledger_auto.on_pr(SESSION, "closed", 12, "abc1234")
        ledger_auto.on_ci(SESSION, "failure", 12, "abc1234", "Unit Tests")
        ledger_auto.on_ci(SESSION, "pending", 12)            # not an outcome
        ledger_auto.on_pr(SESSION, "merged", "twelve")      # not a number: dropped
        await ledger_auto.drain()
    asyncio.run(go())
    sigs = sorted((c[2]["signal"] for c in sent), key=lambda s: s["kind"])
    assert sigs == [{"kind": "ci", "conclusion": "failure", "pr": 12, "check": "Unit Tests", "sha": "abc1234"},
                    {"kind": "pr", "state": "closed", "pr": 12, "sha": "abc1234"}]


def test_a_down_or_refusing_ledger_never_raises(monkeypatch):
    monkeypatch.setenv("LEDGER_AUTO_RECORD", "1")

    async def boom(*a, **k):
        raise RuntimeError("brain is down")
    monkeypatch.setattr(brain, "_req", boom)

    async def go():
        ledger_auto.on_check(SESSION, CHECK)
        ledger_auto.on_check({"id": 5}, CHECK)               # a malformed row is skipped, not raised
        await ledger_auto.drain()
        return await ledger_auto.send("alice", "nova", {"kind": "pr"})
    assert asyncio.run(go()) is False


def test_a_crew_step_failure_carries_its_error_code_only(sent, monkeypatch):
    from types import SimpleNamespace
    from assist.tools import code_task
    monkeypatch.setenv("LEDGER_AUTO_RECORD", "1")

    async def cands(p):
        return [{"id": "proj1", "slug": "nova"}]
    monkeypatch.setattr(code_task, "candidates", cands)
    p = SimpleNamespace(user_id="alice", space=None)
    crew = {"id": "Crew1", "project_id": "proj1"}

    async def go():
        ledger_auto.crew_step_failed(p, crew, "writer", "crews.member_timeout", "job-7")
        ledger_auto.crew_step_failed(p, {"id": "c2"}, "writer", "crews.member_timeout", "job-8")   # no project: skipped
        await ledger_auto.drain()
    asyncio.run(go())
    (_, _, body), = sent
    assert body["project"] == "nova" and body["signal"] == {"kind": "step", "step": "crew", "code": "crews.member_timeout",
                                                             "subject_id": "crew1:writer", "ref": "job-7"}
