# SPDX-License-Identifier: AGPL-3.0-only
"""Project folders, second round (SPEC §21.9, §21.10).

- Nextcloud files prefer the text the Second Brain already indexed (OCR of
  scans included) when it is current; `list` flags indexed / stale / not
  indexed.
- The `local` provider: read-only server folders for their allowed owner,
  confined with realpath, secrets never returned, tokens redacted.

Fictional users (`alice`, `bob`, shared `team`), a fake WebDAV, a fake RAG and
a temporary directory; no network.
"""
import hashlib
import os

import pytest

from conftest import bearer
from test_project_folders import A, B, FOLDER, conversation, project, turn
from test_project_folders import env as _base_env  # noqa: F401  (fixture, by this name)

from assist import project_folders as pf
from assist import project_local as local

SCAN = "Work/Client Città/scan.pdf"
# Fake secrets, assembled at run time so that secret scanners do not flag the
# test source itself.
FAKE_VALUE = "abcd1234" + "efgh5678ijkl"
PEM_BEGIN = "-----BEGIN " + "{} PRIVATE KEY-----"
NOTES = "Work/Client Città/notes.md"


@pytest.fixture
def env(request):
    return request.getfixturevalue("_base_env")


def _md5_text(raw: bytes) -> str:
    return hashlib.md5(raw.decode(errors="ignore").encode()).hexdigest()


def _index(rag, dav, rel, *, chunks, content_hash=None, indexed_at="2026-10-06T08:00:00+00:00",
           user="alice"):
    doc_id = dav.href(rel, False)
    rag.sources.setdefault(user, []).append({
        "doc_id": doc_id, "source": "nextcloud", "title": rel.rsplit("/", 1)[-1],
        "content_hash": content_hash if content_hash is not None else _md5_text(dav.files[rel]),
        "indexed_at": indexed_at})
    rag.docs[(user, doc_id)] = chunks
    return doc_id


def _tool_results(fake):
    return [m["content"] for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"]


# ── chunks back into a document ─────────────────────────────────────────────

def test_join_chunks_writes_the_overlap_once():
    a = "First paragraph of the scanned letter. " * 3 + "The amount due is 1200 euro."
    b = "The amount due is 1200 euro. Payment within thirty days of the date."
    assert pf.join_chunks([a, b]) == a + " Payment within thirty days of the date."
    # no overlap (a part boundary): joined with a newline
    assert pf.join_chunks(["part one text here", "part two text here"]) == (
        "part one text here\npart two text here")
    assert pf.join_chunks([]) == ""


def test_ingest_hash_matches_mem0_ingest():
    raw = "caffè".encode("latin-1")             # not valid UTF-8: ignored bytes
    assert pf.ingest_hash("a.pdf", raw) == hashlib.md5(raw.decode(errors="ignore").encode()).hexdigest()
    assert pf.ingest_hash("a.mp3", raw) == hashlib.md5(raw).hexdigest()


# ── RAG text first ──────────────────────────────────────────────────────────

def test_read_of_a_scan_uses_the_indexed_ocr_text(client, env):
    fake, dav, rag = env
    _index(rag, dav, SCAN, chunks=["Invoice 42 from the client. Amount due: 1200 euro.",
                                   "Amount due: 1200 euro. Payment within 30 days."])
    pr = project(client, [FOLDER])
    cid = conversation(client, pr["id"])
    d = turn(client, fake, "read the scan", cid, tool_calls=[
        ("project_files", {"action": "read", "path": "scan.pdf"})], reply="Done.")
    out = _tool_results(fake)[0]
    assert "indice di ERI Brain" in out and "indicizzato il 2026-10-06" in out
    assert "Invoice 42" in out and out.count("Amount due: 1200 euro.") == 1
    assert [c["path"] for c in d["citations"]] == [FOLDER + "/scan.pdf"]
    # looked up by the exact doc id, under the owner the ingest gives the file
    assert rag.lists[-1]["doc_id_prefix"] == dav.href(SCAN, False)
    assert rag.lists[-1]["user_id"] == "alice"


def test_stale_index_falls_back_to_the_live_text(client, env):
    fake, dav, rag = env
    _index(rag, dav, NOTES, chunks=["An OLD version of the notes, indexed long ago."],
           content_hash="0" * 32)
    pr = project(client, [FOLDER])
    cid = conversation(client, pr["id"])
    turn(client, fake, "read the notes", cid, tool_calls=[
        ("project_files", {"action": "read", "path": "notes.md"})], reply="Done.")
    out = _tool_results(fake)[0]
    assert "kickoff" in out and "OLD version" not in out
    assert "estratto ora" in out and "indice è vecchio" in out


def test_stale_scan_still_gets_the_old_ocr_text_with_a_warning(client, env):
    fake, dav, rag = env
    _index(rag, dav, SCAN, chunks=["Invoice 41, the previous version of the scan."],
           content_hash="0" * 32)
    pr = project(client, [FOLDER])
    cid = conversation(client, pr["id"])
    turn(client, fake, "read the scan", cid, tool_calls=[
        ("project_files", {"action": "read", "path": "scan.pdf"})], reply="Done.")
    out = _tool_results(fake)[0]
    assert "Invoice 41" in out and "ATTENZIONE" in out


def test_listing_flags_indexed_stale_and_not_indexed(client, env):
    fake, dav, rag = env
    _index(rag, dav, NOTES, chunks=["x"], indexed_at="2026-10-06T08:00:00+00:00")
    # the fake WebDAV says every file was modified on 2026-10-05 10:00 GMT
    _index(rag, dav, SCAN, chunks=["x"], indexed_at="2026-10-01T08:00:00+00:00")
    # outside the folder: an older RAG that ignores the prefix returns it, it must not match
    _index(rag, dav, "Personal/diary.txt", chunks=["x"])
    rag.ignore_prefix = True
    pr = project(client, [FOLDER])
    d = client.get(f"/v1/history/projects/{pr['id']}/files", headers=A).json()
    st = {e["name"]: e.get("index", {}).get("status") for e in d["entries"]}
    assert st["notes.md"] == "indexed" and st["scan.pdf"] == "stale"
    assert st["page.html"] == "not_indexed" and st["Sub"] is None
    notes = next(e for e in d["entries"] if e["name"] == "notes.md")
    assert notes["index"]["indexed_at"].startswith("2026-10-06")
    assert rag.lists[-1]["doc_id_prefix"] == dav.href("Work/Client Città", True)
    cid = conversation(client, pr["id"])
    turn(client, fake, "list", cid, tool_calls=[("project_files", {"action": "list"})],
         reply="Done.")
    out = _tool_results(fake)[0]
    assert "notes.md" in out and "; indicizzato)" in out and "non indicizzato" in out
    assert "modificato dopo l'indicizzazione" in out


def test_preview_prefers_the_indexed_text(client, env):
    fake, dav, rag = env
    _index(rag, dav, SCAN, chunks=["OCR text of the scanned page."])
    pr = project(client, [FOLDER])
    d = client.get(f"/v1/history/projects/{pr['id']}/files/preview",
                   params={"path": FOLDER + "/scan.pdf"}, headers=A).json()
    assert d["text_source"] == "rag" and d["text"] == "OCR text of the scanned page."
    assert d["index"]["status"] == "indexed" and d["provider"] == "nextcloud"


def test_rag_down_means_live_extraction(client, env):
    fake, dav, rag = env
    import httpx
    fake.routes["GET rag/v1/sources"] = lambda r: httpx.Response(503)
    pr = project(client, [FOLDER])
    d = client.get(f"/v1/history/projects/{pr['id']}/files/preview",
                   params={"path": FOLDER + "/notes.md"}, headers=A).json()
    assert d["text_source"] == "live" and "kickoff" in d["text"]
    assert d["index"] == {"status": "not_indexed"}


# ── the local provider ──────────────────────────────────────────────────────

@pytest.fixture
def tree(tmp_path, monkeypatch):
    root = tmp_path / "srv"
    repo = root / "demo-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text(
        "API_TOKEN = '" + FAKE_VALUE + "'\n"
        "token = get_token()\n"
        "GH = 'ghp_" + "a" * 36 + "'\n"
        "def kickoff():\n    return 'kickoff on Monday'\n")
    (repo / "README.md").write_text("# Demo repo\nThe kickoff module.\n")
    (repo / ".env").write_text("SECRET=supersecretvalue123\n")
    (repo / ".env.example").write_text("SECRET=\n")
    (repo / "id_rsa").write_text(PEM_BEGIN.format("OPENSSH") + "\nxx\n")
    (repo / "server.pem").write_text("pem")
    (repo / "credentials.json").write_text("{}")
    (repo / "secrets").mkdir()
    (repo / "secrets" / "db.txt").write_text("kickoff password in a secret dir")
    (repo / "node_modules" / "lib").mkdir(parents=True)
    (repo / "node_modules" / "lib" / "x.js").write_text("kickoff in a dependency")
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text("[remote] kickoff")
    (repo / "sub-worktree").mkdir()
    (repo / "sub-worktree" / ".git").write_text("gitdir: /elsewhere\n")
    (repo / "blob.bin").write_bytes(b"kickoff\x00\x01\x02" * 10)
    (repo / "big.txt").write_text("kickoff " * 300_000)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("kickoff outside the root")
    os.symlink(outside, repo / "escape")
    os.symlink(outside / "private.txt", repo / "escape.txt")
    os.symlink(repo / ".env", repo / "innocent.txt")
    os.symlink(repo / "src", repo / "src-link")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_ROOTS", f"code={root}")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_USERS", "alice")
    return root


def test_roots_and_allowed(tree, monkeypatch):
    assert local.roots() == {"code": os.path.realpath(tree)}
    assert local.allowed("alice", "alice")
    assert not local.allowed("alice", "bob") and not local.allowed("team", "alice")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_ROOTS", "bad name=/x;ok=/does/not/exist")
    assert local.roots() == {} and not local.allowed("alice", "alice")


def test_listing_hides_secrets_vcs_deps_and_escapes(tree):
    names = {e.name for e in local.children("/code/demo-repo")}
    assert names == {"src", "src-link", "sub-worktree", "README.md", "blob.bin", "big.txt"}
    assert local.children("/code/demo-repo/sub-worktree") == []     # a worktree's .git FILE
    assert [e.name for e in local.children("/")] == ["code"]


@pytest.mark.parametrize("bad", [
    "/code/demo-repo/.env", "/code/demo-repo/.env.example", "/code/demo-repo/id_rsa",
    "/code/demo-repo/server.pem", "/code/demo-repo/credentials.json",
    "/code/demo-repo/secrets/db.txt", "/code/demo-repo/.git/config",
    "/code/demo-repo/node_modules/lib/x.js", "/code/demo-repo/escape/private.txt",
    "/code/demo-repo/escape.txt", "/code/demo-repo/innocent.txt", "/code/../outside/private.txt",
    "/nope/x", "/code/demo-repo/missing.txt"])
def test_resolve_refuses(tree, bad):
    with pytest.raises(local.LocalError):
        local.resolve(bad)


def test_symlink_inside_the_root_is_fine(tree):
    e, text = local.text_of("/code/demo-repo/src-link/app.py")
    assert "kickoff" in text


def test_text_is_redacted_and_binaries_and_big_files_are_not_read(tree):
    _e, text = local.text_of("/code/demo-repo/src/app.py")
    assert FAKE_VALUE not in text and "API_TOKEN = '[REDACTED]'" in text
    assert "token = get_token()" in text            # code, not a secret
    assert "ghp_" not in text
    assert local.text_of("/code/demo-repo/blob.bin")[1] is None
    assert local.text_of("/code/demo-repo/big.txt")[1] is None


def test_redact_shapes():
    s = local.redact("password: hunter2hunter2\nkey=sk-" + "x" * 30 + "\nx = 'short'\n"
                     + PEM_BEGIN.format("RSA") + "\nabc\n-----END RSA PRIVATE KEY-----")
    assert "hunter2hunter2" not in s and "sk-xxx" not in s and "x = 'short'" in s
    assert "BEGIN RSA" not in s


def test_grep_is_bounded_and_skips_what_it_must(tree, monkeypatch):
    hits, cut = local.grep(["/code/demo-repo"], "KICKOFF")
    paths = {p for p, _n, _s in hits}
    assert paths == {"/code/demo-repo/README.md", "/code/demo-repo/src/app.py",
                     "/code/demo-repo/src-link/app.py"}
    assert not cut
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_GREP_MATCHES", "1")
    hits, cut = local.grep(["/code/demo-repo"], "kickoff")
    assert len(hits) == 1 and cut
    assert local.grep(["/code/demo-repo"], "k") == ([], False)


def test_search_dirs(tree):
    assert local.search_dirs("/", "DEMO") == [{"name": "demo-repo", "path": "/code/demo-repo"}]
    assert {f["path"] for f in local.search_dirs("/code", "src")} == {
        "/code/demo-repo/src", "/code/demo-repo/src-link"}
    assert local.search_dirs("/code", "node") == []


# ── local provider through the API and the tool ─────────────────────────────

def test_picker_offers_server_folders_to_their_owner_only(client, env, tree):
    d = client.get("/v1/history/folders", headers=A).json()
    assert {p["id"] for p in d["providers"]} == {"nextcloud", "local"}
    d = client.get("/v1/history/folders", params={"provider": "local"}, headers=A).json()
    assert d["configured"] is True and d["folders"] == [{"name": "code", "path": "/code"}]
    d = client.get("/v1/history/folders", params={"provider": "local", "path": "/code"},
                   headers=A).json()
    assert d["folders"] == [{"name": "demo-repo", "path": "/code/demo-repo"}]
    d = client.get("/v1/history/folders", params={"provider": "local", "q": "repo"},
                   headers=A).json()
    assert [f["path"] for f in d["folders"]] == ["/code/demo-repo"]
    # bob, and the shared account even for alice: nothing
    for h, owner in ((B, None), (A, "team")):
        params = {"provider": "local", **({"owner": owner} if owner else {})}
        d = client.get("/v1/history/folders", params=params, headers=h).json()
        assert d["configured"] is False and d["folders"] == []
        assert [p["id"] for p in d["providers"]] == ["nextcloud"]
    r = client.get("/v1/history/folders", params={"provider": "local", "path": "/code/../x"},
                   headers=A)
    assert r.status_code == 422


def test_only_the_allowed_owner_can_link_server_folders(client, env, tree):
    lf = {"provider": "local", "path": "/code/demo-repo"}
    pr = project(client, [lf])
    assert pr["knowledge_folders"] == [lf]
    r = client.post("/v1/history/projects", json={"name": "x", "knowledge_folders": [lf]}, headers=B)
    assert r.status_code == 403 and r.json()["error"]["code"] == "projects.provider_denied"
    r = client.post("/v1/history/projects", json={"name": "x", "owner": "team",
                                                  "knowledge_folders": [lf]}, headers=A)
    assert r.status_code == 403
    r = client.post("/v1/history/projects", json={"name": "x", "knowledge_folders": [
        {"provider": "local", "path": "/unknown/x"}]}, headers=A)
    assert r.status_code == 422


def test_server_folder_files_preview_and_raw(client, env, tree):
    pr = project(client, [FOLDER, {"provider": "local", "path": "/code/demo-repo"}])
    d = client.get(f"/v1/history/projects/{pr['id']}/files", params={"folder": 1},
                   headers=A).json()
    assert d["provider"] == "local" and d["path"] == "/code/demo-repo"
    assert {e["name"] for e in d["entries"]} == {"src", "src-link", "sub-worktree", "README.md",
                                                 "blob.bin", "big.txt"}
    d = client.get(f"/v1/history/projects/{pr['id']}/files/preview",
                   params={"path": "/code/demo-repo/src/app.py", "provider": "local"},
                   headers=A).json()
    assert d["kind"] == "text" and "[REDACTED]" in d["text"] and "abcd1234" not in d["text"]
    for bad in ("/code/demo-repo/.env", "/code/demo-repo/escape.txt",
                "/code/demo-repo/innocent.txt"):
        for sub in ("files/preview", "files/raw"):
            r = client.get(f"/v1/history/projects/{pr['id']}/{sub}",
                           params={"path": bad, "provider": "local"}, headers=A)
            assert r.status_code == 404, (sub, bad)
    r = client.get(f"/v1/history/projects/{pr['id']}/files/raw",
                   params={"path": "/code/demo-repo/README.md", "provider": "local"}, headers=A)
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")
    r = client.get(f"/v1/history/projects/{pr['id']}/files",
                   params={"folder": 1, "path": "/code"}, headers=A)
    assert r.status_code == 404


def test_server_folders_disappear_when_the_owner_is_no_longer_allowed(client, env, tree,
                                                                       monkeypatch):
    fake, dav, rag = env
    pr = project(client, [{"provider": "local", "path": "/code/demo-repo"}])
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_USERS", "bob")
    r = client.get(f"/v1/history/projects/{pr['id']}/files", params={"folder": 0}, headers=A)
    assert r.status_code == 404 and r.json()["error"]["code"] == "projects.provider_unavailable"
    cid = conversation(client, pr["id"])
    turn(client, fake, "hello", cid)
    tools = [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]]
    assert "project_files" not in tools


def test_tool_on_a_server_folder(client, env, tree):
    fake, dav, rag = env
    pr = project(client, [{"provider": "local", "path": "/code/demo-repo"}])
    cid = conversation(client, pr["id"])
    d = turn(client, fake, "look at the repo", cid, tool_calls=[
        ("project_files", {"action": "list"}),
        ("project_files", {"action": "read", "path": "src/app.py"}),
        ("project_files", {"action": "search", "query": "kickoff"}),
        ("project_files", {"action": "read", "path": ".env"}),
        ("project_files", {"action": "read", "path": "/code/demo-repo/escape/private.txt"}),
        ("project_files", {"action": "read", "path": "/code/other"}),
    ], reply="Done.")
    out = _tool_results(fake)
    assert "README.md" in out[0] and ".env" not in out[0] and "node_modules" not in out[0]
    assert "kickoff" in out[1] and "[REDACTED]" in out[1] and "file del server" in out[1]
    assert "README.md:2" in out[2] and "src/app.py:5" in out[2] and "secrets" not in out[2]
    assert "non trovato" in out[3] and "supersecret" not in out[3]
    assert "non trovato" in out[4] and "outside the root" not in out[4]
    assert "Path outside" in out[5]
    assert d["citations"] == [{"title": "app.py", "path": "/code/demo-repo/src/app.py",
                               "provider": "local"}]
    user_msg = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert "server folder(s) /code/demo-repo" in user_msg and rag.searches == []


def test_answers_and_uploads_never_go_to_a_server_folder(client, env, tree):
    fake, dav, rag = env
    pr = project(client, [{"provider": "local", "path": "/code/demo-repo"}])
    cid = conversation(client, pr["id"])
    d = turn(client, fake, "summarise", cid, reply="## Summary")
    r = client.post(f"/v1/history/conversations/{cid}/messages/{d['message_id']}/save-to-project",
                    json={}, headers=A)
    assert r.status_code == 409
    r = client.post(f"/v1/history/projects/{pr['id']}/reindex", headers=A)
    assert r.status_code == 409
    # mixed project: the answer goes to the Nextcloud folder even if it is second
    pr2 = project(client, [{"provider": "local", "path": "/code/demo-repo"}, FOLDER])
    cid2 = conversation(client, pr2["id"])
    d2 = turn(client, fake, "summarise", cid2, reply="## Summary")
    url = f"/v1/history/conversations/{cid2}/messages/{d2['message_id']}/save-to-project"
    r = client.post(url, json={"dry_run": True}, headers=A)
    assert r.status_code == 200 and r.json()["folder"] == FOLDER
    r = client.post(url, json={"dry_run": True, "folder": 0}, headers=A)
    assert r.status_code == 422


def test_bob_cannot_reach_alices_project_folders(client, env, tree):
    pr = project(client, [{"provider": "local", "path": "/code/demo-repo"}])
    r = client.get(f"/v1/history/projects/{pr['id']}/files", headers=bearer("sbmcp_bob"))
    assert r.status_code == 404
