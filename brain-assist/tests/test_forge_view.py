# SPDX-License-Identifier: MPL-2.0
"""The «Codice» view of a project's primary repository (SPEC §63).

* read through the SPACE's connection for the primary's host (never a mirror,
  never a person's own connection); GETs only; the token never in the answer;
* cached per repo; ETags reused (a 304 costs nothing on GitHub);
* the forge's rate limit respected: below the threshold or on 429 the view
  stops calling and serves the last answer as `stale`;
* each part fails alone; Forgejo without Actions → `ci_available: false`;
* in the hub: the `code` section and `GET …/code`, for everyone who reads the
  project; ERI Code sessions only with the code permission.
Fictional repositories only («acme/care»)."""
import json

import httpx
import pytest

from assist.code import forge_view as fv
from assist.code import forges

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
TOKEN = "ghp_SECRETSECRETSECRETSECRET"
GH = {"id": "c-gh", "provider": "github", "base_url": "", "public_url": "", "space_id": WS}
FJ = {"id": "c-fj", "provider": "forgejo", "base_url": "https://forge.example", "public_url": "",
      "space_id": WS}
PRIMARY = {"url": "https://github.com/acme/care", "provider": "github", "owner": "acme", "repo": "care"}
FPRIMARY = {"url": "https://forge.example/acme/care", "provider": "forgejo", "owner": "acme", "repo": "care"}


@pytest.fixture
def forge(fake, monkeypatch):
    monkeypatch.setenv("CODE_FORGE_HOSTS", "forge.example")   # these mocks route by host name: no DNS pinning here (see test_code_forges)
    fv.reset_cache()
    box = {"conns": [GH, FJ], "calls": [], "remaining": "4999", "status": {}, "etag": True}
    monkeypatch.setattr(forges, "space_rows", lambda sid: list(box["conns"]) if sid == WS else [])
    monkeypatch.setattr(forges, "token_of", lambda r: TOKEN)

    def route(payload):
        def h(req):
            box["calls"].append((req.method, req.url.host, req.url.path, req.headers.get("if-none-match"),
                                 req.headers.get("authorization")))
            st = box["status"].get(req.url.path, 200)
            hdr = {"x-ratelimit-remaining": box["remaining"], "x-ratelimit-reset": "9999999999"}
            if box["etag"]:
                hdr["etag"] = '"e-' + req.url.path.replace("/", "-") + '"'
            if req.headers.get("if-none-match") and box["etag"]:
                return httpx.Response(304, headers=hdr)
            if st != 200:
                return httpx.Response(st, json={"message": "x"}, headers=hdr)
            return httpx.Response(200, json=payload, headers=hdr)
        return h

    g = "api.github.com/repos/acme/care"
    fake.routes[f"GET {g}"] = route({"full_name": "acme/care", "default_branch": "main", "private": True,
                                     "html_url": "https://github.com/acme/care", "open_issues_count": 3})
    fake.routes[f"GET {g}/pulls"] = route([{"number": 7, "title": "Fix login", "draft": False,
                                            "user": {"login": "octo"}, "html_url": "https://github.com/acme/care/pull/7",
                                            "head": {"ref": "eri/code/ACME-1"}, "base": {"ref": "main"}}])
    fake.routes[f"GET {g}/actions/runs"] = route({"workflow_runs": [
        {"id": 1, "name": "CI", "status": "completed", "conclusion": "success", "head_branch": "main",
         "html_url": "https://github.com/acme/care/actions/runs/1"}]})
    fake.routes[f"GET {g}/branches"] = route([{"name": "main", "commit": {"sha": "abc"}, "protected": True}])
    fake.routes[f"GET {g}/commits"] = route([])
    fake.routes[f"GET {g}/forks"] = route([])
    f = "forge.example/api/v1/repos/acme/care"
    fake.routes[f"GET {f}"] = route({"full_name": "acme/care", "default_branch": "main", "private": False})
    fake.routes[f"GET {f}/pulls"] = route([])
    fake.routes[f"GET {f}/branches"] = route([{"name": "main", "commit": {"id": "def"}}])
    fake.routes[f"GET {f}/actions/tasks"] = route({"workflow_runs": [
        {"id": 9, "display_title": "build", "status": "failure", "head_branch": "main"}]})
    fake.routes[f"GET {f}/commits"] = route([])
    fake.routes[f"GET {f}/forks"] = route([])
    return box


async def _sum(primary=PRIMARY):
    return await fv.summary(WS, primary)


def test_github_summary_and_no_token_in_it(forge):
    import asyncio
    d = asyncio.run(_sum())
    assert d["available"] is True and d["provider"] == "github" and d["errors"] == {}
    assert d["repo"]["default_branch"] == "main" and d["repo"]["private"] is True
    assert d["pulls"][0]["number"] == 7 and d["pulls"][0]["head"] == "eri/code/ACME-1"
    assert d["ci"][0]["conclusion"] == "success" and d["branches"][0]["sha"] == "abc"
    assert TOKEN not in json.dumps(d)
    assert all(m == "GET" for m, *_ in forge["calls"])
    assert {h for _m, h, *_ in forge["calls"]} == {"api.github.com"}      # the primary's host only


def test_cache_then_etag_then_rate_limit(forge, monkeypatch):
    import asyncio
    asyncio.run(_sum())
    n = len(forge["calls"])
    assert asyncio.run(_sum())["cached"] is True and len(forge["calls"]) == n      # cached: no call
    fv._CACHE.clear()
    d = asyncio.run(_sum())                                                          # ETags: 304s
    assert d["pulls"][0]["number"] == 7
    assert all(c[3] for c in forge["calls"][n:])                                     # If-None-Match sent
    # few calls left on the forge: stop calling, serve the last answer as stale
    fv._CACHE.clear()
    fv._ETAGS.clear()
    forge["remaining"] = "5"
    asyncio.run(_sum())
    m = len(forge["calls"])
    fv._CACHE.clear()
    fv._CACHE[(GH["id"], "acme/care")] = (0, {"available": True, "repo": {"full_name": "acme/care"},
                                               "errors": {}})
    d = asyncio.run(_sum())
    assert len(forge["calls"]) == m and d["stale"] is True and d["errors"]["pulls"] == "rate_limited"


def test_429_pauses_the_connection(forge):
    import asyncio
    forge["status"]["/repos/acme/care/pulls"] = 429
    d = asyncio.run(_sum())
    assert d["errors"].get("pulls") == "rate_limited"
    assert fv._PAUSED.get(GH["id"], 0) > 0


def test_parts_fail_alone_and_denied_is_reported(forge):
    import asyncio
    forge["status"]["/repos/acme/care/branches"] = 500
    forge["status"]["/repos/acme/care/actions/runs"] = 403
    forge["etag"] = False
    d = asyncio.run(_sum())
    assert d["errors"] == {"branches": "code.forge_error", "ci": "code.forge_denied"}
    assert d["pulls"] and d["repo"]


def test_forgejo_and_no_actions(forge):
    import asyncio
    d = asyncio.run(_sum(FPRIMARY))
    assert d["provider"] == "forgejo" and d["ci"][0]["conclusion"] == "failure"
    assert d["ci_available"] is True and d["branches"][0]["sha"] == "def"
    assert all(c[4] == f"token {TOKEN}" for c in forge["calls"])
    fv.reset_cache()
    forge["status"]["/api/v1/repos/acme/care/actions/tasks"] = 404
    d = asyncio.run(_sum(FPRIMARY))
    assert d["ci"] == [] and d["ci_available"] is False and "ci" not in d["errors"]


def test_no_connection_for_the_host_or_no_primary(forge):
    import asyncio
    forge["conns"] = [FJ]
    d = asyncio.run(_sum())
    assert d == {"available": False, "reason": "no_connection",
                 "repo": {"url": PRIMARY["url"], "provider": "github"}}
    assert asyncio.run(fv.summary(WS, None)) == {"available": False, "reason": "no_primary"}
    assert not forge["calls"]


def test_another_space_has_no_connection(forge):
    import asyncio
    d = asyncio.run(fv.summary("ws_01JZZZZZZZZZZZZZZZZZZZZZZ0", PRIMARY))
    assert d["reason"] == "no_connection" and not forge["calls"]


def test_github_non_fork_has_no_upstream(forge):
    import asyncio
    d = asyncio.run(_sum())
    assert d["available"] is True
    assert "upstream" not in d
    assert "commits" in d  # but commits/forks should exist
    assert "forks" in d




def test_github_fork_commits_forks_and_upstream(forge, fake):
    import asyncio
    calls = []
    g = "api.github.com/repos/bob/care"
    fake.routes[f"GET {g}"] = lambda r: httpx.Response(200, json={
        "full_name": "bob/care", "default_branch": "dev", "fork": True, "forks_count": 2,
        "parent": {"full_name": "acme/care", "html_url": "https://github.com/acme/care", "default_branch": "main"}})
    for part in ("pulls", "branches"):
        fake.routes[f"GET {g}/{part}"] = lambda r: httpx.Response(200, json=[])
    fake.routes[f"GET {g}/actions/runs"] = lambda r: httpx.Response(200, json={"workflow_runs": []})
    fake.routes[f"GET {g}/commits"] = lambda r: httpx.Response(200, json=[
        {"sha": "a" * 40, "html_url": "https://github.com/bob/care/commit/a",
         "commit": {"message": "Fix login\n\nbody", "author": {"name": "alice", "date": "2026-10-20T10:00:00Z"}}}])
    fake.routes[f"GET {g}/forks"] = lambda r: httpx.Response(200, json=[
        {"full_name": "carol/care", "html_url": "https://github.com/carol/care", "owner": {"login": "carol"}}])

    def compare(req):
        calls.append((req.url.path, dict(req.url.params)))
        return httpx.Response(forge["cmp"], json={"ahead_by": 3, "behind_by": 1, "status": "diverged"})
    fake.routes["GET api.github.com/repos/acme/care/compare/main...bob:dev"] = compare
    forge["cmp"] = 200
    d = asyncio.run(_sum({**PRIMARY, "url": "https://github.com/bob/care", "owner": "bob"}))
    assert d["repo"]["fork"] is True and d["repo"]["parent"]["full_name"] == "acme/care"
    assert d["commits"][0]["short"] == "a" * 7 and d["commits"][0]["message"] == "Fix login"
    assert d["commits"][0]["author"] == "alice" and d["forks"][0]["owner"] == "carol"
    assert d["upstream"] == {"full_name": "acme/care", "url": "https://github.com/acme/care",
                             "default_branch": "main", "ahead_by": 3, "behind_by": 1, "status": "diverged"}
    assert calls and calls[0][1].get("per_page") == "1"
    fv.reset_cache()
    fv._ETAGS.clear()
    forge["cmp"] = 500                                       # a failing compare fails alone
    d = asyncio.run(_sum({**PRIMARY, "url": "https://github.com/bob/care", "owner": "bob"}))
    assert "upstream" in d["errors"] and "ahead_by" not in d["upstream"] and d["commits"]


def test_forgejo_fork_has_upstream_without_compare(forge, fake):
    import asyncio
    f = "forge.example/api/v1/repos/acme/care"
    fake.routes[f"GET {f}"] = lambda r: httpx.Response(200, json={
        "full_name": "acme/care", "default_branch": "main", "fork": True,
        "parent": {"full_name": "up/care", "html_url": "https://forge.example/up/care", "default_branch": "main"}})
    d = asyncio.run(_sum(FPRIMARY))
    assert d["upstream"]["full_name"] == "up/care" and "ahead_by" not in d["upstream"]
    assert not any("compare" in c[2] for c in forge["calls"])
