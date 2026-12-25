# SPDX-License-Identifier: MPL-2.0
"""Deep Research shown live in its chat (SPEC §76.5). Fictional people and sites."""
import asyncio
import json

import httpx
import pytest

from assist import bgtasks, research, research_live, turns
from assist.voice import ws
from assist.auth import Principal
from assist.mcp_client import netguard

ERIN = Principal("erin", ("erin",), "test", "erin")
PAGE = "Testo della pagina con fatti verificabili sul tema richiesto. " * 10


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "tasks.sqlite"))
    monkeypatch.setenv("FIRECRAWL_URL", "http://firecrawl")
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: (
        ["93.184.216.34"] if host.endswith(".example") else ["127.0.0.1"]))
    turns.reset()
    yield
    turns.reset()


@pytest.fixture
def pushes(monkeypatch):
    sent = []

    async def fake_notify(user, payload, **kw):
        sent.append((user, payload))
        raise RuntimeError("no push in tests")
    monkeypatch.setattr(bgtasks.notify, "notify", fake_notify)
    return sent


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
    r = client.post("/v1/history/conversations", headers=bearer(token), json={"title": "Ricerca"}).json()
    return r.get("id") or r["conversation"]["id"]


def _routes(fake):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"url": "https://one.example/a", "title": "Fonte Uno"},
        {"url": "https://two.example/b", "title": "Fonte Due"}]})
    fake.routes["GET one.example/a"] = lambda req: httpx.Response(
        200, text=f"<html><body><p>{PAGE}</p></body></html>", headers={"content-type": "text/html"})
    fake.routes["GET two.example/b"] = lambda req: httpx.Response(403)
    fake.routes["POST firecrawl/v1/scrape"] = lambda req: httpx.Response(408)


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_a_viewer_sees_brief_searches_reads_and_the_report(client, fake, pushes):
    cid = _conversation(client, fake)
    conn = _viewer(ERIN, cid)
    row = bgtasks.enqueue(ERIN, "storia del faro di Capo Esempio", origin="deep_research",
                          conversation_id=cid)
    _routes(fake)
    fake.llm_reply('["faro Capo Esempio storia"]')
    fake.llm_reply("[]")
    fake.llm_reply("Il faro risale al 1890 [1].")
    done = asyncio.run(bgtasks.run_task(row["id"]))
    assert done["status"] == "done"
    sent = conn.ws.sent
    tid = "research-" + row["id"]
    assert sent[0] == {"type": "turn_started", "turn_id": tid, "conversation_id": cid, "v": 1, "seq": 1}   # SPEC §843.2
    steps = [m["step"] for m in sent if m["type"] == "step"]
    assert steps[0] == {"id": "brief", "kind": "text", "text": "Cerco: storia del faro di Capo Esempio",
                       "phase": "interim", "seg": 0}
    searches = [s for s in steps if s.get("name") == "web_search"]
    assert [s["status"] for s in searches[:2]] == ["running", "ok"]
    reads = {s["id"]: s for s in steps if s.get("name") == "read_url"}       # last version of each
    assert sorted(s["status"] for s in reads.values()) == ["error", "ok"]
    assert any(s.get("error") == "accesso negato dal sito" for s in reads.values())
    statuses = [m["text"] for m in sent if m["type"] == "status"]
    assert statuses[0] == "Pianifico le ricerche…" and any("Leggo le fonti · 1 lette" in t for t in statuses)
    assert any(t.startswith("Scrivo il rapporto (1 pagine lette)") for t in statuses)
    final = [m for m in sent if m["type"] == "done"][-1]
    assert final["turn_id"] == tid and final["message_id"] and final["sources"][0]["n"] == 1
    assert "Il faro risale al 1890" in [m for m in sent if m["type"] == "text_done"][-1]["text"]
    # stored with its timeline; the turn is over; the push is still sent
    from conftest import bearer
    msg = client.get(f"/v1/history/conversations/{cid}", headers=bearer("sbmcp_e")).json()["messages"][-1]
    assert msg["id"] == final["message_id"] and msg["steps"][0]["text"].startswith("Cerco:")
    assert not any(s.get("status") == "running" for s in msg["steps"])
    assert turns.running(cid) is None and turns.state(cid)["status"] == "done"
    assert pushes and pushes[0][1]["title"].startswith("Fatto:")


def test_reopening_the_chat_finds_the_running_research(client, fake, pushes, monkeypatch):
    """Nobody watching: the chat opened later finds it with GET …/turn (§16.8)."""
    cid = _conversation(client, fake)
    seen = {}

    async def slow_run(topic, model, out=None, *, entities=(), progress=None, tid="", person=None):
        await progress({"phase": "search", "query": "faro"})
        seen["state"] = turns.state(cid)
        seen["run"] = turns.running(cid)
        out["note"] = "Rapporto breve."
        return "Rapporto breve.", 2
    monkeypatch.setattr(research, "run", slow_run)
    row = bgtasks.enqueue(ERIN, "faro", origin="deep_research", conversation_id=cid)
    asyncio.run(bgtasks.run_task(row["id"]))
    st = seen["state"]
    assert st["status"] == "streaming" and st["turn_id"] == "research-" + row["id"]
    assert st["user_text"] == "" and st["status_text"] == "Cerco: faro"
    assert seen["run"].conn is None and seen["run"].notify_detached is False
    events = [e["step"]["name"] for e in seen["run"].events if e["type"] == "step" and e["step"].get("name")]
    assert events == ["web_search"]          # replayed on attach


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_ferma_stops_the_research_without_a_push(client, fake, pushes, monkeypatch):
    cid = _conversation(client, fake)
    conn = _viewer(ERIN, cid)
    gate = {}

    async def endless(topic, model, out=None, *, entities=(), progress=None, tid="", person=None):
        await progress({"phase": "search", "query": "faro"})
        await progress({"phase": "read", "url": "https://one.example/a", "status": "running"})
        out["steps"] = 2
        gate["started"].set()
        await asyncio.Event().wait()
    monkeypatch.setattr(research, "run", endless)
    row = bgtasks.enqueue(ERIN, "faro", origin="deep_research", conversation_id=cid)

    async def scenario():
        gate["started"] = asyncio.Event()
        job = asyncio.create_task(bgtasks.run_task(row["id"]))
        await gate["started"].wait()
        # another person never stops it
        bob = _viewer(Principal("bob", ("bob",), "test", "bob"), cid)
        assert research_live.cancel_from(bob, "") is False
        assert research_live.cancel_from(conn, "research-other") is False
        assert research_live.cancel_from(conn, "research-" + row["id"]) is True
        return await job
    done = asyncio.run(scenario())
    assert done["status"] == "failed" and done["error"] == "cancelled" and done["steps"] == 2
    assert not pushes
    final = [m for m in conn.ws.sent if m["type"] == "done"][-1]
    assert final["cancelled"] is True
    from conftest import bearer
    msg = client.get(f"/v1/history/conversations/{cid}", headers=bearer("sbmcp_e")).json()["messages"][-1]
    assert msg["content"] == "Ricerca fermata su tua richiesta."
    assert all(s.get("status") != "running" for s in msg["steps"])
    assert turns.state(cid)["status"] == "error" and turns.state(cid)["error"] == "cancelled"


def test_a_busy_chat_gets_the_research_without_live_view(client, fake, pushes, monkeypatch):
    cid = _conversation(client, fake)
    conn = _viewer(ERIN, cid)
    other = turns.TurnRun("t-user", "erin", "chat", "ciao")
    asyncio.run(other.emit({"type": "turn_started", "turn_id": "t-user", "conversation_id": cid}))
    monkeypatch.setattr(research_live, "WAIT_TURN_S", 0.2)
    monkeypatch.setattr(research_live, "POLL_S", 0.05)
    row = bgtasks.enqueue(ERIN, "faro", origin="deep_research", conversation_id=cid)
    _routes(fake)
    fake.llm_reply('["faro"]')
    fake.llm_reply("[]")
    fake.llm_reply("Rapporto [1].")
    assert asyncio.run(bgtasks.run_task(row["id"]))["status"] == "done"
    assert not [m for m in conn.ws.sent if m.get("turn_id", "").startswith("research-")]
    assert turns.running(cid) is other            # the person's own turn is untouched


def test_a_new_message_detaches_the_research_instead_of_stopping_it():
    async def scenario():
        conn = ws.Conn(FakeWS())
        conn.p, conn.client = ERIN, "chat"
        run = turns.TurnRun("research-abc", "erin", "chat", "")
        run.task = asyncio.create_task(asyncio.Event().wait())
        conn.attach(run)
        assert conn.turn_task is run.task

        async def turn(r):
            return None
        conn.start("t2", turn)
        await asyncio.sleep(0)
        assert not run.task.cancelled() and run.conn is None
        run.task.cancel()
    asyncio.run(scenario())


def test_live_view_can_be_turned_off(client, fake, pushes, monkeypatch):
    monkeypatch.setenv("RESEARCH_LIVE", "0")
    cid = _conversation(client, fake)
    conn = _viewer(ERIN, cid)
    row = bgtasks.enqueue(ERIN, "faro", origin="deep_research", conversation_id=cid)
    _routes(fake)
    fake.llm_reply('["faro"]')
    fake.llm_reply("[]")
    fake.llm_reply("Rapporto [1].")
    asyncio.run(bgtasks.run_task(row["id"]))
    # no live research stream; only the report's «conversation changed» (SPEC §153.1)
    assert all(m.get("type") == "conversation_updated" for m in conn.ws.sent), conn.ws.sent
