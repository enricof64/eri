# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §865: files attached to the e-mail card. References only on the card; fetched, re-checked and
scanned at send time; one bad file aborts the whole send; the MIME message is built correctly."""
import asyncio
import base64
import email
import json
import time
from email import policy

import pytest

from assist import attachment_gate, attachments, himalaya, mail_attachments, mail_card, orchestrator
from assist.auth import Principal
from assist.errors import ApiError
from assist.tools import ToolContext, mail
from conftest import bearer
from test_mail_card import ERIN_BOX, _fields, _wait
from test_mail_card import env as _upstream_env  # noqa: F401  (a fixture, used through `env` below)

PDF = b"%PDF-1.4\n" + b"x" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"y" * 120


@pytest.fixture
def env(request):
    """The mail card suite's world (people, tokens, the himalaya recorder)."""
    return request.getfixturevalue("_upstream_env")


@pytest.fixture
def gate(monkeypatch):
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example")
    monkeypatch.setenv("ATTACH_GATE_TOKEN", "t")
    seen = []

    def scan(owner, name, data, **kw):
        seen.append((owner, name, kw.get("channel")))
        if b"EICAR" in data:
            return attachment_gate.Verdict("rejected", reason="infected")
        return attachment_gate.Verdict("delivered", mode="av_only")
    monkeypatch.setattr(attachment_gate, "scan", scan)
    return seen


@pytest.fixture
def sess():
    s = orchestrator.Session(id="s-att", user_id="erin", token_name="tok")
    s.cards = ("mail",)
    orchestrator.SESSIONS["s-att"] = s
    yield s
    orchestrator.SESSIONS.pop("s-att", None)


def _chat_files(sess, *files):
    atts = [attachments.from_bytes(d, n, "application/octet-stream") for n, d in files]
    attachments.store(sess, atts)
    return atts


def _card(sess, atts, **kw):
    items = [{"src": "attachment", "ref": a.id, "name": a.name, "size": len(a.data)} for a in atts]
    return mail_card.create("erin", "c1", ERIN_BOX, ["mario@example.com"], "Cena", "Ecco i file.",
                            attachments=items, session_id=sess.id, **kw)


def _send(client, card, **kw):
    return client.post(f"/v1/mail/cards/{card['id']}/send", headers=bearer("sbmcp_erin"),
                       json={"nonce": card["nonce"], "mode": kw.pop("mode", "now"), "account": "",
                             "fields": _fields(card, **kw)})


def _msg(raw: str):
    return email.message_from_bytes(raw.encode("utf-8", "surrogateescape"), policy=policy.default)


# ── the MIME message ────────────────────────────────────────────────────────

def test_build_message_types_names_and_payloads():
    m = himalaya.build_message(ERIN_BOX, ["a@example.org"], "S", "Body text",
                               files=[("Relazione finale.pdf", PDF), ("foto.png", PNG), ("dati.bin", b"\x00\x01")])
    parsed = email.message_from_bytes(bytes(m), policy=policy.default)
    assert parsed.get_content_type() == "multipart/mixed"
    parts = list(parsed.iter_attachments())
    assert [p.get_filename() for p in parts] == ["Relazione finale.pdf", "foto.png", "dati.bin"]
    assert [p.get_content_type() for p in parts] == ["application/pdf", "image/png", "application/octet-stream"]
    assert parts[0].get_content() == PDF and parts[1].get_content() == PNG
    assert parsed.get_body(("plain",)).get_content().strip() == "Body text"
    assert all(p.get_content_disposition() == "attachment" for p in parts)


def test_build_message_without_files_is_unchanged():
    m = himalaya.build_message(ERIN_BOX, ["a@example.org"], "S", "Body")
    assert m.get_content_type() == "text/plain"


def test_non_ascii_file_name_is_rfc2231_encoded_and_round_trips():
    name = "Resumé città – è.pdf"
    m = himalaya.build_message(ERIN_BOX, ["a@example.org"], "S", "B", files=[(name, PDF)])
    raw = bytes(m)
    assert b"filename*" in raw                                   # RFC 2231, not a raw 8-bit header
    assert email.message_from_bytes(raw, policy=policy.default).get_payload()[1].get_filename() == name


@pytest.mark.parametrize("evil", ["a.pdf\r\nBcc: spy@example.org", "x\nContent-Type: text/html", "../../etc/passwd",
                                  "C:\\Users\\me\\secret.txt", 'we"ird<name>.pdf', "/var/data/file.pdf"])
def test_file_names_cannot_inject_headers_or_leak_a_path(evil):
    m = himalaya.build_message(ERIN_BOX, ["a@example.org"], "S", "B", files=[(evil, PDF)])
    raw = bytes(m)
    parsed = email.message_from_bytes(raw, policy=policy.default)
    assert parsed["Bcc"] is None and parsed.get_all("Content-Type")[0].startswith("multipart/mixed")
    fn = list(parsed.iter_attachments())[0].get_filename()
    assert fn and "/" not in fn and "\\" not in fn and "\n" not in fn and '"' not in fn and not fn.startswith(".")
    assert b"etc/passwd" not in raw and b"Users" not in raw and b"/var/data" not in raw
    assert parsed.get_all("To") == ["a@example.org"]


def test_two_files_with_one_name_both_arrive():
    m = himalaya.build_message(ERIN_BOX, ["a@example.org"], "S", "B", files=[("a.pdf", PDF), ("A.pdf", PDF)])
    names = [p.get_filename() for p in email.message_from_bytes(bytes(m), policy=policy.default).iter_attachments()]
    assert len(set(n.casefold() for n in names)) == 2


def test_send_timeout_grows_with_the_message():
    assert himalaya._send_timeout(10_000) == 40 and 100 < himalaya._send_timeout(10_000_000) <= 300
    assert himalaya._send_timeout(10 ** 9) == 300


# ── the card flow ───────────────────────────────────────────────────────────

def test_attachments_go_out_scanned_with_the_share_channel(client, env, gate, sess):
    atts = _chat_files(sess, ("relazione.pdf", PDF), ("foto.png", PNG))
    card = _card(sess, atts)
    v = client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]
    assert v["attachments"]["count"] == 2 and v["attachments"]["total"] == len(PDF) + len(PNG)
    assert [f["kind"] for f in v["attachments"]["files"]] == ["pdf", "image"] and "data" not in json.dumps(v)
    assert _send(client, card).status_code == 200
    done = _wait(client, card, "sent")
    assert "2 attachments" in done["result"]
    s = env.sends()
    assert len(s) == 1 and gate == [("erin", "relazione.pdf", "share"), ("erin", "foto.png", "share")]
    m = _msg(s[0]["raw"])
    assert [p.get_filename() for p in m.iter_attachments()] == ["relazione.pdf", "foto.png"]


def test_one_blocked_file_aborts_the_whole_send_and_can_be_unticked(client, env, gate, sess):
    atts = _chat_files(sess, ("ok.pdf", PDF), ("virus.txt", b"EICAR test file"))
    card = _card(sess, atts)
    _send(client, card)
    v = _wait(client, card, "failed")
    assert env.sends() == [] and "Nothing was sent" in v["result"] and "virus.txt" in v["result"]
    probs = {f["name"]: f["problem"] for f in v["attachments"]["files"]}
    assert probs == {"ok.pdf": "", "virus.txt": "blocked"}
    # the card is editable again: untick the bad one and send again
    r = _send(client, card, attachments=[0])
    assert r.status_code == 200
    _wait(client, card, "sent")
    assert [p.get_filename() for p in _msg(env.sends()[0]["raw"]).iter_attachments()] == ["ok.pdf"]


def test_a_file_that_changed_since_the_card_aborts_everything(client, env, gate, sess):
    atts = _chat_files(sess, ("a.pdf", PDF), ("b.png", PNG))
    card = _card(sess, atts)
    _send(client, card)
    atts[1].data = PNG + b"more"                       # edited after the preview, inside the window
    v = _wait(client, card, "failed")
    assert env.sends() == []
    assert {f["name"]: f["problem"] for f in v["attachments"]["files"]}["b.png"] == "changed"


def test_a_vanished_chat_file_is_refused_at_the_click(client, env, gate, sess):
    atts = _chat_files(sess, ("a.pdf", PDF))
    card = _card(sess, atts)
    sess.attachments = []                              # the 10 minutes ran out
    v = client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]
    assert v["attachments"]["files"][0]["problem"] == "gone"
    r = _send(client, card)
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.attach_gone"
    assert env.sends() == []
    assert _send(client, card, attachments=[]).status_code == 200            # without it, it goes
    _wait(client, card, "sent")
    assert len(env.sends()) == 1 and not list(_msg(env.sends()[0]["raw"]).iter_attachments())


def test_caps_total_size_and_count(client, env, gate, sess, monkeypatch):
    monkeypatch.setenv("MAIL_ATTACH_MAX_MB", "0.0004")           # ~420 bytes
    atts = _chat_files(sess, ("a.pdf", PDF), ("b.png", PNG), ("c.pdf", PDF))
    card = _card(sess, atts)
    v = client.get(f"/v1/mail/cards/{card['id']}", headers=bearer("sbmcp_erin")).json()["card"]
    assert v["attachments"]["over"] == "size"
    r = _send(client, card)
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.attach_size"
    assert _send(client, card, attachments=[0]).status_code == 200      # untick two: fits
    monkeypatch.setenv("MAIL_ATTACH_MAX_MB", "20")
    monkeypatch.setenv("MAIL_ATTACH_MAX_FILES", "2")
    card2 = _card(sess, atts)
    r = _send(client, card2)
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.attach_count"


def test_the_client_can_only_untick_never_add(client, env, gate, sess):
    atts = _chat_files(sess, ("a.pdf", PDF))
    card = _card(sess, atts)
    _send(client, card, attachments=[0, 5, -1, 99])          # positions that do not exist are ignored
    _wait(client, card, "sent")
    assert len(list(_msg(env.sends()[0]["raw"]).iter_attachments())) == 1
    bad = _card(sess, atts)
    r = client.post(f"/v1/mail/cards/{bad['id']}/send", headers=bearer("sbmcp_erin"),
                    json={"nonce": bad["nonce"], "mode": "now", "account": "",
                          "fields": _fields(bad, attachments=["../../etc/passwd"])})
    assert r.status_code == 422


def test_no_gate_means_no_attachments_but_plain_mail_still_goes(client, env, sess, monkeypatch):
    monkeypatch.delenv("ATTACH_GATE_URL", raising=False)
    monkeypatch.delenv("ATTACH_GATE_TOKEN", raising=False)
    atts = _chat_files(sess, ("a.pdf", PDF))
    card = _card(sess, atts)
    r = _send(client, card)
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.attach_gate"
    assert _send(client, card, attachments=[]).status_code == 200
    _wait(client, card, "sent")


def test_save_to_drafts_carries_the_files_and_a_bad_one_aborts(client, env, gate, sess):
    atts = _chat_files(sess, ("a.pdf", PDF), ("v.txt", b"EICAR"))
    card = _card(sess, atts)
    r = _send(client, card, mode="draft")
    assert r.status_code == 422 and env.saves() == []
    r = _send(client, card, mode="draft", attachments=[0])
    assert r.status_code == 200 and len(env.saves()) == 1
    assert [p.get_filename() for p in _msg(env.saves()[0]["raw"]).iter_attachments()] == ["a.pdf"]


def test_undo_inside_the_window_sends_nothing_and_keeps_the_references(client, env, gate, sess, monkeypatch):
    monkeypatch.setenv("MAIL_CARD_WINDOW_S", "1.0")
    atts = _chat_files(sess, ("a.pdf", PDF))
    card = _card(sess, atts)
    _send(client, card)
    r = client.post(f"/v1/mail/cards/{card['id']}/undo", headers=bearer("sbmcp_erin"), json={"nonce": card["nonce"]})
    assert r.json()["card"]["state"] == "undone" and r.json()["card"]["attachments"]["count"] == 1
    time.sleep(1.4)
    assert env.sends() == [] and gate == []                  # not even scanned: the window did not end in a send


def test_a_second_person_cannot_preview_or_see_the_attachments(client, env, gate, sess):
    atts = _chat_files(sess, ("a.png", PNG))
    card = _card(sess, atts)
    assert client.get(f"/v1/mail/cards/{card['id']}/attachments/0/preview", headers=bearer("sbmcp_frank")).status_code == 404
    assert client.get(f"/v1/mail/cards/{card['id']}/attachments/0/preview", headers=bearer("sbmcp_x_pi")).status_code == 403


def test_preview_of_an_image_is_reencoded_and_the_pdf_is_served_inline(client, env, gate, sess):
    pytest.importorskip("PIL")
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 10, 10)).save(buf, "PNG")
    atts = _chat_files(sess, ("pic.png", buf.getvalue()), ("doc.pdf", PDF))
    card = _card(sess, atts)
    h = bearer("sbmcp_erin")
    t = client.get(f"/v1/mail/cards/{card['id']}/attachments/0/thumb", headers=h)
    assert t.status_code == 200 and t.headers["content-type"] in ("image/jpeg", "image/png")
    assert t.headers["x-content-type-options"] == "nosniff"
    p = client.get(f"/v1/mail/cards/{card['id']}/attachments/1/preview", headers=h)
    assert p.status_code == 200 and p.headers["content-type"] == "application/pdf"
    assert client.get(f"/v1/mail/cards/{card['id']}/attachments/1/page", headers=h).status_code == 404   # no rasterizer for a chat PDF
    assert client.get(f"/v1/mail/cards/{card['id']}/attachments/7/thumb", headers=h).status_code == 404
    assert client.get(f"/v1/mail/cards/{card['id']}/attachments/0/evil", headers=h).status_code == 404


# ── the tool ────────────────────────────────────────────────────────────────

def _ctx(sess, text="manda una mail a mario con il file"):
    c = ToolContext(principal=Principal("erin", ("erin",), "tok", "erin"), session=sess, user_text=text,
                    turn_id="t1", channel={})
    c.conversation = {"id": "c1", "owner": "erin"}
    return c


def test_the_tool_stores_references_not_bytes_and_reports_names(env, gate, sess):
    _chat_files(sess, ("relazione.pdf", PDF))
    ctx = _ctx(sess)
    out = asyncio.run(mail._mail_send(ctx, {"to": "mario@example.com", "subject": "x", "body": "y",
                                            "attachments": ["chat:all"]}))
    assert out.startswith("CARD PREPARED") and "relazione.pdf" in out
    c = mail_card._db().execute("SELECT attach_json, session_id FROM mail_cards WHERE id=?", (ctx.mail_card["id"],)).fetchone()
    stored = json.loads(c["attach_json"])
    assert stored == [{"src": "attachment", "ref": stored[0]["ref"], "name": "relazione.pdf", "size": len(PDF)}]
    assert c["session_id"] == "s-att" and base64.b64encode(PDF).decode() not in c["attach_json"]
    assert ctx.mail_card["attachments"]["count"] == 1


def test_the_tool_refuses_what_it_cannot_resolve_and_the_assistants_own_mailbox(env, gate, sess, monkeypatch):
    ctx = _ctx(sess)
    out = asyncio.run(mail._mail_send(ctx, {"to": "mario@example.com", "subject": "x", "body": "y",
                                            "attachments": ["chat:nothing.pdf"]}))
    assert out.startswith("Not prepared") and ctx.mail_card is None
    out = asyncio.run(mail._mail_send(_ctx(sess), {"to": "mario@example.com", "subject": "x", "body": "y",
                                                   "attachments": ["/etc/passwd"]}))
    assert out.startswith("Not prepared") and "nextcloud:/path" in out
    monkeypatch.delenv("ATTACH_GATE_URL", raising=False)
    out = asyncio.run(mail._mail_send(_ctx(sess), {"to": "mario@example.com", "subject": "x", "body": "y",
                                                   "attachments": ["chat:all"]}))
    assert "attachment gate" in out


def test_an_artifact_the_assistant_made_is_a_source(env, gate, sess, monkeypatch):
    from assist.artifacts import routes as ar, store as st
    art = {"id": "ar_1", "title": "Quarterly report", "type": "pdf", "conversation_id": "c1", "owner": "erin"}

    class Fake:
        def get(self, aid): return art
        def version(self, aid, v=None): return {"type": "pdf", "title": "Quarterly report", "data": PDF}
    monkeypatch.setattr(st, "store_for", lambda aid: Fake())

    async def visible(aid, p):
        if aid != "ar_1" or p.user_id != "erin":
            raise ApiError(404, "artifact.not_found", "x")
        return art
    monkeypatch.setattr(ar, "visible", visible)
    ctx = _ctx(sess)
    out = asyncio.run(mail._mail_send(ctx, {"to": "mario@example.com", "subject": "x", "body": "y",
                                            "attachments": ["artifact:ar_1"]}))
    assert out.startswith("CARD PREPARED") and "quarterly-report.pdf" in out
    data = asyncio.run(mail_attachments.artifact_bytes("erin", "ar_1"))
    assert data == PDF
    assert asyncio.run(mail_attachments.artifact_bytes("frank", "ar_1")) is None
    out = asyncio.run(mail._mail_send(_ctx(sess), {"to": "mario@example.com", "subject": "x", "body": "y",
                                                   "attachments": ["artifact:ar_nope"]}))
    assert out.startswith("Not prepared")
