# SPDX-License-Identifier: MPL-2.0
"""GitHub Issues as a tracker (SPEC §68, design work-phase2 §6.3, §6.8).

Reads (PR 9): changed issues and comments since a cursor, with
``If-None-Match`` (a ``304`` does not count against GitHub's primary rate
limit), ``Link`` pagination, pull requests skipped (the issues API returns
them too). Errors become :class:`ProviderError` codes — never the response
body. The API base is ``CODE_GITHUB_API`` (GitHub Enterprise works the same).

Writes (PR 10): create/update an issue, create/update/delete a comment, and
find an issue we created by its hidden marker after a create whose outcome
is unknown. The engine paces them (serial per connection, ≥ 1 s apart).
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

import httpx

from ... import http
from ...code import forges
from . import (Credential, Page, ProviderCaps, ProviderError, RemoteComment, RemoteIssue,
               RemoteRepo)

API_VERSION = "2022-11-28"
PER_PAGE = 100
MAX_PAGES = 10                 # per read; the cursor resumes from the last item
MAX_COMMENTS = 200
_TIMEOUT = 20.0
_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
_ISSUE_URL_RE = re.compile(r"/issues/(\d+)$")


def _headers(cred: Credential, etag: Optional[str] = None) -> Dict[str, str]:
    h = {**cred.headers(), "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
    if etag:
        h["If-None-Match"] = etag
    return h


def _error(r: httpx.Response) -> ProviderError:
    s = r.status_code
    retry = 0.0
    if r.headers.get("retry-after"):
        try:
            retry = float(r.headers["retry-after"])
        except ValueError:
            retry = 60.0
    elif r.headers.get("x-ratelimit-remaining") == "0" and r.headers.get("x-ratelimit-reset"):
        try:
            retry = max(1.0, float(r.headers["x-ratelimit-reset"]) - time.time())
        except ValueError:
            retry = 60.0
    if s == 429 or (s == 403 and retry):
        return ProviderError("rate_limited", s, retry or 60.0)
    if s == 401:
        return ProviderError("auth", s)
    if s == 403:
        return ProviderError("forbidden", s)
    if s in (404, 410):
        return ProviderError("repo_not_found", s)
    return ProviderError("upstream", s)


def _assoc(d: Dict[str, Any]) -> Optional[str]:
    v = str(d.get("author_association") or "").strip().upper()
    return v[:30] or None


def _utype(d: Dict[str, Any]) -> Optional[str]:
    v = str((d.get("user") or {}).get("type") or "").strip()
    return v[:30] or None


def _issue(d: Dict[str, Any]) -> RemoteIssue:
    try:
        return RemoteIssue(
            remote_id=str(d.get("node_id") or d["id"]), number=int(d["number"]),
            url=str(d.get("html_url") or ""), title=str(d.get("title") or ""),
            body=str(d.get("body") or ""), state=str(d.get("state") or "open"),
            state_reason=d.get("state_reason"),
            labels=tuple(str(lb.get("name") if isinstance(lb, dict) else lb)
                         for lb in d.get("labels") or [] if lb),
            assignees=tuple(str(a.get("login")) for a in d.get("assignees") or [] if a and a.get("login")),
            author=str((d.get("user") or {}).get("login") or ""),
            created_at=d.get("created_at"), updated_at=d.get("updated_at"),
            closed_at=d.get("closed_at"), comments=int(d.get("comments") or 0),
            is_pull_request="pull_request" in d,
            author_association=_assoc(d), author_type=_utype(d), locked=bool(d.get("locked")))
    except (KeyError, TypeError, ValueError):
        raise ProviderError("bad_answer")


def _comment(d: Dict[str, Any]) -> Optional[RemoteComment]:
    m = _ISSUE_URL_RE.search(str(d.get("issue_url") or ""))
    if not m:
        return None
    # the numeric REST id: what PATCH/DELETE of a comment take (PR 10)
    return RemoteComment(remote_id=str(d.get("id") or d.get("node_id")), issue_number=int(m.group(1)),
                         author=str((d.get("user") or {}).get("login") or ""),
                         body=str(d.get("body") or ""), created_at=d.get("created_at"),
                         updated_at=d.get("updated_at"),
                         author_association=_assoc(d), author_type=_utype(d))


class GitHubProvider:
    key = "github"
    caps = ProviderCaps(webhooks=True, labels=True, multi_assignees=True, comment_edit=True,
                        state_reasons=True, max_body=65536, conditional_requests=True)

    # ── refs ────────────────────────────────────────────────────────────────
    def parse_ref(self, ref: str) -> RemoteRepo:
        parsed = forges.parse_remote(ref or "")
        web = forges.canon_host(urlsplit(forges.github_web()).hostname or "")
        if not parsed or forges.canon_host(parsed[0]) != web:
            raise ProviderError("bad_ref")
        return RemoteRepo("github", web, parsed[1], parsed[2])

    def _base(self, cred: Credential, repo: RemoteRepo) -> str:
        api = (cred.api_base or forges.github_api()).rstrip("/")
        return f"{api}/repos/{quote(repo.owner, safe='')}/{quote(repo.name, safe='')}"

    # ── transport ───────────────────────────────────────────────────────────
    async def _get(self, url: str, cred: Credential, params: Optional[Dict[str, Any]] = None,
                   etag: Optional[str] = None) -> httpx.Response:
        try:
            r = await http.client().get(url, headers=_headers(cred, etag), params=params,
                                        timeout=_TIMEOUT, follow_redirects=False)
        except httpx.HTTPError:
            raise ProviderError("unreachable")
        if r.status_code == 304:
            return r
        if r.status_code >= 300:
            raise _error(r)
        return r

    async def _pages(self, url: str, cred: Credential, params: Dict[str, Any],
                     etag: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[str], bool, bool]:
        """(raw items, etag of the first page, not modified, truncated)."""
        r = await self._get(url, cred, params, etag)
        if r.status_code == 304:
            return [], etag, True, False
        first_etag = r.headers.get("etag")
        items: List[Dict[str, Any]] = []
        pages = 0
        while True:
            try:
                data = r.json()
            except ValueError:
                raise ProviderError("bad_answer")
            if not isinstance(data, list):
                raise ProviderError("bad_answer")
            items.extend(x for x in data if isinstance(x, dict))
            pages += 1
            m = _NEXT_RE.search(r.headers.get("link") or "")
            if not m:
                return items, first_etag, False, False
            if pages >= MAX_PAGES:
                return items, first_etag, False, True
            nxt = m.group(1)
            if urlsplit(nxt).hostname != urlsplit(url).hostname:
                raise ProviderError("bad_answer")      # never follow a link elsewhere
            r = await self._get(nxt, cred)

    # ── reads ───────────────────────────────────────────────────────────────
    async def changed_issues(self, cred: Credential, repo: RemoteRepo, since: Optional[str],
                             etag: Optional[str] = None) -> Page:
        params: Dict[str, Any] = {"state": "all", "sort": "updated", "direction": "asc",
                                  "per_page": PER_PAGE}
        if since:
            params["since"] = since
        raw, et, nm, more = await self._pages(self._base(cred, repo) + "/issues", cred, params, etag)
        page = Page(items=[_issue(d) for d in raw], etag=et, not_modified=nm, truncated=more)
        return page

    async def changed_comments(self, cred: Credential, repo: RemoteRepo, since: Optional[str],
                               etag: Optional[str] = None) -> Page:
        params: Dict[str, Any] = {"sort": "updated", "direction": "asc", "per_page": PER_PAGE}
        if since:
            params["since"] = since
        raw, et, nm, more = await self._pages(self._base(cred, repo) + "/issues/comments", cred,
                                              params, etag)
        return Page(items=[c for c in (_comment(d) for d in raw) if c is not None], etag=et,
                    not_modified=nm, truncated=more)

    async def list_issues(self, cred: Credential, repo: RemoteRepo, state: str,
                          since: Optional[str] = None) -> Page:
        params: Dict[str, Any] = {"state": state, "sort": "updated", "direction": "desc",
                                  "per_page": PER_PAGE}
        if since:
            params["since"] = since
        raw, et, _nm, more = await self._pages(self._base(cred, repo) + "/issues", cred, params, None)
        return Page(items=[_issue(d) for d in raw], etag=et, truncated=more)

    async def get_issue(self, cred: Credential, repo: RemoteRepo, number: int) -> RemoteIssue:
        r = await self._get(f"{self._base(cred, repo)}/issues/{int(number)}", cred)
        try:
            return _issue(r.json())
        except ValueError:
            raise ProviderError("bad_answer")

    async def issue_comments(self, cred: Credential, repo: RemoteRepo, number: int) -> List[RemoteComment]:
        raw, _e, _nm, _more = await self._pages(f"{self._base(cred, repo)}/issues/{int(number)}/comments",
                                                cred, {"per_page": PER_PAGE}, None)
        out = [c for c in (_comment(d) for d in raw) if c is not None]
        return out[:MAX_COMMENTS]

    # ── writes (PR 10) ──────────────────────────────────────────────────────
    async def _send(self, method: str, url: str, cred: Credential, body: Optional[Dict[str, Any]] = None
                    ) -> httpx.Response:
        try:
            r = await http.client().request(method, url, headers=_headers(cred), json=body,
                                            timeout=_TIMEOUT, follow_redirects=False)
        except httpx.TimeoutException:
            raise ProviderError("timeout")                # outcome unknown: the engine checks
        except httpx.HTTPError:
            raise ProviderError("unreachable")
        if r.status_code >= 300:
            if r.status_code == 422:
                raise ProviderError("rejected", 422)       # validation: retrying will not help
            raise _error(r)
        return r

    async def repo_info(self, cred: Credential, repo: RemoteRepo) -> Dict[str, Any]:
        r = await self._get(self._base(cred, repo), cred)
        try:
            d = r.json()
        except ValueError:
            raise ProviderError("bad_answer")
        perms = d.get("permissions") or {}
        return {"private": bool(d.get("private")), "push": bool(perms.get("push") or perms.get("triage")),
                "has_issues": bool(d.get("has_issues", True))}

    async def find_by_marker(self, cred: Credential, repo: RemoteRepo, marker: str,
                             since: Optional[str]) -> Optional[RemoteIssue]:
        page = await self.list_issues(cred, repo, "all", since)
        for iss in page.items:
            if not iss.is_pull_request and marker in (iss.body or ""):
                return iss
        return None

    async def create_issue(self, cred: Credential, repo: RemoteRepo, fields: Dict[str, Any]) -> RemoteIssue:
        r = await self._send("POST", self._base(cred, repo) + "/issues", cred, _issue_body(fields, create=True))
        iss = _issue(r.json())
        if fields.get("state") == "closed":                # an issue is born open
            iss = await self.update_issue(cred, repo, iss.number,
                                          {"state": "closed", "state_reason": fields.get("state_reason")})
        return iss

    async def update_issue(self, cred: Credential, repo: RemoteRepo, number: int,
                           fields: Dict[str, Any]) -> RemoteIssue:
        r = await self._send("PATCH", f"{self._base(cred, repo)}/issues/{int(number)}", cred,
                             _issue_body(fields))
        return _issue(r.json())

    async def create_comment(self, cred: Credential, repo: RemoteRepo, number: int, body: str) -> RemoteComment:
        r = await self._send("POST", f"{self._base(cred, repo)}/issues/{int(number)}/comments", cred,
                             {"body": body})
        c = _comment(r.json())
        if c is None:
            raise ProviderError("bad_answer")
        return c

    async def update_comment(self, cred: Credential, repo: RemoteRepo, remote_id: str, body: str) -> RemoteComment:
        cid = _comment_number(remote_id)
        r = await self._send("PATCH", f"{self._base(cred, repo)}/issues/comments/{cid}", cred, {"body": body})
        c = _comment(r.json())
        if c is None:
            raise ProviderError("bad_answer")
        return c

    async def install_webhook(self, cred: Credential, repo: RemoteRepo, url: str, secret: str) -> Optional[str]:
        return await install_webhook(self, cred, repo, url, secret)

    async def remove_webhook(self, cred: Credential, repo: RemoteRepo, hook_id: str) -> None:
        await remove_webhook(self, cred, repo, hook_id)

    async def delete_comment(self, cred: Credential, repo: RemoteRepo, remote_id: str) -> None:
        cid = _comment_number(remote_id)
        try:
            await self._send("DELETE", f"{self._base(cred, repo)}/issues/comments/{cid}", cred)
        except ProviderError as e:
            if e.code != "repo_not_found":                 # already gone: done
                raise


# ── webhooks (PR 11) ─────────────────────────────────────────────────────────

HOOK_EVENTS = ["issues", "issue_comment", "label", "pull_request"]


async def install_webhook(prov: "GitHubProvider", cred: Credential, repo: RemoteRepo, url: str,
                          secret: str) -> Optional[str]:
    """The hook's id, or None when the token may not manage hooks (the person
    then pastes the URL and secret in GitHub once)."""
    body = {"name": "web", "active": True, "events": HOOK_EVENTS,
            "config": {"url": url, "content_type": "json", "secret": secret, "insecure_ssl": "0"}}
    try:
        r = await prov._send("POST", prov._base(cred, repo) + "/hooks", cred, body)
    except ProviderError as e:
        if e.code in ("forbidden", "repo_not_found", "rejected"):
            return None
        raise
    try:
        return str(r.json()["id"])
    except (ValueError, KeyError, TypeError):
        raise ProviderError("bad_answer")


async def remove_webhook(prov: "GitHubProvider", cred: Credential, repo: RemoteRepo, hook_id: str) -> None:
    if not str(hook_id or "").isdigit():
        return
    try:
        await prov._send("DELETE", f"{prov._base(cred, repo)}/hooks/{int(hook_id)}", cred)
    except ProviderError as e:
        if e.code not in ("repo_not_found", "forbidden"):
            raise


def _issue_body(fields: Dict[str, Any], create: bool = False) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k in ("title", "body", "labels", "assignees"):
        if k in fields:
            out[k] = fields[k]
    if not create and "state" in fields:
        out["state"] = fields["state"]
        if fields["state"] == "closed" and fields.get("state_reason"):
            out["state_reason"] = fields["state_reason"]
        elif fields["state"] == "open":
            out["state_reason"] = "reopened"
    return out


def _comment_number(remote_id: str) -> int:
    """The REST id of a comment (what `_comment` stores as remote_id)."""
    tail = str(remote_id or "")
    if not tail.isdigit():
        raise ProviderError("bad_ref")
    return int(tail)
