# SPDX-License-Identifier: MPL-2.0
"""The second producers (finance, brain) and the read-only adapters (mail attachment, Paperless, photo) of ERI Share.

Same fake Files server as `test_artifact_share.py`. Every name, number and id is invented. The sources are stubbed at their seams
(finance view call, Brain document, mailbox, Paperless, photo library); what is checked is what the person's Files receive and what is refused."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from test_artifact_share import FILES, SESSION, FakeFiles

from assist import attachment_gate, brain, doc_files, docstores, http, share_eri, share_producers, share_sources
from assist.auth import Principal
from assist.errors import ApiError
from assist.finance import view as fview
from assist.mailclient import backend as B, service as V

ERIN = Principal(user_id="erin", scopes=("erin",), token_name="app-erin", declared_scope="erin")
BOB = Principal(user_id="bob", scopes=("bob",), token_name="app-bob", declared_scope="bob")


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    w = FakeFiles()
    http.reset(httpx.MockTransport(lambda req: w.handle(req) if req.url.host == "files.example" else fake.handler(req)))
    monkeypatch.setenv("SHARE_PROVIDER", "eri")
    monkeypatch.setenv("SHARE_FILES_URL", FILES)
    monkeypatch.setenv("SHARE_OWNERS", "erin")
    monkeypatch.setenv("SHARE_SOURCES_STORE", str(tmp_path / "ss.sqlite"))
    monkeypatch.setattr(share_eri, "session_token", lambda principal: SESSION)
    for f in share_producers.FLAGS.values():
        monkeypatch.delenv(f, raising=False)
    share_sources.reset()
    yield w
    share_sources.reset()
    http.reset(None)


def run(coro):
    return asyncio.run(coro)


def share(kind, ref, **kw):
    return run(share_sources.materialize_and_share(ERIN, kind, ref, **kw))


def code_of(kind, ref, **kw):
    with pytest.raises(ApiError) as e:
        share(kind, ref, **kw)
    return e.value.code


def test_everything_is_off_by_default(world):
    assert share_producers.enabled_kinds() == []
    for kind, ref in (("finance_report", "net-worth"), ("brain_export", "doc-1"), ("mail_attachment", "box/m1/p1"),
                      ("paperless", "12"), ("photo", "11111111-1111-1111-1111-111111111111")):
        assert code_of(kind, ref) == "share.source_off"
    assert world.puts == [] and world.posted == []


def test_a_switch_turns_one_kind_on(world, monkeypatch):
    monkeypatch.setenv("SHARE_PRODUCER_FINANCE", "1")
    assert share_producers.enabled_kinds() == ["finance_report"]


# ── finance ─────────────────────────────────────────────────────────────────

def test_finance_report_is_escaped_markdown_for_up_to_14_days(world, monkeypatch):
    monkeypatch.setenv("SHARE_PRODUCER_FINANCE", "on")
    monkeypatch.setattr(fview, "enabled", lambda: True)
    seen = {}

    async def call(p, path, params, **kw):
        seen["who"], seen["path"] = p.user_id, path
        return {"total": 1234, "label": "<script>alert(1)</script>", "lines": [{"name": "Fund A", "value": 10}]}
    monkeypatch.setattr(fview, "_call", call)
    out = share("finance_report", "net-worth", password="a long invented pass")
    assert seen == {"who": "erin", "path": "net-worth"} and out["days"] == 7 and out["extras"] == ["contains_net_worth"]
    path, data = world.puts[0]
    assert path.startswith("Condivisi dalla chat/finance-net-worth-") and path.endswith(".md")
    assert b"<script>" not in data and b"1234" in data and b"Fund A" in data
    assert world.posted[0]["mode"] == "download" and world.posted[0]["days"] == 7
    assert code_of("finance_report", "net-worth", days=15) == "share.days"
    assert share("finance_report", "net-worth", days=14)["days"] == 14
    assert code_of("finance_report", "../secrets") == "share.ref"


def test_finance_report_needs_the_finance_service(world, monkeypatch):
    monkeypatch.setenv("SHARE_PRODUCER_FINANCE", "1")
    monkeypatch.setattr(fview, "enabled", lambda: False)
    assert code_of("finance_report", "net-worth") == "share.source_off"
    assert world.puts == []


# ── brain dossier ───────────────────────────────────────────────────────────

def test_brain_export_joins_readable_documents_and_refuses_the_rest(world, monkeypatch):
    monkeypatch.setenv("SHARE_PRODUCER_BRAIN", "1")
    docs = {"n1": {"title": "Garden notes", "chunks": [{"text": "plant beans"}]}, "n2": {"title": "Roof", "chunks": [{"text": "call the roofer"}]}}

    async def document(did, uid, source=None, timeout=15.0):
        assert uid == "erin"
        if did not in docs:
            raise ApiError(404, "not_found", "not found")
        return docs[did]
    monkeypatch.setattr(brain, "document", document)
    out = share("brain_export", "n1, n2,n1", password="a long invented pass", options={"title": "Home dossier"})
    assert out["days"] == 7 and len(world.puts) == 1
    body = world.puts[0][1].decode()
    assert body.count("## ") == 2 and "plant beans" in body and "call the roofer" in body
    assert code_of("brain_export", "n1,nope") == "not_found"
    assert code_of("brain_export", ",".join(f"d{i}" for i in range(21))) == "share.ref"
    assert code_of("brain_export", "n1", days=31) == "share.days"


# ── mail attachment ─────────────────────────────────────────────────────────

def _mail(monkeypatch, verdict="delivered", data=b"%PDF invented"):
    monkeypatch.setenv("SHARE_SOURCE_MAIL", "1")
    calls = {"scan": 0}

    async def box_of(user, mailbox_id):
        return SimpleNamespace(user=user, id=mailbox_id) if user == "erin" and mailbox_id == "box1" else None

    async def attachment_bytes(box, mid, aid, cap):
        assert box.user == "erin" and mid == "m/1" and aid == "p2"
        return B.Attachment(id=aid, name="../Invoice 7.pdf", size=len(data), mime="application/pdf"), data

    def scan(owner, name, d, **kw):
        calls["scan"] += 1
        assert kw["channel"] == "share" and name == "Invoice 7.pdf"
        return attachment_gate.Verdict(verdict, reason="bad" if verdict != "delivered" else "")
    monkeypatch.setattr(V, "box_of", box_of)
    monkeypatch.setattr(V, "attachment_bytes", attachment_bytes)
    monkeypatch.setattr(attachment_gate, "enabled", lambda: True)
    monkeypatch.setattr(attachment_gate, "scan", scan)
    return calls


def test_mail_attachment_is_scanned_before_it_is_copied(world, monkeypatch):
    calls = _mail(monkeypatch)
    out = share("mail_attachment", "box1/m/1/p2", password="a long invented pass")
    assert calls["scan"] == 1 and out["saved"][0]["name"] == "Invoice 7.pdf"
    assert world.puts[0] == ("Condivisi dalla chat/Invoice 7.pdf", b"%PDF invented")


def test_a_blocked_attachment_never_reaches_files(world, monkeypatch):
    _mail(monkeypatch, verdict="blocked")
    assert code_of("mail_attachment", "box1/m/1/p2") == "share.blocked"
    assert world.puts == [] and world.posted == []


def test_mail_attachment_is_only_from_the_persons_own_mailbox(world, monkeypatch):
    _mail(monkeypatch)
    assert code_of("mail_attachment", "box9/m/1/p2") == "share.not_found"
    assert code_of("mail_attachment", "box1/p2") == "share.ref"
    assert code_of("mail_attachment", "box1/m/1/x2") == "share.ref"
    with pytest.raises(ApiError):        # bob may not make links at all, and has no such mailbox
        run(share_sources.materialize_and_share(BOB, "mail_attachment", "box1/m/1/p2"))
    assert world.puts == []


def test_mail_attachment_without_the_gate_is_refused(world, monkeypatch):
    _mail(monkeypatch)
    monkeypatch.setattr(attachment_gate, "enabled", lambda: False)
    assert code_of("mail_attachment", "box1/m/1/p2") == "share.gate_off"


# ── paperless ───────────────────────────────────────────────────────────────

def test_paperless_hands_over_the_original_after_the_brain_check(world, monkeypatch):
    monkeypatch.setenv("SHARE_SOURCE_PAPERLESS", "1")

    async def document(did, uid, source=None, timeout=15.0):
        if did != "paperless:12":
            raise ApiError(404, "not_found", "not found")
        return {"source": "paperless", "title": "Lease"}

    async def conf():
        return SimpleNamespace(url="http://paperless.example", token="t")

    async def pl(c, method, path, **kw):
        return SimpleNamespace(status_code=200, json=lambda: {"original_filename": "lease-2026.pdf"})

    async def get(url, *, cap, **kw):
        assert url.endswith("/api/documents/12/download/") and kw["params"] == {"original": "true"}
        return b"original bytes"
    monkeypatch.setattr(brain, "document", document)
    monkeypatch.setattr(docstores, "paperless_conf", conf)
    monkeypatch.setattr(docstores, "_pl", pl)
    monkeypatch.setattr(doc_files, "_get", get)
    out = share("paperless", "paperless:12", password="a long invented pass")
    assert out["saved"][0]["name"] == "lease-2026.pdf" and world.puts[0][1] == b"original bytes"
    assert code_of("paperless", "13") == "not_found"
    assert code_of("paperless", "abc") == "share.ref"


# ── photos ──────────────────────────────────────────────────────────────────

def test_photo_comes_from_the_persons_own_library(world, monkeypatch):
    from assist import brain_app
    monkeypatch.setenv("SHARE_SOURCE_PHOTOS", "1")
    pid = "22222222-2222-2222-2222-222222222222"

    async def conf(user_id):
        assert user_id == "erin"
        return "http://photos.example", "key"

    async def meta(url, key, aid):
        return {"originalFileName": "beach.jpg", "originalMimeType": "image/jpeg"}

    async def get(url, *, cap, **kw):
        assert url == f"http://photos.example/api/assets/{pid}/original" and kw["headers"] == {"x-api-key": "key"}
        return b"jpeg bytes"
    monkeypatch.setattr(brain_app, "immich_conf", conf)
    monkeypatch.setattr(share_producers, "_photo_meta", meta)
    monkeypatch.setattr(doc_files, "_get", get)
    out = share("photo", pid, password="a long invented pass")
    assert out["saved"][0]["name"] == "beach.jpg" and world.puts[0][1] == b"jpeg bytes"
    assert code_of("photo", "not-an-id") == "share.ref"
    assert code_of("photo", pid, days=31) == "share.days"
