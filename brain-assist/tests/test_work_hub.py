# SPDX-License-Identifier: MPL-2.0
"""The project hub and ticket attachments (SPEC §61, design work-phase2 §9).

* only inside the work space the URL names; an unknown project is 404;
* every eri-brain-api call as the PERSON (never the space scope);
* each section fails alone (`partial`, `errors`), the others still answer;
* chats come from the project's chat folder, code only with ERI Code there;
* attachments: the bytes on disk under the space, the type sniffed from the
  bytes, registered in eri-brain-api as the person (a refusal leaves no file),
  served only after eri-brain-api says yes and always as a download, size limit.
Fictional people only (alice, bob)."""
import json

import httpx
import pytest

import spaces_golden as g
from assist import spaces

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
WS2 = "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
PID = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
TID = "tk_01JBBBBBBBBBBBBBBBBBBBBBBB"
BASE = f"mem0/v1/internal/spaces/{WS}"
H = {"Authorization": "Bearer sbmcp_alice", "X-Brain-Space": WS}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _ctx(user):
    if user != "alice":
        return httpx.Response(404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
    return httpx.Response(200, json={
        "personal": False, "role": "owner", "project_scope": "all", "projects": [],
        "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                  "instructions": "", "status": "active"},
        "readable": [SC, AG], "writable": [SC, AG], "code": True, "code_project_ids": []})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    g.setup_world(fake, monkeypatch, tmp_path)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("TICKET_FILES_DIR", str(tmp_path / "files"))
    spaces.reset_cache()
    box = {"calls": [], "atts": {}, "fail": set(), "refuse_att": False}

    def rec(req):
        box["calls"].append((req.method, req.url.path, dict(req.url.params)))
        for k in box["fail"]:
            if k in req.url.path or k == req.url.params.get("kind"):
                return httpx.Response(500, json={"detail": "boom"})
        return None

    def ok(payload):
        def h(req):
            return rec(req) or httpx.Response(200, json=payload(req) if callable(payload) else payload)
        return h

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: _ctx(r.url.params.get("as_user"))
    fake.routes[f"GET {BASE}/projects"] = ok({"projects": [
        {"id": PID, "slug": "acme-care", "key": "ACME", "name": "Acme Care", "status": "active",
         "links": [], "has_repo": False}]})
    fake.routes[f"GET {BASE}/tickets"] = ok({"tickets": [
        {"id": TID, "key": "ACME-1", "title": "Login lento", "status": "todo",
         "status_category": "unstarted", "priority": "high", "assignee": "alice", "trust": "member"},
        {"id": "tk_2", "key": "ACME-2", "title": "PDF", "status": "in_progress",
         "status_category": "started", "priority": "none", "assignee": "bob", "trust": "member"}],
        "next_cursor": None})
    fake.routes[f"GET {BASE}/projects/{PID}/docs"] = ok(lambda r: {
        "docs": [{"id": "pd_1", "key": ("ADR-1" if r.url.params.get("kind") == "decision" else "DOC-1"),
                  "title": "x"}], "can_write": True})
    fake.routes[f"GET {BASE}/projects/{PID}/memories"] = ok({"memories": [{"id": "m1", "memory": "fatto"}]})
    fake.routes[f"GET {BASE}/tickets/feed"] = ok({"events": [{"seq": 1, "kind": "created"},
                                                              {"seq": 2, "kind": "comment"}]})

    def att_post(req):
        r = rec(req)
        if r:
            return r
        if box["refuse_att"]:
            return httpx.Response(403, json={"detail": "no"}, headers={"X-Error-Code": "space.forbidden"})
        body = json.loads(req.content)
        box["atts"][body["id"]] = body
        return httpx.Response(201, json={**body, "ticket_id": TID, "uploaded_by": "alice"})

    def att_get(req):
        rec(req)
        aid = req.url.path.rsplit("/", 1)[-1]
        if aid not in box["atts"]:
            return httpx.Response(404, json={"detail": "x"},
                                  headers={"X-Error-Code": "tickets.attachment_not_found"})
        return httpx.Response(200, json={**box["atts"][aid], "ticket_id": TID})

    def att_del(req):
        rec(req)
        aid = req.url.path.rsplit("/", 1)[-1]
        box["atts"].pop(aid, None)
        return httpx.Response(200, json={"status": "deleted", "id": aid})

    fake.routes[f"POST {BASE}/tickets/ACME-1/attachments"] = att_post
    box["att_get"], box["att_del"] = att_get, att_del
    return box


def _route_att(fake, box, aid):
    fake.routes[f"GET {BASE}/attachments/{aid}"] = box["att_get"]
    fake.routes[f"DELETE {BASE}/attachments/{aid}"] = box["att_del"]


# ── the hub ───────────────────────────────────────────────────────────────────

def test_hub_only_inside_its_space(client, fake, world):
    url = f"/v1/app/spaces/{WS}/projects/{PID}/hub"
    r = client.get(url, headers={"Authorization": "Bearer sbmcp_alice"})          # personal
    assert r.status_code == 404 and r.json()["error"]["code"] == "space.not_found"
    r = client.get(f"/v1/app/spaces/{WS2}/projects/{PID}/hub", headers=H)          # another space
    assert r.status_code == 404
    r = client.get(f"/v1/app/spaces/{WS}/projects/pr_01JZZZZZZZZZZZZZZZZZZZZZZZ/hub", headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "project.not_found"
    r = client.get(url, headers={"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS})
    assert r.status_code == 404                                                  # not a member


def test_hub_sections_as_the_person(client, fake, world):
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/hub", headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["project"]["key"] == "ACME" and d["partial"] is False and d["errors"] == {}
    s = d["sections"]
    assert s["tickets"]["open"] == 2 and s["tickets"]["by_category"] == {"unstarted": 1, "started": 1}
    assert [t["key"] for t in s["tickets"]["assigned_to_me"]] == ["ACME-1"]
    assert s["decisions"]["items"][0]["key"] == "ADR-1" and s["docs"]["items"][0]["key"] == "DOC-1"
    assert s["memory"]["items"][0]["memory"] == "fatto"
    assert [e["seq"] for e in s["activity"]["events"]] == [2, 1]                 # newest first
    assert s["chats"] == {"folder_id": None, "conversations": []}
    assert s["code"] == {"available": False, "eri_code": False, "primary": None, "sessions": [],
                         "forge": {"available": False, "reason": "no_primary"}}    # no repo
    for method, path, params in world["calls"]:
        assert params.get("as_user") == "alice", path
        assert SC not in params.values()
    feed = [c for c in world["calls"] if c[1].endswith("/tickets/feed")][0]
    assert feed[2]["project"] == PID and feed[2]["latest"] == "15"


def test_a_failing_section_does_not_blank_the_page(client, fake, world):
    world["fail"].add("/docs")
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/hub", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["partial"] is True and set(d["errors"]) == {"decisions", "docs"}
    assert "tickets" in d["sections"] and "memory" in d["sections"]


def test_hub_chats_from_the_project_folder(client, fake, world):
    from assist.history import service as hsvc
    folder = hsvc.store().create_project(SC, "Acme Care", space_id=WS, brain_project_id=PID)
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/hub", headers=H)
    assert r.json()["sections"]["chats"]["folder_id"] == folder["id"]


def test_hub_architecture_section_present(client, fake, world, arch):
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/hub", headers=H)
    assert r.status_code == 200, r.text
    d = r.json()
    assert "architecture" in d["sections"]
    a = d["sections"]["architecture"]
    assert "available" in a and "stats" in a
    assert "mermaid" not in a  # never the diagram in the hub


def test_hub_architecture_unavailable_when_no_repo(client, fake, world):
    # Project without repo
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/hub", headers=H)
    d = r.json()
    a = d["sections"]["architecture"]
    assert a["available"] is False and a["reason"] == "no_repo"


# ── attachments ───────────────────────────────────────────────────────────────

def _files(tmp_path):
    d = tmp_path / "files" / WS
    return sorted(x.name for x in d.iterdir()) if d.exists() else []


def test_upload_download_delete(client, fake, world, tmp_path):
    r = client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/attachments", headers=H,
                    files={"file": ("shot.png", PNG, "application/octet-stream")})
    assert r.status_code == 201, r.text
    meta = r.json()
    aid = meta["id"]
    assert aid.startswith("ta_") and meta["mime"] == "image/png" and meta["size"] == len(PNG)
    reg = world["atts"][aid]
    import hashlib
    assert reg["sha256"] == hashlib.sha256(PNG).hexdigest() and reg["name"] == "shot.png"
    assert _files(tmp_path) == [aid]
    post = [c for c in world["calls"] if c[0] == "POST"][0]
    assert post[2]["as_user"] == "alice"
    _route_att(fake, world, aid)
    d = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H)
    assert d.status_code == 200 and d.content == PNG
    assert d.headers["content-disposition"].startswith("attachment")
    assert d.headers["x-content-type-options"] == "nosniff"
    assert d.headers["content-type"] == "application/octet-stream"
    # outside the space: nothing
    assert client.get(f"/v1/app/spaces/{WS}/attachments/{aid}",
                      headers={"Authorization": "Bearer sbmcp_alice"}).status_code == 404
    r = client.delete(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H)
    assert r.status_code == 200 and _files(tmp_path) == []
    assert client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H).status_code == 404


def test_refused_upload_keeps_no_file(client, fake, world, tmp_path):
    world["refuse_att"] = True
    r = client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/attachments", headers=H,
                    files={"file": ("x.txt", b"ciao", "text/plain")})
    assert r.status_code == 403 and r.json()["error"]["code"] == "space.forbidden"
    assert _files(tmp_path) == []


def test_download_needs_mem0_s_yes(client, fake, world, tmp_path):
    aid = "ta_01JCCCCCCCCCCCCCCCCCCCCCCC"
    (tmp_path / "files" / WS).mkdir(parents=True)
    (tmp_path / "files" / WS / aid).write_bytes(b"segreto")
    _route_att(fake, world, aid)                       # eri-brain-api does not know it → 404
    r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H)
    assert r.status_code == 404 and b"segreto" not in r.content
    for bad in ("..%2F..%2Fetc", "ta_short", "x"):
        assert client.get(f"/v1/app/spaces/{WS}/attachments/{bad}", headers=H).status_code == 404


def _stored(fake, world, tmp_path, data: bytes, name="foto.png"):
    aid = "ta_01JDDDDDDDDDDDDDDDDDDDDDDD"
    (tmp_path / "files" / WS).mkdir(parents=True, exist_ok=True)
    (tmp_path / "files" / WS / aid).write_bytes(data)
    world["atts"][aid] = {"id": aid, "name": name, "mime": "image/png", "size": len(data)}
    _route_att(fake, world, aid)
    return aid


def test_inline_only_for_raster_images(client, fake, world, tmp_path):
    """SPEC §84: ?inline=1 shows a PNG/JPEG/GIF/WebP in place, sandboxed; the
    type is read from the file's bytes, not from the stored name or type."""
    aid = _stored(fake, world, tmp_path, PNG)
    r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H, params={"inline": "1"})
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["content-disposition"].startswith("inline")
    assert "sandbox" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "private, no-store"
    # HTML (or SVG) stored as «foto.png» with an image type: still a download
    html = b"<html><script>alert(1)</script></html>"
    (tmp_path / "files" / WS / aid).write_bytes(html)
    r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H, params={"inline": "1"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment")
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>'
    (tmp_path / "files" / WS / aid).write_bytes(svg)
    r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H, params={"inline": "1"})
    assert r.headers["content-type"] == "application/octet-stream"
    # JPEG, GIF, WebP by their magic bytes
    for data, mime in ((b"\xff\xd8\xff\xe0" + b"\x00" * 32, "image/jpeg"),
                       (b"GIF89a" + b"\x00" * 32, "image/gif"),
                       (b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32, "image/webp")):
        (tmp_path / "files" / WS / aid).write_bytes(data)
        r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H, params={"inline": "true"})
        assert r.headers["content-type"] == mime and r.content == data


def test_inline_name_with_quotes_and_accents(client, fake, world, tmp_path):
    aid = _stored(fake, world, tmp_path, PNG, name='schermata "più" bella.png')
    r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H)
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment; filename*=utf-8''") and '"' not in cd.split("''", 1)[1]


def test_another_person_gets_nothing(client, fake, world, tmp_path):
    aid = _stored(fake, world, tmp_path, PNG)
    r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", params={"inline": "1"},
                   headers={"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS})
    assert r.status_code == 404 and PNG not in r.content
    r = client.get(f"/v1/app/spaces/{WS2}/attachments/{aid}", headers=H)       # another space
    assert r.status_code == 404 and PNG not in r.content


def test_symlinks_in_the_store_are_never_followed(client, fake, world, tmp_path):
    """A link at the file's name, or a linked space folder, serves nothing."""
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"chiave privata")
    aid = _stored(fake, world, tmp_path, PNG)
    f = tmp_path / "files" / WS / aid
    f.unlink()
    f.symlink_to(secret)
    for params in ({}, {"inline": "1"}):
        r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H, params=params)
        assert r.status_code == 404 and b"chiave" not in r.content
    # the whole space folder linked elsewhere
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / aid).write_bytes(b"chiave privata")
    f.unlink()
    (tmp_path / "files" / WS).rmdir()
    (tmp_path / "files" / WS).symlink_to(other, target_is_directory=True)
    r = client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H)
    assert r.status_code == 404 and b"chiave" not in r.content
    # an upload does not write through it either, and a delete removes nothing there
    r = client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/attachments", headers=H,
                    files={"file": ("x.png", PNG, "image/png")})
    assert r.status_code == 404 and sorted(x.name for x in other.iterdir()) == [aid]
    client.delete(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H)
    assert (other / aid).exists()


def test_a_folder_at_the_file_name_is_not_served(client, fake, world, tmp_path):
    aid = _stored(fake, world, tmp_path, PNG)
    f = tmp_path / "files" / WS / aid
    f.unlink()
    f.mkdir()
    assert client.get(f"/v1/app/spaces/{WS}/attachments/{aid}", headers=H).status_code == 404


def test_upload_to_a_comment_and_a_safe_name(client, fake, world, tmp_path):
    r = client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/attachments", headers=H,
                    data={"comment_id": "tc_01JEEEEEEEEEEEEEEEEEEEEEEE"},
                    files={"file": ("../../etc/passwd\x00.png", PNG, "text/html")})
    assert r.status_code == 201, r.text
    reg = world["atts"][r.json()["id"]]
    assert reg["comment_id"] == "tc_01JEEEEEEEEEEEEEEEEEEEEEEE"
    assert "/" not in reg["name"] and "\x00" not in reg["name"] and not reg["name"].startswith(".")
    assert reg["mime"] == "image/png"                  # from the bytes, not the label
    assert _files(tmp_path) == [r.json()["id"]]        # inside the space's folder, nothing else


def test_empty_file_refused(client, fake, world, tmp_path):
    r = client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/attachments", headers=H,
                    files={"file": ("vuoto.png", b"", "image/png")})
    assert r.status_code == 422 and r.json()["error"]["code"] == "tickets.file_empty"
    assert _files(tmp_path) == []


def test_size_limit(client, fake, world, tmp_path, monkeypatch):
    monkeypatch.setenv("TICKET_FILE_MAX_BYTES", "10")
    r = client.post(f"/v1/app/spaces/{WS}/tickets/ACME-1/attachments", headers=H,
                    files={"file": ("big.bin", b"x" * 11, "application/octet-stream")})
    assert r.status_code == 413 and _files(tmp_path) == []
    assert not [c for c in world["calls"] if c[0] == "POST"]


# ── folder links (SPEC §62) ─────────────────────────────────────────────────

@pytest.fixture
def folders(fake, world, monkeypatch):
    from assist import project_folders
    from assist.project_folders import Entry
    box = {"linked": {SC: {"url": "http://dav", "user": "work", "password": "pw"},
                      "alice": {"url": "http://dav", "user": "alice", "password": "pa"}},
           "stat_users": [], "notes_users": [], "browse_calls": []}
    fake.routes["GET mem0/v1/internal/connections/nextcloud"] = lambda r: httpx.Response(
        200, json={"service": "nextcloud", "scope": "per_user", "users": dict(box["linked"])})
    tree = {"/Lavoro/Acme Care": True, "/Lavoro/brief.pdf": False}

    async def stat(conf, path):
        box["stat_users"].append(conf.user)
        if path not in tree:
            return None
        return Entry(path.rsplit("/", 1)[-1], path, tree[path], "/remote.php/dav/files/work" + path)
    monkeypatch.setattr(project_folders, "stat", stat)

    async def browse(conf, path):
        box["browse_calls"].append(path)
        if path == "/":
            return [{"name": "Lavoro", "path": "/Lavoro"}]
        elif path == "/Lavoro":
            return [{"name": "Acme Care", "path": "/Lavoro/Acme Care"}]
        else:
            return None
    monkeypatch.setattr(project_folders, "browse", browse)

    def notes(req):
        box["notes_users"].append(req.headers.get("authorization"))
        return httpx.Response(200, json=[{"id": 1, "category": "Lavoro/Acme Care"},
                                         {"id": 2, "category": "Lavoro/Acme Care/Riunioni"},
                                         {"id": 3, "category": "Personale"}])
    fake.routes["GET dav/index.php/apps/notes/api/v1/notes"] = notes

    # which store the space's notes are in is WRITTEN once (SPEC §246.3, §989): eri-brain-api's record of it
    box["recorded"] = {}

    def choice_get(req):
        u = req.url.params.get("user_id")
        return httpx.Response(200, json={"user_id": u, "personal": False, "space": True,
                                         "backend": box["recorded"].get(u), "since": None, "count": 0})

    def choice_put(req):
        u, d = req.url.params.get("user_id"), json.loads(req.content)
        box["recorded"].setdefault(u, d["backend"])                  # first write wins
        return httpx.Response(200, json={"user_id": u, "backend": box["recorded"][u], "since": 1})
    fake.routes["GET mem0/v1/internal/notes/choice"] = choice_get
    fake.routes["PUT mem0/v1/internal/notes/choice"] = choice_put
    return box


def _check(client, kind, ref, h=H, pid=PID):
    return client.get(f"/v1/app/spaces/{WS}/projects/{pid}/links/check", headers=h,
                      params={"kind": kind, "ref": ref})


def test_nextcloud_folder_check(client, fake, world, folders):
    d = _check(client, "nextcloud_folder", "Lavoro//Acme Care/").json()
    assert d["ok"] is True and d["ref"] == "/Lavoro/Acme Care" and d["exists"] is True
    assert _check(client, "nextcloud_folder", "/Lavoro/Nope").json() == {
        "kind": "nextcloud_folder", "ref": "/Lavoro/Nope", "ok": False, "reason": "not_found"}
    assert _check(client, "nextcloud_folder", "/Lavoro/brief.pdf").json()["reason"] == "not_a_folder"
    assert set(folders["stat_users"]) == {"work"}                 # the SPACE's account only


def test_note_folder_check(client, fake, world, folders):
    import base64
    d = _check(client, "note_folder", "/Lavoro/Acme Care/").json()
    assert d == {"kind": "note_folder", "ref": "Lavoro/Acme Care", "ok": True, "exists": True, "notes": 2}
    d = _check(client, "note_folder", "Lavoro/Nuovo").json()
    assert d["ok"] is True and d["exists"] is False and d["notes"] == 0      # the first note creates it
    users = {base64.b64decode(a.split()[1]).decode().split(":")[0] for a in folders["notes_users"]}
    assert users == {"work"}


def _internal_notes(fake, rows):
    """eri-brain-api's `/v1/internal/notes/categories`: what ERI's own store answers for a space's scope."""
    seen = []

    def cats(req):
        seen.append(req.url.params.get("user_id"))
        return httpx.Response(200, json={"categories": rows})
    fake.routes["GET mem0/v1/internal/notes/categories"] = cats
    return seen


def test_folder_check_never_uses_the_persons_nextcloud(client, fake, world, folders):
    del folders["linked"][SC]                                     # the space has no account of its own
    d = _check(client, "nextcloud_folder", "Lavoro/Acme Care").json()
    assert d["ok"] is False and d["reason"] == "not_configured"
    assert folders["stat_users"] == [] and folders["notes_users"] == []


def test_note_folder_check_without_a_nextcloud_uses_the_space_s_own_store(client, fake, world, folders):
    """SPEC §989: the note folders of a project work with ERI's own store too; never the person's Nextcloud."""
    del folders["linked"][SC]
    seen = _internal_notes(fake, [{"name": "Lavoro/Acme Care", "count": 2}, {"name": "Lavoro/Acme Care/Riunioni", "count": 1}])
    d = _check(client, "note_folder", "Lavoro/Acme Care").json()
    assert d == {"kind": "note_folder", "ref": "Lavoro/Acme Care", "ok": True, "exists": True, "notes": 3}
    assert _check(client, "note_folder", "Nuovo").json()["exists"] is False
    assert set(seen) == {SC}                                      # the SPACE's scope, nobody else
    assert folders["notes_users"] == []                           # Nextcloud Notes was never asked
    seen.clear()
    fake.routes["GET mem0/v1/internal/notes/categories"] = lambda r: httpx.Response(500, json={"detail": "x"})
    assert _check(client, "note_folder", "Lavoro").json()["reason"] == "provider_error"


def test_a_space_s_notes_store_is_recorded_not_re_derived(client, fake, world, folders):
    """SPEC §246.3 for spaces: unlinking the space's Nextcloud later must not put its notes on an empty internal
    store, and linking one later must not hide the notes it already has."""
    assert _check(client, "note_folder", "Lavoro/Acme Care").json()["notes"] == 2          # first use: Nextcloud, recorded
    assert folders["recorded"] == {SC: "nextcloud"}
    del folders["linked"][SC]
    from assist import docstores
    docstores.reset_cache()
    _internal_notes(fake, [])
    d = _check(client, "note_folder", "Lavoro/Acme Care").json()
    assert d["ok"] is False and d["reason"] == "provider_error"                          # never «0 notes»
    assert folders["recorded"] == {SC: "nextcloud"}


def test_folder_check_refusals(client, fake, world, folders):
    for kind, ref in (("note_folder", "/"), ("nextcloud_folder", "a/../b"), ("repo", "x")):
        r = _check(client, kind, ref)
        assert r.status_code == 422 and r.json()["error"]["code"] == "project.bad_link", (kind, ref)
    r = _check(client, "note_folder", "x", h={"Authorization": "Bearer sbmcp_alice"})
    assert r.status_code == 404                                   # not in the space
    r = _check(client, "note_folder", "x", pid="pr_01JZZZZZZZZZZZZZZZZZZZZZZZ")
    assert r.status_code == 404 and r.json()["error"]["code"] == "project.not_found"


def _browse(client, kind, path="", h=H, pid=PID):
    return client.get(f"/v1/app/spaces/{WS}/projects/{pid}/links/browse", headers=h,
                      params={"kind": kind, "path": path})


def test_nextcloud_browse_at_root(client, fake, world, folders):
    r = _browse(client, "nextcloud_folder", "").json()
    assert r["kind"] == "nextcloud_folder" and r["path"] == "/" and r["parent"] is None
    assert r["ok"] is True
    assert len(r["folders"]) == 1 and r["folders"][0]["name"] == "Lavoro"
    r = _browse(client, "nextcloud_folder", "/").json()
    assert r["path"] == "/" and r["ok"] is True


def test_nextcloud_browse_at_subfolder(client, fake, world, folders):
    r = _browse(client, "nextcloud_folder", "Lavoro").json()
    assert r["path"] == "/Lavoro" and r["parent"] == "/" and r["ok"] is True
    assert [f["name"] for f in r["folders"]] == ["Acme Care"]
    # "/Lavoro/Acme Care" exists in the tree but browse on it returns None (no children)
    r = _browse(client, "nextcloud_folder", "/Lavoro/Acme Care").json()
    assert r["path"] == "/Lavoro/Acme Care" and r["parent"] == "/Lavoro"
    assert r["ok"] is False and r["reason"] == "not_found"
    assert r["folders"] == []


def test_nextcloud_browse_unknown_folder(client, fake, world, folders):
    r = _browse(client, "nextcloud_folder", "Nope").json()
    assert r["ok"] is False and r["reason"] == "not_found"


def test_notes_browse_at_root(client, fake, world, folders):
    r = _browse(client, "note_folder", "").json()
    assert r["kind"] == "note_folder" and r["path"] == "" and r["parent"] is None
    assert r["ok"] is True
    assert len(r["folders"]) == 2
    folders_by_name = {f["name"]: f for f in r["folders"]}
    assert "Lavoro" in folders_by_name and "Personale" in folders_by_name
    assert folders_by_name["Lavoro"]["notes"] == 2
    assert folders_by_name["Personale"]["notes"] == 1
    r = _browse(client, "note_folder", "/").json()
    assert r["path"] == "" and r["ok"] is True


def test_notes_browse_at_subfolder(client, fake, world, folders):
    r = _browse(client, "note_folder", "Lavoro").json()
    assert r["path"] == "Lavoro" and r["parent"] == "" and r["ok"] is True
    assert len(r["folders"]) == 1
    assert r["folders"][0]["name"] == "Acme Care" and r["folders"][0]["notes"] == 2
    r = _browse(client, "note_folder", "Lavoro/Acme Care").json()
    assert r["path"] == "Lavoro/Acme Care" and r["parent"] == "Lavoro"
    assert len(r["folders"]) == 1 and r["folders"][0]["name"] == "Riunioni"
    assert r["folders"][0]["notes"] == 1


def test_notes_browse_empty_folder(client, fake, world, folders):
    # An empty folder (no notes in it): ok is still True
    r = _browse(client, "note_folder", "Lavoro/Acme Care/Riunioni").json()
    assert r["ok"] is True and r["path"] == "Lavoro/Acme Care/Riunioni"
    assert r["folders"] == []


def test_folder_browse_without_space_nextcloud(client, fake, world, folders):
    del folders["linked"][SC]
    r = _browse(client, "nextcloud_folder", "Lavoro").json()
    assert r["ok"] is False and r["reason"] == "not_configured" and r["folders"] == []
    assert folders["browse_calls"] == []
    # the note folders come from ERI's own store (SPEC §989)
    _internal_notes(fake, [{"name": "Lavoro/Acme Care", "count": 2}, {"name": "Lavoro/Altro", "count": 1},
                           {"name": "Personale", "count": 1}])
    r = _browse(client, "note_folder", "Lavoro").json()
    assert r["ok"] is True and r["folders"] == [{"name": "Acme Care", "path": "Lavoro/Acme Care", "notes": 2},
                                                {"name": "Altro", "path": "Lavoro/Altro", "notes": 1}]


def test_folder_browse_refusals(client, fake, world, folders):
    for kind, path in (("repo", "x"), ("note_folder", "a/../b")):
        r = _browse(client, kind, path)
        assert r.status_code == 422 and r.json()["error"]["code"] == "project.bad_link", (kind, path)
    r = _browse(client, "note_folder", "x", h={"Authorization": "Bearer sbmcp_alice"})
    assert r.status_code == 404                                   # not in the space
    r = _browse(client, "note_folder", "x", pid="pr_01JZZZZZZZZZZZZZZZZZZZZZZZ")
    assert r.status_code == 404 and r.json()["error"]["code"] == "project.not_found"


# ── the «Codice» section (SPEC §63) ─────────────────────────────────────────

def test_code_section_with_a_primary_repo(client, fake, world, monkeypatch):
    from assist.code import forge_view
    seen = {}

    async def summary(space_id, primary):
        seen["args"] = (space_id, primary["url"], primary["owner"], primary["repo"])
        return {"available": True, "pulls": [{"number": 7}], "errors": {}}
    monkeypatch.setattr(forge_view, "summary", summary)
    fake.routes[f"GET {BASE}/projects"] = lambda r: httpx.Response(200, json={"projects": [
        {"id": PID, "slug": "acme-care", "key": "ACME", "name": "Acme Care", "status": "active",
         "has_repo": True, "links": [
             {"kind": "repo", "ref": "https://github.com/acme/care", "role": "primary", "meta": {}},
             {"kind": "repo", "ref": "https://forge.example/acme/care", "role": "mirror",
              "mirror_of": "https://github.com/acme/care", "meta": {}}]}]})
    for url in (f"/v1/app/spaces/{WS}/projects/{PID}/hub", f"/v1/app/spaces/{WS}/projects/{PID}/code"):
        d = client.get(url, headers=H).json()
        code = d["sections"]["code"] if "sections" in d else d
        assert code["available"] is True and code["eri_code"] is True
        assert code["primary"]["url"] == "https://github.com/acme/care"          # never the mirror
        assert code["forge"]["pulls"] == [{"number": 7}]
    assert seen["args"] == (WS, "https://github.com/acme/care", "acme", "care")
    r = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/code", headers={"Authorization": "Bearer sbmcp_alice"})
    assert r.status_code == 404                                                  # outside the space



# ── «Architettura» (issue #355) ──────────────────────────────────────────────

MMD = 'flowchart LR\n  s_api["api"]\n  s_db[("db")]\n  s_api --> s_db\n'


@pytest.fixture
def arch(fake, world, monkeypatch):
    from assist import work_hub
    from assist.code import graph
    work_hub._ARCH_CACHE.clear()
    monkeypatch.setenv("CODE_GRAPH_MCP_URL", "http://graph.example/mcp")
    box = {"calls": [], "fail": False, "extra": {}}

    async def call(tool, args, timeout=None, max_chars=None):
        box["calls"].append((tool, args))
        box["max_chars"] = max_chars
        if box["fail"]:
            raise graph.GraphError("code graph unreachable (ConnectError)")
        return json.dumps({**box["extra"], "repo": args["repo"], "level": args["level"], "available": True,
                           "mermaid": MMD, "generated_at": "2026-10-21T06:10:00Z",
                           "source": {"kind": "compose", "files": ["docker-compose.yml"],
                                      "updated_at": "2026-10-21T06:00:00Z"},
                           "stats": {"nodes": 2, "edges": 1}, "secret_field": "x",
                           "details": {"s_api": {"kind": "service", "label": "api", "path": "api",
                                                 "drill": {"level": "modules", "scope": "api"}}},
                           "version": "v1", **({"scope": args["scope"]} if args.get("scope") else {})})
    monkeypatch.setattr(graph, "call", call)
    fake.routes[f"GET {BASE}/projects"] = lambda r: httpx.Response(200, json={"projects": [
        {"id": PID, "slug": "acme-care", "key": "ACME", "name": "Acme Care", "status": "active",
         "has_repo": True, "links": [
             {"kind": "repo", "ref": "https://github.com/acme/care", "role": "primary", "meta": {}}]}]})
    return box


def test_architecture_of_the_primary_repo(client, arch):
    url = f"/v1/app/spaces/{WS}/projects/{PID}/architecture"
    d = client.get(url + "?level=modules", headers=H).json()
    assert d["available"] is True and d["repo"] == "care" and d["level"] == "modules"
    assert d["mermaid"] == MMD and d["source"]["updated_at"] == "2026-10-21T06:00:00Z"
    assert "secret_field" not in d
    assert arch["calls"] == [("architecture_diagram", {"repo": "care", "level": "modules", "format": "json"})]
    client.get(url + "?level=modules", headers=H)
    assert len(arch["calls"]) == 1                                               # cached
    assert client.get(url, headers=H).json()["level"] == "services"             # the default
    assert client.get(url + "?level=everything", headers=H).status_code == 422
    r = client.get(url, headers={"Authorization": "Bearer sbmcp_alice"})
    assert r.status_code == 404                                                  # outside the space


def test_architecture_layers_scope_details_and_version(client, arch):
    url = f"/v1/app/spaces/{WS}/projects/{PID}/architecture"
    d = client.get(url + "?level=files&scope=/web/app/", headers=H).json()
    assert arch["calls"][-1] == ("architecture_diagram", {"repo": "care", "level": "files", "format": "json",
                                                          "scope": "web/app"})
    assert d["details"]["s_api"]["drill"] == {"level": "modules", "scope": "api"} and d["version"] == "v1"
    client.get(url + "?level=files&scope=web/lib", headers=H)
    assert len(arch["calls"]) == 2                                   # cached per scope
    client.get(url + "?level=services&scope=web", headers=H)         # services ignore the scope
    assert arch["calls"][-1][1] == {"repo": "care", "level": "services", "format": "json"}
    n = len(arch["calls"])
    assert client.get(url + "?level=files&scope=web/../etc", headers=H).json()["reason"] == "bad_scope"
    assert client.get(url + "?level=files&scope=a%20b", headers=H).status_code == 422
    assert len(arch["calls"]) == n


def test_architecture_without_compose_comes_from_the_code_graph(client, arch):
    # a repo without docker-compose: the services view is the code graph's modules
    arch["extra"] = {"fallback": "code_graph"}
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/architecture", headers=H).json()
    assert d["available"] is True and d["level"] == "services" and d["fallback"] == "code_graph"


def test_architecture_unavailable_reasons(client, fake, arch):
    url = f"/v1/app/spaces/{WS}/projects/{PID}/architecture"
    arch["fail"] = True
    d = client.get(url, headers=H).json()
    assert d["available"] is False and d["reason"] == "unavailable"
    fake.routes[f"GET {BASE}/projects"] = lambda r: httpx.Response(200, json={"projects": [
        {"id": PID, "slug": "acme-care", "name": "Acme Care", "status": "active", "links": []}]})
    assert client.get(url, headers=H).json()["reason"] == "no_repo"


def test_architecture_needs_the_code_permission(client, fake, arch):
    def ctx(r):
        res = _ctx(r.url.params.get("as_user"))
        body = json.loads(res.content)
        body["code"] = False
        return httpx.Response(200, json=body)
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    spaces.reset_cache()
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/architecture", headers=H).json()
    assert d["reason"] == "no_code_permission" and arch["calls"] == []


def test_architecture_render_is_a_sandboxed_page_for_an_iframe(client, arch):
    url = f"/v1/app/spaces/{WS}/projects/{PID}/architecture/render?level=services&lang=it"
    # an iframe sends no X-Brain-Space: the space comes from the path
    r = client.get(url, headers={"Authorization": "Bearer sbmcp_alice"})
    assert r.status_code == 200, r.text
    csp = r.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts") and "connect-src 'none'" in csp
    assert "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
    assert r.headers["cache-control"] == "private, no-store"
    html = r.text
    assert "pz(r," in html and "Adatta alla finestra" in html and "s_api" in html
    # a member of the space only
    r = client.get(url, headers={"Authorization": "Bearer sbmcp_bob"})
    assert r.status_code == 404
    arch["fail"] = True
    from assist import work_hub
    work_hub._ARCH_CACHE.clear()
    r = client.get(url, headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "architecture.unavailable"


def test_plain_mermaid_artifacts_are_unchanged():
    from assist.artifacts import render
    doc, _ = render.document({"type": "mermaid", "title": "t"}, {"type": "mermaid", "content": MMD})
    assert "pz(" not in doc and "pz-tools" not in doc


def test_architecture_json_is_never_cut_at_the_model_cap(monkeypatch):
    """A diagram over MCP_RESULT_MAX_CHARS (4000) used to be truncated with a
    trailing note, so json.loads failed and the tab said «unavailable»."""
    import asyncio

    from assist.code import graph
    from assist.mcp_client import protocol
    monkeypatch.setenv("CODE_GRAPH_MCP_URL", "http://graph.example/mcp")
    big = json.dumps({"available": True, "mermaid": "flowchart LR\n" + "  a --> b\n" * 2000})
    assert len(big) > 4000

    async def call_tool(ep, name, arguments):
        return {"content": [{"type": "text", "text": big}]}
    monkeypatch.setattr(protocol, "call_tool", call_tool)
    full = asyncio.run(graph.call("architecture_diagram", {"repo": "acme"}, max_chars=graph.JSON_MAX_CHARS))
    assert json.loads(full)["available"] is True
    assert "truncated" in asyncio.run(graph.call("architecture_diagram", {"repo": "acme"}))
