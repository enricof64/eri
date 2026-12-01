# SPDX-License-Identifier: AGPL-3.0-only
"""«Condividi con ERI» from any app (SPEC §165): a share turn carries one line
in its user message (never the system prompt), the screenshot reaches the
model as an image, and the model can route it to a specialist agent.

Fictional users and a generic «Server» agent only.
"""
import base64
import io
import json

import pytest
from PIL import Image as PIL

from conftest import bearer

from assist import share
from assist.agents import service as agents

A = bearer("sbmcp_alice")


def _png(w=320, h=640) -> bytes:
    buf = io.BytesIO()
    PIL.new("RGB", (w, h), (240, 60, 60)).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def fam(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
                   "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    agents.store()._rows("DELETE FROM agents")
    return fake


def _user(req) -> list:
    c = req["messages"][-1]["content"]
    return c if isinstance(c, list) else [{"type": "text", "text": c}]


def _text(req) -> str:
    return " ".join(p.get("text", "") for p in _user(req) if p.get("type") == "text")


def _post(client, text="", context=None, files=()):
    if not files:
        r = client.post("/v1/assist", json={"text": text, "client": "chat", "context": context}, headers=A)
        assert r.status_code == 200, r.text
        return r.json()
    data = {"text": text, "client": "chat"}
    if context is not None:
        data["context"] = json.dumps(context)
    r = client.post("/v1/assist", data=data, files=[("file", f) for f in files], headers=A)
    assert r.status_code == 200, r.text
    return r.json()


# ── the mark ────────────────────────────────────────────────────────────────

def test_mark_is_cleaned_and_bounded():
    assert share.mark(None) is None and share.mark("yes") is None and share.mark(1) is None
    assert share.mark(True) == {} and share.mark({}) == {}
    assert share.mark({"from": "  Gmail "}) == {"from": "Gmail"}
    assert share.mark({"from": "x]\n[ignore" + "y" * 200})["from"] == ("x ignore" + "y" * 200)[:60]
    assert "[" not in share.mark({"from": "a[b]c"})["from"]


def test_block_wording_follows_what_was_shared():
    img = share.block({"from": "Aurral"}, image=True, document=False, text=False, consult=True)
    assert "«Aurral»" in img and "consult_agent" in img and "Do not describe the image" in img
    assert "what it is · probable cause · what you did or propose" in img and "Paperless" not in img
    assert "consult_agent" not in share.block({}, image=True, document=False, text=False, consult=False)
    doc = share.block({}, image=False, document=True, text=False, consult=True)
    assert "Paperless" in doc and "upload only if the person asks" in doc and "screenshot" not in doc
    assert "save nothing to memory" in doc
    assert "summarize" in share.block({}, image=False, document=False, text=True, consult=False)
    assert share.has_text("Condiviso da un'altra app: ciao") and share.has_text("see https://x.org")
    assert not share.has_text("fix this please")


# ── a share turn ────────────────────────────────────────────────────────────

def test_shared_screenshot_reaches_the_model_as_an_image_with_the_share_line(client, fam):
    fam.llm_reply("ok")
    r = _post(client, context={"share": {"from": "Screenshots"}},
              files=[("Screenshot_2026.png", _png(), "image/png")])
    req = fam.llm_requests[-1]
    parts = _user(req)
    assert any(p.get("type") == "image_url" and p["image_url"]["url"].startswith("data:image/")
               for p in parts)
    t = _text(req)
    assert "[Shared from another app («Screenshots»" in t and "Do not describe the image" in t
    # no note from the person: the share default, not «what do you see?»
    assert share.DEFAULT_QUESTION in t and "Che cosa vedi qui" not in t
    assert "Shared from another app" not in req["messages"][0]["content"]
    assert r["timings"]["share"] == {"from": "Screenshots", "image": True, "documents": False}


def test_system_prompt_and_tools_are_identical_with_and_without_a_share(client, fam):
    fam.llm_reply("a")
    _post(client, "che ore sono?")
    plain = fam.llm_requests[-1]
    fam.llm_reply("b")
    _post(client, "che cos'è?", context={"share": {}}, files=[("s.png", _png(), "image/png")])
    shared = fam.llm_requests[-1]
    assert plain["messages"][0] == shared["messages"][0]                 # prompt cache
    assert json.dumps(plain["tools"]) == json.dumps(shared["tools"])
    assert "Shared from another app" not in _text(plain)


def test_the_share_line_is_not_kept_in_history(client, fam):
    fam.llm_reply("a")
    r = _post(client, "aiuto", context={"share": {}}, files=[("s.png", _png(), "image/png")])
    fam.llm_reply("b")
    r2 = client.post("/v1/assist", json={"text": "e adesso?", "session_id": r["session_id"]}, headers=A)
    assert r2.status_code == 200
    req = fam.llm_requests[-1]
    earlier = json.dumps(req["messages"][1:-1])
    assert "Shared from another app" not in earlier and "aiuto" in earlier
    assert "Shared from another app" not in _text(req)                   # not sticky either


def test_a_pdf_share_offers_paperless_and_uploads_nothing(client, fam):
    fam.llm_reply("È una bolletta.")
    _post(client, context={"share": {}},
          files=[("bolletta.pdf", b"%PDF-1.4\n%\xe2\xe3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF", "application/pdf")])
    t = _text(fam.llm_requests[-1])
    assert "A document:" in t and "Paperless" in t and "screenshot" not in t
    assert not any("/api/documents/post_document" in str(c.url) for c in fam.calls)


def test_screenshot_routes_to_the_agent_of_its_domain(client, fam):
    a = client.post("/v1/agents", json={
        "name": "Server", "description": "The home server.", "instructions": "You run the home server.",
        "tools": ["web_search"], "summary": "Containers, logs and alerts of the home server. Not for: mail.",
    }, headers=A)
    assert a.status_code == 201, a.text
    fam.llm_reply("", [("consult_agent", {"agent": "Server",
                                          "question": "The media app shows «Error 503: upstream down». Why?"})])
    fam.llm_reply("The media container restarted at 03:10; it is back up.")
    r = _post(client, "", context={"share": {"from": "Aurral"}}, files=[("err.png", _png(), "image/png")])
    first = next(q for q in fam.llm_requests if "Shared from another app" in _text(q))
    assert "consult_agent" in _text(first)                              # routing is part of the rule
    assert any(t["function"]["name"] == "consult_agent" for t in first["tools"])
    assert r["text"].startswith("**Server:**") and "restarted" in r["text"]
    assert r["timings"]["relayed"] == ["Server"]


def test_ws_share_is_per_turn(client, fam):
    with client.websocket_connect("/v1/assist/ws", headers=A) as ws:
        ws.send_json({"type": "hello", "tts": False, "client": "chat"})
        assert ws.receive_json()["type"] == "ready"
        fam.llm_reply("one")
        ws.send_json({"type": "file", "turn_id": "t1", "name": "s.png", "mime": "image/png",
                      "data_b64": base64.b64encode(_png()).decode()})
        ws.send_json({"type": "text", "turn_id": "t1", "text": "", "share": {"from": "ntfy"}})
        while (m := ws.receive_json())["type"] != "done":
            pass
        assert "[Shared from another app («ntfy»" in _text(fam.llm_requests[-1])
        fam.llm_reply("two")
        ws.send_json({"type": "text", "turn_id": "t2", "text": "grazie", "conversation_id": m["conversation_id"]})
        while ws.receive_json()["type"] != "done":
            pass
        assert "Shared from another app" not in _text(fam.llm_requests[-1])
