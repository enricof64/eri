# SPDX-License-Identifier: MPL-2.0
"""Share an artifact (or another thing) with a link: the sources layer, the REST routes and the assistant tool.

The Files server is a fake behind the same MockTransport as the other backends (routed by host). It checks what a naive client gets wrong:
every call carries the PERSON's Files session, a PUT is `If-None-Match: *` (a clash is 409 and nothing is overwritten), the link is made
on the ids the PUT returned, and no byte is ever read back. Every name is invented."""
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from conftest import bearer

from assist import http, share_eri, share_sources
from assist.artifacts.store import store

FILES = "http://files.example:8795"
SESSION = "files-session-of-erin"
H = bearer("sbmcp_erin")


class FakeFiles:
    def __init__(self):
        self.puts = []                  # (path, bytes)
        self.names = {}                 # path -> id
        self.dirs = {"": "root-e"}      # path -> id
        self.posted = []
        self.deleted = []
        self.shares = []
        self.links_off = False
        self.create_error = None
        self.create_status = 422
        self.mkdirs = []

    def handle(self, req):
        u = urlsplit(str(req.url))
        path, m = u.path, req.method
        assert req.headers.get("authorization") == f"Bearer {SESSION}", "the call must carry the person's Files session"
        if path == "/v1/files/spaces":
            return httpx.Response(200, json={"spaces": [
                {"name": "family", "kind": "shared", "scope": "family", "role": "owner", "root": "root-f"},
                {"name": "erin", "kind": "personal", "scope": "erin", "role": "owner", "root": "root-e"}]})
        if path == "/v1/files/erin/tree":
            parent = parse_qs(u.query).get("parent", [""])[0]
            pp = next((k for k, v in self.dirs.items() if v == parent), None)
            kids = []
            for k, v in self.dirs.items():
                if k and "/".join(k.split("/")[:-1]) == pp:
                    kids.append({"id": v, "name": k.split("/")[-1], "is_dir": True, "size": 0})
            for k, v in self.names.items():
                if "/".join(k.split("/")[:-1]) == pp:
                    kids.append({"id": v, "name": k.split("/")[-1], "is_dir": False, "size": 1})
            return httpx.Response(200, json={"items": kids, "next": None})
        if path == "/v1/files/erin/ops" and m == "POST":
            for o in json.loads(req.content)["ops"]:
                assert o["op"] == "mkdir"
                self.mkdirs.append(o["path"])
                self.dirs[o["path"]] = "dir-%d" % len(self.dirs)
            return httpx.Response(200, json={"results": []})
        if path == "/v1/files/erin/content" and m == "PUT":
            assert req.headers.get("if-none-match") == "*", "a save must never overwrite"
            assert req.headers.get("x-op-id")
            p = parse_qs(u.query)["path"][0]
            if p in self.names:
                return httpx.Response(409, json={"error": {"code": "conflict", "message": "exists"}})
            self.puts.append((p, req.content))
            self.names[p] = "f-%d" % len(self.names)
            return httpx.Response(200, json={"id": self.names[p], "name": p.split("/")[-1], "size": len(req.content)})
        if "/content" in path or "/download" in path:
            raise AssertionError("brain-assist must not read any bytes back")
        if path == "/v1/share-links" and m == "POST":
            self.posted.append(json.loads(req.content))
            if self.create_error:
                return httpx.Response(self.create_status, json={"error": {"code": self.create_error, "message": "x"}})
            sid = "S%d" % len(self.posted)
            self.shares.append({"id": sid, "mine": True, "state": "active", "expires": 9e9, "downloads": 0, "max_downloads": None,
                                "url": f"https://share.example/files/{sid}"})
            return httpx.Response(201, json={"id": sid, "url": f"https://share.example/files/{sid}", "expires": 9e9, "entries": 1,
                                             "bytes": 3, "scan": "clean"})
        if path == "/v1/share-links" and m == "GET":
            if self.links_off:
                return httpx.Response(404, json={"error": {"code": "not_found", "message": "x"}})
            return httpx.Response(200, json={"shares": self.shares})
        if path.startswith("/v1/share-links/") and m == "DELETE":
            sid = path.rsplit("/", 1)[1]
            self.deleted.append(sid)
            self.shares = [s for s in self.shares if s["id"] != sid]
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "x"}})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    w = FakeFiles()

    def route(req):
        return w.handle(req) if req.url.host == "files.example" else fake.handler(req)

    http.reset(httpx.MockTransport(route))
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    monkeypatch.setenv("SHARE_PROVIDER", "eri")
    monkeypatch.setenv("SHARE_FILES_URL", FILES)
    monkeypatch.setenv("SHARE_OWNERS", "erin")
    monkeypatch.setenv("SHARE_SOURCES_STORE", str(tmp_path / "ss.sqlite"))
    monkeypatch.delenv("SHARE_SOURCE_FOLDER", raising=False)
    monkeypatch.delenv("MAIL_FILING_FILES_URL", raising=False)
    monkeypatch.setattr(share_eri, "session_token", lambda principal: SESSION)
    share_sources.reset()
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    yield w
    share_sources.reset()
    http.reset(None)


def make(owner="erin", type_="markdown", title="Trip plan", content="# Plan\nbody", language=None):
    return store().create("conv-1", owner, type_, title, content, language)["id"]


def post(client, aid, **body):
    return client.post(f"/v1/artifacts/{aid}/share-links", json=body, headers=H)


# ── config ──────────────────────────────────────────────────────────────────

def test_config_says_enabled_or_why_not(world, client, monkeypatch):
    r = client.get("/v1/artifact-share/config", headers=H).json()
    assert r["enabled"] and r["folder"] == "Condivisi dalla chat" and r["max_days"] == 90
    assert not client.get("/v1/artifact-share/config", headers=bearer("sbmcp_bob")).json()["enabled"]
    assert client.get("/v1/artifact-share/config", headers=bearer("sbmcp_bob")).json()["reason"] == "not_allowed"
    share_sources.reset()
    world.links_off = True
    r = client.get("/v1/artifact-share/config", headers=H).json()
    assert not r["enabled"] and r["reason"] == "links_off"
    monkeypatch.setenv("SHARE_PROVIDER", "external")
    assert client.get("/v1/artifact-share/config", headers=H).json()["reason"] == "not_configured"


# ── saving and linking ──────────────────────────────────────────────────────

def test_a_document_is_saved_in_files_then_linked(world, client):
    aid = make()
    r = post(client, aid, days=3, max_downloads=5)
    assert r.status_code == 201, r.text
    j = r.json()
    assert j["share"]["url"] == "https://share.example/files/S1" and j["generated"] and len(j["password"]) >= 12
    assert world.mkdirs == ["Condivisi dalla chat"]
    assert [p for p, _ in world.puts] == ["Condivisi dalla chat/trip-plan.md"]
    assert world.puts[0][1] == b"# Plan\nbody"
    body = world.posted[0]
    assert body["space"] == "erin" and body["items"] == ["f-0"] and body["days"] == 3 and body["mode"] == "download"
    assert body["max_downloads"] == 5 and body["password"] == j["password"]
    assert j["saved"] == [{"name": "trip-plan.md", "path": "Condivisi dalla chat/trip-plan.md", "reused": False}]


def test_defaults_and_a_chosen_password(world, client):
    aid = make(type_="code", title="Sorter", content="print(1)", language="python")
    j = post(client, aid, password="a-long-chosen-pass").json()
    assert j["days"] == 7 and not j["generated"] and j["password"] == "a-long-chosen-pass"
    assert world.puts[0][0].endswith("/sorter.py")
    assert post(client, aid, password="short").status_code == 422
    assert post(client, aid, days=91).status_code == 422


def test_never_overwrites_and_the_same_bytes_reuse_the_copy(world, client):
    aid = make()
    post(client, aid)
    r = post(client, aid)                                       # same bytes again: reused, nothing written
    assert len(world.puts) == 1 and r.json()["saved"][0]["reused"] and world.posted[1]["items"] == ["f-0"]
    other = make(title="Trip plan", content="# Different")      # another artifact, same file name: next free name
    r = post(client, other)
    assert [p for p, _ in world.puts][-1] == "Condivisi dalla chat/trip-plan (2).md"
    assert r.json()["saved"][0]["name"] == "trip-plan (2).md"
    again = post(client, other).json()["saved"][0]               # reused: the path is the one that exists, not the plain name
    assert again["reused"] and again["path"] == "Condivisi dalla chat/trip-plan (2).md"


def test_a_copy_deleted_from_files_is_written_again(world, client):
    aid = make()
    post(client, aid)
    world.names.clear()
    r = post(client, aid)
    assert len(world.puts) == 2 and not r.json()["saved"][0]["reused"]


def test_the_chosen_version_is_the_one_saved(world, client):
    aid = make(content="v1 text")
    store().update(aid, "v2 text") if hasattr(store(), "update") else None
    r = post(client, aid, version=1)
    assert r.status_code == 201 and world.puts[0][1] == b"v1 text"
    assert post(client, aid, version=9).status_code == 404


def test_markdown_gets_a_pdf_when_the_converter_exists(world, client, monkeypatch):
    from assist.convert import engine

    async def fake_pdf(html, wait_ms=0):
        return b"%PDF-1.7 fake"

    monkeypatch.setattr(engine, "enabled", lambda: True)
    monkeypatch.setattr(engine, "html_to_pdf", fake_pdf)
    j = post(client, make()).json()
    assert sorted(p for p, _ in world.puts) == ["Condivisi dalla chat/trip-plan.md", "Condivisi dalla chat/trip-plan.pdf"]
    assert len(world.posted[0]["items"]) == 2 and j["extras"] == []


def test_a_failed_pdf_still_shares_the_markdown(world, client, monkeypatch):
    from assist.convert import engine

    async def boom(html, wait_ms=0):
        raise RuntimeError("down")

    monkeypatch.setattr(engine, "enabled", lambda: True)
    monkeypatch.setattr(engine, "html_to_pdf", boom)
    j = post(client, make()).json()
    assert len(world.posted[0]["items"]) == 1 and j["extras"] == ["pdf_unavailable"]


def test_the_folder_is_configurable(world, client, monkeypatch):
    monkeypatch.setenv("SHARE_SOURCE_FOLDER", "Out/Links")
    post(client, make())
    assert world.mkdirs == ["Out", "Out/Links"] and world.puts[0][0] == "Out/Links/trip-plan.md"


# ── who and what ────────────────────────────────────────────────────────────

def test_another_person_cannot_share_or_see_it(world, client):
    aid = make()
    assert post(client, aid).status_code == 201
    assert client.post(f"/v1/artifacts/{aid}/share-links", json={}, headers=bearer("sbmcp_bob")).status_code == 403
    assert client.get(f"/v1/artifacts/{aid}/share-links", headers=bearer("sbmcp_bob")).status_code == 403
    other = make(owner="bob")
    assert post(client, other).status_code == 404            # erin may not read bob's artifact


def test_what_cannot_be_shared(world, client):
    assert post(client, make(type_="ui", content='{"openui":"x"}')).status_code == 422
    assert post(client, make(type_="html", content='<meta name="eri-mail-view" content="1"><p>x')).status_code == 422
    assert not world.puts


def test_html_is_saved_as_a_file_and_the_link_downloads_it(world, client):
    post(client, make(type_="html", title="Landing", content="<h1>x</h1>"))
    assert world.puts[0][0].endswith("/landing.html") and world.posted[0]["mode"] == "download"


# ── Files server errors keep their codes ────────────────────────────────────

@pytest.mark.parametrize("code,status,api", [("scan_unavailable", 503, "share.scan_unavailable"), ("unscanned", 422, "share.unscanned"),
                                             ("blocked", 422, "share.blocked"), ("quota", 409, "share.quota")])
def test_share_errors_have_stable_codes_and_the_file_stays_saved(world, client, code, status, api):
    world.create_error, world.create_status = code, status
    r = post(client, make())
    assert r.status_code == status and r.json()["error"]["code"] == api
    assert "Condivisi dalla chat/trip-plan.md" in r.json()["error"]["message"]      # the saved file is not lost
    assert world.puts


def test_links_off_is_a_clear_error(world, client):
    world.create_error, world.create_status = "not_found", 404
    r = post(client, make())
    assert r.status_code == 409 and r.json()["error"]["code"] == "share.disabled"


# ── list and revoke ─────────────────────────────────────────────────────────

def test_list_and_revoke_only_this_artifacts_links(world, client):
    a, b = make(), make(title="Other", content="# o")
    post(client, a)
    post(client, b)
    links = client.get(f"/v1/artifacts/{a}/share-links", headers=H).json()["links"]
    assert [l["id"] for l in links] == ["S1"] and links[0]["url"].endswith("/S1") and links[0]["names"] == ["trip-plan.md"]
    assert client.delete(f"/v1/artifacts/{a}/share-links/S2", headers=H).status_code == 404     # b's link, not a's
    assert client.delete(f"/v1/artifacts/{a}/share-links/S1", headers=H).status_code == 200
    assert world.deleted == ["S1"]
    assert client.get(f"/v1/artifacts/{a}/share-links", headers=H).json()["links"] == []
    assert [l["id"] for l in client.get(f"/v1/artifacts/{b}/share-links", headers=H).json()["links"]] == ["S2"]


def test_a_link_gone_at_the_files_server_drops_out(world, client):
    a = make()
    post(client, a)
    world.shares.clear()
    assert client.get(f"/v1/artifacts/{a}/share-links", headers=H).json()["links"] == []


# ── the other adapters ──────────────────────────────────────────────────────

def test_brain_document_is_authorised_by_the_brain_and_saved_as_markdown(world, monkeypatch):
    import asyncio
    from assist import brain
    from assist.auth import Principal

    async def doc(doc_id, user_id, source=None, timeout=15.0):
        assert user_id == "erin"
        return {"doc_id": doc_id, "title": "Lease.pdf", "chunks": [{"text": "one"}, {"text": "two"}]}

    monkeypatch.setattr(brain, "document", doc)
    p = Principal("erin", ("erin",), "app-erin", "erin")
    out = asyncio.run(share_sources.materialize_and_share(p, "brain_document", "paperless:42", days=2))
    assert out["saved"][0]["name"] == "Lease.md" and world.puts[0][1].startswith(b"# Lease.pdf\n\none\n\ntwo")
    with pytest.raises(Exception):
        asyncio.run(share_sources.materialize_and_share(p, "brain_document", "x", days=31))     # the policy's own cap is 30


def test_an_unknown_kind_is_refused():
    import asyncio
    from assist.auth import Principal
    with pytest.raises(Exception):
        asyncio.run(share_sources.materialize_and_share(Principal("erin", ("erin",), "t", "erin"), "nonsense", "x"))


# ── the assistant tool: the same operation behind an approval ───────────────

def test_the_tool_stages_without_writing_then_creates_after_a_yes(world, fake):
    import asyncio
    from assist import orchestrator, share_card
    from assist.auth import Principal
    from assist.tools import REGISTRY, ToolContext, share as st, files as ftools
    st.register_all()
    ftools.DRAFTS.clear()
    share_card.reset()
    try:
        aid = make()
        sess = orchestrator.Session(id="s1", user_id="erin", token_name="tok")
        pr = Principal("erin", ("erin",), "tok", "erin")

        def ctx(text, turn):
            return ToolContext(principal=pr, session=sess, user_text=text, turn_id=turn)

        c1 = ctx("share this document with a link", "t1")
        out = asyncio.run(st._stage(c1, {"artifact_id": aid}))
        assert "NOT DONE YET" in out and "Condivisi dalla chat" in out and "trip-plan.md" in out
        assert not world.puts and not world.posted and c1.confirm["tool"] == "share_stage"
        cid = next(iter(ftools.DRAFTS))
        assert "Not done" in asyncio.run(st._create(ctx("yes", "t1"), {"confirm_id": cid}))     # same turn: refused
        assert not world.puts
        done = asyncio.run(st._create(ctx("yes", "t2"), {"confirm_id": cid}))
        assert "Link created" in done and "https://share.example/files/S1" in done
        assert world.puts and world.posted[0]["items"] == ["f-0"] and world.posted[0]["mode"] == "download"
        assert "Password:" in done
    finally:
        for n in st.SHARE_TOOL_NAMES:
            REGISTRY.pop(n, None)
        ftools.DRAFTS.clear()
        share_card.reset()
