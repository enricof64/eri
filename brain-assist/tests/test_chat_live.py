# SPDX-License-Identifier: MPL-2.0
"""ERI Chat live (SPEC §153): results reach an open chat, a tool's progress on
its step, sources that open at the passage the answer used. Fictional data."""
import asyncio
import json

import httpx
import pytest

from assist import bgtasks, extract, extract_limits, project_folders, sources, steps, turns
from assist.voice import ws
from assist.auth import Principal
from assist.tools import close_report, open_report, report
from assist.tools import brain_tools

ERIN = Principal("erin", ("erin",), "test", "erin")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "tasks.sqlite"))
    turns.reset()
    extract.reset()
    extract_limits.reset_cache()
    yield
    turns.reset()
    extract.reset()


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_text(self, text):
        self.sent.append(json.loads(text))


def _viewer(p, cid):
    conn = ws.Conn(FakeWS())
    conn.p, conn.conversation_id, conn.client = p, cid, "chat"
    turns.add_conn(conn)
    return conn


def _conversation(client, fake, token="sbmcp_e", user="erin"):
    from conftest import bearer
    fake.add_token(token, user, [user])
    r = client.post("/v1/history/conversations", headers=bearer(token), json={"title": "Bollette"}).json()
    return r.get("id") or r["conversation"]["id"]


def _types(conn):
    return [m.get("type") for m in conn.ws.sent]


# ── §153.1 results reach an open chat ───────────────────────────────────────

def test_announce_reaches_only_the_clients_showing_the_chat():
    async def scenario():
        here = _viewer(ERIN, "c1")
        other = _viewer(ERIN, "c2")
        streaming = _viewer(ERIN, "c1")
        hidden = _viewer(ERIN, "c1")
        hidden.viewing = False
        n = turns.announce("erin", "c1", "background_task", exclude=streaming, message_id="m1")
        await asyncio.sleep(0)
        assert n == 1
        assert here.ws.sent == [{"type": "conversation_updated", "conversation_id": "c1",
                                 "reason": "background_task", "message_id": "m1"}]
        assert other.ws.sent == [] and streaming.ws.sent == [] and hidden.ws.sent == []
    asyncio.run(scenario())


def test_announce_without_a_loop_or_a_chat_is_a_no_op():
    assert turns.announce("erin", "c1", "x") == 0          # no running loop: nothing scheduled
    assert turns.announce("erin", "", "x") == 0


def test_a_note_in_the_history_is_announced(client, fake):
    from assist.history import service as history
    cid = _conversation(client, fake)

    async def scenario():
        conn = _viewer(ERIN, cid)
        mid = history.append_note(cid, "erin", "[Lavoro in background finito] «bollette» (job x): done.",
                                  "background_result", role="user")
        await asyncio.sleep(0)
        assert mid
        assert _types(conn) == ["conversation_updated"]
        assert conn.ws.sent[0]["reason"] == "background_result"
        assert conn.ws.sent[0]["message_id"] == mid
    asyncio.run(scenario())


def test_a_turn_that_ends_tells_the_other_clients(client, fake):
    cid = _conversation(client, fake)

    async def scenario():
        streaming, other = _viewer(ERIN, cid), _viewer(ERIN, cid)
        run = turns.TurnRun("t1", "erin", "chat", "ciao")
        run.conn = streaming
        turns.reserve(cid, run)
        await turns.finish(run, "done")
        await asyncio.sleep(0)
        assert _types(other) == ["conversation_updated"]
        assert other.ws.sent[0]["reason"] == "turn_done" and other.ws.sent[0]["turn_id"] == "t1"
        assert streaming.ws.sent == []
    asyncio.run(scenario())


def test_turn_route_reports_last_seq_and_pending_background_work(client, fake):
    from conftest import bearer
    from assist.history import service as history
    cid = _conversation(client, fake)
    st = client.get(f"/v1/history/conversations/{cid}/turn", headers=bearer("sbmcp_e")).json()
    assert st["last_seq"] == 0 and st["bg_pending"] == 0
    history.append_note(cid, "erin", "Resoconto.", "background_task")
    row = bgtasks.enqueue(ERIN, "estrai il canone", origin=bgtasks.ORIGIN_EXTRACT, conversation_id=cid,
                          meta={"fields": [{"name": "canone"}], "filters": {}, "scopes": ["erin"]})
    st = client.get(f"/v1/history/conversations/{cid}/turn", headers=bearer("sbmcp_e")).json()
    assert st["last_seq"] >= 1 and st["bg_pending"] == 1
    # finished, its follow-through still to start: still pending here
    bgtasks._exec("UPDATE bg_tasks SET status='done' WHERE id=?", (row["id"],))
    bgtasks.set_followup(row["id"], "pending")
    assert bgtasks.pending_in(cid) == 1
    bgtasks.set_followup(row["id"], "resumed", expect="pending")
    assert bgtasks.pending_in(cid) == 0
    assert bgtasks.pending_in(None) == 0


def test_snapshot_carries_the_turn_age():
    run = turns.TurnRun("t1", "erin", "chat", "")
    run.started_at -= 130
    assert run.snapshot()["age_ms"] >= 130_000


# ── §153.2 a tool's progress on its step ────────────────────────────────────

def test_report_detail_reaches_the_tool_step():
    rep, token = open_report("c1")
    try:
        report(source="nextcloud", results=1, detail="  parte   2/3 ")
    finally:
        close_report(token)
    assert rep["detail"] == "parte 2/3"

    sent = []

    async def emit(obj):
        sent.append(obj)
    log = steps.StepLog("t1", emit)
    asyncio.run(log.tool_end("s1", "project_files", {"path": "/x"}, True, 12, 1, detail="parte 2/3"))
    assert sent[-1]["step"]["detail"] == "parte 2/3"
    assert steps.sanitize([sent[-1]["step"]])[0]["detail"] == "parte 2/3"


def test_part_label():
    r = project_folders.READ_CHARS
    assert project_folders.part_label(0, 1000, False) == ""
    assert project_folders.part_label(0, 3 * r - 10, True) == "parte 1/3"     # full text known
    assert project_folders.part_label(r, r + r + 1, True) == "parte 2"        # fetched only up to here
    assert project_folders.part_label(2 * r, 2 * r + 10, False) == "parte 3/3"


# ── §153.3 sources at the right spot ────────────────────────────────────────

def test_brain_source_keeps_where_it_was_read():
    ts = sources.TurnSources()
    n = ts.add_brain("paperless:7", "Offerta", "paperless", "erin", chunk=4, page="2", quote="  canone  mensile ")
    again = ts.add_brain("paperless:7", "Offerta", "paperless", "erin", chunk=9)
    assert n == again == 1
    s = ts.get(1)
    assert (s["chunk"], s["page"], s["quote"]) == (4, 2, "canone mensile")    # the first hit wins
    clean = sources.sanitize([dict(s, n=1)])[0]
    assert (clean["chunk"], clean["page"], clean["quote"]) == (4, 2, "canone mensile")
    bad = sources.sanitize([{"n": 1, "kind": "brain", "doc_id": "d", "chunk": True, "page": 0, "quote": ""}])[0]
    assert "chunk" not in bad and "page" not in bad and "quote" not in bad


def test_ask_brain_hits_cite_their_chunk():
    ts = sources.TurnSources()
    text = brain_tools._fmt_ask([{"layer": "document", "id": "paperless:7", "user_id": "erin",
                                  "text": "Il canone mensile è 40 €",
                                  "meta": {"title": "Offerta", "source": "paperless", "doc_id": "paperless:7",
                                           "chunk_index": 3}}], ts=ts)
    assert text.startswith("[1]")
    assert ts.get(1)["chunk"] == 3


def test_quote_chunk_and_evidence_sources():
    chunks = [{"index": 0, "text": "Intestazione"}, {"index": 5, "text": "Il canone\nmensile è 40 €"}]
    assert extract.quote_chunk(chunks, "CANONE mensile") == 5
    assert extract.quote_chunk(chunks, "non c'è") is None
    assert extract.quote_chunk(chunks, "ab") is None
    fields = [{"name": "canone"}, {"name": "scadenza"}]
    rows = [{"doc_id": "paperless:1", "title": "Offerta", "source": "paperless", "user_id": "erin",
             "quotes": {"canone": "canone mensile è 40 €", "scadenza": None}, "chunk": 5},
            {"doc_id": "paperless:2", "title": "Altro", "quotes": {"canone": None}}]
    out = extract.evidence_sources(fields, rows)
    assert len(out) == 1
    assert out[0]["n"] == 1 and out[0]["kind"] == "brain" and out[0]["chunk"] == 5
    assert out[0]["quote"] == "canone mensile è 40 €"


def test_extraction_job_gives_its_report_sources_with_quotes(fake, monkeypatch):
    from assist import brain

    def handler(req):
        return httpx.Response(200, json={"mode": "list", "total": 1, "documents": [
            {"doc_id": "paperless:1", "title": "Offerta", "source": "paperless", "user_id": "erin"}]})
    fake.routes["POST rag/v1/documents/query"] = handler

    async def fake_document(doc_id, user_id, source=None, timeout=15.0):
        return {"title": "Offerta", "source": "paperless",
                "chunks": [{"index": 0, "text": "Fornitore Esempio"}, {"index": 1, "text": "Canone mensile: 40 €"}]}
    monkeypatch.setattr(brain, "document", fake_document)

    async def fake_part(part_text, fields, model):
        return {"canone": "40"}, {"canone": "Canone mensile: 40 €"}, False
    monkeypatch.setattr(extract, "extract_part", fake_part)
    row = {"goal": "canone", "conversation_id": None,
           "meta": json.dumps({"filters": {}, "scopes": ["erin"], "max_docs": 1,
                               "fields": [{"name": "canone", "type": "string", "description": ""}]})}
    extra = {}
    text, done = asyncio.run(extract.run("tid-src", row, ERIN, None, extra))
    assert done == 1
    assert extra["sources"] == [{"n": 1, "kind": "brain", "title": "Offerta", "doc_id": "paperless:1",
                                 "source": "paperless", "user_id": "erin", "chunk": 1,
                                 "quote": "Canone mensile: 40 €"}]
