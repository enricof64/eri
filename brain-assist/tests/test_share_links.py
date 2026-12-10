# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §861: external share links (`share_stage`, `share_create`, `share_list`, `share_revoke`).

Pingvin is a fake server behind httpx.MockTransport that enforces what the real v2.1.1 enforces and a naive client
gets wrong: cookie-only auth, exact chunk indexes and sizes, raw octet-stream bodies, `recipients` present,
nothing downloadable before `complete`. Nextcloud is the in-memory WebDAV of test_mail_attach_nextcloud, the gate is a
fake. Every name is invented."""
import asyncio
import json
import math
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from assist import attachment_gate, attachments, authz, brain, docstores, http, orchestrator, share_links
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext
from assist.tools import files as ftools
from assist.tools import share as st

from test_mail_attach_nextcloud import BASE, NC, WebDav

PV = "http://share.example:3000"
CHUNK = 16
TOKEN = "jwt-of-the-service-account"


def run(c):
    return asyncio.run(c)


class FakePingvin:
    def __init__(self):
        self.shares = {}            # id -> {body, files{fid: bytearray}, names, done}
        self.sign_ins = 0
        self.fail_upload_of = ""
        self.expire_token_once = False
        self.totp = False
        self.log = []

    def handle(self, req):
        u = urlsplit(str(req.url))
        path, m = u.path, req.method
        self.log.append((m, path))
        if path == "/api/configs":
            return httpx.Response(200, json=[{"key": "share.chunkSize", "value": str(CHUNK)}, {"key": "x.y", "value": "1"}])
        if path == "/api/auth/signIn":
            self.sign_ins += 1
            b = json.loads(req.content)
            if b.get("username") != "eri_service" or b.get("password") != "service-secret":
                return httpx.Response(401, json={"message": "wrong"})
            if self.totp:
                return httpx.Response(200, json={"loginToken": "x"})
            return httpx.Response(200, json={"accessToken": TOKEN, "refreshToken": "r"})
        cookie = req.headers.get("cookie", "")
        if f"access_token={TOKEN}" not in cookie or self.expire_token_once:
            self.expire_token_once = False
            return httpx.Response(401, json={"message": "Unauthorized"})
        if "authorization" in req.headers:
            raise AssertionError("Pingvin ignores Authorization; the client must not rely on it")
        if path == "/api/shares" and m == "POST":
            b = json.loads(req.content)
            assert "recipients" in b and b["recipients"] == []
            assert 3 <= len(b["id"]) <= 50 and len(b["id"]) >= 16 and 3 <= len(b["name"]) <= 30
            assert b["expiration"].endswith("-days")
            if b.get("security", {}).get("password") is not None:
                assert 3 <= len(b["security"]["password"]) <= 30
            self.shares[b["id"]] = {"body": b, "files": {}, "names": {}, "done": False}
            return httpx.Response(201, json={"id": b["id"]})
        if path == "/api/shares" and m == "GET":
            return httpx.Response(200, json=[{"id": i, "views": 3, "security": {"maxViews": 10}} for i in self.shares])
        parts = path.split("/")
        if len(parts) >= 4 and parts[1] == "api" and parts[2] == "shares":
            sid = parts[3]
            s = self.shares.get(sid)
            if s is None:
                return httpx.Response(404, json={"message": "not found"})
            if len(parts) == 4 and m == "DELETE":
                del self.shares[sid]
                return httpx.Response(204)
            if len(parts) == 5 and parts[4] == "files" and m == "POST":
                assert req.headers["content-type"] == "application/octet-stream"
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                idx, total = int(q["chunkIndex"]), int(q["totalChunks"])
                if self.fail_upload_of and q["name"] == self.fail_upload_of:
                    return httpx.Response(500, json={"message": "disk full"})
                buf = s["files"].setdefault(q["id"], bytearray())
                if idx != math.ceil(len(buf) / CHUNK):
                    return httpx.Response(400, json={"message": "unexpected chunk", "error": "unexpected_chunk_index"})
                if idx < total - 1:
                    assert len(req.content) == CHUNK, "every non-final chunk must be exactly share.chunkSize"
                assert len(req.content) <= CHUNK
                buf.extend(req.content)
                s["names"][q["id"]] = q["name"]
                return httpx.Response(201, json={"id": q["id"]})
            if len(parts) == 5 and parts[4] == "complete" and m == "POST":
                if not s["files"]:
                    return httpx.Response(400, json={"message": "no file"})
                s["done"] = True
                return httpx.Response(202 if len(s["files"]) > 1 else 201, json={"id": sid})
        return httpx.Response(404)


class World:
    def __init__(self):
        self.pv, self.dav = FakePingvin(), WebDav()
        self.paperless = {"7": b"%PDF paperless seven"}
        self.scans = []

    def handle(self, req):
        host = req.url.host
        if host == "share.example":
            return self.pv.handle(req)
        if host == "pl.example":
            p = req.url.path
            if p.startswith("/api/documents/") and p.endswith("/metadata/"):
                n = p.split("/")[3]
                return httpx.Response(200, json={"original_filename": f"scan-{n}.pdf", "original_size": len(self.paperless[n])})
            if p.startswith("/api/documents/") and p.endswith("/download/"):
                return httpx.Response(200, content=self.paperless[p.split("/")[3]])
            return httpx.Response(404)
        return self.dav.handle(req)


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World()
    http.reset(httpx.MockTransport(w.handle))
    docstores.reset_cache()
    share_links.reset()
    ftools.DRAFTS.clear()
    st.register_all()
    pwfile = tmp_path / "pw"
    pwfile.write_text("service-secret\n")
    monkeypatch.setenv("PINGVIN_URL", PV)
    monkeypatch.setenv("PINGVIN_PUBLIC_URL", "https://share.example")
    monkeypatch.setenv("PINGVIN_USER", "eri_service")
    monkeypatch.setenv("PINGVIN_PASSWORD_FILE", str(pwfile))
    monkeypatch.setenv("SHARE_LINKS_STORE", str(tmp_path / "share.sqlite"))
    monkeypatch.setenv("SHARE_OWNERS", "erin")
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example")
    monkeypatch.setenv("ATTACH_GATE_TOKEN", "t")

    async def conf(uid):
        return docstores.NextcloudConf(NC, "alice", "pw") if uid in ("erin", "bob") else None
    monkeypatch.setattr(docstores, "nextcloud_conf", conf)

    async def pconf():
        return docstores.PaperlessConf("http://pl.example", "tok")
    monkeypatch.setattr(docstores, "paperless_conf", pconf)

    async def document(doc_id, user_id, source=None, timeout=15.0):
        if user_id != "erin" or doc_id.split(":")[1] not in w.paperless:
            from assist.errors import ApiError
            raise ApiError(404, "not_found", "no")
        return {"doc_id": doc_id, "source": "paperless", "title": "Seven"}
    monkeypatch.setattr(brain, "document", document)

    def scan(owner, name, data, **kw):
        w.scans.append((owner, name, kw.get("channel")))
        if b"EICAR" in data:
            return attachment_gate.Verdict("rejected", reason="infected")
        return attachment_gate.Verdict("delivered", mode="sandbox")
    monkeypatch.setattr(attachment_gate, "scan", scan)
    w.dav.files["Docs/Invoices/a.pdf"] = b"%PDF a" * 5          # 30 bytes: two chunks of 16
    w.dav.files["Docs/b.txt"] = b"hello b"
    w.dav.files["Docs/bad.txt"] = b"EICAR test"
    yield w
    for n in st.SHARE_TOOL_NAMES:
        REGISTRY.pop(n, None)               # the other suites assert the registry of an installation without Pingvin
    ftools.DRAFTS.clear()
    share_links.reset()
    http.reset()


def _ctx(user="erin", text="share them", turn="t1", sess=None, token="tok", channel=None):
    p = Principal(user, (user, "family"), token, f"{user}+family")
    sess = sess or orchestrator.Session(id="s1", user_id=user, token_name=token)
    return ToolContext(principal=p, session=sess, user_text=text, turn_id=turn, channel=channel or {})


def _att(sess, name="photo.png", data=b"PNGDATA"):
    a = attachments.from_bytes(data, name, "image/png")
    attachments.store(sess, [a])
    return a


def _go(w, args, sess=None, user="erin"):
    """stage in turn 1, approve in turn 2: (stage text, create text, ctx of stage)."""
    sess = sess or orchestrator.Session(id="s1", user_id=user, token_name="tok")
    c1 = _ctx(user, sess=sess)
    out1 = run(st._stage(c1, args))
    cid = next(iter(ftools.DRAFTS)) if ftools.DRAFTS else ""
    out2 = run(st._create(_ctx(user, "yes", "t2", sess), {"confirm_id": cid}))
    return out1, out2, c1


NC_ARGS = {"nextcloud": ["Docs/Invoices/a.pdf", "Docs/b.txt"]}


# ── the preview ─────────────────────────────────────────────────────────────

def test_stage_previews_and_creates_nothing(world):
    c = _ctx()
    out = run(st._stage(c, {**NC_ARGS, "expires_days": 3, "password": True}))
    assert "NOT DONE YET" in out and "a.pdf" in out and "b.txt" in out
    assert world.pv.shares == {} and world.pv.log == [] and world.scans == []     # no call to Pingvin, no scan, no download
    card = c.confirm
    assert card["kind"] == "share" and card["tool"] == "share_stage" and card["id"] in ftools.DRAFTS
    s = card["share"]
    assert s["expires_days"] == 3 and s["password"] is True and s["total"] == 37
    assert [f["name"] for f in s["files"]] == ["a.pdf", "b.txt"] and {f["source"] for f in s["files"]} == {"nextcloud"}
    assert "a.pdf" in card["text"] and "30 B" in card["text"] and "3 day" in card["text"] and "Anyone with the link" in card["text"]
    d = ftools.DRAFTS[card["id"]]
    assert d.tool == "share_create" and d.files == [] and "service-secret" not in json.dumps(d.params, default=str)
    assert not any(isinstance(v, bytes) for it in d.params["items"] for v in it.values())     # references, never bytes


def test_defaults_are_a_week_no_password(world):
    c = _ctx()
    run(st._stage(c, NC_ARGS))
    assert c.confirm["share"]["expires_days"] == 7 and c.confirm["share"]["password"] is False


@pytest.mark.parametrize("days", [0, -1, 31, 3650, "never", "abc"])
def test_no_permanent_or_absurd_expiry(world, days):
    out = run(st._stage(_ctx(), {**NC_ARGS, "expires_days": days}))
    assert "NOT DONE" not in out and not ftools.DRAFTS


def test_restaging_replaces_the_open_draft(world):
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(st._stage(_ctx(sess=sess), NC_ARGS))
    run(st._stage(_ctx(sess=sess, turn="t1b"), {"nextcloud": ["Docs/b.txt"]}))
    assert len(ftools.DRAFTS) == 1


def test_stage_needs_gate_and_pingvin(world, monkeypatch):
    monkeypatch.delenv("ATTACH_GATE_URL")
    assert "gate is not configured" in run(st._stage(_ctx(), NC_ARGS)) and not ftools.DRAFTS
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example")
    monkeypatch.delenv("PINGVIN_URL")
    assert "not set up" in run(st._stage(_ctx(), NC_ARGS)) and not ftools.DRAFTS
    assert not st._offered(Principal("erin", ("erin",), "tok", "erin"))           # the tools are not even offered


# ── the approval ────────────────────────────────────────────────────────────

def test_approved_share_uploads_in_exact_chunks_and_returns_the_link(world):
    _o1, out, _c = _go(world, {**NC_ARGS, "password": True, "expires_days": 2, "max_views": 5})
    assert "Link created: https://share.example/s/" in out and "Password:" in out
    (sid, s), = world.pv.shares.items()
    assert s["done"] and out.count(sid) == 1
    assert s["body"]["expiration"] == "2-days" and s["body"]["security"]["maxViews"] == 5
    assert sorted(bytes(b) for b in s["files"].values()) == sorted([world.dav.files["Docs/Invoices/a.pdf"], world.dav.files["Docs/b.txt"]])
    assert world.pv.sign_ins == 1
    assert all(o == "erin" and ch == "share" for o, _n, ch in world.scans) and len(world.scans) == 2
    pw = out.split("Password: ")[1].split(" ")[0]
    assert pw and pw not in json.dumps(share_links.ledger_active("erin"))        # the password is never stored


def test_token_reuse_and_one_relogin_on_401(world):
    _go(world, {"nextcloud": ["Docs/b.txt"]})
    first = world.pv.sign_ins
    world.pv.expire_token_once = True
    _go(world, {"nextcloud": ["Docs/b.txt"]})
    assert world.pv.sign_ins == first + 1


def test_same_turn_or_non_yes_never_creates(world):
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(st._stage(_ctx(sess=sess), NC_ARGS))
    cid = next(iter(ftools.DRAFTS))
    assert "NEXT message" in run(st._create(_ctx(text="yes", turn="t1", sess=sess), {"confirm_id": cid}))
    assert "not an explicit confirmation" in run(st._create(_ctx(text="what is it?", turn="t2", sess=sess), {"confirm_id": cid}))
    assert "Use share_stage first" in run(st._create(_ctx(), {}))
    assert world.pv.shares == {} and world.pv.log == []


def test_one_blocked_file_aborts_the_whole_share(world):
    _o, out, _c = _go(world, {"nextcloud": ["Docs/b.txt", "Docs/bad.txt"]})
    assert "NOTHING WAS SHARED" in out and "bad.txt" in out and "infected" in out
    assert world.pv.shares == {} and share_links.ledger_active("erin") == []


def test_a_file_changed_since_the_preview_aborts(world):
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(st._stage(_ctx(sess=sess), {"nextcloud": ["Docs/b.txt"]}))
    cid = next(iter(ftools.DRAFTS))
    world.dav.files["Docs/b.txt"] = b"hello b, edited later"
    out = run(st._create(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": cid}))
    assert "changed since the preview" in out and world.pv.shares == {}


def test_nobrain_tag_is_refused_at_stage_and_again_at_create(world):
    world.dav.tags["Docs"] = ["nobrain"]
    out = run(st._stage(_ctx(), {"nextcloud": ["Docs/b.txt"]}))
    assert "nobrain" in out and not ftools.DRAFTS
    world.dav.tags.clear()
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(st._stage(_ctx(sess=sess), {"nextcloud": ["Docs/b.txt"]}))
    cid = next(iter(ftools.DRAFTS))
    world.dav.tags["Docs/b.txt"] = ["nobrain"]                     # tagged between preview and yes
    out = run(st._create(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": cid}))
    assert "nobrain" in out and world.pv.shares == {}


def test_folder_and_missing_file_are_refused(world):
    assert "folder" in run(st._stage(_ctx(), {"nextcloud": ["Docs"]}))
    assert "does not exist" in run(st._stage(_ctx(), {"nextcloud": ["Docs/none.pdf"]}))
    assert not ftools.DRAFTS


def test_chat_attachment_and_paperless_sources(world):
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    _att(sess)
    c = _ctx(sess=sess)
    out = run(st._stage(c, {"attachments": ["all"], "paperless": ["paperless:7"]}))
    assert "photo.png" in out and "scan-7.pdf" in out
    assert {f["source"] for f in c.confirm["share"]["files"]} == {"attachment", "paperless"}
    cid = next(iter(ftools.DRAFTS))
    out = run(st._create(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": cid}))
    (sid, s), = world.pv.shares.items()
    assert sorted(s["names"].values()) == ["photo.png", "scan-7.pdf"] and "Link created" in out


def test_attachment_gone_at_create_aborts(world):
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    _att(sess)
    run(st._stage(_ctx(sess=sess), {"attachments": ["photo.png"]}))
    cid = next(iter(ftools.DRAFTS))
    sess.attachments = []
    out = run(st._create(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": cid}))
    assert "no longer attached" in out and world.pv.shares == {}


def test_paperless_document_the_person_cannot_read_is_refused(world):
    out = run(st._stage(_ctx("erin"), {"paperless": ["9"]}))
    assert "not available" in out and not ftools.DRAFTS


def test_failed_upload_deletes_the_half_share(world):
    world.pv.fail_upload_of = "b.txt"
    _o, out, _c = _go(world, NC_ARGS)
    assert "Nothing was shared" in out and "disk full" in out
    assert world.pv.shares == {}
    assert any(m == "DELETE" for m, _p in world.pv.log) and share_links.ledger_active("erin") == []


def test_totp_service_account_fails_closed(world):
    world.pv.totp = True
    _o, out, _c = _go(world, {"nextcloud": ["Docs/b.txt"]})
    assert "second factor" in out and world.pv.shares == {}


# ── who ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("user,token,channel", [
    ("bob", "tok", {}),                                  # a person who is not in SHARE_OWNERS
    ("family", "tok", {}),
    ("secretary", "tok", {}),
    ("erin", "channel:whatsapp", {}),
    ("erin", "tok", {"role": "group"}),                  # a couple group
])
def test_refused_for_everyone_but_the_owner_in_a_private_conversation(world, user, token, channel):
    c = _ctx(user, token=token, channel=channel)
    assert "not available" in run(st._stage(c, NC_ARGS)) and not ftools.DRAFTS
    assert "not available" in run(st._create(c, {"confirm_id": "x"}))
    assert "not available" in run(st._list(c, {})) and "not available" in run(st._revoke(c, {"link": "abc"}))
    if user not in ("erin",) or token.startswith("channel:"):
        assert not st._offered(Principal(user, (user,), token, user))


def test_default_owner_is_the_installation_owner(world, monkeypatch):
    monkeypatch.delenv("SHARE_OWNERS")
    monkeypatch.setattr(authz, "owners", lambda *a, **k: ("erin",))
    assert st._offered(Principal("erin", ("erin",), "tok", "erin")) and not st._offered(Principal("bob", ("bob",), "tok", "bob"))


# ── list and revoke: one Pingvin account, many people ───────────────────────

def test_list_and_revoke_are_scoped_to_the_creator(world, monkeypatch):
    monkeypatch.setenv("SHARE_OWNERS", "erin,bob")
    _o, out, _c = _go(world, {"nextcloud": ["Docs/b.txt"]}, user="erin")
    sid = next(iter(world.pv.shares))
    link = f"https://share.example/s/{sid}"
    assert sid in out
    # bob sees nothing of erin's, even though Pingvin itself would list it
    assert "No active" in run(st._list(_ctx("bob"), {}))
    assert "not among your active links" in run(st._revoke(_ctx("bob"), {"link": link}))
    assert sid in world.pv.shares and not ftools.DRAFTS
    # erin sees it with its views, and revokes it in two steps
    lst = run(st._list(_ctx("erin"), {}))
    assert link in lst and "3 view(s) of 10" in lst and "b.txt" in lst
    sess = orchestrator.Session(id="s2", user_id="erin", token_name="tok")
    out = run(st._revoke(_ctx(sess=sess), {"link": link}))
    assert "NOT DONE YET" in out and sid in world.pv.shares
    cid = next(iter(ftools.DRAFTS))
    assert "not an explicit" in run(st._revoke(_ctx(text="maybe", turn="t2", sess=sess), {"confirm_id": cid}))
    out = run(st._revoke(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": cid}))
    assert "revoked" in out and world.pv.shares == {} and "No active" in run(st._list(_ctx("erin"), {}))


def test_a_draft_made_by_one_person_cannot_be_confirmed_by_another(world, monkeypatch):
    monkeypatch.setenv("SHARE_OWNERS", "erin,bob")
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(st._stage(_ctx(sess=sess), {"nextcloud": ["Docs/b.txt"]}))
    cid = next(iter(ftools.DRAFTS))
    out = run(st._create(_ctx("bob", "yes", "t2", orchestrator.Session(id="s1", user_id="bob", token_name="tok")), {"confirm_id": cid}))
    assert "expired" in out and world.pv.shares == {}


def test_expired_links_are_not_listed(world, monkeypatch):
    share_links.ledger_add("old-id-0000000000", "erin", 1.0, ["x.txt"], False)
    assert "No active" in run(st._list(_ctx(), {}))


# ── registration ────────────────────────────────────────────────────────────

def test_registrations(world):
    from assist import architect, ephemeral, egress, undo_log
    for n in ("share_create", "share_revoke"):
        assert n in architect.DENY_DEFAULT and n in ephemeral.CONFIRMED_WRITES
    assert {"share_stage", "share_list"} <= egress.PRIVATE_READ_TOOLS
    assert undo_log.REVERSIBILITY["share_create"].inverse == "share_revoke"
    assert undo_log.REVERSIBILITY["share_revoke"].cls == undo_log.IRREVERSIBLE
    assert all(n in REGISTRY for n in st.SHARE_TOOL_NAMES)


def test_a_validation_error_never_echoes_the_request_back():
    r = httpx.Response(400, json={"message": [{"property": "security", "target": {"security": {"password": "hunter2"}}}]})
    assert "hunter2" not in share_links._why(r) and share_links._why(r).startswith("HTTP 400")
    assert share_links._why(httpx.Response(400, json={"message": ["name must be longer"]})) == "HTTP 400: name must be longer"
