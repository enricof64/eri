# SPDX-License-Identifier: AGPL-3.0-only
"""Git hosting (GitHub, Forgejo/Gitea): push, pull requests, repo creation.

Runs in code-runner only, never in the sandbox, and only when brain-assist asks
for it after a phone approval. brain-assist owns the tokens (encrypted at rest)
and hands one to the runner for a single request in a `Forge` object; the runner
keeps it in memory for that request and never writes it anywhere:

- git gets it as an `http.<base>/.extraHeader` through `GIT_CONFIG_*`
  environment variables of the one `git push` process — not in argv (visible
  in `ps`), not in a remote URL, not in `.git/config`, not in a credential
  helper's store;
- errors are passed through `redact()` before they reach a log or an API answer.

GitHub App (SPEC §88): with no connection from brain-assist, the runner asks
brain-assist for an installation token scoped to the session's repository
(`github_app_token`) right before the push or the PR, uses it for that call
and drops it; only when there is none does it use its own `CODE_GITHUB_TOKEN_FILE`.

Provider differences handled here:
- GitHub: `Authorization: Bearer`, draft PRs (`draft: true`), repo creation at
  `/user/repos` or `/orgs/{org}/repos`.
- Forgejo (and Gitea): `Authorization: token`, API under `/api/v1`. There is no
  draft flag in `CreatePullRequestOption`: a title starting with `WIP:` is the
  forge's own "work in progress" marker (blocks merging until removed).

Pull request status and merge (SPEC §97): check CI status from check runs and
commit statuses, find or search for PRs by branch, merge with optional branch
deletion, mark draft PRs ready, and query allowed merge methods per repository.
Supported for both GitHub and Forgejo.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

log = logging.getLogger("code-runner.forges")
PROVIDERS = ("github", "forgejo")
WIP_PREFIX = "WIP: "
NAME_RX = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class ForgeError(RuntimeError):
    pass


@dataclass
class Forge:
    provider: str            # github | forgejo
    api_url: str             # https://api.github.com | http://forgejo:3000/api/v1
    git_url: str             # where git pushes: https://github.com | http://forgejo:3000
    token: str = field(repr=False)
    username: str = ""       # login of the token (basic auth user for git)
    owner: str = ""          # repo owner (user or organisation)
    repo: str = ""
    public_url: str = ""     # what goes into `origin` and links (default git_url)
    private: bool = True

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ForgeError("unknown provider")
        for u in (self.api_url, self.git_url, self.public_url or self.git_url):
            if urlsplit(u).scheme not in ("http", "https", "file"):
                raise ForgeError("forge URLs must be http(s)")
        self.api_url = self.api_url.rstrip("/")
        self.git_url = self.git_url.rstrip("/")
        self.public_url = (self.public_url or self.git_url).rstrip("/")
        for v in (self.owner, self.repo):
            if v and not NAME_RX.match(v):
                raise ForgeError("invalid owner or repository name")

    # ── URLs ────────────────────────────────────────────────────────────────
    def repo_git_url(self) -> str:
        return f"{self.git_url}/{self.owner}/{self.repo}.git"

    def repo_public_url(self) -> str:
        return f"{self.public_url}/{self.owner}/{self.repo}.git"

    def headers(self) -> Dict[str, str]:
        if self.provider == "github":
            return {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28"}
        return {"Authorization": f"token {self.token}", "Accept": "application/json"}

    def redact(self, text: str) -> str:
        return redact(text, self.token)


def redact(text: str, *secrets: str) -> str:
    """`text` without any of `secrets` (and their basic-auth encodings)."""
    out = str(text or "")
    for s in secrets:
        if not s:
            continue
        variants = {s}
        for user in ("x-access-token", "oauth2", ""):
            variants.add(base64.b64encode(f"{user}:{s}".encode()).decode())
        for v in sorted(variants, key=len, reverse=True):
            out = out.replace(v, "***")
    return re.sub(r"(?i)(authorization:\s*(?:basic|bearer|token)\s+)\S+", r"\1***", out)


def is_wip(title: str) -> bool:
    """True when title.strip() upper-cased starts with 'WIP:' or '[WIP]'."""
    t = (title or "").strip().upper()
    return t.startswith("WIP:") or t.startswith("[WIP]")


def strip_wip(title: str) -> str:
    """Remove one leading 'WIP:' or '[WIP]' (case-insensitive) and the whitespace after it."""
    t = (title or "").strip()
    if not t:
        return t
    t_upper = t.upper()
    if t_upper.startswith("WIP:"):
        t = t[4:].lstrip()
    elif t_upper.startswith("[WIP]"):
        t = t[5:].lstrip()
    return t


def git_auth_env(f: Forge) -> Dict[str, str]:
    """GIT_CONFIG_* variables for one git process: `safe.directory=*` plus the
    auth header, scoped to the forge's git base URL (git sends it only there)."""
    user = f.username or ("x-access-token" if f.provider == "github" else "oauth2")
    basic = base64.b64encode(f"{user}:{f.token}".encode()).decode()
    return {"GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*",
            "GIT_CONFIG_KEY_1": f"http.{f.git_url}/.extraheader",
            "GIT_CONFIG_VALUE_1": f"Authorization: Basic {basic}"}


# ── remotes ─────────────────────────────────────────────────────────────────

def clean_url(url: str) -> str:
    """A remote URL without credentials (`https://user:pw@host/...`)."""
    url = (url or "").strip()
    if "://" in url:
        p = urlsplit(url)
        if p.username or p.password:
            host = p.hostname or ""
            if p.port:
                host += f":{p.port}"
            return p._replace(netloc=host).geturl()
    return url


def parse_remotes(config_lines: str) -> List[Dict[str, str]]:
    """`git config --get-regexp '^remote\\..*\\.url$'` -> [{name, url}] (clean)."""
    out: List[Dict[str, str]] = []
    for line in (config_lines or "").splitlines():
        key, _, url = line.strip().partition(" ")
        if key.startswith("remote.") and key.endswith(".url") and url:
            out.append({"name": key[len("remote."):-len(".url")], "url": clean_url(url)})
    out.sort(key=lambda r: (r["name"] != "origin", r["name"]))
    return out


# ── HTTP API ────────────────────────────────────────────────────────────────

async def _post(f: Forge, path: str, body: Dict[str, Any], client: Any = None) -> Tuple[int, Any]:
    return await _request(f, "POST", path, body=body, client=client)


def _api_message(data: Any) -> str:
    if isinstance(data, dict):
        msg = data.get("message") or ""
        errs = data.get("errors")
        if isinstance(errs, list) and errs:
            msg += " " + "; ".join(str(e.get("message") if isinstance(e, dict) else e) for e in errs[:3])
        return str(msg)[:300]
    return ""


async def _request(f: Forge, method: str, path: str, body: Any = None, params: Any = None,
                   client: Any = None) -> Tuple[int, Any]:
    """Generic HTTP request to forge API. Returns (status_code, response_json or {})."""
    import httpx
    own = client is None
    c = client or httpx.AsyncClient(timeout=30, follow_redirects=False)
    try:
        kwargs: Dict[str, Any] = {"headers": f.headers()}
        if params:
            kwargs["params"] = params
        if body is not None:
            kwargs["json"] = body
        r = await c.request(method, f"{f.api_url}{path}", **kwargs)
    except Exception as e:  # noqa: BLE001
        raise ForgeError(f"{f.provider} unreachable ({type(e).__name__})")
    finally:
        if own:
            await c.aclose()
    try:
        data = r.json()
    except ValueError:
        data = {}
    return r.status_code, data


async def find_pr(f: Forge, branch: str, number: Optional[int] = None,
                  client: Any = None) -> Optional[Dict[str, Any]]:
    """Find a PR by number or branch. Returns full PR dict or None if not found.

    If number is given, GET /repos/{owner}/{repo}/pulls/{number}.
    Else search by head branch, pick the open one, or the newest by updated_at,
    then fetch the full PR (list lacks mergeable). HTTP >=300 other than 404 raises.
    For Forgejo: searches open PRs first, then closed if none found.
    """
    if number is not None:
        # Fetch specific PR by number
        st, data = await _request(f, "GET", f"/repos/{f.owner}/{f.repo}/pulls/{number}", client=client)
        if st == 404:
            return None
        if st >= 300:
            raise ForgeError(f.redact(f"{f.provider} PR fetch failed: HTTP {st} {_api_message(data)}"))
        return data

    # Search by head branch
    if f.provider == "forgejo":
        # Forgejo: search open PRs first
        st, data = await _request(f, "GET", f"/repos/{f.owner}/{f.repo}/pulls",
                                 params={"state": "open", "limit": 50}, client=client)
        if st >= 300 and st != 404:
            raise ForgeError(f.redact(f"{f.provider} PR search failed: HTTP {st} {_api_message(data)}"))

        prs = data if isinstance(data, list) else []
        pr_to_fetch = next((pr for pr in prs if (pr.get("head") or {}).get("ref") == branch), None)

        # If no open PR, search closed
        if not pr_to_fetch:
            st, data = await _request(f, "GET", f"/repos/{f.owner}/{f.repo}/pulls",
                                     params={"state": "closed", "sort": "recentupdate", "limit": 50},
                                     client=client)
            if st >= 300 and st != 404:
                raise ForgeError(f.redact(f"{f.provider} PR search failed: HTTP {st} {_api_message(data)}"))
            mine = [pr for pr in (data if isinstance(data, list) else [])
                    if (pr.get("head") or {}).get("ref") == branch]
            # the newest PR of THIS branch, never another branch's
            pr_to_fetch = max(mine, key=lambda p: p.get("updated_at") or "") if mine else None
    else:
        # GitHub: search with head parameter
        st, data = await _request(f, "GET", f"/repos/{f.owner}/{f.repo}/pulls",
                                 params={"head": f"{f.owner}:{branch}", "state": "all", "per_page": 10},
                                 client=client)
        if st == 404:
            return None
        if st >= 300:
            raise ForgeError(f.redact(f"{f.provider} PR search failed: HTTP {st} {_api_message(data)}"))

        if not isinstance(data, list):
            return None

        if not data:
            return None

        # Pick the open one, else the newest by updated_at
        prs = data
        open_pr_dict = next((pr for pr in prs if pr.get("state") == "open"), None)
        pr_to_fetch = open_pr_dict or max(prs, key=lambda p: p.get("updated_at", ""))

    if not pr_to_fetch:
        return None

    # Fetch the full PR to get mergeable and other fields
    pr_number = pr_to_fetch.get("number")
    if pr_number:
        st, data = await _request(f, "GET", f"/repos/{f.owner}/{f.repo}/pulls/{pr_number}",
                                 client=client)
        if st < 300:
            return data

    return pr_to_fetch


async def ci_status(f: Forge, sha: str, client: Any = None) -> Dict[str, Any]:
    """Get CI status for a commit. Returns {state, total, passed, failed, pending, failed_checks}.

    For GitHub: uses both check runs and commit statuses.
    For Forgejo: uses only commit statuses (check-runs endpoint does not exist).
    """
    total = passed = failed = pending = 0
    failed_checks: List[Dict[str, str]] = []

    # Fetch check runs (GitHub only)
    if f.provider == "github":
        st_checks, check_runs_data = await _request(
            f, "GET", f"/repos/{f.owner}/{f.repo}/commits/{sha}/check-runs",
            params={"per_page": 100}, client=client)
        check_runs = []
        if st_checks < 300 and isinstance(check_runs_data.get("check_runs"), list):
            check_runs = check_runs_data["check_runs"]

        # Count check runs
        for run in check_runs:
            total += 1
            status = run.get("status")
            conclusion = run.get("conclusion")
            if status == "completed":
                if conclusion in ("success", "neutral", "skipped"):
                    passed += 1
                elif conclusion in ("failure", "cancelled", "timed_out", "action_required", "stale",
                                  "startup_failure"):
                    failed += 1
                    output = run.get("output") or {}
                    failed_checks.append({
                        "name": str(run.get("name") or ""),
                        "url": str(run.get("html_url") or ""),
                        "summary": str((output.get("title") or output.get("summary") or
                                       run.get("output", {}).get("summary") or ""))[:300]
                    })
            else:
                pending += 1

    # Fetch commit statuses
    params = {"limit": 50} if f.provider == "forgejo" else None
    st_status, status_data = await _request(
        f, "GET", f"/repos/{f.owner}/{f.repo}/commits/{sha}/status",
        params=params, client=client)
    statuses = []
    if st_status < 300 and isinstance(status_data.get("statuses"), list):
        statuses = status_data["statuses"]

    # De-duplicate by context, keep newest (GitHub already returns newest first)
    seen_contexts = set()
    for status in statuses:
        context = status.get("context", "")
        if context in seen_contexts:
            continue
        seen_contexts.add(context)
        total += 1
        state = status.get("state") or status.get("status", "")  # Gitea uses "status"
        if state == "success":
            passed += 1
        elif state in ("failure", "error"):
            failed += 1
            failed_checks.append({
                "name": str(context),
                "url": str(status.get("target_url") or ""),
                "summary": str(status.get("description") or "")[:300]
            })
        elif state == "pending":
            pending += 1
        elif state == "warning" and f.provider == "forgejo":
            # Forgejo: "warning" counts as passed
            passed += 1

    # Determine overall state
    if failed > 0:
        state = "failure"
    elif pending > 0:
        state = "pending"
    elif total == 0:
        state = "none"
    else:
        state = "success"

    return {
        "state": state,
        "total": total,
        "passed": passed,
        "failed": failed,
        "pending": pending,
        "failed_checks": failed_checks[:10]
    }


async def pr_status(f: Forge, branch: str, number: Optional[int] = None,
                   client: Any = None) -> Dict[str, Any]:
    """Get comprehensive PR status. Returns the full shape or {available: False, reason: ...}.

    Supported for GitHub and Forgejo. For Forgejo, draft detection uses WIP prefix.
    """
    if f.provider not in ("github", "forgejo"):
        return {"available": False, "reason": "not_supported",
               "message": f"PR status is not supported for {f.provider}"}

    # Find the PR
    pr_dict = await find_pr(f, branch, number, client=client)
    if pr_dict is None:
        return {"available": False, "reason": "no_pr"}

    # Get CI status
    head_sha = pr_dict.get("head", {}).get("sha", "")
    ci = await ci_status(f, head_sha, client=client) if head_sha else {
        "state": "none", "total": 0, "passed": 0, "failed": 0, "pending": 0, "failed_checks": []
    }

    # Extract PR fields
    pr_number = pr_dict.get("number")
    pr_state = pr_dict.get("state", "")
    merged = pr_dict.get("merged", False)
    title = pr_dict.get("title", "")

    # Draft detection: GitHub has draft flag, Forgejo uses WIP prefix
    if f.provider == "github":
        draft = pr_dict.get("draft", False)
    else:
        draft = is_wip(title)

    mergeable = pr_dict.get("mergeable")

    # Mergeable state handling
    if f.provider == "forgejo":
        # Forgejo: mergeable is boolean or null
        if mergeable is False:
            mergeable_state = "dirty"
        elif draft:
            mergeable_state = "draft"
        elif mergeable is True:
            mergeable_state = "clean"
        else:
            mergeable_state = "unknown"
    else:
        mergeable_state = pr_dict.get("mergeable_state", "unknown")

    # Determine blockers
    blockers = []
    if merged:
        blockers.append("merged")
    elif pr_state != "open":
        blockers.append("closed")

    if ci["state"] == "failure":
        blockers.append("ci_failed")
    elif ci["state"] == "pending":
        blockers.append("ci_pending")
    elif ci["state"] == "none":
        blockers.append("ci_none")

    if mergeable is False or mergeable_state == "dirty":
        blockers.append("conflicts")
    elif mergeable_state not in ("clean", "draft", "unknown") and "conflicts" not in blockers:
        blockers.append("not_clean")

    merge_ready = len(blockers) == 0

    return {
        "available": True,
        "pr": {
            "number": pr_number,
            "url": pr_dict.get("html_url", ""),
            "title": title,
            "state": pr_state,
            "merged": merged,
            "draft": draft,
            "head": pr_dict.get("head", {}).get("ref", ""),
            "base": pr_dict.get("base", {}).get("ref", ""),
            "head_sha": head_sha,
            "mergeable": mergeable,
            "mergeable_state": mergeable_state,
            "changed_files": pr_dict.get("changed_files", 0),
            "additions": pr_dict.get("additions", 0),
            "deletions": pr_dict.get("deletions", 0),
            "node_id": "" if f.provider == "forgejo" else pr_dict.get("node_id", "")
        },
        "ci": ci,
        "merge_ready": merge_ready,
        "blockers": blockers,
        "checked_at": time.time()
    }


async def pr_files(f: Forge, number: int, client: Any = None) -> List[Dict[str, str]]:
    """[{path, status}] the PR changes (GitHub and Forgejo:
    GET /repos/{owner}/{repo}/pulls/{number}/files), at most 100. Status:
    added / modified / removed / renamed. [] when the forge does not answer."""
    params = {"per_page": 100} if f.provider == "github" else {"limit": 100}
    st, data = await _request(f, "GET", f"/repos/{f.owner}/{f.repo}/pulls/{int(number)}/files",
                              params=params, client=client)
    if st >= 300 or not isinstance(data, list):
        return []
    out = []
    for x in data[:100]:
        if isinstance(x, dict) and x.get("filename"):
            stt = str(x.get("status") or "")
            out.append({"path": str(x["filename"]), "status": {"deleted": "removed"}.get(stt, stt)})
    return out


def compact_status(st: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return a compact PR status for the API, or None if not available."""
    if not st.get("available"):
        return None
    pr = st.get("pr") or {}
    ci = st.get("ci") or {}
    return {
        "number": pr.get("number"),
        "url": pr.get("url"),
        "state": pr.get("state"),
        "draft": pr.get("draft"),
        "merged": pr.get("merged"),
        "mergeable_state": pr.get("mergeable_state"),
        "ci": {
            "state": ci.get("state"),
            "total": ci.get("total"),
            "passed": ci.get("passed"),
            "failed": ci.get("failed"),
            "pending": ci.get("pending")
        },
        "merge_ready": st.get("merge_ready"),
        "checked_at": st.get("checked_at")
    }


async def mark_ready(f: Forge, node_id: str, client: Any = None) -> None:
    """Mark a draft PR as ready via GraphQL mutation (GitHub only)."""
    import httpx
    own = client is None
    c = client or httpx.AsyncClient(timeout=30, follow_redirects=False)
    try:
        query = ("mutation($id: ID!) { markPullRequestReadyForReview"
                "(input: {pullRequestId: $id}) { pullRequest { isDraft } } }")
        payload = {"query": query, "variables": {"id": node_id}}
        r = await c.post(f"{f.api_url}/graphql", headers=f.headers(), json=payload)
    except Exception as e:  # noqa: BLE001
        raise ForgeError(f"{f.provider} unreachable ({type(e).__name__})")
    finally:
        if own:
            await c.aclose()

    try:
        data = r.json()
    except ValueError:
        data = {}

    if r.status_code >= 300:
        raise ForgeError(f.redact(f"{f.provider} mark ready failed: HTTP {r.status_code} "
                                 f"{_api_message(data)}"))

    errors = data.get("errors")
    if errors:
        raise ForgeError(f.redact(f"{f.provider} mark ready failed: {_api_message(data)}"))


async def unmark_wip(f: Forge, number: int, title: str, client: Any = None) -> None:
    """Remove WIP prefix from Forgejo PR title to mark it ready (Forgejo only)."""
    st, data = await _request(f, "PATCH", f"/repos/{f.owner}/{f.repo}/pulls/{number}",
                             body={"title": strip_wip(title)}, client=client)
    if st >= 300:
        raise ForgeError(f.redact(f"{f.provider} mark ready failed: HTTP {st} {_api_message(data)}"))


async def merge_method(f: Forge, preferred: str = "squash", client: Any = None) -> str:
    """Get the first allowed merge method from {squash, merge, rebase}.

    Field names differ: GitHub uses allow_merge_commit, Forgejo uses allow_merge_commits.
    """
    st, data = await _request(f, "GET", f"/repos/{f.owner}/{f.repo}", client=client)
    if st >= 300:
        raise ForgeError(f.redact(f"{f.provider} repo fetch failed: HTTP {st} {_api_message(data)}"))

    allowed = {}
    allowed["squash"] = data.get("allow_squash_merge", True)
    if f.provider == "forgejo":
        allowed["merge"] = data.get("allow_merge_commits", True)
        allowed["rebase"] = data.get("allow_rebase", True)
    else:
        allowed["merge"] = data.get("allow_merge_commit", True)
        allowed["rebase"] = data.get("allow_rebase_merge", True)

    if allowed.get(preferred):
        return preferred

    for method in ("squash", "merge", "rebase"):
        if allowed.get(method):
            return method

    raise ForgeError("the repository allows no merge method")


async def merge_pr(f: Forge, number: int, method: str, sha: str, client: Any = None) -> Dict[str, Any]:
    """Merge a PR. Returns {merged: True, sha, message}.

    For GitHub: PUT with merge_method and sha.
    For Forgejo: POST with Do (method), head_commit_id (sha), delete_branch_after_merge.
    """
    if f.provider == "forgejo":
        st, data = await _request(f, "POST", f"/repos/{f.owner}/{f.repo}/pulls/{number}/merge",
                                 body={"Do": method, "head_commit_id": sha, "delete_branch_after_merge": True},
                                 client=client)
        if st == 200:
            # Fetch the full PR to get merge_commit_sha
            st_pr, pr_data = await _request(f, "GET", f"/repos/{f.owner}/{f.repo}/pulls/{number}",
                                           client=client)
            merge_sha = str(pr_data.get("merge_commit_sha") or "") if st_pr < 300 else ""
            return {"merged": True, "sha": merge_sha, "message": ""}
        if st == 405:
            raise ForgeError(f.redact(f"{f.provider} merge failed: HTTP {st} not mergeable {_api_message(data)}"))
        raise ForgeError(f.redact(f"{f.provider} merge failed: HTTP {st} {_api_message(data)}"))
    else:
        st, data = await _request(f, "PUT", f"/repos/{f.owner}/{f.repo}/pulls/{number}/merge",
                                 body={"merge_method": method, "sha": sha}, client=client)
        if st == 200:
            return {"merged": True, "sha": data.get("sha", ""), "message": data.get("message", "")}
        raise ForgeError(f.redact(f"{f.provider} merge failed: HTTP {st} {_api_message(data)}"))


async def delete_branch(f: Forge, branch: str, client: Any = None) -> bool:
    """Delete a branch. Returns True on success, False on 404/422 or other error (never raises).

    For GitHub: DELETE git/refs/heads/{branch} (204=True, 404/422=False).
    For Forgejo: DELETE branches/{branch} (204=True, 404=True already deleted, 403/422=False).
    """
    try:
        if f.provider == "forgejo":
            path = f"/repos/{f.owner}/{f.repo}/branches/{quote(branch, safe='')}"
        else:
            path = f"/repos/{f.owner}/{f.repo}/git/refs/heads/{quote(branch, safe='')}"

        st, data = await _request(f, "DELETE", path, client=client)
        if st == 204:
            return True
        if f.provider == "forgejo":
            if st == 404:
                # Forgejo: branch already deleted, return True (goal achieved)
                return True
            if st in (403, 422):
                return False
        else:
            # GitHub: keep original behavior (404/422 = False)
            if st in (404, 422):
                return False
        log.info("delete branch %s: HTTP %s (token redacted)", branch, st)
        return False
    except Exception as e:  # noqa: BLE001
        log.info("delete branch %s: %s", branch, type(e).__name__)
        return False


async def open_pr(f: Forge, head: str, base: str, title: str, body: str, client: Any = None, draft: bool = True) -> str:
    """Draft PR on GitHub, `WIP:` PR on Forgejo (draft=False: a ready PR). Returns its web URL."""
    title = (title or "").strip()[:200] or head
    payload: Dict[str, Any] = {"head": head, "base": base, "body": (body or "")[:6000]}
    if f.provider == "github":
        payload.update(title=title, draft=bool(draft))
    else:
        if draft:
            payload["title"] = title if title.upper().startswith("WIP") else WIP_PREFIX + title
        else:
            payload["title"] = strip_wip(title)
    st, data = await _post(f, f"/repos/{f.owner}/{f.repo}/pulls", payload, client)
    if st >= 300:
        raise ForgeError(f.redact(f"{f.provider} PR creation failed: HTTP {st} {_api_message(data)}".strip()))
    return str((data or {}).get("html_url") or "")


async def update_pr(f: Forge, number: int, title: str, body: str, draft: bool = True,
                    client: Any = None) -> str:
    """Retitle / rewrite the body of an existing PR (GitHub and Forgejo:
    PATCH /repos/{owner}/{repo}/pulls/{number}). On Forgejo the `WIP:` prefix
    follows `draft`; GitHub's draft flag is not changed here (that is
    `mark_ready`). Returns the PR's web URL."""
    title = (title or "").strip()[:200]
    payload: Dict[str, Any] = {"body": (body or "")[:6000]}
    if title:
        if f.provider == "github":
            payload["title"] = title
        else:
            payload["title"] = (title if title.upper().startswith("WIP") else WIP_PREFIX + title) if draft else strip_wip(title)
    st, data = await _request(f, "PATCH", f"/repos/{f.owner}/{f.repo}/pulls/{int(number)}", body=payload, client=client)
    if st >= 300:
        raise ForgeError(f.redact(f"{f.provider} PR update failed: HTTP {st} {_api_message(data)}".strip()))
    return str((data or {}).get("html_url") or "")


async def create_repo(f: Forge, description: str = "", client: Any = None) -> Dict[str, Any]:
    """Create `owner/repo` (private by default), empty (no auto-init)."""
    if not f.repo:
        raise ForgeError("repository name missing")
    under_org = bool(f.owner) and f.username and f.owner.lower() != f.username.lower()
    path = f"/orgs/{f.owner}/repos" if under_org else "/user/repos"
    body = {"name": f.repo, "private": bool(f.private), "description": (description or "")[:250],
            "auto_init": False}
    st, data = await _post(f, path, body, client)
    if st in (409, 422) and "exist" in _api_message(data).lower() + str(data).lower():
        raise ForgeError(f"a repository named {f.owner or f.username}/{f.repo} already exists")
    if st >= 300:
        raise ForgeError(f.redact(f"{f.provider} repository creation failed: HTTP {st} {_api_message(data)}".strip()))
    full = str((data or {}).get("full_name") or "")
    if "/" in full:
        f.owner, f.repo = full.split("/", 1)
    elif not f.owner:
        f.owner = f.username
    return {"full_name": f"{f.owner}/{f.repo}", "html_url": str((data or {}).get("html_url") or ""),
            "private": bool((data or {}).get("private", f.private))}


ASSIST_TRANSPORT: Any = None   # tests inject an httpx.MockTransport


async def github_app_token(assist_url: str, runner_token: str, session_id: str, owner: str,
                           repo: str) -> Optional[str]:
    """brain-assist's GitHub App token for `owner/repo` (SPEC §88), or None
    when the App cannot be used here (off, not set up, not installed on the
    repository, not this owner's, brain-assist unreachable): the caller then
    falls back to its own token. Never logs nor returns anything but the token."""
    if not (assist_url and runner_token):
        return None
    import httpx
    try:
        async with httpx.AsyncClient(transport=ASSIST_TRANSPORT, timeout=30, follow_redirects=False) as c:
            r = await c.post(f"{assist_url}/v1/code/github-app/token",
                             headers={"Authorization": f"Bearer {runner_token}"},
                             json={"session_id": session_id, "owner": owner, "repo": repo})
    except Exception as e:  # noqa: BLE001
        log.warning("github app token: brain-assist unreachable (%s)", type(e).__name__)
        return None
    if r.status_code != 200:
        try:
            code = ((r.json() or {}).get("error") or {}).get("code") or ""
        except ValueError:
            code = ""
        log.info("github app token for %s/%s: none (HTTP %s %s)", owner, repo, r.status_code, code)
        return None
    try:
        d = r.json() or {}
        tok = str(d.get("token") or "")
    except ValueError:
        return None
    if tok:
        remember_author(session_id, d.get("author"))
    return tok or None


async def forge_token(assist_url: str, runner_token: str, session_id: str,
                      remotes: List[Dict[str, str]]) -> Optional[Dict[str, Any]]:
    """brain-assist's Forgejo forge token and config, or None when unavailable.

    Returns the full forge dict (with provider, api_url, git_url, token, etc.)
    when available and provider is 'forgejo'; None otherwise.
    """
    if not (assist_url and runner_token):
        return None
    import httpx
    try:
        async with httpx.AsyncClient(transport=ASSIST_TRANSPORT, timeout=30, follow_redirects=False) as c:
            r = await c.post(f"{assist_url}/v1/code/internal/forge-token",
                             headers={"Authorization": f"Bearer {runner_token}"},
                             json={"session_id": session_id, "remotes": remotes})
    except Exception as e:  # noqa: BLE001
        log.warning("forge token: brain-assist unreachable (%s)", type(e).__name__)
        return None
    if r.status_code != 200:
        try:
            code = ((r.json() or {}).get("error") or {}).get("code") or ""
        except ValueError:
            code = ""
        log.info("forge token: none (HTTP %s %s)", r.status_code, code)
        return None
    try:
        forge_dict = (r.json() or {}).get("forge") or {}
    except ValueError:
        return None
    if isinstance(forge_dict, dict) and forge_dict.get("provider") == "forgejo":
        remember_author(session_id, forge_dict.get("author"))
        return forge_dict
    return None


async def assist_artifacts(assist_url: str, runner_token: str, session_id: str,
                           req: Dict[str, Any]) -> Tuple[bool, Any]:
    """SPEC §145: the project's artifacts from brain-assist, asked AS the
    session (brain-assist answers as its person): (True, json) or (False, a
    short reason for the agent). The runner's own bearer; nothing of it, and
    no credential at all, reaches the sandbox."""
    if not (assist_url and runner_token):
        return False, "the project's artifacts are not available on this server"
    import httpx
    body = {k: req[k] for k in ("op", "id", "version", "offset", "limit") if req.get(k) not in (None, "")}
    try:
        async with httpx.AsyncClient(transport=ASSIST_TRANSPORT, timeout=30, follow_redirects=False) as c:
            r = await c.post(f"{assist_url}/v1/code/internal/artifacts",
                             headers={"Authorization": f"Bearer {runner_token}"},
                             json={"session_id": session_id, **body})
    except Exception as e:  # noqa: BLE001
        log.warning("artifacts: brain-assist unreachable (%s)", type(e).__name__)
        return False, "ERI cannot be reached right now; try again later"
    try:
        data = r.json() or {}
    except ValueError:
        data = {}
    if r.status_code != 200:
        err = (data.get("error") or {}) if isinstance(data, dict) else {}
        code = str(err.get("code") or "")
        log.info("artifacts: HTTP %s %s", r.status_code, code)
        if code in ("artifact.not_found", "artifact.version_not_found"):
            return False, ("no such artifact in this project (or no such version): call project_artifacts "
                           "for the list")
        if code in ("space.member_gone", "code.permission_gone"):
            return False, "the person of this session can no longer read this project"
        if r.status_code == 422:
            return False, str(err.get("message") or "invalid arguments")[:200]
        return False, f"the artifacts could not be read (HTTP {r.status_code})"
    return True, data


# ── the commit author of a session (SPEC §124.4) ────────────────────────────
# brain-assist sends, next to a token, the identity of the person the session
# works for ({name, email}: their forge connection's, e.g. a GitHub noreply
# address). Only the identity is kept (never the token), per session id.
AUTHORS: Dict[str, Tuple[str, str]] = {}
_EMAIL_RX = re.compile(r"^[^\s<>@]{1,100}@[^\s<>@]{1,200}$")


def clean_author(a: Any) -> Optional[Tuple[str, str]]:
    """(name, email) when `a` is a usable identity, else None."""
    if isinstance(a, str):
        m = re.match(r"^\s*(.+?)\s*<([^<>]+)>\s*$", a)
        a = {"name": m.group(1), "email": m.group(2)} if m else None
    if not isinstance(a, dict):
        return None
    name = " ".join(str(a.get("name") or "").split())[:100]
    email = str(a.get("email") or "").strip()
    if not name or any(c in name for c in "<>") or not _EMAIL_RX.match(email):
        return None
    return name, email


def remember_author(session_id: str, a: Any) -> None:
    got = clean_author(a)
    if session_id and got:
        AUTHORS[session_id] = got


def from_dict(d: Optional[Dict[str, Any]]) -> Optional[Forge]:
    if not d:
        return None
    keys = Forge.__dataclass_fields__
    return Forge(**{k: v for k, v in d.items() if k in keys and v is not None})
