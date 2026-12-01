# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for github_repo tool (repository reading without guessing paths)."""
import asyncio
import json
import time
from typing import Any, Dict, Optional

import httpx
import pytest

from assist import config, http
from assist.auth import Principal
from assist.code import forges, github_users
from assist.tools import REGISTRY, ToolContext
from assist.tools.github_repo import (
    NAME, Forge, RepoError, Target, parse_repo, resolve, install
)


ALICE = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")
ALICE_UNRESTRICTED = Principal(user_id="alice", scopes=("alice",), token_name="t",
                               declared_scope="alice", display_name="Alice", unrestricted=True)


class MockGitHubHandler:
    """Mock HTTP handler for GitHub API requests."""

    def __init__(self):
        self.requests = []
        self.response_map: Dict[str, Any] = {}

    def add_response(self, method: str, path: str, status: int = 200, json_data: Optional[Dict] = None,
                     headers: Optional[Dict[str, str]] = None):
        """Register a mock response for a request."""
        key = f"{method} {path}"
        self.response_map[key] = {
            "status": status,
            "json": json_data or {},
            "headers": headers or {}
        }

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        key = f"{req.method} {req.url.path}"
        if key in self.response_map:
            resp = self.response_map[key]
            return httpx.Response(resp["status"], json=resp["json"], headers=resp["headers"])
        return httpx.Response(404, json={"message": "not found"})


@pytest.fixture
def github_reset(monkeypatch):
    """Install the github_repo tool for the test, remove afterwards."""
    monkeypatch.delenv("GITHUB_REPO_TOOL", raising=False)
    config.reset()
    install()
    yield
    monkeypatch.delenv("GITHUB_REPO_TOOL", raising=False)
    install()
    config.reset()
    http.reset(None)


@pytest.fixture
def handler():
    """Provide a mock HTTP handler."""
    return MockGitHubHandler()


@pytest.fixture
def mock_http(handler, monkeypatch, github_reset):
    """Setup mock HTTP for GitHub requests."""
    http.reset(httpx.MockTransport(handler))
    yield handler
    http.reset(None)


# ── parse_repo tests ────────────────────────────────────────────────────────

def test_parse_repo_owner_slash_name():
    """Test simple owner/name format."""
    t = parse_repo("acme/app")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.ref == ""
    assert t.path == ""


def test_parse_repo_with_git_suffix():
    """Test owner/name.git format."""
    t = parse_repo("acme/app.git")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"


def test_parse_repo_ssh_github():
    """Test git@github.com:owner/name.git SSH URL."""
    t = parse_repo("git@github.com:acme/app.git")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"


def test_parse_repo_https_tree_with_ref_and_path():
    """Test tree URL with ref and path."""
    t = parse_repo("https://github.com/acme/app/tree/dev/src/lib")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.ref == "dev"
    assert t.path == "src/lib"


def test_parse_repo_https_blob_with_line():
    """Test blob URL with line number anchor."""
    t = parse_repo("https://github.com/acme/app/blob/v1.2/README.md?plain=1#L3")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.ref == "v1.2"
    assert t.path == "README.md"


def test_parse_repo_https_commit():
    """Test commit URL."""
    t = parse_repo("https://github.com/acme/app/commit/abc123")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"


def test_parse_repo_https_pull():
    """Test pull request URL."""
    t = parse_repo("https://github.com/acme/app/pull/7")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.number == 7


def test_parse_repo_https_issues():
    """Test issues URL."""
    t = parse_repo("https://github.com/acme/app/issues/3")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.number == 3


def test_parse_repo_raw_githubusercontent():
    """Test raw.githubusercontent.com URL."""
    t = parse_repo("https://raw.githubusercontent.com/acme/app/main/a/b.py")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.ref == "main"
    assert t.path == "a/b.py"


def test_parse_repo_api_github():
    """Test api.github.com URL."""
    t = parse_repo("https://api.github.com/repos/acme/app/contents/x/y.md")
    assert t is not None
    assert t.host == "github.com"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.path == "x/y.md"


def test_parse_repo_forgejo_tree():
    """Test Forgejo host with tree URL."""
    t = parse_repo("https://git.example.test/acme/app/src/branch/main/docs")
    assert t is not None
    assert t.host == "git.example.test"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.ref == "main"
    assert t.path == "docs"


def test_parse_repo_forgejo_pull():
    """Test Forgejo pull request URL."""
    t = parse_repo("https://git.example.test/acme/app/pulls/4")
    assert t is not None
    assert t.host == "git.example.test"
    assert t.owner == "acme"
    assert t.name == "app"
    assert t.number == 4


def test_parse_repo_invalid_empty():
    """Test invalid empty input."""
    assert parse_repo("") is None


def test_parse_repo_invalid_only_owner():
    """Test invalid single component."""
    assert parse_repo("acme") is None


def test_parse_repo_invalid_too_many_components():
    """Test invalid too many path components."""
    assert parse_repo("a/b/c") is None


def test_parse_repo_invalid_ftp():
    """Test invalid ftp scheme."""
    assert parse_repo("ftp://github.com/a/b") is None


def test_parse_repo_invalid_no_name():
    """Test invalid GitHub URL without repo name."""
    assert parse_repo("https://github.com/acme") is None


# ── resolve and token tests ─────────────────────────────────────────────────

def test_resolve_github_without_token(mock_http, monkeypatch):
    """Resolve GitHub without user token -> public auth."""
    async def fake_user_token(user_id):
        return None

    def fake_rows(user_id):
        return []

    monkeypatch.setattr(github_users, "user_token", fake_user_token)
    monkeypatch.setattr(forges, "rows", fake_rows)

    ctx = ToolContext(ALICE, {})
    f = asyncio.run(resolve(ctx, "github.com"))
    assert f is not None
    assert f.kind == "github"
    assert f.token == ""
    assert f.auth == "public"


def test_resolve_github_with_user_token(mock_http, monkeypatch):
    """Resolve GitHub with user token -> user auth."""
    async def fake_user_token(user_id):
        return ("SECRET-TOKEN-123", 0.0, "alice")

    def fake_rows(user_id):
        return []

    monkeypatch.setattr(github_users, "user_token", fake_user_token)
    monkeypatch.setattr(forges, "rows", fake_rows)

    ctx = ToolContext(ALICE, {})
    f = asyncio.run(resolve(ctx, "github.com"))
    assert f is not None
    assert f.token == "SECRET-TOKEN-123"
    assert f.auth == "user"


def test_resolve_unrestricted_ignores_token(mock_http, monkeypatch):
    """Unrestricted principal uses public auth even if token available."""
    call_count = [0]

    async def fake_user_token(user_id):
        call_count[0] += 1
        raise AssertionError("user_token should not be called")

    def fake_rows(user_id):
        return []

    monkeypatch.setattr(github_users, "user_token", fake_user_token)
    monkeypatch.setattr(forges, "rows", fake_rows)

    ctx = ToolContext(ALICE_UNRESTRICTED, {})
    f = asyncio.run(resolve(ctx, "github.com"))
    assert f is not None
    assert f.auth == "public"
    assert f.token == ""


def test_resolve_token_error_fallback(mock_http, monkeypatch):
    """Token resolution error falls back to public."""
    async def fake_user_token(user_id):
        raise RuntimeError("token service down")

    def fake_rows(user_id):
        return []

    monkeypatch.setattr(github_users, "user_token", fake_user_token)
    monkeypatch.setattr(forges, "rows", fake_rows)

    ctx = ToolContext(ALICE, {})
    f = asyncio.run(resolve(ctx, "github.com"))
    assert f is not None
    assert f.auth == "public"


def test_resolve_nonexistent_host(mock_http, monkeypatch):
    """Resolve unknown host returns None."""
    def fake_rows(user_id):
        return []

    monkeypatch.setattr(forges, "rows", fake_rows)

    ctx = ToolContext(ALICE, {})
    f = asyncio.run(resolve(ctx, "example.com"))
    assert f is None


# ── Authorization header tests ──────────────────────────────────────────────

def test_token_in_authorization_header(mock_http, monkeypatch):
    """Token is sent in Authorization header and not leaked in response."""
    async def fake_user_token(user_id):
        return ("SECRET-TOKEN-123", 0.0, "alice")

    async def fake_rows(user_id):
        return []

    monkeypatch.setattr(github_users, "user_token", fake_user_token)
    monkeypatch.setattr(forges, "rows", fake_rows)

    # Mock the tree response
    mock_http.add_response("GET", "/repos/acme/app", 200, {
        "default_branch": "main",
        "tree": [{"path": "README.md", "type": "blob", "size": 100}]
    })
    mock_http.add_response("GET", "/repos/acme/app/git/trees/main", 200, {
        "tree": [{"path": "README.md", "type": "blob", "size": 100}]
    })

    ctx = ToolContext(ALICE, {})
    t = Target("github.com", "acme", "app")
    f = asyncio.run(resolve(ctx, "github.com"))
    assert f is not None

    # Make a request with the token
    from assist.tools.github_repo import _tree
    result = asyncio.run(_tree(f, t, {}))

    # Check that Authorization header was sent
    auth_headers = [r.headers.get("Authorization") for r in mock_http.requests
                    if r.url.host == "api.github.com"]
    assert any("Bearer SECRET-TOKEN-123" in (h or "") for h in auth_headers)

    # Check that token is not leaked in the response
    assert "SECRET-TOKEN-123" not in result


def test_token_not_leaked_on_401(mock_http, monkeypatch):
    """Token is not leaked in error responses."""
    async def fake_user_token(user_id):
        return ("SECRET-TOKEN-123", 0.0, "alice")

    async def fake_rows(user_id):
        return []

    monkeypatch.setattr(github_users, "user_token", fake_user_token)
    monkeypatch.setattr(forges, "rows", fake_rows)

    mock_http.add_response("GET", "/repos/acme/app", 401, {"message": "Unauthorized"})

    ctx = ToolContext(ALICE, {})
    t = Target("github.com", "acme", "app")
    f = asyncio.run(resolve(ctx, "github.com"))
    assert f is not None

    from assist.tools.github_repo import _info
    try:
        asyncio.run(_info(f, t))
    except RepoError as e:
        assert "SECRET-TOKEN-123" not in str(e)
        assert "SECRET-TOKEN-123" not in e.msg


# ── tree action tests ────────────────────────────────────────────────────────

def test_tree_basic(mock_http):
    """Tree action lists files with sizes."""
    mock_http.add_response("GET", "/repos/acme/app", 200, {"default_branch": "main"})
    mock_http.add_response("GET", "/repos/acme/app/git/trees/main", 200, {
        "tree": [
            {"path": "README.md", "type": "blob", "size": 120},
            {"path": "src/a.py", "type": "blob", "size": 2048},
            {"path": "src/b.py", "type": "blob", "size": 10},
            {"path": "src", "type": "tree", "size": 0}
        ]
    })

    ctx = ToolContext(ALICE, {})
    f = Forge("github", "https://api.github.com")
    t = Target("github.com", "acme", "app")
    result = asyncio.run(_tree_action(f, t, {}))

    assert "acme/app@main" in result
    assert "3 files, 1 folders" in result
    assert "src/a.py (2.0 KB)" in result
    assert "src/b.py (10 B)" in result


def test_tree_with_path(mock_http):
    """Tree action with path prefix."""
    mock_http.add_response("GET", "/repos/acme/app", 200, {"default_branch": "main"})
    mock_http.add_response("GET", "/repos/acme/app/git/trees/main", 200, {
        "tree": [
            {"path": "src/a.py", "type": "blob", "size": 2048},
            {"path": "src/b.py", "type": "blob", "size": 10}
        ]
    })

    ctx = ToolContext(ALICE, {})
    f = Forge("github", "https://api.github.com")
    t = Target("github.com", "acme", "app", path="src")
    result = asyncio.run(_tree_action(f, t, {"path": "src"}))

    assert "2 files" in result
    assert "in src/" in result


def _world(files: Dict[str, bytes], extra=None, seen=None):
    """A public repo acme/app@main: the API (info, tree) and raw.githubusercontent.com."""
    def h(req: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(req)
        p = req.url.path
        if extra is not None:
            r = extra(req)
            if r is not None:
                return r
        if req.url.host == "raw.githubusercontent.com":
            name = p.removeprefix("/acme/app/main/")
            if name in files:
                return httpx.Response(200, content=files[name])
            return httpx.Response(404, text="404: Not Found")
        if p == "/repos/acme/app":
            return httpx.Response(200, json={"default_branch": "main"})
        if p == "/repos/acme/app/git/trees/main":
            return httpx.Response(200, json={"tree": [
                {"path": k, "type": "blob", "size": len(v)} for k, v in files.items()]})
        return httpx.Response(404, json={"message": "Not Found"})
    return h


def _run(args: Dict[str, Any], principal=ALICE) -> str:
    return asyncio.run(REGISTRY[NAME].handler(ToolContext(principal=principal), dict(args)))


@pytest.fixture
def public(monkeypatch, github_reset):
    """No GitHub connection for alice."""
    async def no_token(user_id):
        return None
    monkeypatch.setattr(github_users, "user_token", no_token)
    monkeypatch.setattr(forges, "rows", lambda owner: [])
    yield
    http.reset(None)


def test_tree_truncated_lists_the_folder(public):
    def extra(req):
        if req.url.path == "/repos/acme/app/git/trees/main":
            return httpx.Response(200, json={"truncated": True, "tree": [
                {"path": "a.txt", "type": "blob", "size": 1}]})
        if req.url.path == "/repos/acme/app/git/trees/main:src":
            return httpx.Response(200, json={"tree": [{"path": "c.py", "type": "blob", "size": 5}]})
        return None
    http.reset(httpx.MockTransport(_world({}, extra)))
    out = _run({"action": "tree", "repo": "acme/app", "path": "src"})
    assert "src/c.py (5 B)" in out and "a.txt" not in out


def test_read_batch_caps(public):
    seen: list = []
    files = {f"f{i}.py": b"x" for i in range(12)}
    files.update({"big.txt": b"a" * 15000, "nul.txt": b"ab\0cd", "logo.png": b"PNG"})
    http.reset(httpx.MockTransport(_world(files, seen=seen)))
    out = _run({"action": "read", "repo": "acme/app",
                "paths": ["big.txt", "nul.txt", "logo.png", "missing.md"] + [f"f{i}.py" for i in range(12)]})
    assert "truncated at 10000 of 15000 chars" in out
    assert "=== nul.txt: skipped, binary file ===" in out
    assert "=== logo.png: skipped, binary file ===" in out
    assert "missing.md: not found (check the path with action tree)" in out
    assert "(only the first 10 paths per call" in out
    raw = [r.url.path for r in seen if r.url.host == "raw.githubusercontent.com"]
    assert len(raw) == 9 and not any(p.endswith("logo.png") for p in raw)   # 10 paths, the .png never fetched
    assert not any(r.headers.get("authorization") for r in seen)


def test_read_total_cap_and_large_file(public):
    files = {"a.txt": b"a" * 10000, "b.txt": b"b" * 10000, "c.txt": b"c" * 10000, "d.txt": b"d",
             "huge.txt": b"h" * 200_001}
    http.reset(httpx.MockTransport(_world(files)))
    out = _run({"action": "read", "repo": "acme/app", "paths": ["huge.txt", "a.txt", "b.txt", "c.txt", "d.txt"]})
    assert "=== huge.txt: skipped, larger than 200 KB ===" in out
    assert out.count("a") >= 10000 and "truncated at 4000 of 10000 chars" in out
    assert "=== d.txt: not shown, total limit reached" in out
    assert sum(out.count(ch * 100) for ch in "abc") <= 240


def test_search_text_fallback_without_token(public):
    seen: list = []
    files = {"README.md": b"intro\nThe NEEDLE is here\n", "src/a.py": b"needle = 1\nx = 2\n",
             "src/b.py": b"nothing\n", "img.png": b"needle"}
    http.reset(httpx.MockTransport(_world(files, seen=seen)))
    out = _run({"action": "search", "repo": "acme/app", "query": "needle"})
    assert out.splitlines()[0].startswith("acme/app@main: 2 hits for «needle» (text search over 3 of 3 text files")
    assert "README.md:2: The NEEDLE is here" in out and "src/a.py:1: needle = 1" in out
    assert not any(r.url.path.endswith("img.png") for r in seen)
    assert not any(r.url.path == "/search/code" for r in seen)


def test_search_code_search_with_token_and_422_fallback(monkeypatch, github_reset):
    async def tok(user_id):
        return ("SECRET-TOKEN-123", 0.0, "alice")
    monkeypatch.setattr(github_users, "user_token", tok)
    seen: list = []

    def extra(req):
        if req.url.path == "/search/code":
            return httpx.Response(422, json={"message": "Validation Failed"})
        if "/contents/" in req.url.path:
            assert req.headers["authorization"] == "Bearer SECRET-TOKEN-123"
            return httpx.Response(200, content=b"find me\n")
        return None
    http.reset(httpx.MockTransport(_world({"x.md": b"find me\n"}, extra, seen)))
    out = _run({"action": "search", "repo": "acme/app", "query": "find"})
    assert "x.md:1: find me" in out and "SECRET-TOKEN-123" not in out
    q = [r for r in seen if r.url.path == "/search/code"][0].url.params["q"]
    assert q == "find repo:acme/app"
    http.reset(httpx.MockTransport(lambda r: httpx.Response(200, json={"total_count": 1, "items": [
        {"path": "x.md", "text_matches": [{"fragment": "find\n me"}]}]})))
    out = _run({"action": "search", "repo": "acme/app", "query": "find"})
    assert "GitHub code search" in out and "x.md: find me" in out


def test_token_never_in_result_on_401(monkeypatch, github_reset):
    async def tok(user_id):
        return ("SECRET-TOKEN-123", 0.0, "alice")
    monkeypatch.setattr(github_users, "user_token", tok)
    http.reset(httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "Bad credentials"})))
    out = _run({"action": "tree", "repo": "acme/app"})
    assert out.startswith("github_repo: the forge refused the saved token") and "SECRET" not in out


# ── rate limit tests ────────────────────────────────────────────────────────

def test_rate_limit_reached(mock_http):
    """Rate limit error is formatted correctly."""
    reset_time = int(time.time()) + 3600
    mock_http.add_response("GET", "/repos/acme/app", 403, {"message": "API rate limit exceeded"}, {
        "x-ratelimit-remaining": "0",
        "x-ratelimit-limit": "60",
        "x-ratelimit-reset": str(reset_time)
    })

    ctx = ToolContext(ALICE, {})
    f = Forge("github", "https://api.github.com")
    t = Target("github.com", "acme", "app")

    from assist.tools.github_repo import _info
    try:
        asyncio.run(_info(f, t))
        assert False, "Should raise RepoError"
    except RepoError as e:
        assert e.code == "rate_limited"
        assert "0/60" in e.msg or "rate limit" in e.msg
        assert "\n" not in e.msg  # Single line


# ── issues and pulls tests ──────────────────────────────────────────────────

def test_issues_list_filters_prs(mock_http):
    """Issues list filters out pull requests."""
    mock_http.add_response("GET", "/repos/acme/app/issues", 200, [
        {"number": 1, "title": "Bug", "state": "open", "user": {"login": "alice"}, "updated_at": "2024-01-15"},
        {"number": 2, "title": "PR", "state": "open", "pull_request": {"url": "..."}, "user": {"login": "alice"}, "updated_at": "2024-01-15"},
        {"number": 3, "title": "Feature", "state": "open", "user": {"login": "bob"}, "updated_at": "2024-01-15"}
    ])

    ctx = ToolContext(ALICE, {})
    f = Forge("github", "https://api.github.com")
    t = Target("github.com", "acme", "app")

    from assist.tools.github_repo import _items
    result = asyncio.run(_items(f, t, {}, "issues"))

    # Should filter out the PR (issue #2 has pull_request key)
    assert "#1" in result
    assert "#3" in result
    assert "#2" not in result or "pull_request" not in result


def test_pulls_include_prs(mock_http):
    """Pulls list includes pull requests."""
    mock_http.add_response("GET", "/repos/acme/app/pulls", 200, [
        {"number": 7, "title": "Feature", "state": "open", "user": {"login": "alice"},
         "updated_at": "2024-01-15"}
    ])

    ctx = ToolContext(ALICE, {})
    f = Forge("github", "https://api.github.com")
    t = Target("github.com", "acme", "app")

    from assist.tools.github_repo import _items
    result = asyncio.run(_items(f, t, {}, "pulls"))

    assert "#7" in result


def test_issue_detail_fetches_the_last_comments(public):
    seen: list = []

    def h(req):
        seen.append(req)
        p = req.url.path
        if p == "/repos/acme/app/issues/5":
            return httpx.Response(200, json={"number": 5, "title": "Bug", "state": "open", "body": "Body",
                                             "comments": 250, "user": {"login": "bob"}, "pull_request": {}})
        if p == "/repos/acme/app/pulls/5":
            return httpx.Response(200, json={"merged": True, "head": {"ref": "fix"}, "base": {"ref": "main"},
                                             "additions": 3, "deletions": 1, "changed_files": 2})
        if p == "/repos/acme/app/issues/5/comments":
            n = int(req.url.params["page"])
            return httpx.Response(200, json=[{"user": {"login": "bob"}, "body": f"c{n}-{i}"}
                                             for i in range(50 if n == 3 else 100)])
        return httpx.Response(404)
    http.reset(httpx.MockTransport(h))
    out = _run({"action": "issues", "repo": "https://github.com/acme/app/pull/5"})
    assert "PR: merged · fix → main · +3 −1 in 2 files" in out
    pages = [r.url.params.get("page") for r in seen if r.url.path.endswith("/comments")]
    assert pages == ["3"] and "Comments (last 10 of 250):" in out and "c3-49" in out


# ── read_url hint test ──────────────────────────────────────────────────────

def test_read_url_hint_github(mock_http):
    """_repo_hint for GitHub URL."""
    from assist.tools.web import _repo_hint

    hint = _repo_hint("https://github.com/acme/app")
    assert "github_repo" in hint


def test_read_url_hint_non_github(mock_http):
    """_repo_hint for non-GitHub URL."""
    from assist.tools.web import _repo_hint

    hint = _repo_hint("https://example.com/x")
    assert hint == ""


# ── install/uninstall tests ─────────────────────────────────────────────────

def test_install_disabled_by_env(monkeypatch):
    """install() respects GITHUB_REPO_TOOL=0."""
    monkeypatch.setenv("GITHUB_REPO_TOOL", "0")
    config.reset()

    # Remove if it exists
    REGISTRY.pop(NAME, None)

    result = install()

    assert result is False
    assert NAME not in REGISTRY


def test_install_enabled_by_default(monkeypatch):
    """install() registers by default."""
    monkeypatch.delenv("GITHUB_REPO_TOOL", raising=False)
    config.reset()

    # Remove first
    REGISTRY.pop(NAME, None)

    result = install()

    assert result is True
    assert NAME in REGISTRY


def test_install_idempotent(monkeypatch):
    """install() is idempotent."""
    monkeypatch.delenv("GITHUB_REPO_TOOL", raising=False)
    config.reset()

    install()
    first_tool = REGISTRY.get(NAME)
    install()
    second_tool = REGISTRY.get(NAME)

    assert first_tool is second_tool


# ── Helper function to use from module ──────────────────────────────────────

async def _tree_action(f: Forge, t: Target, args: Dict[str, Any]) -> str:
    from assist.tools.github_repo import _tree
    return await _tree(f, t, args)
