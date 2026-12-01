# SPDX-License-Identifier: AGPL-3.0-only
"""Local forks of a project (SPEC §86): who may see and clean them, the PRs
read with the caller's own connection, and what reaches the runner.
Fictional people (alice owns ERI Code and the space, bob is a member with
code, carol has code on Acme only, dave has none) and «Acme» repos."""
import json

import httpx
import pytest

from test_spaces_code import GH, P1, P2, WS, H, world  # noqa: F401 - the shared fixture

from assist.code import forks as cforks

TIP = "a" * 40
SCAN = {"projects": [{"path": "app", "key": "github.test/acme/app", "main": "/projects/app",
                      "default_branch": "main",
                      "counts": {"active": 1, "merged": 1, "abandoned": 0, "cleanable": 1, "merged_dirty": 0},
                      "forks": [
                          {"path": "wt-login", "name": "wt-login", "kind": "worktree", "main": "app",
                           "branch": "feat/login", "state": "merged", "cleanable": True, "blocked": []},
                          {"path": "/elsewhere/wt-x", "name": "wt-x", "kind": "worktree", "main": "/elsewhere/app",
                           "branch": "feat/x", "state": "active", "cleanable": False,
                           "blocked": ["not_merged", "outside_root"]}]}],
        "autoclean": {"enabled": False, "last_run": None, "last_result": None}, "stale_days": 30}


@pytest.fixture
def forks_world(world, fake):  # noqa: F811
    cforks.reset_cache()
    calls = []

    def runner(req):
        body = json.loads(req.content)
        calls.append((req.url.path, body))
        if req.url.path == "/forks/scan":
            return httpx.Response(200, json=SCAN)
        return httpx.Response(200, json={"removed": [{"path": p} for p in body["paths"] or ["wt-login"]],
                                         "skipped": [], "errors": [], "dry_run": False})

    fake.routes["POST runner/forks/scan"] = runner
    fake.routes["POST runner/forks/cleanup"] = runner
    seen = []

    def pulls(req):
        seen.append((req.headers.get("authorization"), dict(req.url.params)))
        return httpx.Response(200, json=[
            {"number": 7, "html_url": f"{GH}/acme/app/pull/7", "state": "closed", "merged_at": "2026-10-01T10:00:00Z",
             "title": "Login", "head": {"ref": "feat/login", "sha": TIP, "repo": {"full_name": "acme/app"}}},
            {"number": 8, "html_url": f"{GH}/acme/app/pull/8", "state": "open", "merged_at": None,
             "title": "From someone's fork", "head": {"ref": "feat/x", "sha": "b" * 40,
                                                     "repo": {"full_name": "mallory/app"}}},
            {"number": 5, "html_url": f"{GH}/acme/app/pull/5", "state": "closed", "merged_at": None,
             "title": "First try", "head": {"ref": "feat/login", "sha": "c" * 40, "repo": {"full_name": "acme/app"}}},
        ])

    fake.routes["GET api.github.test/repos/acme/app/pulls"] = pulls
    world.update(calls=calls, pulls=seen)
    return world


def test_owner_lists_forks_with_prs_from_her_connection(client, forks_world):
    r = client.get("/v1/code/forks", params={"project": "app"}, headers=H("alice", space=False))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["project"] == "app" and d["counts"]["cleanable"] == 1
    # absolute server paths never reach the client
    assert [f["path"] for f in d["forks"]] == ["wt-login", "wt-x"]
    assert d["forks"][1]["main"] is None
    path, body = forks_world["calls"][-1]
    assert path == "/forks/scan" and body["project"] == "app"
    # the merged PR wins over the older closed one; a PR from another repo is ignored
    assert body["prs"]["*"] == {"feat/login": {"number": 7, "url": f"{GH}/acme/app/pull/7", "state": "merged",
                                               "merged": True, "head_sha": TIP, "title": "Login"}}
    auth, params = forks_world["pulls"][0]
    assert auth.startswith("Bearer ") and params["state"] == "all"


def test_pr_list_is_cached(client, forks_world):
    for _ in range(2):
        client.get("/v1/code/forks", params={"project": "app"}, headers=H("alice", space=False))
    assert len(forks_world["pulls"]) == 1


def test_other_people_cannot_see_the_owners_forks(client, forks_world):
    for who in ("bob", "dave"):
        r = client.get("/v1/code/forks", params={"project": "app"}, headers=H(who, space=False))
        assert r.status_code == 403
    assert forks_world["calls"] == []


def test_unknown_folder_is_404(client, forks_world):
    r = client.get("/v1/code/forks", params={"project": "nope"}, headers=H("alice", space=False))
    assert r.status_code == 404


def test_owner_cleanup_reaches_the_runner_with_her_name(client, forks_world):
    r = client.post("/v1/code/forks/cleanup", json={"project": "app", "paths": ["wt-login"]},
                    headers=H("alice", space=False))
    assert r.status_code == 200, r.text
    path, body = forks_world["calls"][-1]
    assert path == "/forks/cleanup" and body["paths"] == ["wt-login"] and body["who"] == "alice"
    assert body["prs"]["*"]["feat/login"]["merged"] is True


def test_work_space_member_reads_only_the_space_projects(client, forks_world):
    r = client.get("/v1/code/forks", params={"project": "app"}, headers=H("bob"))
    assert r.status_code == 200, r.text
    # alice's personal repo is not a project of the space
    assert client.get("/v1/code/forks", params={"project": "diary"}, headers=H("bob")).status_code == 404
    # no code permission in the space
    assert client.get("/v1/code/forks", params={"project": "app"}, headers=H("dave")).status_code == 403


def test_work_space_cleanup_needs_a_manager(client, forks_world):
    r = client.post("/v1/code/forks/cleanup", json={"project": "app"}, headers=H("bob"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "code.forks_forbidden"
    assert not [c for c in forks_world["calls"] if c[0] == "/forks/cleanup"]
    r = client.post("/v1/code/forks/cleanup", json={"project": "app"}, headers=H("alice"))
    assert r.status_code == 200, r.text
    assert forks_world["calls"][-1][1]["paths"] == []


def test_lavoro_project_page_forks(client, forks_world):
    url = f"/v1/app/spaces/{WS}/projects/{P1}/forks"
    r = client.get(url, headers=H("bob"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["available"] and d["can_clean"] is False and d["project"] == "app"
    assert client.get(url, headers=H("alice")).json()["can_clean"] is True
    # carol has code on Acme only: Beta's forks are not hers to see
    r = client.get(f"/v1/app/spaces/{WS}/projects/{P2}/forks", headers=H("carol"))
    assert r.status_code == 403
    assert client.get(url, headers=H("dave")).status_code == 403
    # outside the space: 404
    assert client.get(url, headers=H("bob", space=False)).status_code == 404


def test_lavoro_cleanup_rules(client, forks_world):
    url = f"/v1/app/spaces/{WS}/projects/{P1}/forks/cleanup"
    assert client.post(url, json={"paths": ["wt-login"]}, headers=H("bob")).status_code == 403
    r = client.post(url, json={"paths": ["wt-login"]}, headers=H("alice"))
    assert r.status_code == 200, r.text
    assert r.json()["removed"] == [{"path": "wt-login"}]
    assert forks_world["calls"][-1][1]["who"] == "alice"


def test_lavoro_project_without_local_repo(client, forks_world):
    # Beta's primary has a folder; a project with no repo at all is said plainly
    r = client.get(f"/v1/app/spaces/{WS}/projects/{P2}/forks", headers=H("alice"))
    assert r.status_code == 200 and r.json()["available"] is True
    r = client.get(f"/v1/app/spaces/{WS}/projects/pr_01JAAAAAAAAAAAAAAAAAAAAAA3/forks", headers=H("alice"))
    assert r.status_code == 200 and r.json() == {
        "space_id": WS, "project_id": "pr_01JAAAAAAAAAAAAAAAAAAAAAA3", "available": False,
        "reason": "no_local_repo", "forks": [], "counts": {}, "can_clean": False}


# ── the fork graph (SPEC §87) ───────────────────────────────────────────────

GRAPH = {"project": "app", "default_branch": "main", "lanes": 2, "limit": 300, "truncated": False,
         "rows": [{"sha": "wip:/elsewhere/wt-x", "lane": 1, "segs": [[1, 1, 1, 2, 1]], "parents": ["b" * 40],
                   "labels": [], "wip": True},
                  {"sha": "b" * 40, "lane": 1, "segs": [], "parents": ["a" * 40],
                   "labels": [{"kind": "fork", "name": "feat/x", "fork": "/elsewhere/wt-x", "state": "active"}]},
                  {"sha": "a" * 40, "lane": 0, "segs": [], "parents": [],
                   "labels": [{"kind": "default", "name": "main"}]}],
         "forks": [{"path": "/elsewhere/wt-x", "name": "wt-x", "branch": "feat/x", "state": "active"},
                   {"path": "wt-login", "name": "wt-login", "branch": "feat/login", "state": "merged"}]}


@pytest.fixture
def graph_world(forks_world, fake):
    def runner(req):
        body = json.loads(req.content)
        forks_world["calls"].append((req.url.path, body))
        if req.url.path == "/forks/graph":
            return httpx.Response(200, json=json.loads(json.dumps(GRAPH)))
        return httpx.Response(200, json={"sha": body["sha"], "message": "Login", "files": []})

    fake.routes["POST runner/forks/graph"] = runner
    fake.routes["POST runner/forks/commit"] = runner
    return forks_world


def test_owner_graph_with_filters_and_no_server_paths(client, graph_world):
    r = client.get("/v1/code/forks/graph", params={"project": "app", "include": "active,merged,bogus", "limit": 50},
                   headers=H("alice", space=False))
    assert r.status_code == 200, r.text
    path, body = graph_world["calls"][-1]
    assert path == "/forks/graph" and body["include"] == ["active", "merged"] and body["limit"] == 50
    assert body["prs"]["*"]["feat/login"]["merged"] is True
    d = r.json()
    assert d["rows"][0]["sha"] == "wip:wt-x" and d["rows"][1]["labels"][0]["fork"] is None
    assert [f["path"] for f in d["forks"]] == ["wt-x", "wt-login"]
    # defaults: active and abandoned
    client.get("/v1/code/forks/graph", params={"project": "app"}, headers=H("alice", space=False))
    assert graph_world["calls"][-1][1]["include"] == ["active", "abandoned"]
    assert client.get("/v1/code/forks/graph", params={"project": "app", "limit": 5000},
                      headers=H("alice", space=False)).status_code == 422
    assert client.get("/v1/code/forks/graph", params={"project": "app"}, headers=H("bob", space=False)).status_code == 403


def test_commit_detail_validates_the_id(client, graph_world):
    r = client.get("/v1/code/forks/commit", params={"project": "app", "sha": "a" * 40}, headers=H("alice", space=False))
    assert r.status_code == 200 and r.json()["message"] == "Login"
    assert client.get("/v1/code/forks/commit", params={"project": "app", "sha": "HEAD~1"},
                      headers=H("alice", space=False)).status_code == 422
    assert client.get("/v1/code/forks/commit", params={"project": "app", "sha": "a" * 40},
                      headers=H("dave", space=False)).status_code == 403


def test_lavoro_graph_and_commit(client, graph_world):
    base = f"/v1/app/spaces/{WS}/projects/{P1}/forks"
    r = client.get(base + "/graph", params={"include": "merged"}, headers=H("bob"))
    assert r.status_code == 200, r.text
    assert r.json()["available"] and r.json()["can_clean"] is False
    assert graph_world["calls"][-1][1]["include"] == ["merged"]
    assert client.get(base + "/graph", headers=H("dave")).status_code == 403
    assert client.get(f"/v1/app/spaces/{WS}/projects/{P2}/forks/graph", headers=H("carol")).status_code == 403
    r = client.get(base + "/commit", params={"sha": "b" * 12}, headers=H("bob"))
    assert r.status_code == 200 and graph_world["calls"][-1][1] == {"project": "app", "sha": "b" * 12}
    assert client.get(base + "/commit", params={"sha": "xyz"}, headers=H("bob")).status_code == 422
