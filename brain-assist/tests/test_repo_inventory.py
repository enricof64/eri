# SPDX-License-Identifier: AGPL-3.0-only
"""Repo inventory: primary / mirror proposals, confirmed row by row (SPEC §52).

Fixtures modelled on the reference install's inventory (PR #226), with
fictional names: a registry entry pointing at a Forgejo PULL MIRROR of a
GitHub repo, a stale separate Forgejo copy (same name, different head), a
copy with the same head, a Forgejo repo with a PUSH mirror, Forgejo-only and
GitHub-only repos, a project with no repo, a link no connection can see.
Nothing is written before confirmation; tokens never come back.
"""
import json

import httpx
import pytest

from assist.code import repo_inventory as inv

from test_code_forges import ALICE, BOB, FJ_TOKEN, GH_TOKEN, PHONE, add  # noqa: F401
from test_code_forges import env  # noqa: F401  (fixture)

GH = "https://github.test"
FJ = "https://git.example.org"

GH_REPOS = [
    {"name": "care", "full_name": "octo/care", "html_url": f"{GH}/octo/care",
     "clone_url": f"{GH}/octo/care.git", "default_branch": "main"},
    {"name": "brain", "full_name": "octo/brain", "html_url": f"{GH}/octo/brain",
     "clone_url": f"{GH}/octo/brain.git", "default_branch": "main"},
    {"name": "site", "full_name": "octo/site", "html_url": f"{GH}/octo/site",
     "clone_url": f"{GH}/octo/site.git", "default_branch": "main"},
    {"name": "hub", "full_name": "octo/hub", "html_url": f"{GH}/octo/hub",
     "clone_url": f"{GH}/octo/hub.git", "default_branch": "main"},
    {"name": "old", "full_name": "octo/old", "html_url": f"{GH}/octo/old",
     "clone_url": f"{GH}/octo/old.git", "default_branch": "main", "archived": True},
    {"name": "pushed", "full_name": "octo/pushed", "html_url": f"{GH}/octo/pushed",
     "clone_url": f"{GH}/octo/pushed.git", "default_branch": "main"},
]
FJ_REPOS = [
    # a pull mirror of GitHub (credentials in original_url must vanish)
    {"name": "care", "full_name": "srv/care", "html_url": f"{FJ}/srv/care",
     "clone_url": f"{FJ}/srv/care.git", "default_branch": "main", "mirror": True,
     "original_url": f"https://octo:{GH_TOKEN}@github.test/octo/care.git"},
    # a separate, stale copy (different head)
    {"name": "brain", "full_name": "srv/brain", "html_url": f"{FJ}/srv/brain",
     "clone_url": f"{FJ}/srv/brain.git", "default_branch": "main"},
    # a copy with the same head
    {"name": "site", "full_name": "srv/site", "html_url": f"{FJ}/srv/site",
     "clone_url": f"{FJ}/srv/site.git", "default_branch": "main"},
    # Forgejo is the primary and pushes to GitHub
    {"name": "pushed", "full_name": "srv/pushed", "html_url": f"{FJ}/srv/pushed",
     "clone_url": f"{FJ}/srv/pushed.git", "default_branch": "main",
     "push_mirrors": [f"https://octo:{GH_TOKEN}@github.test/octo/pushed.git"]},
    # Forgejo only
    {"name": "dash", "full_name": "srv/dash", "html_url": f"{FJ}/srv/dash",
     "clone_url": f"{FJ}/srv/dash.git", "default_branch": "main"},
]
HEADS = {"github.test/octo/brain": "aaa", "git.example.org/srv/brain": "bbb",
         "github.test/octo/site": "ccc", "git.example.org/srv/site": "ccc"}


def P(slug, *refs, roles=None):
    roles = roles or {}
    return {"id": f"pr_{slug}", "slug": slug, "links": [
        {"kind": "repo", "ref": r, "meta": {}, "role": roles.get(r), "mirror_of": None} for r in refs]}


PROJECTS = [
    P("care", f"{FJ}/srv/care"),                     # registry knew only the mirror
    P("brain", f"{FJ}/srv/brain"),                   # stale copy
    P("site", f"{GH}/octo/site.git", f"{FJ}/srv/site"),
    P("pushed", f"{FJ}/srv/pushed"),
    P("dash", f"{FJ}/srv/dash"),
    P("hub", f"git@github.test:octo/hub.git"),        # ssh form, GitHub only
    P("ops"),                                         # no repo at all
    P("gone", "https://elsewhere.example/x/y"),
]


@pytest.fixture
def report(monkeypatch):
    monkeypatch.setenv("CODE_GITHUB_WEB", GH)
    idx = inv.build_index(GH_REPOS, [dict(r, push_mirrors=[inv.strip_credentials(u)
                                                          for u in r.get("push_mirrors", [])])
                                     for r in FJ_REPOS])
    return inv.propose(PROJECTS, idx, HEADS)


def _row(rep, slug):
    rows = [r for r in rep["rows"] if r["project_slug"] == slug]
    assert len(rows) == 1, (slug, rows)
    return rows[0]


def test_pull_mirror_registry_entry_gets_its_github_primary(report):
    r = _row(report, "care")
    assert (r["evidence"], r["confidence"]) == ("forgejo_pull_mirror", "certain")
    assert r["primary"] == {"provider": "github", "url": f"{GH}/octo/care"}
    assert r["actions"] == [
        {"op": "add_link", "kind": "repo", "ref": f"{GH}/octo/care", "role": "primary",
         "mirror_of": None, "meta": {"provider": "github"}},
        {"op": "set_role", "kind": "repo", "ref": f"{FJ}/srv/care", "role": "mirror",
         "mirror_of": f"{GH}/octo/care", "meta": {"provider": "forgejo"}}]
    assert r["id"] and len(r["id"]) == 16


def test_stale_copy_and_same_head(report):
    b = _row(report, "brain")
    assert (b["evidence"], b["confidence"]) == ("diverged", "diverged")
    assert b["primary"]["provider"] == "github" and "pull mirror" in b["notes"][0]
    s = _row(report, "site")
    assert (s["evidence"], s["confidence"]) == ("same_head", "probable")
    assert [a["op"] for a in s["actions"]] == ["set_role", "set_role"]


def test_push_mirror_forgejo_only_github_only(report):
    pu = _row(report, "pushed")
    assert pu["primary"] == {"provider": "forgejo", "url": f"{FJ}/srv/pushed"}
    assert pu["mirrors"][0]["url"] == f"{GH}/octo/pushed" and pu["evidence"] == "forgejo_push_mirror"
    d = _row(report, "dash")
    assert d["evidence"] == "forgejo_only" and d["actions"][0]["role"] == "primary"
    h = _row(report, "hub")
    assert h["evidence"] == "github_only" and h["actions"][0]["ref"] == "git@github.test:octo/hub.git"


def test_unknown_links_no_repo_and_unattached(report):
    g = _row(report, "gone")
    assert g["status"] == "unknown" and g["id"] is None and not g["actions"]
    assert not [r for r in report["rows"] if r["project_slug"] == "ops"]
    assert {u["url"] for u in report["unattached"]} == {f"{GH}/octo/old"}


def test_already_right_is_ok_and_ids_track_content(report):
    idx = inv.build_index(GH_REPOS, FJ_REPOS)
    done = P("dash", f"{FJ}/srv/dash", roles={f"{FJ}/srv/dash": "primary"})
    rep = inv.propose([done], idx, {})
    assert rep["rows"][0]["status"] == "ok" and rep["rows"][0]["id"] is None
    assert inv.row_id("p", [{"a": 1}], "u") != inv.row_id("p", [{"a": 2}], "u")


def test_no_credentials_anywhere(report):
    blob = json.dumps(report)
    assert GH_TOKEN not in blob and "octo:" not in blob


def test_repo_key_forms():
    for u in (f"{GH}/octo/care", f"{GH}/octo/care.git", f"{GH}/octo/care/",
              "git@github.test:octo/care.git", f"https://u:p@github.test/octo/care.git"):
        assert inv.repo_key(u) == "github.test/octo/care", u


# ── the API ──────────────────────────────────────────────────────────────────

@pytest.fixture
def forge_world(request, client, monkeypatch):
    env_ = request.getfixturevalue("env")
    fake = env_["fake"]
    calls = {"links": [], "forge_writes": [], "env": env_}

    def gh_repos(req):
        assert req.headers["authorization"] == f"Bearer {GH_TOKEN}"
        return httpx.Response(200, json=GH_REPOS if req.url.params.get("page") == "1" else [])

    def fj_search(req):
        assert req.headers["authorization"] == f"token {FJ_TOKEN}"
        page = req.url.params.get("page")
        data = [{k: v for k, v in r.items() if k != "push_mirrors"} for r in FJ_REPOS]
        return httpx.Response(200, json={"ok": True, "data": data if page == "1" else []})

    def fj_push(req):
        name = req.url.path.split("/")[-2]
        r = next((x for x in FJ_REPOS if x["name"] == name), {})
        return httpx.Response(200, json=[{"remote_address": u} for u in r.get("push_mirrors", [])])

    def head(sha):
        return lambda req: httpx.Response(200, json={"commit": {"sha": sha, "id": sha}})

    fake.routes["GET api.github.test/user/repos"] = gh_repos
    fake.routes["GET forge.internal/api/v1/repos/search"] = fj_search
    for r in FJ_REPOS:
        fake.routes[f"GET forge.internal/api/v1/repos/srv/{r['name']}/push_mirrors"] = fj_push
    fake.routes["GET api.github.test/repos/octo/brain/branches/main"] = head("aaa")
    fake.routes["GET forge.internal/api/v1/repos/srv/brain/branches/main"] = head("bbb")
    fake.routes["GET api.github.test/repos/octo/site/branches/main"] = head("ccc")
    fake.routes["GET forge.internal/api/v1/repos/srv/site/branches/main"] = head("ccc")

    def projects(req):
        assert req.url.params.get("as_user") == "alice"
        return httpx.Response(200, json={"projects": PROJECTS})

    def set_link(req):
        calls["links"].append((req.url.path, req.url.params.get("as_user"), json.loads(req.content)))
        return httpx.Response(201, json={"links": []})
    fake.routes["GET mem0/v1/internal/spaces/personal:alice/projects"] = projects
    for p in PROJECTS:
        fake.routes[f"POST mem0/v1/internal/spaces/personal:alice/projects/{p['id']}/links"] = set_link
    assert add(client, "github", GH_TOKEN).status_code == 200
    assert add(client).status_code == 200
    return calls


def test_report_is_read_only_and_never_shows_tokens(client, forge_world):
    r = client.get("/v1/code/repo-inventory", headers=ALICE)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["space_id"] == "personal:alice" and d["counts"]["proposal"] == 6
    assert {c["provider"] for c in d["connections"]} == {"github", "forgejo"}
    assert GH_TOKEN not in r.text and FJ_TOKEN not in r.text
    assert forge_world["links"] == []
    writes = [c for c in forge_world["env"]["fake"].calls if c.method != "GET" and c.url.host != "mem0"]
    assert writes == [] or all(c.url.path.endswith("/user") for c in writes)


def test_confirm_applies_only_the_chosen_rows(client, forge_world):
    rep = client.get("/v1/code/repo-inventory", headers=ALICE).json()
    care = next(r for r in rep["rows"] if r["project_slug"] == "care")
    dry = client.post("/v1/code/repo-inventory/confirm", headers=ALICE,
                      json={"rows": [care["id"]], "dry_run": True}).json()
    assert dry["applied"][0]["id"] == care["id"] and forge_world["links"] == []
    out = client.post("/v1/code/repo-inventory/confirm", headers=ALICE,
                      json={"rows": [care["id"], "deadbeefdeadbeef"]}).json()
    assert [a["id"] for a in out["applied"]] == [care["id"]] and out["stale"] == ["deadbeefdeadbeef"]
    sent = forge_world["links"]
    assert [(s[1], s[2]["ref"], s[2]["role"]) for s in sent] == [
        ("alice", f"{GH}/octo/care", "primary"), ("alice", f"{FJ}/srv/care", "mirror")]
    assert all(s[0].endswith("/pr_care/links") for s in sent)


def test_only_the_code_owner(client, forge_world):
    assert client.get("/v1/code/repo-inventory", headers=BOB).status_code == 403
    r = client.post("/v1/code/repo-inventory/confirm", headers=BOB, json={"rows": ["x"]})
    assert r.status_code == 403 and forge_world["links"] == []
    assert client.get("/v1/code/repo-inventory",
                      headers={"Authorization": "Bearer sbmcp_all"}).status_code == 403
