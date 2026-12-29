# SPDX-License-Identifier: MPL-2.0
"""Advisory ledger claims from brain-assist (assist/ledger_auto.py claim/release, the crew coding slot): off by
default, advisory only, the overlap text is a data block. The brain is a double; invented data."""
import asyncio
from types import SimpleNamespace

import pytest

from assist import brain, ledger_auto, untrusted
from assist.crews import code_slot
from assist.errors import ApiError


@pytest.fixture
def server(monkeypatch):
    calls = []
    state = {"conflict": True, "fail": False}

    async def fake_req(method, url, **kw):
        calls.append((url.rsplit("/v1/", 1)[-1], kw.get("json")))
        if state["fail"]:
            raise RuntimeError("down")
        if url.endswith("/release"):
            return {"released": 7}
        return {"id": 7, "conflict": state["conflict"], "text": "<<<ERI-RECALLED-DATA-0123456789abcdef BEGIN: x>>>\n"
                "[claimed] #3 topic:code-session by writer\n<<<ERI-RECALLED-DATA-0123456789abcdef END>>>"}
    monkeypatch.setattr(brain, "_req", fake_req)
    monkeypatch.delenv("LEDGER_CLAIMS", raising=False)
    state["calls"] = calls
    return state


def go(c):
    return asyncio.run(c)


def test_off_by_default_claims_nothing(server):
    assert go(ledger_auto.claim("alice", "nova", "topic:x", agent="a", run_id="r")) is None
    go(ledger_auto.release("alice", "nova", 7))
    assert server["calls"] == []


def test_a_claim_and_its_overlap_note_is_an_unverified_data_block(server, monkeypatch):
    monkeypatch.setenv("LEDGER_CLAIMS", "1")
    ans = go(ledger_auto.claim("alice", "nova", "topic:code-session", agent="crew:c1:writer", run_id="c1", minutes=30))
    assert ans["id"] == 7 and server["calls"][0][1]["agent"] == "crew:c1:writer" and server["calls"][0][1]["minutes"] == 30
    note = ledger_auto.overlap_note(ans)
    assert untrusted.is_wrapped(note) and "ERI-RECALLED-DATA" not in note and "[claimed] #3" in note
    assert ledger_auto.overlap_note({"id": 1, "conflict": False}) == "" and ledger_auto.overlap_note(None) == ""


def test_a_down_server_never_raises_and_gives_no_claim(server, monkeypatch):
    monkeypatch.setenv("LEDGER_CLAIMS", "1")
    server["fail"] = True
    assert go(ledger_auto.claim("alice", "nova", "topic:x", agent="a", run_id="r")) is None
    go(ledger_auto.release("alice", "nova", 7))


def test_the_coding_slot_claims_adds_the_advisory_and_releases(server, monkeypatch):
    from assist.tools import code_task
    monkeypatch.setenv("LEDGER_CLAIMS", "1")
    monkeypatch.setenv("CREWS_CODE_SLOTS", "1")
    seen = {}

    async def cands(p):
        return [{"id": "pr1", "slug": "nova", "personal": True}]

    async def checkout(p, c):
        return p, None, "no_repo"                      # stops after the claim: the slot itself is not under test
    monkeypatch.setattr(code_task, "candidates", cands)
    monkeypatch.setattr(code_task, "checkout", checkout)
    real = code_slot._run_slot

    async def spy(p, crew, slot, text, c, proofs=None):
        seen["text"] = text
        return await real(p, crew, slot, text, c, proofs)
    monkeypatch.setattr(code_slot, "_run_slot", spy)
    p = SimpleNamespace(user_id="alice", space=None)
    with pytest.raises(ApiError):
        go(code_slot.run(p, {"id": "c1", "name": "Crew", "project_id": "pr1"}, {"id": "writer"}, "do the thing"))
    assert "[claimed] #3" in seen["text"] and untrusted.TAG in seen["text"]
    assert [c[0] for c in server["calls"]] == ["ledger/claims", "ledger/claims/release"]
