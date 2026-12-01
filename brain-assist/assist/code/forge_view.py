# SPDX-License-Identifier: AGPL-3.0-only
"""A project's primary repository, read-only, for the project page (SPEC §63).

The «Codice» tab of a work project shows its primary repo, open pull requests,
recent CI runs, branches, recent commits, and forks. For forks, it also shows
the parent repo and upstream progress. Read through the SPACE's forge connection
(`forges.space_rows`, a linked one reads its person's token at use time, §54.7)
whose host is the primary's — never a mirror, never a person's own connection.

Read-only and rate-limit-safe:

* only GETs, never following redirects, the token never in the answer or logs;
* an in-memory cache per (connection, repo) for `CODE_FORGE_VIEW_TTL_S`
  (default 120 s): a page reload costs nothing;
* conditional requests: each URL keeps its ETag, a `304` reuses the body (on
  GitHub a 304 does not count against the rate limit);
* when the forge says few calls are left (`X-RateLimit-Remaining` below
  `CODE_FORGE_VIEW_MIN_REMAINING`, default 100) or answers 429 / a secondary
  limit (403 with `Retry-After` or remaining 0), the view stops calling until
  the reset and serves the last answer marked `stale`;
* each part (repo, pulls, ci, branches, commits, forks) fails alone (`errors`).

GitHub: `/repos/{o}/{r}`, `/pulls?state=open`, `/actions/runs`, `/branches`,
`/commits`, `/forks`, and `/compare` (for upstream progress on forks).
Forgejo/Gitea: `/api/v1/repos/{o}/{r}`, `/pulls?state=open`, `/actions/tasks`
(older servers without Actions answer 404: `ci` is then `[]` with
`ci_available: false`), `/branches`, `/commits`, `/forks`.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

from .. import http
from ..errors import ApiError
from . import forges

log = logging.getLogger("brain-assist.code.forge_view")

PULLS_MAX = 10
RUNS_MAX = 10
BRANCHES_MAX = 20
COMMITS_MAX = 5
FORKS_MAX = 10
TIMEOUT_S = 10.0

#: (connection id, owner/repo) -> (expires, summary)
_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
#: url -> (etag, parsed body)
_ETAGS: Dict[str, Tuple[str, Any]] = {}
#: connection id -> epoch seconds until which no call is made
_PAUSED: Dict[str, float] = {}


def ttl_s() -> float:
    try:
        return max(10.0, float(os.getenv("CODE_FORGE_VIEW_TTL_S", "120")))
    except ValueError:
        return 120.0


def min_remaining() -> int:
    try:
        return max(0, int(os.getenv("CODE_FORGE_VIEW_MIN_REMAINING", "100")))
    except ValueError:
        return 100


def reset_cache() -> None:
    _CACHE.clear()
    _ETAGS.clear()
    _PAUSED.clear()


def connection_for(space_id: str, primary: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The space's connection serving the primary's host (provider first)."""
    host = forges.canon_host(urlsplit(str(primary.get("url") or "")).hostname or "")
    if not host:
        return None
    rows = [r for r in forges.space_rows(space_id) if host in forges._hosts(r)]
    rows.sort(key=lambda r: r["provider"] != primary.get("provider"))
    return rows[0] if rows else None


class _Limited(Exception):
    pass


def _api_base(conn: Dict[str, Any]) -> str:
    if conn["provider"] == "github":
        return forges.github_api()
    return f"{(conn.get('base_url') or '').rstrip('/')}/api/v1"


def _headers(conn: Dict[str, Any], token: str) -> Dict[str, str]:
    if conn["provider"] == "github":
        return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"}
    return {"Authorization": f"token {token}", "Accept": "application/json"}


def _note_limits(conn_id: str, r: Any) -> None:
    rem = r.headers.get("x-ratelimit-remaining")
    reset = r.headers.get("x-ratelimit-reset")
    retry = r.headers.get("retry-after")
    now = time.time()
    until = 0.0
    if retry and retry.isdigit():
        until = now + int(retry)
    elif rem is not None and rem.isdigit() and int(rem) < min_remaining():
        until = float(reset) if reset and reset.isdigit() else now + 600
    if until > now:
        _PAUSED[conn_id] = min(until, now + 3600)


async def _get(conn: Dict[str, Any], token: str, path: str, params: Dict[str, Any]) -> Any:
    """One GET; None for 404. Raises _Limited, ApiError."""
    if _PAUSED.get(conn["id"], 0) > time.time():
        raise _Limited()
    url = _api_base(conn) + path
    key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    headers = _headers(conn, token)
    cached = _ETAGS.get(key)
    if cached:
        headers["If-None-Match"] = cached[0]
    try:
        r = await http.client().get(url, params=params, headers=headers, timeout=TIMEOUT_S,
                                    follow_redirects=False)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "code.forge_unreachable", type(e).__name__)
    _note_limits(conn["id"], r)
    if r.status_code == 304 and cached:
        return cached[1]
    if r.status_code == 404:
        return None
    if r.status_code == 429 or (r.status_code == 403 and (r.headers.get("retry-after")
                                                          or r.headers.get("x-ratelimit-remaining") == "0")):
        _PAUSED.setdefault(conn["id"], time.time() + 60)
        raise _Limited()
    if r.status_code in (401, 403):
        raise ApiError(502, "code.forge_denied", "the space's connection cannot read this repository")
    if r.status_code >= 300:
        raise ApiError(502, "code.forge_error", f"HTTP {r.status_code}")
    try:
        body = r.json()
    except ValueError:
        raise ApiError(502, "code.forge_error", "not a forge API answer")
    etag = r.headers.get("etag")
    if etag:
        _ETAGS[key] = (etag, body)
    return body


def _repo(conn: Dict[str, Any], d: Dict[str, Any]) -> Dict[str, Any]:
    par = d.get("parent")
    parent = None
    if isinstance(par, dict) and par.get("full_name"):
        parent = {"full_name": par.get("full_name"), "url": par.get("html_url"),
                  "default_branch": par.get("default_branch")}
    return {"full_name": d.get("full_name"), "default_branch": d.get("default_branch"),
            "private": bool(d.get("private")), "archived": bool(d.get("archived")),
            "url": d.get("html_url"), "open_issues": d.get("open_issues_count"),
            "updated_at": d.get("updated_at") or d.get("pushed_at"),
            "fork": bool(d.get("fork")), "forks_count": d.get("forks_count"),
            "stars": d.get("stargazers_count", d.get("stars_count")), "parent": parent}


def _pull(d: Dict[str, Any]) -> Dict[str, Any]:
    user = d.get("user") or {}
    return {"number": d.get("number"), "title": d.get("title"), "draft": bool(d.get("draft")),
            "author": user.get("login") or user.get("username"), "url": d.get("html_url"),
            "head": (d.get("head") or {}).get("ref"), "base": (d.get("base") or {}).get("ref"),
            "updated_at": d.get("updated_at")}


def _run_github(d: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": d.get("id"), "name": d.get("name") or d.get("display_title"),
            "status": d.get("status"), "conclusion": d.get("conclusion"),
            "branch": d.get("head_branch"), "event": d.get("event"), "url": d.get("html_url"),
            "created_at": d.get("created_at")}


def _run_forgejo(d: Dict[str, Any]) -> Dict[str, Any]:
    status = str(d.get("status") or "")
    done = status in ("success", "failure", "cancelled", "skipped")
    return {"id": d.get("id"), "name": d.get("display_title") or d.get("name"),
            "status": "completed" if done else (status or None),
            "conclusion": status if done else None, "branch": d.get("head_branch"),
            "event": d.get("event"), "url": d.get("url"), "created_at": d.get("created_at")}


def _branch(d: Dict[str, Any]) -> Dict[str, Any]:
    c = d.get("commit") or {}
    return {"name": d.get("name"), "sha": c.get("sha") or c.get("id"),
            "protected": bool(d.get("protected"))}


def _commit(d: Dict[str, Any]) -> Dict[str, Any]:
    commit = d.get("commit") or {}
    author = commit.get("author") or {}
    sha = d.get("sha") or ""
    message = (commit.get("message") or "").split("\n")[0].strip()
    if len(message) > 200:
        message = message[:200]
    return {"sha": sha, "short": sha[:7], "message": message,
            "author": author.get("name") or (d.get("author") or {}).get("login"),
            "date": author.get("date") or (commit.get("committer") or {}).get("date") or d.get("created"),
            "url": d.get("html_url")}


def _fork(d: Dict[str, Any]) -> Dict[str, Any]:
    owner = d.get("owner") or {}
    return {"full_name": d.get("full_name"), "url": d.get("html_url"),
            "owner": owner.get("login"), "default_branch": d.get("default_branch"),
            "updated_at": d.get("pushed_at") or d.get("updated_at")}


async def summary(space_id: str, primary: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The «Codice» view of a primary repo; never raises for a forge problem."""
    if not primary or not primary.get("owner") or not primary.get("repo"):
        return {"available": False, "reason": "no_primary"}
    conn = connection_for(space_id, primary)
    if conn is None:
        return {"available": False, "reason": "no_connection",
                "repo": {"url": primary.get("url"), "provider": primary.get("provider")}}
    o, rp = primary["owner"], primary["repo"]
    key = (conn["id"], f"{o}/{rp}")
    hit = _CACHE.get(key)
    now = time.time()
    if hit and hit[0] > now:
        return {**hit[1], "cached": True}
    try:
        await forges.ready(conn)
        token = forges.token_of(conn)
    except ApiError as e:
        return {"available": False, "reason": e.code}
    base = f"/repos/{quote(o, safe='')}/{quote(rp, safe='')}"
    gh = conn["provider"] == "github"
    parts: Dict[str, Tuple[str, Dict[str, Any]]] = {
        "repo": ("", {}),
        "pulls": ("/pulls", {"state": "open", ("per_page" if gh else "limit"): PULLS_MAX}),
        "ci": ("/actions/runs" if gh else "/actions/tasks", {("per_page" if gh else "limit"): RUNS_MAX}),
        "branches": ("/branches", {("per_page" if gh else "limit"): BRANCHES_MAX}),
        "commits": ("/commits", {("per_page" if gh else "limit"): COMMITS_MAX,
                                  **({"stat": "false", "verification": "false", "files": "false"} if not gh else {})}),
        "forks": ("/forks", {("per_page" if gh else "limit"): FORKS_MAX, **({"sort": "newest"} if gh else {})}),
    }
    out: Dict[str, Any] = {"available": True, "provider": conn["provider"],
                           "connection_id": conn["id"], "errors": {}, "fetched_at": now}
    limited = False
    for name, (path, params) in parts.items():
        try:
            body = await _get(conn, token, base + path, params)
        except _Limited:
            limited = True
            out["errors"][name] = "rate_limited"
            continue
        except ApiError as e:
            out["errors"][name] = e.code
            continue
        if name == "repo":
            if body is None:
                out["errors"]["repo"] = "not_found"
            else:
                out["repo"] = _repo(conn, body)
        elif name == "pulls":
            out["pulls"] = [_pull(x) for x in (body or [])[:PULLS_MAX] if isinstance(x, dict)]
        elif name == "ci":
            if body is None:
                out["ci"], out["ci_available"] = [], False
            else:
                runs = body.get("workflow_runs") if gh else (body.get("workflow_runs") or body.get("tasks"))
                fn = _run_github if gh else _run_forgejo
                out["ci"] = [fn(x) for x in (runs or [])[:RUNS_MAX] if isinstance(x, dict)]
                out["ci_available"] = True
        elif name == "branches":
            out["branches"] = [_branch(x) for x in (body or [])[:BRANCHES_MAX] if isinstance(x, dict)]
        elif name == "commits":
            out["commits"] = [_commit(x) for x in (body or [])[:COMMITS_MAX] if isinstance(x, dict)]
        elif name == "forks":
            out["forks"] = [_fork(x) for x in (body or [])[:FORKS_MAX] if isinstance(x, dict)]
    # Handle upstream comparison for forks on GitHub
    if out.get("repo", {}).get("fork"):
        parent = out.get("repo", {}).get("parent")
        if parent and parent.get("full_name") and "/" in parent.get("full_name"):
            po, pr = parent.get("full_name").split("/", 1)
            our_default = out.get("repo", {}).get("default_branch")
            parent_default = parent.get("default_branch")
            up = {"full_name": parent.get("full_name"), "url": parent.get("url"),
                  "default_branch": parent.get("default_branch")}
            if gh and parent_default and our_default:
                try:
                    cmp = await _get(conn, token,
                                     f"/repos/{quote(po, safe='')}/{quote(pr, safe='')}/compare/"
                                     f"{quote(parent_default, safe='')}...{quote(o, safe='')}:{quote(our_default, safe='')}",
                                     {"per_page": 1})       # only the counts, not the commit list
                    if isinstance(cmp, dict):
                        up["ahead_by"] = cmp.get("ahead_by")
                        up["behind_by"] = cmp.get("behind_by")
                        up["status"] = cmp.get("status")
                except _Limited:
                    limited = True
                    out["errors"]["upstream"] = "rate_limited"
                except ApiError as e:
                    out["errors"]["upstream"] = e.code
            out["upstream"] = up

    # Add CI info to each pull from the runs (match by head branch)
    if "pulls" in out and "ci" in out:
        for pull in out["pulls"]:
            branch = pull.get("head")
            if branch:
                for run in out["ci"]:
                    if run.get("branch") == branch:
                        pull["ci"] = {"status": run.get("status"), "conclusion": run.get("conclusion"),
                                      "url": run.get("url")}
                        break
                else:
                    pull["ci"] = None
    if limited and hit:
        # keep showing the last good answer while the forge asks us to wait
        return {**hit[1], "cached": True, "stale": True, "errors": {**hit[1].get("errors", {}),
                                                                    **out["errors"]}}
    if not out["errors"] or len(out["errors"]) < len(parts):
        _CACHE[key] = (now + ttl_s(), out)
    return {**out, "cached": False}
