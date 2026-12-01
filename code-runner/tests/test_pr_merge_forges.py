# SPDX-License-Identifier: AGPL-3.0-only
"""Pull request status and merge helpers (forges.py PR functions).

No network: forge APIs are httpx MockTransports. Tests verify:
- Finding PRs by branch or number
- CI status from check runs and commit statuses
- PR status with blockers and merge readiness
- Merging with method fallback and error handling
- Branch deletion
- Draft PR marking ready (GraphQL)
"""
import asyncio
import json

import httpx
import pytest

from code_runner import forges


TOKEN = "fake_tok_0123456789abcdef"


def gh():
    """Return a GitHub Forge for testing."""
    return forges.Forge(provider="github", api_url="https://api.github.com", git_url="https://github.com",
                        token=TOKEN, username="alice", owner="acme", repo="app")


def fj():
    """Return a Forgejo Forge for testing."""
    return forges.Forge(provider="forgejo", api_url="http://forge:3000/api/v1", git_url="http://forge:3000",
                        token=TOKEN, username="alice", owner="acme", repo="app")


class FakePrApi:
    """Mock transport for PR-related API calls."""

    def __init__(self):
        self.requests = []
        self.responses = {}  # (method, path) -> (status, body)

    def add_response(self, method: str, path: str, status: int = 200, body=None):
        """Register a response for a method+path combination."""
        self.responses[(method, path)] = (status, body or {})

    def __call__(self, req: httpx.Request):
        self.requests.append(req)
        method = req.method
        path = req.url.path.replace("/api/v1", "")  # normalize Forgejo paths

        # Also try without query string for matching
        path_no_qs = path.split("?")[0]

        # Check with path and query first, then without query
        key = (method, str(req.url).replace("https://api.github.com", "")
                                    .replace("http://forge:3000/api/v1", ""))
        if key in self.responses:
            st, body = self.responses[key]
            return httpx.Response(st, json=body)

        # Try matching just the path
        if (method, path_no_qs) in self.responses:
            st, body = self.responses[(method, path_no_qs)]
            return httpx.Response(st, json=body)

        # Default 404
        return httpx.Response(404, json={})

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


def test_find_pr_by_number():
    """Test finding a PR by its number."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "html_url": "https://github.com/acme/app/pull/12",
        "title": "Fix bug",
        "state": "open",
        "merged": False,
        "draft": False,
        "head": {"ref": "fix/bug", "sha": "abc123def456"},
        "base": {"ref": "main"},
        "mergeable": True,
        "mergeable_state": "clean",
        "changed_files": 3,
        "additions": 10,
        "deletions": 2,
        "node_id": "PR_abc"
    })

    result = asyncio.run(forges.find_pr(gh(), "fix/bug", number=12, client=api.client()))
    assert result is not None
    assert result["number"] == 12
    assert result["state"] == "open"


def test_find_pr_by_branch_picks_open():
    """Test finding PR by branch prefers open PR over closed."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 10,
            "state": "closed",
            "updated_at": "2025-01-01T00:00:00Z",
            "head": {"ref": "fix/old"},
            "html_url": "https://github.com/acme/app/pull/10"
        },
        {
            "number": 12,
            "state": "open",
            "updated_at": "2025-01-02T00:00:00Z",
            "head": {"ref": "fix/bug", "sha": "abc123"},
            "html_url": "https://github.com/acme/app/pull/12",
            "title": "Fix bug",
            "merged": False,
            "draft": False,
            "base": {"ref": "main"},
            "mergeable": True,
            "mergeable_state": "clean",
            "changed_files": 1,
            "additions": 5,
            "deletions": 1,
            "node_id": "PR_12"
        }
    ])

    result = asyncio.run(forges.find_pr(gh(), "fix/bug", client=api.client()))
    assert result is not None
    assert result["number"] == 12
    assert result["state"] == "open"


def test_find_pr_not_found():
    """Test find_pr returns None on 404."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app/pulls", 200, [])

    result = asyncio.run(forges.find_pr(gh(), "nonexistent", client=api.client()))
    assert result is None


def test_ci_status_green():
    """Test CI status when all checks pass."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/check-runs", 200, {
        "check_runs": [
            {
                "name": "tests",
                "status": "completed",
                "conclusion": "success",
                "html_url": "https://github.com/acme/app/runs/1"
            },
            {
                "name": "lint",
                "status": "completed",
                "conclusion": "success",
                "html_url": "https://github.com/acme/app/runs/2"
            }
        ]
    })
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {
        "statuses": [
            {
                "context": "coverage",
                "state": "success",
                "target_url": "https://example.com/cov",
                "description": "Coverage OK"
            }
        ]
    })

    result = asyncio.run(forges.ci_status(gh(), sha, client=api.client()))
    assert result["state"] == "success"
    assert result["total"] == 3
    assert result["passed"] == 3
    assert result["failed"] == 0
    assert result["pending"] == 0


def test_ci_status_with_failures():
    """Test CI status when checks fail."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/check-runs", 200, {
        "check_runs": [
            {
                "name": "tests",
                "status": "completed",
                "conclusion": "failure",
                "html_url": "https://github.com/acme/app/runs/1",
                "output": {"title": "Test failed", "summary": "2 tests failed"}
            }
        ]
    })
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.ci_status(gh(), sha, client=api.client()))
    assert result["state"] == "failure"
    assert result["total"] == 1
    assert result["failed"] == 1
    assert len(result["failed_checks"]) == 1
    assert result["failed_checks"][0]["name"] == "tests"


def test_ci_status_pending():
    """Test CI status when checks are pending."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/check-runs", 200, {
        "check_runs": [
            {
                "name": "tests",
                "status": "in_progress",
                "conclusion": None,
                "html_url": "https://github.com/acme/app/runs/1"
            }
        ]
    })
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.ci_status(gh(), sha, client=api.client()))
    assert result["state"] == "pending"
    assert result["pending"] == 1


def test_ci_status_none():
    """Test CI status when no checks exist."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/check-runs", 200, {"check_runs": []})
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.ci_status(gh(), sha, client=api.client()))
    assert result["state"] == "none"
    assert result["total"] == 0


def test_pr_status_green_and_ready():
    """Test PR status for a mergeable PR with green CI."""
    api = FakePrApi()
    sha = "abc123def456"

    # find_pr by branch
    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 12,
            "state": "open",
            "html_url": "https://github.com/acme/app/pull/12",
            "title": "Fix bug",
            "merged": False,
            "draft": False,
            "head": {"ref": "fix/bug", "sha": sha},
            "base": {"ref": "main"},
            "mergeable": True,
            "mergeable_state": "clean",
            "changed_files": 1,
            "additions": 5,
            "deletions": 1,
            "node_id": "PR_12"
        }
    ])

    # Get full PR
    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "state": "open",
        "html_url": "https://github.com/acme/app/pull/12",
        "title": "Fix bug",
        "merged": False,
        "draft": False,
        "head": {"ref": "fix/bug", "sha": sha},
        "base": {"ref": "main"},
        "mergeable": True,
        "mergeable_state": "clean",
        "changed_files": 1,
        "additions": 5,
        "deletions": 1,
        "node_id": "PR_12"
    })

    # CI status
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/check-runs", 200, {
        "check_runs": [
            {
                "name": "tests",
                "status": "completed",
                "conclusion": "success",
                "html_url": "https://github.com/acme/app/runs/1"
            }
        ]
    })
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.pr_status(gh(), "fix/bug", client=api.client()))

    assert result["available"] is True
    assert result["pr"]["number"] == 12
    assert result["pr"]["state"] == "open"
    assert result["pr"]["draft"] is False
    assert result["pr"]["mergeable"] is True
    assert result["pr"]["mergeable_state"] == "clean"
    assert result["ci"]["state"] == "success"
    assert result["merge_ready"] is True
    assert result["blockers"] == []


def test_pr_status_draft_but_ready():
    """Test that a draft PR with green CI and mergeable=True can be ready."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 12,
            "state": "open",
            "html_url": "https://github.com/acme/app/pull/12",
            "title": "Fix bug",
            "merged": False,
            "draft": True,
            "head": {"ref": "fix/bug", "sha": sha},
            "base": {"ref": "main"},
            "mergeable": True,
            "mergeable_state": "draft",
            "changed_files": 1,
            "additions": 5,
            "deletions": 1,
            "node_id": "PR_12"
        }
    ])

    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "state": "open",
        "html_url": "https://github.com/acme/app/pull/12",
        "title": "Fix bug",
        "merged": False,
        "draft": True,
        "head": {"ref": "fix/bug", "sha": sha},
        "base": {"ref": "main"},
        "mergeable": True,
        "mergeable_state": "draft",
        "changed_files": 1,
        "additions": 5,
        "deletions": 1,
        "node_id": "PR_12"
    })

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/check-runs", 200, {
        "check_runs": [
            {
                "name": "tests",
                "status": "completed",
                "conclusion": "success",
                "html_url": "https://github.com/acme/app/runs/1"
            }
        ]
    })
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.pr_status(gh(), "fix/bug", client=api.client()))

    assert result["available"] is True
    assert result["pr"]["draft"] is True
    assert result["ci"]["state"] == "success"
    # Draft is OK as long as mergeable=True and no other blockers
    assert result["merge_ready"] is True
    assert "not_clean" not in result["blockers"]


def test_pr_status_ci_pending_blocker():
    """Test that pending CI is a blocker."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 12,
            "state": "open",
            "html_url": "https://github.com/acme/app/pull/12",
            "title": "Fix bug",
            "merged": False,
            "draft": False,
            "head": {"ref": "fix/bug", "sha": sha},
            "base": {"ref": "main"},
            "mergeable": True,
            "mergeable_state": "clean",
            "changed_files": 1,
            "additions": 5,
            "deletions": 1,
            "node_id": "PR_12"
        }
    ])

    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "state": "open",
        "html_url": "https://github.com/acme/app/pull/12",
        "title": "Fix bug",
        "merged": False,
        "draft": False,
        "head": {"ref": "fix/bug", "sha": sha},
        "base": {"ref": "main"},
        "mergeable": True,
        "mergeable_state": "clean",
        "changed_files": 1,
        "additions": 5,
        "deletions": 1,
        "node_id": "PR_12"
    })

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/check-runs", 200, {
        "check_runs": [
            {
                "name": "tests",
                "status": "in_progress",
                "conclusion": None,
                "html_url": "https://github.com/acme/app/runs/1"
            }
        ]
    })
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.pr_status(gh(), "fix/bug", client=api.client()))

    assert "ci_pending" in result["blockers"]
    assert result["merge_ready"] is False


def test_pr_status_conflicts_blocker():
    """Test that conflicts are detected as a blocker."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 12,
            "state": "open",
            "html_url": "https://github.com/acme/app/pull/12",
            "title": "Fix bug",
            "merged": False,
            "draft": False,
            "head": {"ref": "fix/bug", "sha": sha},
            "base": {"ref": "main"},
            "mergeable": False,
            "mergeable_state": "dirty",
            "changed_files": 1,
            "additions": 5,
            "deletions": 1,
            "node_id": "PR_12"
        }
    ])

    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "state": "open",
        "html_url": "https://github.com/acme/app/pull/12",
        "title": "Fix bug",
        "merged": False,
        "draft": False,
        "head": {"ref": "fix/bug", "sha": sha},
        "base": {"ref": "main"},
        "mergeable": False,
        "mergeable_state": "dirty",
        "changed_files": 1,
        "additions": 5,
        "deletions": 1,
        "node_id": "PR_12"
    })

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/check-runs", 200, {"check_runs": []})
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.pr_status(gh(), "fix/bug", client=api.client()))

    assert "conflicts" in result["blockers"]
    assert result["merge_ready"] is False


def test_pr_status_no_pr():
    """Test pr_status when no PR is found."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app/pulls", 200, [])

    result = asyncio.run(forges.pr_status(gh(), "nonexistent", client=api.client()))

    assert result["available"] is False
    assert result["reason"] == "no_pr"


def test_pr_status_not_supported():
    """Test pr_status returns not_supported for unsupported forges."""
    # Create a GitHub forge and then mutate the provider to test the error path
    f = gh()
    f.provider = "gitlab"
    result = asyncio.run(forges.pr_status(f, "any-branch"))

    assert result["available"] is False
    assert result["reason"] == "not_supported"
    assert "gitlab" in result["message"]


def test_compact_status_available():
    """Test compact_status reduces the full status to essentials."""
    full = {
        "available": True,
        "pr": {
            "number": 12,
            "url": "https://github.com/acme/app/pull/12",
            "state": "open",
            "draft": False,
            "merged": False,
            "mergeable_state": "clean"
        },
        "ci": {
            "state": "success",
            "total": 5,
            "passed": 5,
            "failed": 0,
            "pending": 0
        },
        "merge_ready": True,
        "checked_at": 1234567890.0
    }

    compact = forges.compact_status(full)

    assert compact is not None
    assert compact["number"] == 12
    assert compact["state"] == "open"
    assert compact["merge_ready"] is True
    assert compact["ci"]["state"] == "success"
    assert compact["checked_at"] == 1234567890.0


def test_compact_status_unavailable():
    """Test compact_status returns None when not available."""
    unavailable = {"available": False, "reason": "no_pr"}

    result = forges.compact_status(unavailable)

    assert result is None


def test_mark_ready_success():
    """Test mark_ready mutation succeeds."""
    api = FakePrApi()
    api.add_response("POST", "/graphql", 200, {
        "data": {
            "markPullRequestReadyForReview": {
                "pullRequest": {"isDraft": False}
            }
        }
    })

    # Should not raise
    asyncio.run(forges.mark_ready(gh(), "PR_abc123", client=api.client()))

    assert len(api.requests) == 1
    req = api.requests[0]
    assert req.method == "POST"
    body = json.loads(req.content)
    assert "markPullRequestReadyForReview" in body["query"]
    assert body["variables"]["id"] == "PR_abc123"


def test_mark_ready_graphql_error():
    """Test mark_ready raises on GraphQL errors."""
    api = FakePrApi()
    api.add_response("POST", "/graphql", 200, {
        "errors": [{"message": "Invalid node ID"}]
    })

    with pytest.raises(forges.ForgeError):
        asyncio.run(forges.mark_ready(gh(), "invalid_id", client=api.client()))


def test_mark_ready_http_error():
    """Test mark_ready raises on HTTP errors."""
    api = FakePrApi()
    api.add_response("POST", "/graphql", 500, {"message": "Internal server error"})

    with pytest.raises(forges.ForgeError):
        asyncio.run(forges.mark_ready(gh(), "PR_abc", client=api.client()))


def test_merge_method_preferred():
    """Test merge_method returns preferred if allowed."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app", 200, {
        "allow_squash_merge": True,
        "allow_merge_commit": True,
        "allow_rebase_merge": False
    })

    method = asyncio.run(forges.merge_method(gh(), "squash", client=api.client()))
    assert method == "squash"


def test_merge_method_fallback():
    """Test merge_method falls back when preferred is not allowed."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app", 200, {
        "allow_squash_merge": False,
        "allow_merge_commit": True,
        "allow_rebase_merge": False
    })

    method = asyncio.run(forges.merge_method(gh(), "squash", client=api.client()))
    assert method == "merge"


def test_merge_method_none_allowed():
    """Test merge_method raises when no methods are allowed."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app", 200, {
        "allow_squash_merge": False,
        "allow_merge_commit": False,
        "allow_rebase_merge": False
    })

    with pytest.raises(forges.ForgeError, match="allows no merge method"):
        asyncio.run(forges.merge_method(gh(), "squash", client=api.client()))


def test_merge_pr_success():
    """Test merge_pr succeeds and returns merged state."""
    api = FakePrApi()
    api.add_response("PUT", "/repos/acme/app/pulls/12/merge", 200, {
        "sha": "merge_commit_abc123",
        "message": "Pull Request successfully merged"
    })

    result = asyncio.run(forges.merge_pr(gh(), 12, "squash", "abc123", client=api.client()))

    assert result["merged"] is True
    assert result["sha"] == "merge_commit_abc123"


def test_merge_pr_not_mergeable():
    """Test merge_pr raises ForgeError when PR is not mergeable (405)."""
    api = FakePrApi()
    api.add_response("PUT", "/repos/acme/app/pulls/12/merge", 405, {
        "message": "Pull Request is not mergeable"
    })

    with pytest.raises(forges.ForgeError):
        asyncio.run(forges.merge_pr(gh(), 12, "squash", "abc123", client=api.client()))


def test_merge_pr_token_not_in_error():
    """Test merge_pr error message redacts the token."""
    api = FakePrApi()
    api.add_response("PUT", "/repos/acme/app/pulls/12/merge", 409, {
        "message": f"Merge conflict with {TOKEN}"
    })

    with pytest.raises(forges.ForgeError) as e:
        asyncio.run(forges.merge_pr(gh(), 12, "squash", "abc123", client=api.client()))

    assert TOKEN not in str(e.value)


def test_delete_branch_success():
    """Test delete_branch returns True on 204."""
    api = FakePrApi()
    api.add_response("DELETE", "/repos/acme/app/git/refs/heads/fix/bug", 204, {})

    result = asyncio.run(forges.delete_branch(gh(), "fix/bug", client=api.client()))

    assert result is True


def test_delete_branch_already_gone():
    """Test delete_branch returns False on 404."""
    api = FakePrApi()
    api.add_response("DELETE", "/repos/acme/app/git/refs/heads/fix/bug", 404, {})

    result = asyncio.run(forges.delete_branch(gh(), "fix/bug", client=api.client()))

    assert result is False


def test_delete_branch_protected():
    """Test delete_branch returns False on 422 (protected)."""
    api = FakePrApi()
    api.add_response("DELETE", "/repos/acme/app/git/refs/heads/main", 422, {})

    result = asyncio.run(forges.delete_branch(gh(), "main", client=api.client()))

    assert result is False


def test_delete_branch_other_error_no_raise():
    """Test delete_branch returns False on other errors, never raises."""
    api = FakePrApi()
    api.add_response("DELETE", "/repos/acme/app/git/refs/heads/fix/bug", 500, {})

    result = asyncio.run(forges.delete_branch(gh(), "fix/bug", client=api.client()))

    assert result is False


def test_redact_in_errors():
    """Verify that error messages redact tokens."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app/pulls/12", 403, {
        "message": f"bad token {TOKEN}"
    })

    with pytest.raises(forges.ForgeError) as e:
        asyncio.run(forges.find_pr(gh(), "any", number=12, client=api.client()))

    assert TOKEN not in str(e.value)
    assert "***" in str(e.value)


# ─── Forgejo tests ──────────────────────────────────────────────────────────

def test_find_pr_forgejo_by_branch_open():
    """Test Forgejo find_pr by branch searches open PRs first."""
    api = FakePrApi()
    # Open PR list
    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 10,
            "state": "open",
            "head": {"ref": "other/feature", "sha": "abc123"}
        },
        {
            "number": 12,
            "state": "open",
            "head": {"ref": "fix/bug", "sha": "def456"}
        }
    ])
    # Full PR fetch
    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "state": "open",
        "html_url": "http://forge/acme/app/pulls/12",
        "title": "Fix bug",
        "merged": False,
        "head": {"ref": "fix/bug", "sha": "def456"},
        "base": {"ref": "main"},
        "mergeable": True,
        "mergeable_state": "clean"
    })

    result = asyncio.run(forges.find_pr(fj(), "fix/bug", client=api.client()))
    assert result is not None
    assert result["number"] == 12


def test_find_pr_forgejo_by_branch_closed_fallback():
    """No open PR of the branch: the newest CLOSED one of THAT branch, never
    another branch's (even a newer one)."""
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.url.path, dict(req.url.params)))
        if req.url.path == "/api/v1/repos/acme/app/pulls":
            if req.url.params.get("state") == "open":
                return httpx.Response(200, json=[{"number": 10, "state": "open", "head": {"ref": "other/feature"}}])
            return httpx.Response(200, json=[
                {"number": 14, "state": "closed", "head": {"ref": "other/x"}, "updated_at": "2025-01-09T00:00:00Z"},
                {"number": 11, "state": "closed", "head": {"ref": "fix/bug"}, "updated_at": "2025-01-01T00:00:00Z"},
                {"number": 12, "state": "closed", "head": {"ref": "fix/bug"}, "updated_at": "2025-01-02T00:00:00Z"}])
        if req.url.path == "/api/v1/repos/acme/app/pulls/12":
            return httpx.Response(200, json={"number": 12, "state": "closed", "merged": True,
                                             "head": {"ref": "fix/bug", "sha": "def456"}})
        return httpx.Response(404, json={})

    c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = asyncio.run(forges.find_pr(fj(), "fix/bug", client=c))
    assert result["number"] == 12 and result["merged"] is True
    assert [p.get("state") for path, p in seen if path.endswith("/pulls")] == ["open", "closed"]
    c2 = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert asyncio.run(forges.find_pr(fj(), "nobody/branch", client=c2)) is None


def test_ci_status_forgejo_green():
    """Test Forgejo CI status with success statuses (no check-runs endpoint)."""
    api = FakePrApi()
    sha = "abc123def456"

    # Forgejo has no check-runs endpoint
    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {
        "statuses": [
            {
                "context": "tests",
                "status": "success",  # Forgejo uses 'status', not 'state'
                "target_url": "http://example.com/tests"
            },
            {
                "context": "coverage",
                "status": "warning",  # Forgejo warning counts as passed
                "target_url": "http://example.com/coverage"
            }
        ]
    })

    result = asyncio.run(forges.ci_status(fj(), sha, client=api.client()))
    assert result["state"] == "success"
    assert result["total"] == 2
    assert result["passed"] == 2
    assert result["failed"] == 0


def test_ci_status_forgejo_failure():
    """Test Forgejo CI status with failures."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {
        "statuses": [
            {
                "context": "tests",
                "status": "failure",
                "target_url": "http://example.com/tests",
                "description": "Tests failed"
            }
        ]
    })

    result = asyncio.run(forges.ci_status(fj(), sha, client=api.client()))
    assert result["state"] == "failure"
    assert result["failed"] == 1
    assert result["failed_checks"][0]["name"] == "tests"


def test_ci_status_forgejo_pending():
    """Test Forgejo CI status with pending."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {
        "statuses": [
            {
                "context": "tests",
                "status": "pending",
                "target_url": "http://example.com/tests"
            }
        ]
    })

    result = asyncio.run(forges.ci_status(fj(), sha, client=api.client()))
    assert result["state"] == "pending"
    assert result["pending"] == 1


def test_pr_status_forgejo_wip_draft():
    """Test Forgejo PR status detects WIP prefix as draft."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 12,
            "state": "open",
            "html_url": "http://forge/acme/app/pulls/12",
            "title": "WIP: Fix bug",
            "merged": False,
            "head": {"ref": "fix/bug", "sha": sha},
            "base": {"ref": "main"},
            "mergeable": True
        }
    ])

    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "state": "open",
        "html_url": "http://forge/acme/app/pulls/12",
        "title": "WIP: Fix bug",
        "merged": False,
        "head": {"ref": "fix/bug", "sha": sha},
        "base": {"ref": "main"},
        "mergeable": True
    })

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.pr_status(fj(), "fix/bug", client=api.client()))

    assert result["available"] is True
    assert result["pr"]["draft"] is True
    assert result["pr"]["mergeable_state"] == "draft"
    assert "[WIP]" not in result["pr"]["title"] or "WIP:" in result["pr"]["title"]


def test_pr_status_forgejo_mergeable_false():
    """Test Forgejo PR status with mergeable=False shows conflicts."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 12,
            "state": "open",
            "html_url": "http://forge/acme/app/pulls/12",
            "title": "Fix bug",
            "merged": False,
            "head": {"ref": "fix/bug", "sha": sha},
            "base": {"ref": "main"},
            "mergeable": False
        }
    ])

    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "state": "open",
        "html_url": "http://forge/acme/app/pulls/12",
        "title": "Fix bug",
        "merged": False,
        "head": {"ref": "fix/bug", "sha": sha},
        "base": {"ref": "main"},
        "mergeable": False
    })

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.pr_status(fj(), "fix/bug", client=api.client()))

    assert result["pr"]["mergeable_state"] == "dirty"
    assert "conflicts" in result["blockers"]
    assert result["merge_ready"] is False


def test_pr_status_forgejo_wip_bracket():
    """Test Forgejo PR status detects [WIP] bracket format as draft."""
    api = FakePrApi()
    sha = "abc123def456"

    api.add_response("GET", "/repos/acme/app/pulls", 200, [
        {
            "number": 12,
            "state": "open",
            "html_url": "http://forge/acme/app/pulls/12",
            "title": "[WIP] Fix bug",
            "merged": False,
            "head": {"ref": "fix/bug", "sha": sha},
            "base": {"ref": "main"},
            "mergeable": True
        }
    ])

    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "number": 12,
        "state": "open",
        "title": "[WIP] Fix bug",
        "merged": False,
        "head": {"ref": "fix/bug", "sha": sha},
        "base": {"ref": "main"},
        "mergeable": True
    })

    api.add_response("GET", f"/repos/acme/app/commits/{sha}/status", 200, {"statuses": []})

    result = asyncio.run(forges.pr_status(fj(), "fix/bug", client=api.client()))

    assert result["pr"]["draft"] is True


def test_unmark_wip_strips_prefix():
    """Test unmark_wip sends PATCH with stripped title."""
    api = FakePrApi()
    api.add_response("PATCH", "/repos/acme/app/pulls/12", 200, {
        "title": "Fix bug",
        "number": 12
    })

    asyncio.run(forges.unmark_wip(fj(), 12, "WIP: Fix bug", client=api.client()))

    assert len(api.requests) == 1
    req = api.requests[0]
    assert req.method == "PATCH"
    body = json.loads(req.content)
    assert body["title"] == "Fix bug"


def test_unmark_wip_bracket_format():
    """Test unmark_wip with [WIP] format."""
    api = FakePrApi()
    api.add_response("PATCH", "/repos/acme/app/pulls/12", 200, {"title": "Fix bug"})

    asyncio.run(forges.unmark_wip(fj(), 12, "[WIP] Fix bug", client=api.client()))

    req = api.requests[0]
    body = json.loads(req.content)
    assert body["title"] == "Fix bug"


def test_unmark_wip_error():
    """Test unmark_wip raises ForgeError on HTTP error."""
    api = FakePrApi()
    api.add_response("PATCH", "/repos/acme/app/pulls/12", 403, {"message": "Forbidden"})

    with pytest.raises(forges.ForgeError) as e:
        asyncio.run(forges.unmark_wip(fj(), 12, "WIP: Fix", client=api.client()))

    assert "403" in str(e.value)
    assert TOKEN not in str(e.value)


def test_merge_method_forgejo():
    """Test merge_method with Forgejo field names."""
    api = FakePrApi()
    api.add_response("GET", "/repos/acme/app", 200, {
        "allow_squash_merge": False,
        "allow_merge_commits": True,  # Forgejo uses allow_merge_commits
        "allow_rebase": False  # Forgejo uses allow_rebase
    })

    method = asyncio.run(forges.merge_method(fj(), "squash", client=api.client()))
    assert method == "merge"


def test_merge_pr_forgejo_success():
    """Test Forgejo merge_pr succeeds with POST and returns merge_commit_sha."""
    api = FakePrApi()
    api.add_response("POST", "/repos/acme/app/pulls/12/merge", 200, {})
    api.add_response("GET", "/repos/acme/app/pulls/12", 200, {
        "merge_commit_sha": "merged_abc123"
    })

    result = asyncio.run(forges.merge_pr(fj(), 12, "squash", "abc123", client=api.client()))

    assert result["merged"] is True
    assert result["sha"] == "merged_abc123"

    # Verify the POST body is correct
    req = api.requests[0]
    assert req.method == "POST"
    body = json.loads(req.content)
    assert body["Do"] == "squash"
    assert body["head_commit_id"] == "abc123"
    assert body["delete_branch_after_merge"] is True


def test_merge_pr_forgejo_not_mergeable():
    """Test Forgejo merge_pr raises on 405 (not mergeable)."""
    api = FakePrApi()
    api.add_response("POST", "/repos/acme/app/pulls/12/merge", 405, {
        "message": "Pull request is not mergeable"
    })

    with pytest.raises(forges.ForgeError) as e:
        asyncio.run(forges.merge_pr(fj(), 12, "squash", "abc123", client=api.client()))

    assert "405" in str(e.value)
    assert TOKEN not in str(e.value)


def test_delete_branch_forgejo_success():
    """Test Forgejo delete_branch succeeds with 204."""
    api = FakePrApi()
    api.add_response("DELETE", "/repos/acme/app/branches/fix%2Fbug", 204, {})

    result = asyncio.run(forges.delete_branch(fj(), "fix/bug", client=api.client()))
    assert result is True


def test_delete_branch_forgejo_not_found():
    """Test Forgejo delete_branch returns True on 404."""
    api = FakePrApi()
    api.add_response("DELETE", "/repos/acme/app/branches/fix%2Fbug", 404, {})

    result = asyncio.run(forges.delete_branch(fj(), "fix/bug", client=api.client()))
    assert result is True


def test_delete_branch_forgejo_forbidden():
    """Test Forgejo delete_branch returns False on 403."""
    api = FakePrApi()
    api.add_response("DELETE", "/repos/acme/app/branches/main", 403, {})

    result = asyncio.run(forges.delete_branch(fj(), "main", client=api.client()))
    assert result is False


def test_is_wip():
    """Test is_wip detection."""
    assert forges.is_wip("WIP: Fix bug") is True
    assert forges.is_wip("[WIP] Fix bug") is True
    assert forges.is_wip("wip: Fix bug") is True
    assert forges.is_wip("[wip] Fix bug") is True
    assert forges.is_wip("  WIP: Fix bug  ") is True
    assert forges.is_wip("Fix bug") is False
    assert forges.is_wip("Draft: Fix") is False
    assert forges.is_wip("") is False


def test_strip_wip():
    """Test strip_wip removal."""
    assert forges.strip_wip("WIP: Fix bug") == "Fix bug"
    assert forges.strip_wip("[WIP] Fix bug") == "Fix bug"
    assert forges.strip_wip("wip: Fix bug") == "Fix bug"
    assert forges.strip_wip("[wip] Fix bug") == "Fix bug"
    assert forges.strip_wip("  WIP: Fix bug  ") == "Fix bug"
    assert forges.strip_wip("Fix bug") == "Fix bug"
    assert forges.strip_wip("WIP: ") == ""
    assert forges.strip_wip("") == ""


def test_forge_token_success():
    """Test forge_token returns forge dict when successful."""
    def mock_post(req: httpx.Request):
        assert req.method == "POST"
        assert "forge-token" in req.url.path
        assert req.headers["Authorization"] == f"Bearer runner_token_123"
        body = json.loads(req.content)
        assert body["session_id"] == "sess_123"
        assert body["remotes"] == [{"name": "origin", "url": "http://forge/org/repo.git"}]
        return httpx.Response(200, json={
            "forge": {
                "provider": "forgejo",
                "api_url": "http://forge/api/v1",
                "git_url": "http://forge",
                "token": "forge_token_abc",
                "username": "user",
                "owner": "org",
                "repo": "repo"
            }
        })

    transport = httpx.MockTransport(mock_post)
    old_transport = forges.ASSIST_TRANSPORT
    try:
        forges.ASSIST_TRANSPORT = transport
        result = asyncio.run(forges.forge_token(
            "http://brain-assist:8000",
            "runner_token_123",
            "sess_123",
            [{"name": "origin", "url": "http://forge/org/repo.git"}]
        ))
        assert result is not None
        assert result["provider"] == "forgejo"
        assert result["token"] == "forge_token_abc"
    finally:
        forges.ASSIST_TRANSPORT = old_transport


def test_forge_token_no_assist():
    """Test forge_token returns None when assist_url is empty."""
    result = asyncio.run(forges.forge_token("", "token", "sess", []))
    assert result is None


def test_forge_token_wrong_provider():
    """Test forge_token returns None when provider is not forgejo."""
    def mock_post(req: httpx.Request):
        return httpx.Response(200, json={
            "forge": {
                "provider": "github"
            }
        })

    transport = httpx.MockTransport(mock_post)
    old_transport = forges.ASSIST_TRANSPORT
    try:
        forges.ASSIST_TRANSPORT = transport
        result = asyncio.run(forges.forge_token("http://assist", "token", "sess", []))
        assert result is None
    finally:
        forges.ASSIST_TRANSPORT = old_transport


def test_forge_token_http_error():
    """Test forge_token returns None on HTTP error."""
    def mock_post(req: httpx.Request):
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    transport = httpx.MockTransport(mock_post)
    old_transport = forges.ASSIST_TRANSPORT
    try:
        forges.ASSIST_TRANSPORT = transport
        result = asyncio.run(forges.forge_token("http://assist", "token", "sess", []))
        assert result is None
    finally:
        forges.ASSIST_TRANSPORT = old_transport
