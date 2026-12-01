# SPDX-License-Identifier: AGPL-3.0-only
"""Project folders (SPEC §21): projects linked to Nextcloud folders.

Fictional users only: `alice` (person), `bob` (person), `team` (shared account
of both). A fake WebDAV server and a fake RAG; no network.
"""
import json
from urllib.parse import quote, unquote, urlsplit

import httpx
import pytest

from conftest import bearer

from assist import docstores, project_folders as pf
from assist.tools import files as ftools

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


class DAV:
    """WebDAV with sizes and percent-encoded hrefs, like Nextcloud's."""

    def __init__(self, user="alice-nc"):
        self.base = f"/remote.php/dav/files/{user}"
        self.dirs = {"", "Work", "Work/Client Città", "Work/Client Città/Sub", "Personal",
                     "Shared Team", "Shared Team/Budget"}
        self.files = {
            "Work/Client Città/notes.md": b"# Notes\nThe kickoff is on Monday with the client.\n" * 3,
            "Work/Client Città/page.html": b"<html><script>alert(1)</script></html>",
            "Work/Client Città/logo.png": b"\x89PNG\r\n\x1a\n" + b"\0" * 64,
            "Work/Client Città/scan.pdf": b"%PDF-1.4 not really a pdf",
            "Work/Client Città/Sub/deep.txt": b"deep file with enough text to be indexed, really.",
            "Personal/diary.txt": b"private",
            "Shared Team/Budget/plan.txt": b"Budget plan for the team: 1000 per month, shared.",
        }
        self.puts = []
        self.gets = []

    def href(self, rel, is_dir):
        segs = [quote(s) for s in rel.split("/") if s]
        return self.base + ("/" + "/".join(segs) if segs else "") + ("/" if is_dir else "")

    def rel(self, req):
        p = unquote(urlsplit(str(req.url)).path)
        assert p.startswith(self.base), p
        return p[len(self.base):].strip("/")

    def _resp(self, rel, is_dir):
        rt = "<d:resourcetype><d:collection/></d:resourcetype>" if is_dir else "<d:resourcetype/>"
        size = "" if is_dir else f"<d:getcontentlength>{len(self.files[rel])}</d:getcontentlength>"
        return (f"<d:response><d:href>{self.href(rel, is_dir)}</d:href><d:propstat><d:prop>"
                f"{rt}{size}<d:getlastmodified>Mon, 05 Oct 2026 10:00:00 GMT</d:getlastmodified>"
                "</d:prop></d:propstat></d:response>")

    def handle(self, req):
        assert req.headers["authorization"].startswith("Basic ")
        rel = self.rel(req)
        if req.method == "PROPFIND":
            if rel in self.dirs:
                items = [self._resp(rel, True)]
                if req.headers.get("depth") == "1":
                    pre = rel + "/" if rel else ""
                    for d in sorted(self.dirs):
                        if d and d.startswith(pre) and "/" not in d[len(pre):]:
                            items.append(self._resp(d, True))
                    for f in sorted(self.files):
                        if f.startswith(pre) and "/" not in f[len(pre):]:
                            items.append(self._resp(f, False))
            elif rel in self.files:
                items = [self._resp(rel, False)]
            else:
                return httpx.Response(404)
            xml = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">' + "".join(items)
                   + "</d:multistatus>")
            return httpx.Response(207, content=xml.encode())
        if req.method == "GET":
            self.gets.append(rel)
            if rel in self.files:
                return httpx.Response(200, content=self.files[rel])
            return httpx.Response(404)
        if req.method == "PUT":
            self.puts.append(rel)
            if req.headers.get("if-none-match") == "*" and rel in self.files:
                return httpx.Response(412)
            self.files[rel] = req.content
            return httpx.Response(201)
        if req.method == "MKCOL":
            self.dirs.add(rel)
            return httpx.Response(201)
        return httpx.Response(405)


class RAG:
    def __init__(self):
        self.searches = []
        self.results = []
        self.sources = {}          # user -> [{doc_id, content_hash, indexed_at?}]
        self.jobs = []
        self.lists = []
        self.docs = {}             # (user, doc_id) -> [chunk texts]
        self.ignore_prefix = False  # an older RAG without doc_id_prefix

    def search(self, req):
        body = json.loads(req.content)
        self.searches.append(body)
        return httpx.Response(200, json={"results": self.results})

    def list(self, req):
        user = req.url.params.get("user_id")
        self.lists.append(dict(req.url.params))
        pre = req.url.params.get("doc_id_prefix")
        rows = self.sources.get(user, [])
        if pre and not self.ignore_prefix:
            rows = [r for r in rows if r["doc_id"].startswith(pre)]
        return httpx.Response(200, json={"sources": rows})

    def document(self, req):
        key = (req.url.params.get("user_id"), req.url.params.get("doc_id"))
        if key not in self.docs:
            return httpx.Response(404, json={"detail": "Document not found"})
        return httpx.Response(200, json={"doc_id": key[1], "title": "t", "source": "nextcloud",
                                         "chunks": [{"index": i, "text": t}
                                                    for i, t in enumerate(self.docs[key])]})

    def enqueue(self, req):
        self.jobs.append(json.loads(req.content))
        return httpx.Response(200, json={"status": "queued"})


@pytest.fixture
def env(fake, monkeypatch):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["team"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["team"]},
        {"user_id": "team", "display_name": "Team", "kind": "shared"},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "team"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "team"], name="app-bob")
    dav, rag = DAV(), RAG()
    docstores.reset_cache()
    pf.reset_cache()
    ftools.DRAFTS.clear()
    monkeypatch.setenv("PUBLIC_NEXTCLOUD_URL", "https://cloud.example")
    monkeypatch.setenv("NEXTCLOUD_FALLBACK_ROOTS", "team=Shared Team")
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": {
            "alice": {"url": "http://nc", "user": "alice-nc", "password": "pw", "path": "/"}}})
    fake.routes["POST rag/v1/search"] = rag.search
    fake.routes["GET rag/v1/sources"] = rag.list
    fake.routes["GET rag/v1/document"] = rag.document
    fake.routes["POST rag/v1/jobs/ingest"] = rag.enqueue
    orig = fake.handler

    def handler(req):
        if req.url.host == "nc":
            fake.calls.append(req)
            return dav.handle(req)
        return orig(req)
    from assist import http
    http.reset(httpx.MockTransport(handler))
    yield fake, dav, rag
    docstores.reset_cache()
    pf.reset_cache()
    ftools.DRAFTS.clear()


def project(client, folders=None, h=A, **kw):
    body = {"name": "Client project", **kw}
    if folders is not None:
        body["knowledge_folders"] = folders
    r = client.post("/v1/history/projects", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def conversation(client, pid, h=A):
    r = client.post("/v1/history/conversations", json={"project_id": pid}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def turn(client, fake, text, cid, h=A, reply="Ok.", tool_calls=None):
    if tool_calls:
        fake.llm_reply("", tool_calls=tool_calls)
    fake.llm_reply(reply)
    r = client.post("/v1/assist", json={"text": text, "conversation_id": cid}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


FOLDER = "/Work/Client Città"


# ── the field ───────────────────────────────────────────────────────────────

def test_normalize_folders():
    assert pf.normalize_folders(["Work//Client/ "]) == [{"provider": "nextcloud",
                                                         "path": "/Work/Client"}]
    assert pf.normalize_folders([{"path": "/a"}, {"path": "a/"}]) == [
        {"provider": "nextcloud", "path": "/a"}]
    for bad in ([{"path": "/a/../b"}], [{"provider": "dropbox", "path": "/a"}], [{"path": 3}],
                [{"path": "/x\x00"}], "notalist", [{"path": f"/{i}"} for i in range(6)]):
        with pytest.raises(Exception) as e:
            pf.normalize_folders(bad)
        assert getattr(e.value, "code", "") == "projects.folders_invalid"


def test_project_api_stores_and_clears_folders(client, env):
    pr = project(client, [{"provider": "nextcloud", "path": "Work/Client Città"}])
    assert pr["knowledge_folders"] == [{"provider": "nextcloud", "path": FOLDER}]
    r = client.get(f"/v1/history/projects/{pr['id']}", headers=A)
    assert r.json()["knowledge_folders"][0]["path"] == FOLDER
    r = client.patch(f"/v1/history/projects/{pr['id']}", json={"knowledge_folders": []}, headers=A)
    assert r.status_code == 200 and r.json()["knowledge_folders"] == []
    r = client.patch(f"/v1/history/projects/{pr['id']}",
                     json={"knowledge_folders": [{"path": "/../etc"}]}, headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "projects.folders_invalid"
    assert project(client)["knowledge_folders"] == []


# ── folder picker ───────────────────────────────────────────────────────────

def test_picker_browses_directories_only(client, env):
    r = client.get("/v1/history/folders", headers=A)
    d = r.json()
    assert r.status_code == 200 and d["configured"] is True and d["path"] == "/"
    assert [f["name"] for f in d["folders"]] == ["Personal", "Shared Team", "Work"]
    d = client.get("/v1/history/folders", params={"path": "/Work"}, headers=A).json()
    assert d["folders"] == [{"name": "Client Città", "path": FOLDER}]
    assert d["parent"] == "/"
    r = client.get("/v1/history/folders", params={"path": "/Nope"}, headers=A)
    assert r.status_code == 404 and r.json()["error"]["code"] == "folders.not_found"


def test_picker_search_is_case_and_accent_insensitive(client, env):
    d = client.get("/v1/history/folders", params={"q": "CITTA"}, headers=A).json()
    assert [f["path"] for f in d["folders"]] == [FOLDER]
    d = client.get("/v1/history/folders", params={"q": "sub"}, headers=A).json()
    assert [f["path"] for f in d["folders"]] == [FOLDER + "/Sub"]


def test_picker_not_configured_and_scope(client, env):
    d = client.get("/v1/history/folders", headers=B).json()
    assert d["configured"] is False and d["folders"] == []
    r = client.get("/v1/history/folders", params={"owner": "alice"}, headers=B)
    assert r.status_code == 403
    # the shared account works through its fallback root, for every member
    d = client.get("/v1/history/folders", params={"owner": "team"}, headers=B).json()
    assert d["configured"] is True and d["root"] == "/Shared Team"
    assert [f["name"] for f in d["folders"]] == ["Budget"]


# ── files of a project ──────────────────────────────────────────────────────

def test_files_listing_preview_and_confinement(client, env):
    pr = project(client, [FOLDER])
    d = client.get(f"/v1/history/projects/{pr['id']}/files", headers=A).json()
    assert d["path"] == FOLDER and d["configured"] is True
    names = [(e["name"], e["is_dir"]) for e in d["entries"]]
    assert names[0] == ("Sub", True) and ("notes.md", False) in names
    notes = next(e for e in d["entries"] if e["name"] == "notes.md")
    assert notes["size"] > 0 and notes["link"].startswith("https://cloud.example/")
    d = client.get(f"/v1/history/projects/{pr['id']}/files",
                   params={"path": FOLDER + "/Sub"}, headers=A).json()
    assert [e["name"] for e in d["entries"]] == ["deep.txt"]
    for bad in ("/Personal", "/Work", FOLDER + "/../../Personal/diary.txt"):
        r = client.get(f"/v1/history/projects/{pr['id']}/files", params={"path": bad}, headers=A)
        assert r.status_code in (404, 422), bad
    r = client.get(f"/v1/history/projects/{pr['id']}/files/preview",
                   params={"path": "/Personal/diary.txt"}, headers=A)
    assert r.status_code == 404 and r.json()["error"]["code"] == "projects.path_outside"
    d = client.get(f"/v1/history/projects/{pr['id']}/files/preview",
                   params={"path": FOLDER + "/notes.md"}, headers=A).json()
    assert d["kind"] == "text" and "kickoff" in d["text"]
    # another user's project does not exist for them
    r = client.get(f"/v1/history/projects/{pr['id']}/files", headers=B)
    assert r.status_code == 404


def test_raw_download_never_renders_active_content(client, env):
    pr = project(client, [FOLDER])
    r = client.get(f"/v1/history/projects/{pr['id']}/files/raw",
                   params={"path": FOLDER + "/page.html"}, headers=A)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["content-security-policy"] == "sandbox"
    assert r.headers["x-content-type-options"] == "nosniff"
    r = client.get(f"/v1/history/projects/{pr['id']}/files/raw",
                   params={"path": FOLDER + "/logo.png"}, headers=A)
    assert r.headers["content-type"] == "image/png"
    assert r.headers["content-disposition"].startswith("inline")


def test_shared_project_uses_the_fallback_root_for_members(client, env):
    fake, dav, rag = env
    pr = project(client, ["/Budget"], h=B, owner="team")
    d = client.get(f"/v1/history/projects/{pr['id']}/files", headers=A).json()
    assert [e["name"] for e in d["entries"]] == ["plan.txt"]
    assert d["entries"][0]["path"] == "/Budget/plan.txt"


# ── the turn ────────────────────────────────────────────────────────────────

def _hit(dav, rel, text, title=None, user="alice"):
    return {"doc_id": dav.href(rel, False), "source": "nextcloud", "title": title or rel.rsplit("/", 1)[-1],
            "text": text, "user_id": user, "score": 0.8}


def test_turn_retrieval_is_scoped_and_cited(client, env):
    fake, dav, rag = env
    pr = project(client, [FOLDER])
    cid = conversation(client, pr["id"])
    rag.results = [
        _hit(dav, "Work/Client Città/notes.md", "The kickoff is on Monday."),
        _hit(dav, "Personal/diary.txt", "a private line that must not leak"),
    ]
    d = turn(client, fake, "When is the kickoff?", cid, reply="On Monday (notes.md).")
    s = rag.searches[-1]
    prefix = dav.href("Work/Client Città", True)
    assert prefix in s["doc_id_prefixes"] and unquote(prefix) in s["doc_id_prefixes"]
    assert s["source"] == "nextcloud" and set(s["user_ids"]) == {"alice", "team"}
    user_msg = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert "kickoff is on Monday" in user_msg and "private line" not in user_msg
    assert FOLDER in user_msg
    tools = [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]]
    assert tools[-1] == "project_files"
    assert d["citations"] == [{"title": "notes.md", "path": FOLDER + "/notes.md",
                               "provider": "nextcloud",
                               "link": d["citations"][0]["link"]}]
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    assert msgs[-1]["citations"][0]["path"] == FOLDER + "/notes.md"


def test_no_project_tool_outside_projects_with_folders(client, env):
    fake, dav, rag = env
    pr = project(client)
    cid = conversation(client, pr["id"])
    turn(client, fake, "hello", cid)
    tools = [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]]
    assert "project_files" not in tools and rag.searches == []


def test_project_files_tool_lists_and_reads_inside_only(client, env):
    fake, dav, rag = env
    pr = project(client, [FOLDER])
    cid = conversation(client, pr["id"])
    d = turn(client, fake, "what is in the folder?", cid, tool_calls=[
        ("project_files", {"action": "list"}),
        ("project_files", {"action": "read", "path": "notes.md"}),
        ("project_files", {"action": "read", "path": "/Personal/diary.txt"}),
        ("project_files", {"action": "read", "path": "scan.pdf"}),
    ], reply="Done.")
    msgs = fake.llm_requests[-1]["messages"]
    results = [m["content"] for m in msgs if m["role"] == "tool"]
    assert "notes.md" in results[0] and "Sub/" in results[0]
    assert "kickoff" in results[1] and "<dati_esterni fonte=\"file del progetto: notes.md\"" in results[1]
    assert "Path outside" in results[2] and "private" not in results[2]
    assert "nessun testo" in results[3]
    assert "Personal/diary.txt" not in dav.gets
    assert [c["path"] for c in d["citations"]] == [FOLDER + "/notes.md"]


def test_upload_defaults_to_the_project_folder_with_confirmation(client, env):
    fake, dav, rag = env
    pr = project(client, [FOLDER])
    cid = conversation(client, pr["id"])
    fake.llm_reply("", tool_calls=[("nextcloud_upload", {})])
    fake.llm_reply("Confirm?")
    r = client.post("/v1/assist", data={"text": "salvalo", "conversation_id": cid},
                    files=[("file", ("offer.txt", b"offer text", "text/plain"))], headers=A)
    assert r.status_code == 200, r.text
    conf = r.json()["confirm"]
    assert conf["tool"] == "nextcloud_upload" and "Client Città" in conf["text"]
    assert dav.puts == []
    sid = r.json()["session_id"]
    fake.llm_reply("", tool_calls=[("nextcloud_upload", {"confirm_id": conf["id"]})])
    fake.llm_reply("Saved.")
    r = client.post("/v1/assist", json={"text": "sì", "conversation_id": cid, "session_id": sid},
                    headers=A)
    assert r.status_code == 200, r.text
    assert dav.puts == ["Work/Client Città/offer.txt"]


# ── save an answer ──────────────────────────────────────────────────────────

def test_save_answer_dry_run_then_save_never_overwrites(client, env):
    fake, dav, rag = env
    pr = project(client, [FOLDER])
    cid = conversation(client, pr["id"])
    d = turn(client, fake, "summarise", cid, reply="## Summary\nAll good.")
    mid = d["message_id"]
    url = f"/v1/history/conversations/{cid}/messages/{mid}/save-to-project"
    r = client.post(url, json={"dry_run": True, "filename": "notes"}, headers=A)
    assert r.status_code == 200, r.text
    assert r.json() == {"folder": FOLDER, "display": FOLDER, "filename": "notes (2).md",
                        "exists": True}
    assert dav.puts == []
    r = client.post(url, json={"filename": "notes"}, headers=A)
    assert r.status_code == 201 and r.json()["filename"] == "notes (2).md"
    assert dav.files["Work/Client Città/notes (2).md"] == "## Summary\nAll good.".encode()
    assert dav.files["Work/Client Città/notes.md"].startswith(b"# Notes")
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=A).json()["messages"]
    user_mid = next(m["id"] for m in msgs if m["role"] == "user")
    r = client.post(f"/v1/history/conversations/{cid}/messages/{user_mid}/save-to-project",
                    json={}, headers=A)
    assert r.status_code == 422
    r = client.post(url, json={}, headers=B)
    assert r.status_code == 404


def test_save_answer_needs_a_project_with_folders(client, env):
    fake, dav, rag = env
    pr = project(client)
    cid = conversation(client, pr["id"])
    d = turn(client, fake, "hi", cid, reply="Hello.")
    r = client.post(f"/v1/history/conversations/{cid}/messages/{d['message_id']}/save-to-project",
                    json={}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "projects.no_folders"


# ── index refresh ───────────────────────────────────────────────────────────

def test_reindex_queues_new_text_and_skips_the_rest(client, env, monkeypatch):
    fake, dav, rag = env
    import hashlib
    notes = dav.files["Work/Client Città/notes.md"]
    rag.sources["alice"] = [{"doc_id": dav.href("Work/Client Città/notes.md", False),
                             "content_hash": hashlib.md5(notes).hexdigest()}]
    monkeypatch.setenv("NC_USER_RULES", "team=Shared Team")
    pr = project(client, [FOLDER])
    r = client.post(f"/v1/history/projects/{pr['id']}/reindex", headers=A)
    assert r.status_code == 202 and r.json()["status"] == "running"
    import time
    for _ in range(100):
        st = client.get(f"/v1/history/projects/{pr['id']}/reindex", headers=A).json()
        if st["status"] != "running":
            break
        time.sleep(0.02)
    assert st["status"] == "done", st
    assert st["unchanged"] == 1 and st["queued"] == 1
    reasons = {s["name"]: s["reason"] for s in st["skipped"]}
    assert reasons["scan.pdf"] == "no_text" and reasons["logo.png"] == "nightly"
    job = next(j for j in rag.jobs if j["title"] == "deep.txt")
    assert job["doc_id"] == dav.href("Work/Client Città/Sub/deep.txt", False)
    assert job["user_id"] == "alice" and job["source"] == "nextcloud"
    assert job["pipeline_version"] == "v1+quick"
    assert job["content_hash"] == hashlib.md5(dav.files["Work/Client Città/Sub/deep.txt"]).hexdigest()
    r = client.post(f"/v1/history/projects/{pr['id']}/reindex", headers=A)
    assert r.status_code == 429
    assert r.json()["error"]["retry_after"] > 0 and int(r.headers["retry-after"]) > 0


def test_ingest_owner_ignores_folder_rules_on_a_personal_account(monkeypatch):
    monkeypatch.setenv("NC_USER_RULES", "team=Shared Team,Common;bob=Bob")
    monkeypatch.delenv("NC_SHARED_ACCOUNTS", raising=False)
    assert pf.ingest_owner("/remote.php/dav/files/x/Bob/a.txt", "alice") == "alice"


def test_ingest_owner_follows_the_folder_rules(monkeypatch):
    monkeypatch.setenv("NC_USER_RULES", "team=Shared Team,Common;bob=Bob")
    monkeypatch.setenv("NC_SHARED_ACCOUNTS", "alice")
    assert pf.ingest_owner("/remote.php/dav/files/x/shared team/a.txt", "alice") == "team"
    assert pf.ingest_owner("/remote.php/dav/files/x/Work/a.txt", "alice") == "alice"
    assert pf.ingest_owner("/remote.php/dav/files/x/a.txt", "alice") == "alice"


def test_reindex_without_folders_is_a_conflict(client, env):
    pr = project(client)
    r = client.post(f"/v1/history/projects/{pr['id']}/reindex", headers=A)
    assert r.status_code == 409
