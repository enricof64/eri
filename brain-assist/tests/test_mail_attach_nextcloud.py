# SPDX-License-Identifier: MPL-2.0
"""SPEC §859: `mail_save_attachments` and the Nextcloud tools (list, read, mkdir, write_text, move, delete).

Himalaya is the fake process of test_mail.py (its attachment download is replaced by a dict), the gate is a fake
scanner, Nextcloud is an in-memory WebDAV behind httpx.MockTransport. All names, senders and files are invented."""
import asyncio
from urllib.parse import unquote, urlsplit

import httpx
import pytest

from assist import attachment_gate, docstores, himalaya, http, mail_profile_attach, orchestrator
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext, mail_attach, nextcloud
from assist.tools import files as ftools

from test_mail import _m, mbox  # noqa: F401  (fixture + message builder)

NC = "http://nc.example"
BASE = "/remote.php/dav/files/alice"


def run(c):
    return asyncio.run(c)


class WebDav:
    """In-memory Nextcloud: folders, files (bytes), `nobrain` tags, and a log of the writes."""

    def __init__(self):
        self.dirs = {"", "Docs", "Docs/Invoices"}
        self.files = {}
        self.tags = {}
        self.writes = []

    def rel(self, req):
        return unquote(urlsplit(str(req.url)).path)[len(BASE):].strip("/")

    def _r(self, rel, is_dir):
        href = BASE + ("/" + rel if rel else "") + ("/" if is_dir else "")
        rt = "<d:resourcetype><d:collection/></d:resourcetype>" if is_dir else "<d:resourcetype/>"
        size = "" if is_dir else f"<d:getcontentlength>{len(self.files[rel])}</d:getcontentlength>"
        return (f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{rt}{size}"
                "<d:getlastmodified>Mon, 07 Dec 2026 10:00:00 GMT</d:getlastmodified></d:prop></d:propstat></d:response>")

    def handle(self, req):
        rel = self.rel(req)
        m = req.method
        if m == "PROPFIND":
            if b"system-tags" in req.content:
                tags = "".join(f"<nc:system-tag>{t}</nc:system-tag>" for t in self.tags.get(rel, []))
                return httpx.Response(207, content=(
                    '<d:multistatus xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns"><d:response>'
                    f"<d:href>{BASE}/{rel}</d:href><d:propstat><d:prop><nc:system-tags>{tags}</nc:system-tags>"
                    "</d:prop></d:propstat></d:response></d:multistatus>").encode())
            if rel in self.dirs:
                items = [self._r(rel, True)]
                if req.headers.get("depth") == "1":
                    pre = rel + "/" if rel else ""
                    items += [self._r(d, True) for d in sorted(self.dirs) if d and d.startswith(pre) and "/" not in d[len(pre):]]
                    items += [self._r(f, False) for f in sorted(self.files) if f.startswith(pre) and "/" not in f[len(pre):]]
            elif rel in self.files:
                items = [self._r(rel, False)]
            else:
                return httpx.Response(404)
            return httpx.Response(207, content=('<d:multistatus xmlns:d="DAV:">' + "".join(items) + "</d:multistatus>").encode())
        if m == "GET":
            return httpx.Response(200, content=self.files[rel]) if rel in self.files else httpx.Response(404)
        if m == "MKCOL":
            self.writes.append(("MKCOL", rel))
            if rel in self.dirs:
                return httpx.Response(405)
            self.dirs.add(rel)
            return httpx.Response(201)
        if m == "PUT":
            self.writes.append(("PUT", rel))
            if req.headers.get("if-none-match") == "*" and rel in self.files:
                return httpx.Response(412)
            self.files[rel] = req.content
            return httpx.Response(201)
        if m == "MOVE":
            self.writes.append(("MOVE", rel))
            dst = unquote(urlsplit(req.headers["destination"]).path)[len(BASE):].strip("/")
            if dst in self.files or dst in self.dirs:
                return httpx.Response(412)
            if rel in self.files:
                self.files[dst] = self.files.pop(rel)
            else:
                self.dirs.discard(rel)
                self.dirs.add(dst)
            return httpx.Response(201)
        if m == "DELETE":
            self.writes.append(("DELETE", rel))
            self.files.pop(rel, None)
            self.dirs.discard(rel)
            return httpx.Response(204)
        return httpx.Response(405)


class FakeScanner:
    av_only_supported = False

    def __init__(self):
        self.seen = []

    def scan(self, owner, name, data, sender, open_in_sandbox):
        self.seen.append((owner, name))
        if b"EICAR" in data:
            return mail_profile_attach.Outcome(name, "rejected", "infected")
        if b"NOSCAN" in data:                       # a verdict that claims clean without a scan: never accepted
            return mail_profile_attach.Outcome(name, "delivered", "", scanned=False)
        return mail_profile_attach.Outcome(name, "delivered", "", "sha", "pdf", scanned=True)


@pytest.fixture
def env(mbox, monkeypatch):  # noqa: F811
    dav, scanner = WebDav(), FakeScanner()
    http.reset(httpx.MockTransport(dav.handle))
    docstores.reset_cache()
    ftools.DRAFTS.clear()
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example")
    monkeypatch.setenv("ATTACH_GATE_TOKEN", "t")

    async def conf(uid):
        return docstores.NextcloudConf(NC, "alice", "pw") if uid == "erin" else None
    monkeypatch.setattr(docstores, "nextcloud_conf", conf)
    monkeypatch.setattr(mail_profile_attach, "default_scanner", lambda: scanner)
    mail_attach.register_all()
    mbox.set({"work": {"INBOX": [
        _m(1, ("Acme Billing", "billing@acme.example"), "Invoice 1", att=True, date="2026-11-03 09:00"),
        _m(2, ("Bob", "bob@example.com"), "Photos", att=True, date="2026-11-04 09:00"),
        _m(3, ("News", "n@example.com"), "No files", att=False)]},
        "gmail": {"INBOX": []}, "eri": {"INBOX": []}})
    store = {"1": {"invoice.pdf": b"%PDF one", "terms.txt": b"terms"}, "2": {"cat.png": b"PNG", "bad.exe": b"EICAR x"}}

    async def fetch_all(acc, mid, *, folder="INBOX", max_files=50):
        if mid not in store:
            raise himalaya.MailError("not found")
        return dict(store[mid]), []
    monkeypatch.setattr(himalaya, "fetch_attachments", fetch_all)
    yield dav, scanner, store
    REGISTRY.pop("mail_save_attachments", None)         # test_mail asserts no mail_* tool without a config
    docstores.reset_cache()
    ftools.DRAFTS.clear()


def _ctx(user="erin", text="save the attachments to Nextcloud", turn="t1", sess=None, token="tok"):
    p = Principal(user, (user, "family"), token, f"{user}+family")
    sess = sess or orchestrator.Session(id="s1", user_id=user, token_name=token)
    return ToolContext(principal=p, session=sess, user_text=text, turn_id=turn, channel={})


ARGS = {"account": "work", "nextcloud_folder": "Docs/Invoices", "since": "2026-10-01"}


def _confirm(args, sess, user="erin"):
    cid = next(iter(ftools.DRAFTS))
    return run(mail_attach._handler(_ctx(user, "yes", "t2", sess), {**args, "confirm_id": cid}))


def test_dry_run_lists_and_writes_nothing(env):
    dav, scanner, _ = env
    out = run(mail_attach._handler(_ctx(), ARGS))
    assert "NOT DONE YET" in out and "confirm_id" in out
    for needle in ("2026-11-03", "billing@acme.example", "invoice.pdf", "terms.txt", "cat.png", "bad.exe", "new"):
        assert needle in out
    assert "Invoice 1" not in out                       # the table is date, sender, file, size: no subjects
    assert dav.writes == [] and scanner.seen == []      # nothing written, nothing scanned in the dry run
    assert len(ftools.DRAFTS) == 1 and not any(isinstance(v, bytes) for v in ftools.DRAFTS[next(iter(ftools.DRAFTS))].params.values())


def test_same_turn_or_no_yes_never_writes(env):
    dav, _, _ = env
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(mail_attach._handler(_ctx(sess=sess), ARGS))
    cid = next(iter(ftools.DRAFTS))
    out = run(mail_attach._handler(_ctx(text="yes", turn="t1", sess=sess), {**ARGS, "confirm_id": cid}))
    assert "NEXT message" in out and dav.writes == []
    out = run(mail_attach._handler(_ctx(text="what is in them?", turn="t2", sess=sess), {**ARGS, "confirm_id": cid}))
    assert "not an explicit confirmation" in out and dav.writes == []


def test_confirmed_run_scans_each_file_saves_clean_and_reports_infected(env):
    dav, scanner, _ = env
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(mail_attach._handler(_ctx(sess=sess), ARGS))
    out = _confirm(ARGS, sess)
    assert sorted(dav.files) == ["Docs/Invoices/cat.png", "Docs/Invoices/invoice.pdf", "Docs/Invoices/terms.txt"]
    assert "bad.exe" in out and "NOT SAVED" in out and "infected" in out
    assert sorted(n for _o, n in scanner.seen) == ["bad.exe", "cat.png", "invoice.pdf", "terms.txt"]
    assert all(o == "erin" for o, _n in scanner.seen)    # the owner is the caller, not a value from the mail


def test_unscanned_verdict_is_never_saved(env):
    dav, _, store = env
    store["1"] = {"x.pdf": b"NOSCAN"}
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(mail_attach._handler(_ctx(sess=sess), {**ARGS, "id": "1"}))
    out = _confirm({**ARGS, "id": "1"}, sess)
    assert dav.files == {} and "NOT SAVED" in out


def test_gate_off_saves_nothing_and_offers_no_draft(env, monkeypatch):
    dav, _, _ = env
    monkeypatch.delenv("ATTACH_GATE_URL")
    out = run(mail_attach._handler(_ctx(), ARGS))
    assert "gate is not configured" in out and not ftools.DRAFTS and dav.writes == []


def test_repeat_is_idempotent_and_different_content_gets_a_new_name(env):
    dav, _, store = env
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(mail_attach._handler(_ctx(sess=sess), ARGS))
    _confirm(ARGS, sess)
    n = len(dav.writes)
    # same request again; the blocked file is still «new» (it was never saved), so ask for the clean ones
    out = run(mail_attach._handler(_ctx(turn="t3", sess=sess), {**ARGS, "name": "invoice,terms,cat"}))
    assert "already there" in out or "Nothing to save" in out
    assert not ftools.DRAFTS and len(dav.writes) == n                          # no draft, no write
    store["1"]["invoice.pdf"] = b"%PDF a different one"                        # same name, other content
    run(mail_attach._handler(_ctx(turn="t4", sess=sess), {**ARGS, "id": "1", "name": "invoice"}))
    _confirm({**ARGS, "id": "1", "name": "invoice"}, sess)
    assert "Docs/Invoices/invoice (2).pdf" in dav.files and dav.files["Docs/Invoices/invoice.pdf"] == b"%PDF one"
    run(mail_attach._handler(_ctx(turn="t5", sess=sess), {**ARGS, "id": "1", "name": "invoice"}))
    assert not ftools.DRAFTS and "Docs/Invoices/invoice (3).pdf" not in dav.files   # never a third copy


def test_missing_folder_is_created_only_after_the_yes(env):
    dav, _, _ = env
    args = {**ARGS, "nextcloud_folder": "Docs/Receipts 2026", "name": "terms"}
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    out = run(mail_attach._handler(_ctx(sess=sess), args))
    assert "NOT DONE YET" in out and "the folder will be created" in out
    assert not [w for w in dav.writes if w[0] == "MKCOL"]
    _confirm(args, sess)
    assert ("MKCOL", "Docs/Receipts 2026") in dav.writes and "Docs/Receipts 2026/terms.txt" in dav.files


def test_name_filter_and_search_only_takes_messages_with_attachments(env):
    out = run(mail_attach._handler(_ctx(), {**ARGS, "name": "pdf,png"}))
    assert "invoice.pdf" in out and "cat.png" in out and "terms.txt" not in out and "No files" not in out


def test_only_own_mailbox_and_own_nextcloud(env):
    out = run(mail_attach._handler(_ctx("cleo"), ARGS))                          # not a mail owner: no such mailbox
    assert "NOT DONE" not in out and not ftools.DRAFTS
    out = run(mail_attach._handler(_ctx(), {**ARGS, "account": "other"}))
    assert "not configured" in out
    out = run(mail_attach._handler(_ctx(), {"account": "work", "nextcloud_folder": ""}))
    assert "Which Nextcloud folder" in out
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")       # a draft of one person is not another's
    run(mail_attach._handler(_ctx(sess=sess), ARGS))
    cid = next(iter(ftools.DRAFTS))
    out = run(mail_attach._handler(_ctx("cleo", "yes", "t2", orchestrator.Session(id="s2", user_id="cleo", token_name="tok")),
                                   {**ARGS, "confirm_id": cid}))
    assert "NOT DONE" not in out and "Saved" not in out


def test_secretary_and_shared_profiles_refused(env):
    c = _ctx("family")
    assert "not available" in run(mail_attach._handler(c, ARGS))
    c = _ctx()
    c.channel = {"role": "couple_group"}
    assert "not available" in run(mail_attach._handler(c, ARGS))


# ── Nextcloud tools ─────────────────────────────────────────────────────────

def test_list_and_read(env):
    dav, _, _ = env
    dav.files["Docs/note.md"] = b"# Plan\nbuy milk"
    out = run(nextcloud._list(_ctx(), {"path": "docs"}))                         # case-insensitive
    assert "[folder] Invoices/" in out and "note.md" in out
    out = run(nextcloud._read(_ctx(), {"path": "Docs/note.md"}))
    assert "buy milk" in out
    assert "does not exist" in run(nextcloud._list(_ctx(), {"path": "Nope"}))
    assert "../" not in run(nextcloud._list(_ctx(), {"path": "../etc"}))


APOS_DIR = "Docs/Affaire L'Essentiel (2026-12)/Pièces envoyées (avril 2025)"
APOS_FILE = "2025-04-07_Capture_L'Essentiel_WC_(publication_du_23_août_2022).png"


def test_list_keeps_apostrophes_and_the_name_round_trips_into_read(env):
    import unicodedata
    dav, _, _ = env
    d = unicodedata.normalize("NFC", APOS_DIR)
    dav.dirs.update({"Docs/Affaire L'Essentiel (2026-12)", d})
    dav.files[d + "/" + unicodedata.normalize("NFC", APOS_FILE)] = b"plain text proof"
    top = run(nextcloud._list(_ctx(), {"path": "Docs"}))
    assert "[folder] Affaire L'Essentiel (2026-12)/" in top
    out = run(nextcloud._list(_ctx(), {"path": "/" + APOS_DIR}))
    assert APOS_FILE in out                                    # verbatim, not «LEssentiel»
    out = run(nextcloud._read(_ctx(), {"path": APOS_DIR + "/" + APOS_FILE}))
    assert "plain text proof" in out and "does not exist" not in out and "not found" not in out.lower()
    assert f"«{APOS_FILE}»" in out
    nfd = unicodedata.normalize("NFD", APOS_DIR + "/" + APOS_FILE)               # accents sent decomposed
    assert "plain text proof" in run(nextcloud._read(_ctx(), {"path": nfd}))
    typo = (APOS_DIR + "/" + APOS_FILE).replace("'", "\u2019")                    # typographic apostrophe
    assert "plain text proof" in run(nextcloud._read(_ctx(), {"path": typo}))


def test_name_label_keeps_punctuation_but_strips_markup_and_bidi():
    from assist.attachment_gate import name_label, _label
    assert name_label("L'Essentiel d\u2019été (1) \"x\".png") == "L'Essentiel d\u2019été (1) \"x\".png"
    assert name_label("a<b>`c`\u202e\x00.txt") == "abc.txt"
    assert _label("L'Essentiel") == "LEssentiel"                                  # the gate's own label is unchanged


def test_read_refuses_nobrain_file_and_folder(env):
    dav, _, _ = env
    dav.files["Docs/secret.txt"] = b"private"
    dav.tags["Docs/secret.txt"] = ["NoBrain"]
    assert "nobrain" in run(nextcloud._read(_ctx(), {"path": "Docs/secret.txt"})).lower() and "private" not in \
        run(nextcloud._read(_ctx(), {"path": "Docs/secret.txt"}))
    dav.files["Docs/Invoices/a.txt"] = b"inherited"
    dav.tags["Docs/Invoices"] = ["nobrain"]
    assert "private" not in run(nextcloud._read(_ctx(), {"path": "Docs/Invoices/a.txt"}))
    assert "inherited" not in run(nextcloud._read(_ctx(), {"path": "Docs/Invoices/a.txt"}))


def _two_step(fn, args, dav, sess=None):
    sess = sess or orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    ftools.DRAFTS.clear()
    first = run(fn(_ctx(sess=sess), args))
    before = list(dav.writes)
    cid = next(iter(ftools.DRAFTS), None)
    return first, before, (lambda: run(fn(_ctx(text="yes", turn="t2", sess=sess), {**args, "confirm_id": cid})))


def test_mkdir_needs_yes(env):
    dav, _, _ = env
    first, before, go = _two_step(nextcloud._mkdir, {"path": "Docs/New"}, dav)
    assert "NOT DONE YET" in first and before == [] and "Docs/New" not in dav.dirs
    assert "Created folder" in go() and "Docs/New" in dav.dirs


def test_write_text_never_overwrites_without_flag_and_yes(env):
    dav, _, _ = env
    dav.files["Docs/a.md"] = b"old"
    first, _b, _go = _two_step(nextcloud._write, {"path": "Docs/a.md", "content": "new"}, dav)
    assert "Not overwritten" in first and dav.files["Docs/a.md"] == b"old" and not ftools.DRAFTS
    first, _b, go = _two_step(nextcloud._write, {"path": "Docs/a.md", "content": "new", "overwrite": True}, dav)
    assert "REPLACE" in first and dav.files["Docs/a.md"] == b"old"
    go()
    assert dav.files["Docs/a.md"] == b"new"
    first, _b, go = _two_step(nextcloud._write, {"path": "Docs/b.md", "content": "hello"}, dav)
    go()
    assert dav.files["Docs/b.md"] == b"hello"
    assert "Only text files" in run(nextcloud._write(_ctx(), {"path": "Docs/x.exe", "content": "x"}))
    assert "does not exist" in run(nextcloud._write(_ctx(), {"path": "Nope/x.md", "content": "x"}))


def test_move_never_replaces_and_delete_needs_yes(env):
    dav, _, _ = env
    dav.files.update({"Docs/a.md": b"A", "Docs/b.md": b"B"})
    first, _b, _go = _two_step(nextcloud._move, {"path": "Docs/a.md", "to": "Docs/b.md"}, dav)
    assert "already exists" in first and dav.files["Docs/b.md"] == b"B"
    first, before, go = _two_step(nextcloud._move, {"path": "Docs/a.md", "to": "Docs/Invoices"}, dav)   # into a folder
    assert before == [] and "Docs/Invoices/a.md" in first
    go()
    assert "Docs/Invoices/a.md" in dav.files and "Docs/a.md" not in dav.files
    first, before, go = _two_step(nextcloud._delete, {"path": "Docs/b.md"}, dav)
    assert "trash" in first and "Docs/b.md" in dav.files and ("DELETE", "Docs/b.md") not in dav.writes
    go()
    assert "Docs/b.md" not in dav.files


def test_nextcloud_tools_refuse_other_profiles_and_unlinked_people(env):
    assert "not available" in run(nextcloud._list(_ctx("family"), {}))
    assert "not linked" in run(nextcloud._list(_ctx("cleo"), {}))                # no account of their own, no fallback


def test_registered_for_the_main_agent_and_the_mail_preset():
    import json
    import os
    from assist.tools import CANONICAL, REGISTRY, packs
    names = nextcloud.NEXTCLOUD_TOOL_NAMES + ["mail_save_attachments"]
    assert all(n in CANONICAL for n in names)
    assert all(n in REGISTRY for n in nextcloud.NEXTCLOUD_TOOL_NAMES)       # mail_* only registers with a himalaya config
    assert all(n in packs.PACKS["filing"].tools for n in nextcloud.NEXTCLOUD_TOOL_NAMES)
    assert "mail_save_attachments" in packs.PACKS["mail"].tools
    preset = json.load(open(os.path.join(os.path.dirname(__file__), "..", "presets", "eri-posta.json")))
    assert "mail_save_attachments*" in preset["tools"]


def test_confirm_with_a_wrong_id_still_finds_the_only_live_request(env):
    dav, _, _ = env
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(mail_attach._handler(_ctx(sess=sess), ARGS))
    out = run(mail_attach._handler(_ctx("erin", "yes", "t2", sess), {**ARGS, "confirm_id": "1a27e0f64bd8f28f"}))
    assert "Saved" in out and dav.files                  # the model passed the mail id: the one live draft is used
    assert ftools.DRAFTS == {}


def test_wrong_id_with_two_live_requests_is_refused(env):
    dav, _, _ = env
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(mail_attach._handler(_ctx(sess=sess), ARGS))
    run(mail_attach._handler(_ctx(turn="t1b", sess=sess), {**ARGS, "since": "2026-11-04"}))
    out = run(mail_attach._handler(_ctx("erin", "yes", "t2", sess), {**ARGS, "confirm_id": "nope"}))
    assert "Unknown or expired" in out and dav.files == {}


def test_read_attachment_returns_text_scans_first_and_saves_nothing(env):
    dav, scanner, store = env
    store["1"] = {"notes.txt": b"coverage: house 300000 EUR", "bad.exe": b"EICAR x"}
    out = run(mail_attach._read_handler(_ctx(text="what does it say?"), {"account": "work", "id": "1"}))
    assert "coverage: house 300000 EUR" in out
    assert "bad.exe" in out and "NOT READ" in out
    assert sorted(n for _o, n in scanner.seen) == ["bad.exe", "notes.txt"]
    assert dav.writes == [] and ftools.DRAFTS == {}


def test_read_attachment_gate_off_reads_nothing(env, monkeypatch):
    monkeypatch.delenv("ATTACH_GATE_URL", raising=False)
    out = run(mail_attach._read_handler(_ctx(), {"account": "work", "id": "1"}))
    assert "not configured" in out
