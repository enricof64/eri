# SPDX-License-Identifier: AGPL-3.0-only
"""The read-only file browser in brain-assist (SPEC §147): who may look at a
project's local folder and at a session's workspace, which folder the runner
is asked for, and the streamed files. The runner (which owns the trees and the
path rules) is faked; its own rules are tested in code-runner/tests/test_browse.py.
Fictional people only."""
import httpx
import pytest

from test_spaces_code import MEMBERS, P1, P2, P3, WS, H, _new, _ok, world  # noqa: F401  (fixture)

PEOPLE = ("alice", "bob", "carol", "dave", "erin")


@pytest.fixture
def browse(world, fake):  # noqa: F811  (the imported fixture)
    calls = []

    def listing(req):
        calls.append(("list", dict(req.url.params)))
        return httpx.Response(200, json={"path": req.url.params.get("path", ""), "truncated": False,
                                         "entries": [{"name": "README.md", "path": "README.md", "kind": "file",
                                                      "size": 5, "modified": 1, "mime": "text/markdown",
                                                      "locked": False, "ignored": False, "link": False}]})

    def file(req):
        calls.append(("file", dict(req.url.params)))
        path = req.url.params.get("path")
        if path == ".env":
            return httpx.Response(403, json={"error": {"code": "browse.locked", "message": "credential"}})
        if path == "big.log":
            return httpx.Response(413, json={"error": {"code": "browse.too_large", "message": "too big"}})
        return httpx.Response(200, content=b"# Hi\n", headers={
            "content-type": "text/plain; charset=utf-8", "content-disposition": 'inline; filename="README.md"',
            "x-content-type-options": "nosniff", "content-security-policy": "sandbox; default-src 'none'",
            "x-runner-internal": "never forwarded"})

    def person_spaces(req):
        u = req.url.params.get("as_user")
        rows = [{"id": f"personal:{u}", "kind": "personal"}]
        if u in MEMBERS:
            rows.append({"id": WS, "kind": "work", "name": "Lavoro", "status": "active"})
        return httpx.Response(200, json={"spaces": rows})

    fake.routes["GET mem0/v1/internal/spaces"] = person_spaces
    for u in PEOPLE:
        fake.routes[f"GET mem0/v1/internal/spaces/personal:{u}/projects"] = \
            lambda req: httpx.Response(200, json={"projects": []})
    fake.routes["GET runner/browse"] = listing
    fake.routes["GET runner/browse/file"] = file
    world["browse_calls"] = calls
    world["listing"], world["file"] = listing, file
    return world


def test_a_project_folder_is_listed_for_whoever_sees_the_project(client, browse):
    url = f"/v1/code/projects/{P1}/files"
    for who in ("alice", "bob", "carol", "dave"):          # dave: a member without the code flag
        d = _ok(client.get(url, headers=H(who)))
        assert d["folders"] == ["app"] and d["folder"] == "app" and d["entries"][0]["name"] == "README.md"
        assert d["project"]["id"] == P1
    # the space is derived from the project: no header needed (SPEC §128)
    assert _ok(client.get(url, headers=H("bob", False)))["folder"] == "app"
    assert browse["browse_calls"][-1] == ("list", {"folder": "app", "path": ""})
    # the mirror-only folder is not the project's; another folder name is refused
    n = len(browse["browse_calls"])
    r = client.get(url + "?folder=app-mirror", headers=H("bob"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.project_not_found"
    assert len(browse["browse_calls"]) == n


def test_a_project_nobody_reaches_is_404_and_never_reaches_the_runner(client, browse):
    n = len(browse["browse_calls"])
    for who, pid in (("erin", P1), ("carol", P3), ("bob", "pr_01JAAAAAAAAAAAAAAAAAAAAAA9"), ("bob", "../x")):
        r = client.get(f"/v1/code/projects/{pid}/files", headers=H(who, False))
        assert r.status_code == 404, (who, pid, r.text)
        r = client.get(f"/v1/code/projects/{pid}/file?path=README.md", headers=H(who, False))
        assert r.status_code == 404
    assert len(browse["browse_calls"]) == n
    # a cron token of a member: not the person's client
    assert client.get(f"/v1/code/projects/{P1}/files", headers=H("bobcron")).status_code in (403, 404)


def test_a_project_without_a_local_folder(client, browse):
    d = _ok(client.get(f"/v1/code/projects/{P3}/files", headers=H("bob")))
    assert d["folders"] == [] and d["folder"] is None and d["entries"] == []
    r = client.get(f"/v1/code/projects/{P3}/file?path=a", headers=H("bob"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.no_folder"


def test_project_files_are_streamed_with_their_headers(client, browse):
    r = client.get(f"/v1/code/projects/{P2}/file?path=README.md&mode=preview", headers=H("carol"))
    assert r.status_code == 200 and r.content == b"# Hi\n"
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"].startswith("sandbox")
    assert r.headers["content-disposition"].startswith("inline")
    assert "x-runner-internal" not in r.headers
    assert browse["browse_calls"][-1] == ("file", {"folder": "svc", "path": "README.md", "mode": "preview"})
    r = client.get(f"/v1/code/projects/{P2}/file?path=.env", headers=H("carol"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "browse.locked"
    r = client.get(f"/v1/code/projects/{P2}/file?path=big.log&mode=preview", headers=H("carol"))
    assert r.status_code == 413 and r.json()["error"]["code"] == "browse.too_large"
    assert client.get(f"/v1/code/projects/{P2}/file?path=a&mode=exec", headers=H("carol")).status_code == 422


def test_personal_projects_show_server_folders_to_the_code_owner_only(client, browse, fake):
    mine = "pr_01JAAAAAAAAAAAAAAAAAAAAAB1"
    theirs = "pr_01JAAAAAAAAAAAAAAAAAAAAAB2"
    personal = {"alice": [{"id": mine, "slug": "diary", "name": "Diary",
                           "links": [{"kind": "code_path", "ref": "diary"}]}],
                "bob": [{"id": theirs, "slug": "notes", "name": "Notes",
                         "links": [{"kind": "code_path", "ref": "app"}]}]}
    for who, rows in personal.items():
        fake.routes[f"GET mem0/v1/internal/spaces/personal:{who}/projects"] = (
            lambda rows: lambda req: httpx.Response(200, json={"projects": rows}))(rows)
    d = _ok(client.get(f"/v1/code/projects/{mine}/files", headers=H("alice", False)))
    assert d["folders"] == ["diary"]
    # bob's personal project names a folder of the server: bob is not its ERI Code owner
    n = len(browse["browse_calls"])
    r = client.get(f"/v1/code/projects/{theirs}/files", headers=H("bob", False))
    assert r.status_code == 404 and len(browse["browse_calls"]) == n
    # and alice cannot read bob's personal project
    assert client.get(f"/v1/code/projects/{theirs}/files", headers=H("alice", False)).status_code == 404


def test_session_files_follow_the_session_visibility(client, browse, fake):
    s = _ok(_new(client, "bob"))
    private = _ok(_new(client, "bob", visibility="private"))
    for sid in (s["id"], private["id"]):
        fake.routes[f"GET runner/sessions/{sid}/browse"] = browse["listing"]
        fake.routes[f"GET runner/sessions/{sid}/browse/file"] = browse["file"]
    url = f"/v1/code/sessions/{s['id']}"
    assert _ok(client.get(url + "/files", headers=H("bob")))["entries"][0]["name"] == "README.md"
    assert _ok(client.get(url + "/files?path=src", headers=H("alice")))["path"] == "src"
    r = client.get(url + f"/file?path=README.md&space={WS}", headers=H("alice", False))
    assert r.status_code == 200 and r.content == b"# Hi\n"
    # outside the space / not a member / no code flag / private: refused
    assert client.get(url + "/files", headers=H("alice", False)).status_code == 404
    assert client.get(url + f"/files?space={WS}", headers=H("erin", False)).status_code == 404
    assert client.get(url + "/files", headers=H("dave")).status_code == 403
    purl = f"/v1/code/sessions/{private['id']}"
    assert client.get(purl + "/files", headers=H("bob")).status_code == 200
    assert client.get(purl + "/files", headers=H("alice")).status_code == 404
    assert client.get(purl + "/file?path=README.md", headers=H("alice")).status_code == 404
