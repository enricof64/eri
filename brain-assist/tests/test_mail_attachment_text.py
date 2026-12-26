# SPDX-License-Identifier: MPL-2.0
"""Attachment TEXT in the search index (SPEC §941.3.7): opt-in per mailbox, sealed, searchable by the person only, removed with
the message, visible state. Invented mail and text only; the gate and the OCR service are fakes. A canary word is hunted in every
byte the store writes and in the logs."""
import base64
import hashlib
import json
import logging
import os
import pathlib
import re
import secrets
import time

import pytest

from assist import attachment_gate, mailboxes
from assist.attachment_gate import Verdict
from assist.mailclient import atext as AT, atext_run as R, backend as B, query as Q, service as V, store as S
from conftest import bearer
from _mailbackend import FakeBackend
from test_mail_client_routes import GM, IM, get  # noqa: F401
from test_mail_client_routes import env as env_routes  # noqa: F401

CANARY = "zephyrcanary"
SUBJECT_CANARY = "OBSIDIANSUBJECT"
PDF_TEXT = f"Home insurance policy {CANARY} Acme Assurance premium 420"


def keyfile(tmp_path):
    p = tmp_path / "key"
    p.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")
    os.chmod(p, 0o600)
    return str(p)


@pytest.fixture
def stenv(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_STORE_ALLOW_ROOTFS", "1")
    monkeypatch.setenv("MAIL_STORE_MIN_FREE_GB", "0")
    monkeypatch.setenv("MAIL_STORE_KEY_FILE", keyfile(tmp_path))
    monkeypatch.setenv("MAIL_STORE_DIR", str(tmp_path / "store"))
    return tmp_path


def envl(mid="g:1", atts=(("p0", "policy.pdf", 5000, "application/pdf"),), date="2026-12-01T10:00:00+00:00", thread="t1", subject=SUBJECT_CANARY):
    return B.Envelope(id=mid, thread_id=thread, from_name="Anna", from_addr="anna@example.com", subject=subject, snippet="hello",
                      date=date, containers=["INBOX"], message_id=f"<{mid}@example.com>", size=100, has_attachment=bool(atts),
                      attachments=[B.Attachment(*a) for a in atts])


def tree_bytes(root) -> bytes:
    return b"".join(p.read_bytes() for p in pathlib.Path(root).rglob("*") if p.is_file())


# ── the store layer ─────────────────────────────────────────────────────────

def test_off_by_default_nothing_is_kept_and_nothing_answers(stenv):
    st = S.MailStore("erin", "box")
    st.upsert(envl())
    assert st.att_enabled() is False and st.att_rows(["policy"]) is None and st.att_status() == {}
    assert not os.path.exists(os.path.join(st.dir, "att.db"))


def test_a_word_in_the_text_finds_the_message_and_only_whole_words_match(stenv):
    st = S.MailStore("erin", "box")
    st.att_enable()
    st.upsert(envl("g:1"))
    st.upsert(envl("g:2", atts=(("p0", "other.pdf", 10, "application/pdf"),), thread="t2", subject="other"))
    rows = {r["mid"]: r["row"] for r in st.meta.execute("SELECT mid, row FROM message")}
    st.att.put_text("sha1", PDF_TEXT)
    st.att.mark(rows["g:1"], "p0", "done", "", "sha1")
    got, _ = st.search_page(att_words=["Zephyrcanary"])
    assert [i["id"] for i in got] == ["g:1"]
    assert st.search_page(att_words=["insurance", "premium"])[0][0]["id"] == "g:1"            # every word, in the same message
    assert st.search_page(att_words=["insurance", "missing"])[0] == []
    assert st.search_page(att_words=["zephyr"])[0] == []                                      # whole words only: no prefix match
    assert st.search_page(att_words=["ASSURANCE"])[0] and st.search_page(att_words=["premium"], words=["obsidiansubject"])[0]
    assert st.search_page(att_words=["premium"], words=["nothinglikeit"])[0] == []            # the message index still ANDs
    assert [h["row"] for h in st.search_threads(att_words=["zephyrcanary"], sort="date")] == [rows["g:1"]]
    assert [h["row"] for h in st.search_threads(att_words=["zephyrcanary"], sort="relevance")] == [rows["g:1"]]


def test_the_text_and_its_words_are_not_on_disk_in_clear(stenv):
    st = S.MailStore("erin", "box")
    st.att_enable()
    st.upsert(envl())
    st.att.put_text("sha1", PDF_TEXT)
    st.att.mark(1, "p0", "done", "", "sha1")
    st.close()
    blob = tree_bytes(stenv).lower()
    assert CANARY.encode() not in blob and b"acme assurance" not in blob and b"premium" not in blob and b"policy.pdf" not in blob
    st2 = S.MailStore("erin", "box")
    st2.att_enable()                                                  # reopening: still searchable, still sealed
    assert st2.att.get_text("sha1") == PDF_TEXT
    assert st2.search_page(att_words=["zephyrcanary"])[0][0]["id"] == "g:1"


def test_a_removed_message_takes_its_text_words_and_links_with_it(stenv):
    st = S.MailStore("erin", "box")
    st.att_enable()
    st.upsert(envl("g:1"))
    st.att.put_text("sha1", PDF_TEXT)
    st.att.mark(1, "p0", "done", "", "sha1")
    st.upsert(envl("g:2", thread="t2", date="2026-12-02T10:00:00+00:00"))             # a second message, not indexed
    assert st.remove(["g:1"]) == 1
    c = st.att.c
    assert c.execute("SELECT COUNT(*) FROM text").fetchone()[0] == 0 and c.execute("SELECT COUNT(*) FROM tok").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM link WHERE row=1").fetchone()[0] == 0
    assert st.search_page(att_words=["zephyrcanary"])[0] == []
    st.upsert(envl("g:3", thread="t3", date="2026-12-03T10:00:00+00:00"))             # a new message may reuse the row number
    assert st.search_page(att_words=["zephyrcanary"])[0] == []                        # ...and never inherits the old text


def test_one_content_is_one_text_and_it_goes_with_its_last_link(stenv):
    st = S.MailStore("erin", "box")
    st.att_enable()
    st.upsert(envl("g:1"))
    st.upsert(envl("g:2", thread="t2", date="2026-12-02T10:00:00+00:00"))
    st.att.put_text("same", PDF_TEXT)
    st.att.mark(1, "p0", "done", "", "same")
    st.att.mark(2, "p0", "done", "", "same")
    assert st.att.c.execute("SELECT COUNT(*) FROM text").fetchone()[0] == 1
    st.remove(["g:1"])
    assert st.search_page(att_words=["zephyrcanary"])[0][0]["id"] == "g:2"
    st.remove(["g:2"])
    assert st.att.c.execute("SELECT COUNT(*) FROM text").fetchone()[0] == 0


def test_an_attachment_that_changes_is_queued_again_and_loses_its_old_text(stenv):
    st = S.MailStore("erin", "box")
    st.att_enable()
    st.upsert(envl("g:1"))
    st.att.put_text("sha1", PDF_TEXT)
    st.att.mark(1, "p0", "done", "", "sha1")
    st.upsert(envl("g:1", atts=(("p0", "policy.pdf", 5000, "application/pdf"),)))     # the same: kept
    assert st.att.counts()["indexed"] == 1
    st.upsert(envl("g:1", atts=(("p0", "policy.pdf", 6000, "application/pdf"),)))     # another size: another file
    c = st.att.counts()
    assert c["indexed"] == 0 and c["pending"] == 1 and c["texts"] == 0
    st.upsert(envl("g:1", atts=()))                                                    # the attachment is gone
    assert st.att.counts() == {"indexed": 0, "pending": 0, "skipped": 0, "failed": 0, "reasons": {}, "texts": 0}


def test_switching_it_off_deletes_the_file_and_the_search_goes_quiet(stenv):
    st = S.MailStore("erin", "box")
    st.att_enable()
    st.upsert(envl())
    st.att.put_text("sha1", PDF_TEXT)
    st.att.mark(1, "p0", "done", "", "sha1")
    path = os.path.join(st.dir, "att.db")
    assert os.path.exists(path)
    st.att_disable()
    assert not any(os.path.exists(path + s) for s in ("", "-wal", "-shm"))
    assert st.att_enabled() is False and st.att_rows(["zephyrcanary"]) is None
    assert S.MailStore("erin", "box").att_enabled() is False                           # it stays off after a restart
    st.upsert(envl("g:9", thread="t9"))
    assert not os.path.exists(path)                                                    # and a new message does not recreate it


def test_enabling_with_existing_mail_queues_it_and_deleting_the_mailbox_removes_everything(stenv):
    st = S.MailStore("erin", "box")
    st.upsert(envl("g:1"))
    st.upsert(envl("g:2", atts=(), thread="t2"))
    assert st.att_enable(backfill=True) == 1 and st.att.counts()["pending"] == 1
    assert S.MailStore("erin", "box2").att_enabled() is False                          # per mailbox
    st.att.put_text("sha1", PDF_TEXT)
    st.delete_all()
    assert CANARY.encode() not in tree_bytes(stenv).lower()


def test_usage_counts_the_file_and_a_pending_count_survives_a_restart(stenv):
    st = S.MailStore("erin", "box")
    st.att_enable()
    st.upsert(envl())
    assert st.usage()["bytes"]["attachment_text"] > 0
    st.close()
    assert S.MailStore("erin", "box").att_status()["pending"] == 1


# ── the query and who can ask ───────────────────────────────────────────────

def test_the_attachment_operator_is_parsed_and_never_sent_to_a_provider():
    q = Q.parse("invoice attachment:ZephyrCanary attachment:premium has:attachment")
    assert q.text == ["invoice"] and Q.att_terms(q) == ["zephyrcanary", "premium"] and not q.empty()
    assert "zephyr" not in Q.to_gmail(q).lower()
    assert Q.parse("attachment:").text == ["attachment:"]


def test_a_capability_list_is_a_grant_only_when_it_names_the_scope_literally():
    assert AT.scope_allows(None, person_session=True) is True
    for caps in (None, [], ["*"], ["mail"], ["mail.read"], "mail.attachment_text", ["mail.attachment_text.read"]):
        assert AT.scope_allows(caps) is False
    assert AT.scope_allows(["mail.read", "mail.attachment_text"]) is True


def test_only_the_person_search_and_the_store_use_the_attachment_text_api():
    """The assistant's tools, the agent views and the MCP servers never reach attachment text: the three names that read it appear
    only in the files below (a new caller has to be added here on purpose, with a review)."""
    root = pathlib.Path(__file__).resolve().parents[1]
    allowed = {"mailclient/store.py", "mailclient/atext.py", "mailclient/atext_run.py", "mailclient/service.py", "mailclient/unified.py",
               "mailclient/routes_atext.py", "mailclient/query.py", "mailclient/routes.py", "mailclient/worker.py", "mailclient/filing.py",
               "mailclient/routes_filing.py"}
    pat = re.compile(r"att_rows|att_words|rows_matching|\.texts_of\(|\.att\.get_text|attachment_text_scope")
    seen = {str(p.relative_to(root / "assist")) for p in (root / "assist").rglob("*.py") if pat.search(p.read_text(encoding="utf-8"))}
    assert seen <= allowed, sorted(seen - allowed)
    for other in (root.parent / "eri-brain-mcp", root.parent / "eri-mcp", root.parent / "eri-coding-mcp"):
        assert not any(pat.search(p.read_text(encoding="utf-8")) for p in other.rglob("*.py")), other


# ── the runner and the routes ───────────────────────────────────────────────

class AttBackend(FakeBackend):
    """The in-memory mailbox, with attachment bytes."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.bytes = {}
        self.fetches = 0

    def put(self, mid, name, data, mime="application/pdf", subject="Invented subject"):
        i = len(self.envs.get(mid).attachments) if mid in self.envs else 0
        if mid not in self.envs:
            self.add(mid, subject=subject, atts=[(name, data, mime)])
            self.envs[mid].attachments = []
        att = B.Attachment(f"p{i}", name, len(data), mime)
        self.envs[mid].attachments.append(att)
        self.envs[mid].has_attachment = True
        self.bytes[(mid, att.id)] = data

    async def message(self, mid, *, fetch="text"):
        m = await super().message(mid, fetch=fetch)
        m.attachments = list(self.envs[mid].attachments)
        return m

    async def attachment(self, mid, att_id):
        self.fetches += 1
        yield self.bytes[(mid, att_id)]


class Gate:
    def __init__(self):
        self.calls, self.texts = [], {}
        self.reply = None

    def __call__(self, owner, name, data, **kw):
        self.calls.append(dict(owner=owner, name=name, **kw))
        if self.reply is not None:
            return self.reply
        sha = hashlib.sha256(data).hexdigest()
        return Verdict("delivered", mode="sandbox", sha256=sha, kind="pdf", extract=self.texts.get(data, ""))


@pytest.fixture
def ab(env_routes, monkeypatch):  # noqa: F811
    be = AttBackend(0, folders=("INBOX",), own="erin@work.example.org")
    monkeypatch.setattr(V, "backend_factory", lambda user, acc, row: be if acc.name == IM.name else env_routes.adapters[(user, acc.name)])
    monkeypatch.setenv("MAIL_WORKER", "inline")
    monkeypatch.setenv("MAIL_ATTACHMENT_TEXT", "1")
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example:8795")
    monkeypatch.setenv("ATTACH_GATE_TOKEN", "t-not-real")
    gate = Gate()
    monkeypatch.setattr(attachment_gate, "scan", gate)
    be.gate = gate
    yield be
    for _ in range(100):
        runs = [t for t in list(V._TASKS.values()) + list(R._TASKS.values()) if not t.done()]
        if not runs:
            break
        time.sleep(0.05)


def put(client, path, body, tok="sbmcp_erin"):
    return client.put("/v1/mail" + path, json=body, headers=bearer(tok))


def post(client, path, body=None, tok="sbmcp_erin"):
    return client.post("/v1/mail" + path, json=body or {}, headers=bearer(tok))


def quiet():
    """The pass the switch itself starts in the background must be over before a test looks at the counts."""
    for _ in range(200):
        if not R._RUNNING and all(t.done() for t in R._TASKS.values()):
            return
        time.sleep(0.02)
    raise AssertionError("a pass is still running")


def enable(client, **kw):
    r = put(client, f"/mailboxes/{IM.name}/attachment-text", dict({"enabled": True}, **kw))
    quiet()
    return r


def settle(client):
    for _ in range(100):
        s = get(client, f"/mailboxes/{IM.name}/changes").json()["status"]
        if s["state"] == "idle" and s.get("last_sync"):
            return
        time.sleep(0.05)
    raise AssertionError(s)


def seeded(client, ab):
    ab.gate.texts[b"PDF-POLICY"] = PDF_TEXT.encode().decode()
    ab.put("f:100", "policy.pdf", b"PDF-POLICY", subject="Your cover")
    ab.put("f:101", "setup.exe", b"MZ-exe", "application/octet-stream", subject="A program")
    ab.put("f:102", "photo.png", b"PNGBYTES", "image/png", subject="A picture")
    get(client, f"/mailboxes/{IM.name}/messages")                    # first list: kicks the first fill
    settle(client)


def state(client):
    return get(client, f"/mailboxes/{IM.name}/attachment-text").json()


def test_it_is_off_and_refused_until_the_operator_and_the_person_say_so(client, ab, monkeypatch):
    seeded(client, ab)
    assert state(client)["state"] == "off" and state(client)["enabled"] is False
    monkeypatch.delenv("MAIL_ATTACHMENT_TEXT")
    r = put(client, f"/mailboxes/{IM.name}/attachment-text", {"enabled": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.attachment_text_off"
    assert not ab.gate.calls and ab.fetches == 0
    r = get(client, f"/mailboxes/{IM.name}/messages?q=attachment:zephyrcanary").json()
    assert r["items"] == [] and r["attachment_text"]["state"] == "off"


def test_the_gate_missing_is_a_visible_state_not_a_silent_empty_index(client, ab, monkeypatch):
    seeded(client, ab)
    monkeypatch.delenv("ATTACH_GATE_URL")
    s = put(client, f"/mailboxes/{IM.name}/attachment-text", {"enabled": True}).json()
    assert s["state"] == "unavailable" and s["reason"] == "gate_not_configured" and s["enabled"] is True
    assert post(client, f"/mailboxes/{IM.name}/attachment-text/run").json()["pass"]["stopped"] == "gate_not_configured"
    assert ab.fetches == 0


def test_a_full_run_indexes_the_pdf_skips_the_rest_and_search_finds_it(client, ab, caplog):
    seeded(client, ab)
    caplog.set_level(logging.DEBUG)
    s = enable(client, existing=True).json()
    assert s["enabled"] is True and s["state"] in ("waiting", "indexing", "ready")
    post(client, f"/mailboxes/{IM.name}/attachment-text/run")
    s = state(client)
    assert s["state"] == "ready" and s["indexed"] == 1 and s["pending"] == 0
    assert s["reasons"] == {"unsupported_type": 1, "ocr_off": 1} and s["skipped"] == 2 and s["texts"] == 1
    for call in ab.gate.calls:                                          # the gate: its own channel, a stranger, no address
        assert call["channel"] == "mail_index" and call["trust"] == "unknown" and call["sender"] == ""
    assert [c["name"] for c in ab.gate.calls] == ["policy.pdf", "photo.png"]       # the .exe never left this process
    got = get(client, f"/mailboxes/{IM.name}/messages?q=attachment:zephyrcanary").json()
    assert [i["id"] for i in got["items"]] == ["f:100"] and got["source"] == "store"
    assert get(client, f"/mailboxes/{IM.name}/messages?q=attachment:nothingmatches").json()["items"] == []
    u = get(client, "/search?q=attachment:zephyrcanary&account=" + IM.name).json()
    assert [i["match"]["id"] for i in u["items"]] == ["f:100"]
    plain = get(client, f"/mailboxes/{IM.name}/messages?q=zephyrcanary").json()    # plain words never read attachment text
    assert plain["items"] == []
    logs = "\n".join(r.getMessage() for r in caplog.records).lower()
    assert CANARY not in logs and "policy.pdf" not in logs and "your cover" not in logs and "example.test" not in logs
    mb = {m["id"]: m for m in get(client, "/mailboxes").json()["mailboxes"]}[IM.name]
    assert mb["attachment_text"]["state"] == "ready"
    assert CANARY not in json.dumps(state(client)) and "policy.pdf" not in json.dumps(state(client))


def test_a_scanned_pdf_goes_to_ocr_only_after_the_gate_and_only_when_ocr_is_configured(client, ab, monkeypatch):
    seeded(client, ab)
    ab.gate.texts[b"PDF-POLICY"] = ""                                     # no text layer
    calls = []

    class Got:
        text = "Scanned lease zephyrcanary"

    monkeypatch.setattr(R.attach_ocr, "enabled", lambda: True)
    monkeypatch.setattr(R.attach_ocr, "run", lambda raw, name, pdf_pages=None: calls.append(name) or Got())
    enable(client, existing=True)
    post(client, f"/mailboxes/{IM.name}/attachment-text/run")
    assert sorted(calls) == ["scan.pdf", "scan.png"]
    assert [c["name"] for c in ab.gate.calls].count("policy.pdf") == 1          # the gate saw it first
    assert get(client, f"/mailboxes/{IM.name}/messages?q=attachment:zephyrcanary").json()["items"]


def test_a_gate_that_rejects_or_blocks_is_a_code_and_a_gate_outage_keeps_the_work(client, ab):
    seeded(client, ab)
    ab.gate.reply = Verdict("blocked", reason="gate_unavailable")
    enable(client, existing=True)
    r = post(client, f"/mailboxes/{IM.name}/attachment-text/run").json()
    assert r["pass"]["stopped"] == "gate_unavailable" and r["state"]["pending"] >= 1 and r["state"]["failed"] == 0
    ab.gate.reply = Verdict("blocked", reason="malware")
    for _ in range(3):
        post(client, f"/mailboxes/{IM.name}/attachment-text/run")
    s = state(client)
    assert s["failed"] >= 1 and "malware" in s["reasons"]
    ab.gate.reply = Verdict("rejected", reason="pdf_encrypted")
    assert post(client, f"/mailboxes/{IM.name}/attachment-text/retry").json()["requeued"] >= 1
    post(client, f"/mailboxes/{IM.name}/attachment-text/run")
    assert "pdf_encrypted" in state(client)["reasons"]


def test_size_limit_and_the_same_content_twice(client, ab, monkeypatch):
    monkeypatch.setenv("MAIL_ATT_INDEX_MAX_MB", "1")
    ab.gate.texts[b"A" * 100] = PDF_TEXT
    ab.put("f:200", "big.pdf", b"B" * (2 * 1024 * 1024), subject="big")
    ab.put("f:201", "one.pdf", b"A" * 100, subject="one")
    ab.put("f:202", "two.pdf", b"A" * 100, subject="two")
    get(client, f"/mailboxes/{IM.name}/messages")
    settle(client)
    enable(client, existing=True)
    post(client, f"/mailboxes/{IM.name}/attachment-text/run")
    s = state(client)
    assert s["reasons"] == {"too_large": 1} and s["indexed"] == 2 and s["texts"] == 1
    assert len([c for c in ab.gate.calls if c["name"] != "big.pdf"]) == 1               # the second copy never reached the gate


def test_turning_it_off_through_the_route_removes_it_and_a_deleted_message_leaves_no_text(client, ab):
    seeded(client, ab)
    enable(client, existing=True)
    post(client, f"/mailboxes/{IM.name}/attachment-text/run")
    st = V._STORES[("erin", IM.name)]
    st.remove(["f:100"])
    assert st.att.counts()["texts"] == 0 and CANARY.encode() not in tree_bytes(st.dir).lower()
    off = put(client, f"/mailboxes/{IM.name}/attachment-text", {"enabled": False}).json()
    assert off["state"] == "off" and not os.path.exists(os.path.join(st.dir, "att.db"))
    assert get(client, f"/mailboxes/{IM.name}/messages?q=attachment:zephyrcanary").json()["attachment_text"]["state"] == "off"


def test_no_agent_or_service_token_can_read_switch_or_run_it(client, ab):
    seeded(client, ab)
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_x_hermes", "sbmcp_x_mcp-erin", "sbmcp_bot"):
        for method, path, body in (("get", "/attachment-text", None), ("put", "/attachment-text", {"enabled": True}),
                                   ("post", "/attachment-text/run", {}), ("post", "/attachment-text/retry", {}),
                                   ("get", "/messages?q=attachment:zephyrcanary", None)):
            h = bearer(tok)
            url = f"/v1/mail/mailboxes/{IM.name}{path}"
            r = getattr(client, method)(url, headers=h, **({"json": body} if body is not None else {}))
            assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", (tok, method, path)
    assert get(client, f"/mailboxes/{IM.name}/attachment-text", "sbmcp_frank").status_code == 404          # another person's mailbox
    assert not ab.gate.calls


def test_brain_assist_never_imports_the_sandbox_package():
    """The service's image carries no `brain_core.attachments` (no hostile-file parser in this process): an import would only fail in the image."""
    root = pathlib.Path(__file__).resolve().parents[1] / "assist"
    bad = [str(p.relative_to(root)) for p in root.rglob("*.py")
           if re.search(r"^\s*(from|import)\s+brain_core\.attachments", p.read_text(encoding="utf-8"), re.M)]
    assert bad == []
