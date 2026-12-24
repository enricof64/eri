# SPDX-License-Identifier: MPL-2.0
"""`SHARE_PROVIDER=eri`: the assistant's public links made by ERI Share through the Files server.

The Files server is a fake behind httpx.MockTransport. It checks what the real one checks and a naive client gets wrong: the bearer
is the PERSON's Files session, the body is `{space, items: [ids]}` (never bytes), and it never answers a download. Every name is
invented. The external provider's own behaviour is pinned by test_share_links.py, which runs unchanged."""
import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from assist import attachment_gate, http, orchestrator, share_card, share_eri, share_links
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext
from assist.tools import files as ftools
from assist.tools import share as st

FILES = "http://files.example:8795"
SESSION = "files-session-of-erin"


def run(c):
    return asyncio.run(c)


class FakeFiles:
    def __init__(self):
        self.log = []                 # (method, path)
        self.posted = []
        self.deleted = []
        self.shares = []              # what GET /v1/share-links answers
        self.create_status = 201
        self.create_error = None
        self.created = {"id": "AbC123", "url_path": "/files/AbC123", "url": "https://share.example/files/AbC123",
                        "title": "t", "expires": 1, "entries": 2, "bytes": 30, "scan": "clean"}
        self.tree = {   # space -> parent uid -> children
            "family": {"root-f": [{"id": "d-docs", "name": "Docs", "is_dir": True, "size": 0},
                                  {"id": "f-b", "name": "b.txt", "is_dir": False, "size": 7}],
                       "d-docs": [{"id": "f-a", "name": "a.pdf", "is_dir": False, "size": 30}]},
            "erin": {"root-e": [{"id": "f-e", "name": "mine.txt", "is_dir": False, "size": 5}]},
        }

    def handle(self, req):
        u = urlsplit(str(req.url))
        path, m = u.path, req.method
        self.log.append((m, path))
        assert req.headers.get("authorization") == f"Bearer {SESSION}", "the call must carry the person's Files session"
        if path == "/v1/files/spaces":
            return httpx.Response(200, json={"spaces": [
                {"name": "family", "kind": "shared", "scope": "family", "role": "owner", "root": "root-f"},
                {"name": "erin", "kind": "personal", "scope": "erin", "role": "owner", "root": "root-e"},
                {"name": "locked", "kind": "shared", "scope": "x", "role": "folder", "root": None}]})
        if path.startswith("/v1/files/") and path.endswith("/tree"):
            space = path.split("/")[3]
            parent = parse_qs(u.query).get("parent", [""])[0]
            return httpx.Response(200, json={"items": self.tree.get(space, {}).get(parent, []), "next": None})
        if "/content" in path or "/download" in path:
            raise AssertionError("brain-assist must not download any bytes on this path")
        if path == "/v1/share-links" and m == "POST":
            self.posted.append(json.loads(req.content))
            if self.create_error:
                return httpx.Response(self.create_status, json={"error": self.create_error})
            return httpx.Response(201, json={**self.created, "password": "server-never-returns-ours"})
        if path == "/v1/share-links" and m == "GET":
            return httpx.Response(200, json={"shares": self.shares})
        if path.startswith("/v1/share-links/") and m == "DELETE":
            self.deleted.append(path.rsplit("/", 1)[1])
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "x"}})


@pytest.fixture
def world(monkeypatch):
    w = FakeFiles()
    http.reset(httpx.MockTransport(w.handle))
    ftools.DRAFTS.clear()
    share_card.reset()
    monkeypatch.setenv("SHARE_PROVIDER", "eri")
    monkeypatch.setenv("SHARE_FILES_URL", FILES)
    monkeypatch.setenv("SHARE_OWNERS", "erin")
    for k in ("ATTACH_GATE_URL", "ATTACH_GATE_TOKEN", "PINGVIN_URL", "PINGVIN_USER", "MAIL_FILING_FILES_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(share_eri, "session_token", lambda principal: SESSION)
    monkeypatch.setattr(attachment_gate, "scan", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no local scan under eri")))
    st.register_all()
    yield w
    for n in st.SHARE_TOOL_NAMES:
        REGISTRY.pop(n, None)
    ftools.DRAFTS.clear()
    share_card.reset()
    http.reset()


def _ctx(user="erin", text="share them", turn="t1", sess=None, token="tok"):
    p = Principal(user, (user, "family"), token, f"{user}+family")
    sess = sess or orchestrator.Session(id="s1", user_id=user, token_name=token)
    return ToolContext(principal=p, session=sess, user_text=text, turn_id=turn)


def _go(args, sess=None):
    sess = sess or orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    c1 = _ctx(sess=sess)
    out1 = run(st._stage(c1, args))
    cid = next(iter(ftools.DRAFTS)) if ftools.DRAFTS else ""
    out2 = run(st._create(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": cid}))
    return out1, out2, c1


ARGS = {"files": ["family/Docs/a.pdf", "family/b.txt"]}


# ── which provider ──────────────────────────────────────────────────────────

def test_the_provider_is_chosen_by_the_setting(monkeypatch):
    monkeypatch.delenv("SHARE_PROVIDER", raising=False)
    assert share_links.provider() == "external"
    monkeypatch.setenv("SHARE_PROVIDER", "ERI")
    assert share_links.provider() == "eri"
    monkeypatch.setenv("SHARE_PROVIDER", "nonsense")
    assert share_links.provider() == "external"        # a typo never switches the provider


def test_the_tools_are_offered_only_when_the_selected_provider_is_set_up(world, monkeypatch):
    p = Principal("erin", ("erin",), "tok", "erin")
    assert st._offered(p)
    assert not st._offered(Principal("bob", ("bob",), "tok", "bob"))               # not an owner
    monkeypatch.delenv("SHARE_FILES_URL")
    assert not st._offered(p)
    # eri selected: a configured external service alone does not offer them
    monkeypatch.setenv("PINGVIN_URL", "http://share.example:3000")
    monkeypatch.setenv("PINGVIN_USER", "u")
    monkeypatch.setenv("PINGVIN_PASSWORD", "p")
    assert not st._offered(p)
    monkeypatch.setenv("SHARE_PROVIDER", "external")
    assert st._offered(p)                                                           # and with external selected it is, as before


# ── the preview ─────────────────────────────────────────────────────────────

def test_stage_resolves_paths_and_changes_nothing(world):
    c = _ctx()
    out = run(st._stage(c, {**ARGS, "expires_days": 90}))
    assert "NOT DONE YET" in out and "a.pdf" in out and "b.txt" in out
    assert world.posted == [] and not any(m != "GET" for m, _p in world.log)         # nothing created, nothing written
    card = c.confirm
    assert card["kind"] == "share" and card["share"]["expires_days"] == 90 and card["share"]["password"] is True
    assert {f["source"] for f in card["share"]["files"]} == {"eri"}
    d = ftools.DRAFTS[card["id"]]
    assert d.params["space"] == "family" and [i["ref"] for i in d.params["items"]] == ["f-a", "f-b"]
    assert d.files == [] and not any(isinstance(v, bytes) for it in d.params["items"] for v in it.values())


def test_a_folder_is_one_item_and_shown_as_a_folder(world):
    c = _ctx()
    run(st._stage(c, {"files": ["family/Docs"]}))
    assert [f["name"] for f in c.confirm["share"]["files"]] == ["Docs/"]


@pytest.mark.parametrize("args,needle", [
    ({"files": ["family/Docs/a.pdf", "erin/mine.txt"]}, "ONE space"),
    ({"files": ["family/Docs/nope.pdf"]}, "was not found"),
    ({"files": ["locked/x"]}, "not a space you can read"),
    ({"files": ["family"]}, "<space>/<path"),
    ({"nextcloud": ["Docs/a.pdf"]}, "save the file to ERI Files first"),
    ({"attachments": ["all"]}, "save the file to ERI Files first"),
    ({"paperless": ["7"]}, "save the file to ERI Files first"),
    ({"files": ["family/b.txt"], "account": "me"}, "own external account"),
    ({"files": ["family/b.txt"], "expires_days": 91}, "at most 90 days"),
    ({"files": ["family/b.txt"], "expires_days": 0}, "at least 1"),
    ({"files": ["family/b.txt"], "password": "none"}, "has a password"),
    ({"files": ["family/b.txt"], "password": "my-own-secret"}, "Never put a password"),
    ({}, "Nothing to share"),
])
def test_stage_refusals_leave_no_draft(world, args, needle):
    out = run(st._stage(_ctx(), args))
    assert needle in out and "NOT DONE" not in out and not ftools.DRAFTS and world.posted == []


def test_stage_does_not_need_the_local_attachment_gate(world):
    assert not attachment_gate.enabled()
    assert "NOT DONE YET" in run(st._stage(_ctx(), ARGS))


# ── the approval ────────────────────────────────────────────────────────────

def test_approved_share_posts_ids_not_bytes_and_returns_the_link(world):
    out1, out2, _ = _go({**ARGS, "expires_days": 5, "max_views": 3, "title": "Docs for Anna", "password": True})
    (b,) = world.posted
    assert set(b) == {"space", "items", "days", "password", "mode", "max_downloads", "title"}
    assert (b["space"], b["items"], b["days"], b["mode"], b["max_downloads"], b["title"]) == (
        "family", ["f-a", "f-b"], 5, "download", 3, "Docs for Anna")
    assert len(b["password"]) >= share_eri.PW_MIN
    assert "Link created: https://share.example/files/AbC123" in out2 and b["password"] in out2
    assert not any("download" in p or "content" in p for _m, p in world.log)


def test_unticked_files_are_not_published(world):
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(st._stage(_ctx(sess=sess), ARGS))
    d = next(iter(ftools.DRAFTS.values()))
    share_card.set_selection(d, [1])
    out = run(st._create(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": d.id}))
    assert world.posted[0]["items"] == ["f-b"] and "Link created" in out


def test_the_password_and_link_go_to_the_card_not_to_the_model(world, monkeypatch):
    async def card(ctx, kind, ref):
        return {"id": "card1", "kind": kind}
    monkeypatch.setattr(st, "_card", card)
    monkeypatch.setattr(st, "_cards", lambda ctx: True)
    out1, out2, _ = _go(ARGS)
    pw = world.posted[0]["password"]
    assert pw not in out2 and "share.example" not in out2 and "Do NOT repeat the link" in out2
    rv = share_card._take_reveal("card1", "erin")
    assert rv["link"] == "https://share.example/files/AbC123" and rv["password"] == pw


def test_without_a_public_address_the_path_is_given_and_says_so(world):
    world.created = {**world.created, "url": None, "share_base": None}
    out = _go(ARGS)[1]
    assert "/files/AbC123" in out and "ERI_FILES_SHARE_PUBLIC_URL" in out


def test_an_unscanned_link_is_called_out(world):
    world.created = {**world.created, "scan": "unscanned"}
    assert "NOT scanned" in _go(ARGS)[1]


@pytest.mark.parametrize("status,code,needle", [
    (503, "scan_unavailable", "virus scan is not available"),
    (422, "unscanned", "too big to be scanned"),
    (422, "blocked", "refused a file"),
    (409, "quota", "limit on active links"),
    (413, "too_large", "bigger than the limit"),
    (413, "too_many_files", "too many files"),
    (422, "bad_name", "cannot be shared"),
    (507, "no_space", "free space"),
    (403, "forbidden", "owner of the space"),
    (404, "not_found", "not turned on"),
    (409, "changed", "try again"),
])
def test_server_refusals_become_fixed_texts_and_echo_no_names(world, status, code, needle):
    world.create_status, world.create_error = status, {"code": code, "message": "the scan refused `SECRET-NAME.pdf`"}
    out = _go(ARGS)[1]
    assert out.startswith("Nothing was shared") and needle in out and "SECRET-NAME" not in out


def test_a_bad_request_keeps_the_servers_limit_sentence(world):
    world.create_status, world.create_error = 400, {"code": "bad_request", "message": "days must be 1 to 10"}
    assert "days must be 1 to 10" in _go(ARGS)[1]


def test_create_needs_a_staged_confirm_id(world):
    assert "Use share_stage first" in run(st._create(_ctx(), {}))
    assert world.posted == []


def test_a_typed_password_needs_twelve_characters(world, monkeypatch):
    run(st._stage(_ctx(), ARGS))
    d = next(iter(ftools.DRAFTS.values()))
    from assist.errors import ApiError
    with pytest.raises(ApiError):
        share_card.set_password("erin", d.id, {"password": "short-one"})
    assert share_card.set_password("erin", d.id, {"password": "a-long-enough-pw"}) == "stored"
    run(st._create(_ctx(text="yes", turn="t2"), {"confirm_id": d.id}))
    assert world.posted[0]["password"] == "a-long-enough-pw"


# ── list and revoke ─────────────────────────────────────────────────────────

def _row(i, mine=True, state="active", title="T"):
    return {"id": i, "mine": mine, "state": state, "title": title, "entries": 2, "expires": 4_102_444_800,
            "url": f"https://share.example/files/{i}", "max_downloads": None}


def test_list_shows_only_my_active_links(world):
    world.shares = [_row("mine1"), _row("theirs", mine=False), _row("old", state="expired"), _row("gone", state="revoked")]
    out = run(st._list(_ctx(), {}))
    assert "mine1" in out and "theirs" not in out and "old" not in out and "gone" not in out and "1 active" in out
    world.shares = []
    assert "No active share links" in run(st._list(_ctx(), {}))


def test_revoke_is_two_step_and_only_for_my_own_links(world):
    world.shares = [_row("mine1"), _row("theirs", mine=False)]
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    assert "not among your active links" in run(st._revoke(_ctx(sess=sess), {"link": "https://share.example/files/theirs"}))
    assert world.deleted == [] and not ftools.DRAFTS
    out = run(st._revoke(_ctx(sess=sess), {"link": "https://share.example/files/mine1"}))
    assert "NOT DONE YET" in out and world.deleted == []                              # the first call changes nothing
    cid = next(iter(ftools.DRAFTS))
    out = run(st._revoke(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": cid}))
    assert "Link revoked" in out and world.deleted == ["mine1"]


def test_revoke_checks_ownership_again_at_the_moment_of_the_action(world):
    world.shares = [_row("mine1")]
    sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
    run(st._revoke(_ctx(sess=sess), {"id": "mine1"}))
    cid = next(iter(ftools.DRAFTS))
    world.shares = [_row("mine1", mine=False)]          # the space changed hands in between
    out = run(st._revoke(_ctx(text="yes", turn="t2", sess=sess), {"confirm_id": cid}))
    assert "not among your active links" in out and world.deleted == []


def test_the_preview_card_never_fetches_an_eri_item(world):
    run(st._stage(_ctx(), ARGS))
    d = next(iter(ftools.DRAFTS.values()))
    assert run(share_card._original(d, d.params["items"][0])) is None


# ── the real session, signed with the broker key, as the Files server verifies it ───────

def test_a_tool_turn_gets_a_real_files_session_for_the_person(tmp_path, monkeypatch):
    import base64
    import time
    from assist.mcp_client import broker
    from brain_core import files_session as spec
    monkeypatch.setenv("MCP_BROKER_KEY_FILE", str(tmp_path / "k.pem"))
    broker.reset()
    try:
        p = Principal("erin", ("erin", "family"), "tok", "erin+family")
        real = share_eri.__dict__["session_token"]            # the function itself, not the fixture's stand-in
        tok = real(p)
        jw = broker.jwks()["keys"][0]
        keys = {jw["kid"]: base64.urlsafe_b64decode(jw["x"] + "=" * (-len(jw["x"]) % 4))}
        c = spec.verify(tok, keys=keys, now=time.time())      # the reference verifier the Files server is held to
        assert c["sub"] == "erin" and c["aud"] == "eri-files" and "erin" in c["wr"]
        # a space-bound or service principal gets nothing: the tool says so instead of publishing
        with pytest.raises(share_eri.ShareError):
            real(Principal("svc", (), "tok", "", unrestricted=True))
    finally:
        broker.reset()
