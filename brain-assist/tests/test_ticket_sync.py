# SPDX-License-Identifier: MPL-2.0
"""Tracker sync, inbound (SPEC §68, design work-phase2 §6–§7).

* the GitHub provider: pagination, PRs skipped, ETag 304, errors as codes
  (never the body), never a link to another host;
* the engine: nothing before an explicit import; the import reads open
  issues + those closed in the last N days; later runs read changes since
  the cursors with ETags; comment-only changes; a tracker on a mirror, a
  missing connection, a rejected token pause it with a code; the token never
  reaches eri-brain-api;
* the routes: members read the status, owners/admins preview and import;
  another space or an unreadable project is 404;
* the identity routes forward to eri-brain-api as the person.
Fictional people and repositories only (alice owner, bob member)."""
import asyncio
import json
import time

import httpx
import pytest

from assist import spaces
from assist.code import forges
from assist.mcp_client import crypto
from assist.tickets import providers
from assist.tickets.providers import Credential, ProviderError
from assist.tickets.providers.github import GitHubProvider
from assist.tickets.sync import engine

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
WS2 = "ws_01JZZZZZZZZZZZZZZZZZZZZZZZ"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
PID = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
PID2 = "pr_01JBBBBBBBBBBBBBBBBBBBBBBB"
REPO = "https://github.com/acme-care/app"
API = "api.github.test/repos/acme-care/app"
TOKEN = "github_pat_SYNC00000000000000000000000000000000"
CID = "c0nn5ync0001"


def _issue(n, *, state="open", updated="2026-10-10T10:00:00Z", pr=False, comments=0, closed=None,
           labels=("bug",), author="outsider", assoc=None, utype="User"):
    d = {"id": 1000 + n, "node_id": f"I_{n}", "number": n, "html_url": f"{REPO}/issues/{n}",
         "title": f"Issue {n}", "body": "Corpo", "state": state, "state_reason": None,
         "labels": [{"name": x} for x in labels], "assignees": [], "user": {"login": author, "type": utype},
         **({"author_association": assoc} if assoc else {}),
         "created_at": "2026-09-01T10:00:00Z", "updated_at": updated, "closed_at": closed,
         "comments": comments}
    if pr:
        d["pull_request"] = {"url": "x"}
    return d


def _comment(cid, n, updated="2026-10-10T11:00:00Z", assoc="COLLABORATOR", login="octobob", utype="User"):
    return {"id": cid, "node_id": f"IC_{cid}", "issue_url": f"https://api.github.test/repos/acme-care/app/issues/{n}",
            "user": {"login": login, "type": utype}, "body": f"Commento {cid}", "created_at": updated,
            "updated_at": updated, **({"author_association": assoc} if assoc else {})}


def _ctx(user):
    if user not in ("alice", "bob"):
        return httpx.Response(404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
    return httpx.Response(200, json={
        "personal": False, "role": "owner" if user == "alice" else "member", "project_scope": "all",
        "projects": [], "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG,
                                  "name": "Lavoro", "instructions": "", "status": "active"},
        "readable": [SC, AG], "writable": [SC, AG]})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    return make_world(fake, monkeypatch, tmp_path)


def make_world(fake, monkeypatch, tmp_path):
    for k, v in {"SPACES_ENABLED": "1", "TICKETS_SYNC_ENABLED": "1", "TICKET_PROVIDERS": "github",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "MCP_SECRET_KEY": "k" * 40,
                 "CODE_GITHUB_API": "https://api.github.test", "CODE_GITHUB_WEB": "https://github.com",
                 "TICKETS_SYNC_POLL_S": "60"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    spaces.reset_cache()
    providers.reset_cache()
    engine.reset()
    now = time.time()
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
              "token_hint, login, check_json, created, updated, space_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (CID, SC, "github", "Acme", "", "", crypto.encrypt(TOKEN), "github…", "acme-bot",
               '{"ok": true}', now, now, WS))
    box = {"applied": [], "states": [], "gh": [], "mem0": [],
           "trackers": [{"project_id": PID, "ref": REPO, "space_id": WS, "project_key": "ACME",
                         "project_slug": "acme", "project_status": "active",
                         "meta": {"provider": "github", "connection_id": CID}, "primary": REPO,
                         "mirrors": [], "state": {"cursors": {}, "etags": {}, "imported_at": None}}]}

    def mem0_rec(req):
        box["mem0"].append((req.method, req.url.path, req.content.decode() if req.content else ""))

    def trackers(req):
        mem0_rec(req)
        return httpx.Response(200, json={"trackers": box["trackers"]})

    def state(req):
        mem0_rec(req)
        d = json.loads(req.content)
        box["states"].append(d)
        return httpx.Response(200, json={"ok": True})

    def apply(req):
        mem0_rec(req)
        d = json.loads(req.content)
        box["applied"].append(d)
        return httpx.Response(200, json={"created": True, "ticket_id": "tk_x", "changed": [],
                                         "conflicts": [], "comments": len(d["comments"])})

    fake.routes["GET mem0/v1/internal/tickets/sync/trackers"] = trackers
    fake.routes["PUT mem0/v1/internal/tickets/sync/state"] = state
    fake.routes["POST mem0/v1/internal/tickets/sync/apply"] = apply
    fake.routes["POST mem0/v1/internal/tickets/sync/outbox/claim"] = lambda r: httpx.Response(200, json={"rows": []})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: _ctx(r.url.params.get("as_user"))
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = lambda r: httpx.Response(200, json={
        "projects": [{"id": PID, "key": "ACME"}] + ([{"id": PID2}] if r.url.params.get("as_user") == "alice" else [])})
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")

    def gh(handler):
        def h(req):
            box["gh"].append((req.method, req.url.path, dict(req.url.params), dict(req.headers)))
            return handler(req)
        return h

    box["gh_routes"] = lambda key, handler: fake.routes.__setitem__(key, gh(handler))
    return box


def _run(coro):
    return asyncio.run(coro)


# ── provider ─────────────────────────────────────────────────────────────────

def test_github_pages_skip_nothing_but_mark_prs(world):
    prov = GitHubProvider()
    repo = prov.parse_ref("git@github.com:acme-care/app.git")
    assert repo.key == "github.com/acme-care/app"
    with pytest.raises(ProviderError) as e:
        prov.parse_ref("https://git.example.org/acme/app")
    assert e.value.code == "bad_ref"
    cred = Credential("pat", TOKEN, "https://api.github.test")

    def issues(req):
        if req.url.params.get("page") == "2":
            return httpx.Response(200, json=[_issue(3)])
        return httpx.Response(200, json=[_issue(1), _issue(2, pr=True)], headers={
            "ETag": 'W/"abc"', "Link": f'<https://{API}/issues?page=2>; rel="next"'})
    world["gh_routes"](f"GET {API}/issues", issues)
    page = _run(prov.changed_issues(cred, repo, "2026-10-01T00:00:00Z"))
    assert [i.number for i in page.items] == [1, 2, 3] and page.items[1].is_pull_request
    assert page.etag == 'W/"abc"' and not page.truncated
    first = world["gh"][0]
    assert first[2]["since"] == "2026-10-01T00:00:00Z" and first[2]["sort"] == "updated"
    assert first[3]["authorization"] == f"Bearer {TOKEN}"
    assert first[3]["x-github-api-version"] == "2022-11-28"


def test_github_carries_the_authors_association_and_account_type(world):
    """The sync's trust gate (eri-brain-api) reads these two; the provider only passes them on."""
    prov = GitHubProvider()
    repo = prov.parse_ref(REPO)
    cred = Credential("pat", TOKEN, "https://api.github.test")
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(200, json=[
        _issue(1, author="maint", assoc="owner"), _issue(2, author="ci-bot[bot]", assoc="NONE", utype="Bot"),
        _issue(3, author="someone", assoc=None)]))
    items = _run(prov.changed_issues(cred, repo, None)).items
    got = [(i.author, i.author_association, i.author_type) for i in items]
    assert got == [("maint", "OWNER", "User"), ("ci-bot[bot]", "NONE", "Bot"), ("someone", None, "User")]
    assert items[1].as_payload()["author_association"] == "NONE" and items[1].as_payload()["author_type"] == "Bot"
    world["gh_routes"](f"GET {API}/issues/comments", lambda r: httpx.Response(200, json=[
        _comment(5, 1, assoc="FIRST_TIME_CONTRIBUTOR", login="newbie"),
        _comment(6, 1, assoc=None, login="x", utype="Bot")]))
    cs = _run(prov.changed_comments(cred, repo, None)).items
    assert [(c.author, c.author_association, c.author_type) for c in cs] == [
        ("newbie", "FIRST_TIME_CONTRIBUTOR", "User"), ("x", None, "Bot")]
    assert cs[0].as_payload()["author_association"] == "FIRST_TIME_CONTRIBUTOR"


def test_github_304_and_errors_as_codes(world):
    prov, cred = GitHubProvider(), Credential("pat", TOKEN, "https://api.github.test")
    repo = prov.parse_ref(REPO)
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(304))
    page = _run(prov.changed_issues(cred, repo, "2026-10-01T00:00:00Z", 'W/"abc"'))
    assert page.not_modified and page.items == []
    assert world["gh"][-1][3]["if-none-match"] == 'W/"abc"'
    for resp, code in ((httpx.Response(401, text="Bad credentials " + TOKEN), "auth"),
                       (httpx.Response(403, headers={"Retry-After": "120"}), "rate_limited"),
                       (httpx.Response(403, headers={"X-RateLimit-Remaining": "0",
                                                     "X-RateLimit-Reset": str(int(time.time()) + 300)}),
                        "rate_limited"),
                       (httpx.Response(429), "rate_limited"),
                       (httpx.Response(403, text="nope"), "forbidden"),
                       (httpx.Response(404), "repo_not_found"),
                       (httpx.Response(502), "upstream")):
        world["gh_routes"](f"GET {API}/issues", lambda r, resp=resp: resp)
        with pytest.raises(ProviderError) as e:
            _run(prov.changed_issues(cred, repo, None))
        assert e.value.code == code and TOKEN not in str(e.value)
        if code == "rate_limited":
            assert e.value.retry_after > 0
    # a pagination link to another host is never followed (the token would go there)
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(
        200, json=[_issue(1)], headers={"Link": '<https://evil.example/x>; rel="next"'}))
    with pytest.raises(ProviderError) as e:
        _run(prov.changed_issues(cred, repo, None))
    assert e.value.code == "bad_answer"
    assert not any("evil" in g[1] for g in world["gh"])


# ── engine ───────────────────────────────────────────────────────────────────

def test_nothing_before_an_import(world):
    out = _run(engine.run_all())
    assert out.pop("outbox") == [] and list(out.values()) == [{"skipped": "not_imported"}]
    assert world["gh"] == [] and world["applied"] == []


def _imported(world, **state):
    world["trackers"][0]["state"] = {"cursors": {}, "etags": {}, "imported_at": "2026-10-10T09:00:00Z",
                                     **state}


def test_import_reads_open_and_recent_closed(world):
    _imported(world)
    now = time.time()
    recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 5 * 86400))
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 90 * 86400))

    def issues(req):
        if req.url.params["state"] == "open":
            return httpx.Response(200, json=[_issue(1, comments=1), _issue(2, pr=True)])
        assert req.url.params["since"]
        return httpx.Response(200, json=[_issue(3, state="closed", closed=recent),
                                         _issue(4, state="closed", closed=old)])
    world["gh_routes"](f"GET {API}/issues", issues)
    world["gh_routes"](f"GET {API}/issues/1/comments", lambda r: httpx.Response(200, json=[_comment(7, 1)]))
    out = _run(engine.run_tracker(world["trackers"][0], now=now))
    assert out["mode"] == "import" and out["issues"] == 2 and out["skipped_prs"] == 1, out
    assert [a["issue"]["number"] for a in world["applied"]] == [1, 3]
    a = world["applied"][0]
    assert a["project_id"] == PID and a["provider"] == "github" and a["repo_key"] == "github.com/acme-care/app"
    assert a["comments"] == [{"remote_id": "7", "author": "octobob", "body": "Commento 7",
                              "created_at": "2026-10-10T11:00:00Z", "updated_at": "2026-10-10T11:00:00Z",
                              "author_association": "COLLABORATOR", "author_type": "User"}]
    # the issue's own author is carried too (no association given by the forge: None, never invented)
    assert (a["issue"]["author_association"], a["issue"]["author_type"]) == (None, "User")
    st = world["states"][-1]
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
    assert st["cursors"] == {"issues_since": started, "comments_since": started}
    assert st["paused_reason"] is None and st["link_ref"] == REPO
    # the forge token never reaches eri-brain-api
    assert all(TOKEN not in body for _m, _p, body in world["mem0"])


def test_incremental_with_cursors_etags_and_comment_only_changes(world):
    _imported(world, cursors={"issues_since": "2026-10-10T00:00:00Z", "comments_since": "2026-10-10T00:00:00Z"},
              etags={"issues": 'W/"i1"', "comments": 'W/"c1"'})
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(
        200, json=[_issue(5, updated="2026-10-10T12:00:00Z"), _issue(6, pr=True, updated="2026-10-10T13:00:00Z")],
        headers={"ETag": 'W/"i2"'}))
    world["gh_routes"](f"GET {API}/issues/comments", lambda r: httpx.Response(
        200, json=[_comment(8, 9, "2026-10-10T14:00:00Z"), _comment(9, 5, "2026-10-10T12:30:00Z")],
        headers={"ETag": 'W/"c2"'}))
    world["gh_routes"](f"GET {API}/issues/9", lambda r: httpx.Response(200, json=_issue(9)))
    out = _run(engine.run_tracker(world["trackers"][0], now=time.time()))
    assert out["mode"] == "incremental" and out["issues"] == 1 and out["comment_issues"] == 1, out
    assert [a["issue"]["number"] for a in world["applied"]] == [5, 9]
    calls = {(g[1]): g for g in world["gh"]}
    assert calls[f"/repos/acme-care/app/issues"][3]["if-none-match"] == 'W/"i1"'
    assert calls[f"/repos/acme-care/app/issues"][2]["since"] == "2026-10-10T00:00:00Z"
    st = world["states"][-1]
    assert st["cursors"] == {"issues_since": "2026-10-10T13:00:00Z", "comments_since": "2026-10-10T14:00:00Z"}
    assert st["etags"] == {"issues": 'W/"i2"', "comments": 'W/"c2"'}


def test_not_modified_changes_nothing(world):
    _imported(world, cursors={"issues_since": "2026-10-10T00:00:00Z", "comments_since": "2026-10-10T00:00:00Z"},
              etags={"issues": 'W/"i1"', "comments": 'W/"c1"'})
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(304))
    world["gh_routes"](f"GET {API}/issues/comments", lambda r: httpx.Response(304))
    _run(engine.run_tracker(world["trackers"][0], now=time.time()))
    assert world["applied"] == []
    st = world["states"][-1]
    assert st["cursors"]["issues_since"] == "2026-10-10T00:00:00Z" and st["etags"]["issues"] == 'W/"i1"'
    # due again only after the poll interval
    assert _run(engine.run_tracker(world["trackers"][0], now=time.time())) == {"skipped": "backoff"}


@pytest.mark.parametrize("change,code", [
    ({"mirrors": ["git@github.com:acme-care/app.git"]}, "tracker_on_mirror"),
    ({"primary": None}, "no_primary"),
    ({"primary": "https://github.com/acme-care/other"}, "not_primary"),
    ({"meta": {"provider": "github", "connection_id": "c0nnm1ss1ng0"}}, "no_connection"),
    ({"meta": {"provider": "linear", "connection_id": CID}}, "provider_disabled")])
def test_paused_before_any_call(world, change, code):
    _imported(world)
    world["trackers"][0].update(change)
    out = _run(engine.run_tracker(world["trackers"][0], now=time.time()))
    assert out == {"error": code}
    assert world["gh"] == [] and world["applied"] == []
    assert world["states"][-1]["paused_reason"] == code


def test_rejected_token_pauses_the_connection(world):
    _imported(world, cursors={"issues_since": "2026-10-10T00:00:00Z"})
    other = json.loads(json.dumps(world["trackers"][0]))
    other.update(project_id=PID2, ref="https://github.com/acme-care/web", primary="https://github.com/acme-care/web")
    world["trackers"].append(other)
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(401, text="Bad credentials"))
    out = _run(engine.run_all(now=time.time()))
    assert out.pop("outbox") == []
    assert list(out.values()) == [{"error": "auth"}, {"skipped": "rate_limited"}]
    assert world["states"][-1]["paused_reason"] == "auth"
    assert len(world["gh"]) == 1


def test_rate_limit_waits_and_apply_failure_backs_off(world):
    _imported(world, cursors={"issues_since": "2026-10-10T00:00:00Z", "comments_since": "2026-10-10T00:00:00Z"})
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(429, headers={"Retry-After": "600"}))
    t = time.time()
    assert _run(engine.run_tracker(world["trackers"][0], now=t)) == {"error": "rate_limited"}
    assert _run(engine.run_tracker(world["trackers"][0], now=t + 300)) == {"skipped": "backoff"}
    engine.reset()
    world["gh_routes"](f"GET {API}/issues", lambda r: httpx.Response(200, json=[_issue(5)]))
    world["gh_routes"](f"GET {API}/issues/comments", lambda r: httpx.Response(200, json=[]))
    st0 = len(world["states"])
    # eri-brain-api fails the apply: the cursor stays, the tracker backs off
    orig = engine.mem0

    async def failing(method, path, **kw):
        if path.endswith("/apply"):
            raise engine.ApiError(502, "upstream.error", "HTTP 500")
        return await orig(method, path, **kw)
    engine.mem0 = failing
    try:
        out = _run(engine.run_tracker(world["trackers"][0], now=t))
    finally:
        engine.mem0 = orig
    assert out == {"error": "upstream.error"}
    new = world["states"][st0:]
    assert new and "cursors" not in new[-1] and new[-1]["last_error"] == "mem0.upstream.error"
    assert _run(engine.run_tracker(world["trackers"][0], now=t + 30)) == {"skipped": "backoff"}


# ── routes ───────────────────────────────────────────────────────────────────

HA = {"Authorization": "Bearer sbmcp_alice", "X-Brain-Space": WS}
HB = {"Authorization": "Bearer sbmcp_bob", "X-Brain-Space": WS}


def test_status_for_members(client, world):
    d = client.get(f"/v1/app/spaces/{WS}/projects/{PID}/tracker", headers=HB).json()
    assert d["sync_enabled"] is True and d["can_manage"] is False and d["providers"] == ["github"]
    t = d["trackers"][0]
    assert t["ref"] == REPO and t["imported"] is False and t["connection_id"] == CID
    assert TOKEN not in json.dumps(d)
    # a project bob cannot read, another space, no space header
    assert client.get(f"/v1/app/spaces/{WS}/projects/{PID2}/tracker", headers=HB).status_code == 404
    assert client.get(f"/v1/app/spaces/{WS2}/projects/{PID}/tracker", headers=HB).status_code == 404
    assert client.get(f"/v1/app/spaces/{WS}/projects/{PID}/tracker",
                      headers={"Authorization": "Bearer sbmcp_bob"}).status_code == 404


def test_preview_and_import_for_owners(client, world, monkeypatch):
    now = time.time()
    recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 2 * 86400))

    def issues(req):
        if req.url.params["state"] == "open":
            return httpx.Response(200, json=[_issue(1, labels=("bug", "ui")), _issue(2, pr=True),
                                             _issue(3, author="octobob", labels=())])
        return httpx.Response(200, json=[_issue(4, state="closed", closed=recent)])
    world["gh_routes"](f"GET {API}/issues", issues)
    world["gh_routes"](f"GET {API}", lambda r: httpx.Response(200, json={"private": False}))
    url = f"/v1/app/spaces/{WS}/projects/{PID}/tracker"
    assert client.get(url + "/preview", headers=HB).status_code == 403
    d = client.get(url + "/preview", headers=HA).json()
    assert (d["open"], d["closed_recent"], d["labels"], d["authors"]) == (2, 1, ["bug", "ui"], ["octobob", "outsider"])
    assert d["already_imported"] is False and d["import_closed_days"] == 30
    assert world["applied"] == []                                  # a dry run
    assert client.post(url + "/import", headers=HB, json={}).status_code == 403
    monkeypatch.setenv("TICKETS_SYNC_ENABLED", "0")
    r = client.post(url + "/import", headers=HA, json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "tracker.sync_disabled"
    monkeypatch.setenv("TICKETS_SYNC_ENABLED", "1")
    r = client.post(url + "/import", headers=HA, json={})
    assert r.status_code == 202 and r.json()["queued"] is True
    assert world["states"][-1] == {"project_id": PID, "link_ref": REPO, "provider": "github",
                                   "imported": True, "paused_reason": None, "last_error": None}
    # a tracker that cannot run is refused before anything is recorded
    world["trackers"][0]["mirrors"] = [REPO]
    n = len(world["states"])
    r = client.post(url + "/import", headers=HA, json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "tracker.tracker_on_mirror"
    assert len(world["states"]) == n


def test_identity_routes_forward_as_the_person(client, fake, world):
    seen = []

    def h(req):
        seen.append((req.method, req.url.path, req.headers.get("authorization"),
                     req.content.decode() if req.content else ""))
        return httpx.Response(200, json={"space_id": WS, "identities": []})
    fake.routes[f"GET mem0/v1/spaces/{WS}/sync/identities"] = h
    fake.routes[f"PUT mem0/v1/spaces/{WS}/sync/identities/github/octobob"] = h
    fake.routes[f"DELETE mem0/v1/spaces/{WS}/sync/identities/github/octobob"] = h
    base = f"/v1/app/spaces/{WS}/sync/identities"
    assert client.get(base, headers=HA).status_code == 200
    assert client.put(base + "/github/octobob", headers=HA, json={"user_id": "bob"}).status_code == 200
    assert client.delete(base + "/github/octobob", headers=HA).status_code == 200
    assert [s[0] for s in seen] == ["GET", "PUT", "DELETE"]
    assert all(s[2] == "Bearer sbmcp_alice" for s in seen) and json.loads(seen[1][3]) == {"user_id": "bob"}
    assert client.get(f"/v1/app/spaces/{WS}/sync/identities/../x", headers=HA).status_code == 404
