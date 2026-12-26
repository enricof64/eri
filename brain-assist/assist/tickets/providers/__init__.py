# SPDX-License-Identifier: MPL-2.0
"""Tracker providers: pure transport to an issue tracker (SPEC §68, design
work-phase2 §7).

A provider never sees Postgres, the mapping or the conflict rules (the sync
engine owns those): it turns a tracker's API into :class:`RemoteIssue` /
:class:`RemoteComment` and back. A new tracker is one module plus its
recorded fixtures.

Registry: ``TICKET_PROVIDERS`` (comma list, default ``github``) enables the
built-in ones; a third-party provider is a Python package exposing the entry
point group ``second_brain.tracker_providers``, loaded only when its key is
listed there (installing a package never enables it by itself).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Protocol, Tuple

ENTRY_POINT_GROUP = "second_brain.tracker_providers"


class ProviderError(Exception):
    """A tracker call that did not succeed. `code` is safe to store and show
    (never the response body): ``auth``, ``forbidden``, ``rate_limited``,
    ``repo_not_found``, ``upstream``, ``unreachable``, ``bad_ref``, ``bad_answer``."""

    def __init__(self, code: str, status: int = 0, retry_after: float = 0.0):
        super().__init__(code)
        self.code, self.status, self.retry_after = code, status, float(retry_after or 0)


@dataclass(frozen=True)
class ProviderCaps:
    webhooks: bool = False
    labels: bool = True
    multi_assignees: bool = True
    comment_edit: bool = True
    state_reasons: bool = True
    max_body: int = 65536
    conditional_requests: bool = False


@dataclass(frozen=True)
class RemoteRepo:
    """Parsed from the tracker link's ref; `key` = ``host/owner/name``."""
    provider: str
    host: str
    owner: str
    name: str

    @property
    def key(self) -> str:
        return f"{self.host}/{self.owner}/{self.name}".lower()


@dataclass(frozen=True)
class RemoteIssue:
    remote_id: str
    number: int
    url: str
    title: str
    body: str
    state: str                       # "open" | "closed"
    state_reason: Optional[str]      # "completed" | "not_planned" | "duplicate" | None
    labels: Tuple[str, ...]
    assignees: Tuple[str, ...]
    author: str
    created_at: Optional[str]
    updated_at: Optional[str]
    closed_at: Optional[str] = None
    comments: int = 0
    is_pull_request: bool = False
    #: the forge's relation of the author to the repo (GitHub ``author_association``) and the
    #: kind of account (``User`` / ``Bot``): the sync's trust gate reads them (SECURITY.md)
    author_association: Optional[str] = None
    author_type: Optional[str] = None
    #: a locked conversation: triage never answers it (SPEC §1002.2)
    locked: bool = False

    def as_payload(self) -> Dict[str, Any]:
        """The body of eri-brain-api's ``/v1/internal/tickets/sync/apply`` `issue`."""
        return {"remote_id": self.remote_id, "number": self.number, "url": self.url,
                "title": self.title, "body": self.body, "state": self.state,
                "state_reason": self.state_reason, "labels": list(self.labels),
                "assignees": list(self.assignees), "author": self.author,
                "created_at": self.created_at, "updated_at": self.updated_at,
                "author_association": self.author_association, "author_type": self.author_type}


@dataclass(frozen=True)
class RemoteComment:
    remote_id: str
    issue_number: int
    author: str
    body: str
    created_at: Optional[str]
    updated_at: Optional[str]
    author_association: Optional[str] = None
    author_type: Optional[str] = None

    def as_payload(self) -> Dict[str, Any]:
        return {"remote_id": self.remote_id, "author": self.author, "body": self.body,
                "created_at": self.created_at, "updated_at": self.updated_at,
                "author_association": self.author_association, "author_type": self.author_type}


@dataclass
class Page:
    """One read of a changing list: the items, the validator for the next
    conditional read, whether nothing changed (304), and whether more pages
    are left (the cursor then resumes from the last item)."""
    items: List[Any] = field(default_factory=list)
    etag: Optional[str] = None
    not_modified: bool = False
    truncated: bool = False


@dataclass(frozen=True)
class Credential:
    """Who signs the calls. Opaque to the engine: a PAT today, a GitHub App
    installation token later (§6.8). Never logged, never stored here."""
    kind: str                         # "pat"
    token: str = field(repr=False)
    api_base: str = ""
    account: str = ""

    def headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


class TrackerProvider(Protocol):
    key: str
    caps: ProviderCaps

    def parse_ref(self, ref: str) -> RemoteRepo: ...
    async def changed_issues(self, cred: Credential, repo: RemoteRepo, since: Optional[str],
                             etag: Optional[str] = None) -> Page: ...
    async def changed_comments(self, cred: Credential, repo: RemoteRepo, since: Optional[str],
                               etag: Optional[str] = None) -> Page: ...
    async def list_issues(self, cred: Credential, repo: RemoteRepo, state: str,
                          since: Optional[str] = None) -> Page: ...
    async def get_issue(self, cred: Credential, repo: RemoteRepo, number: int) -> RemoteIssue: ...
    async def issue_comments(self, cred: Credential, repo: RemoteRepo, number: int) -> List[RemoteComment]: ...
    # writes (PR 10)
    async def repo_info(self, cred: Credential, repo: RemoteRepo) -> Dict[str, Any]: ...
    async def find_by_marker(self, cred: Credential, repo: RemoteRepo, marker: str,
                             since: Optional[str]) -> Optional[RemoteIssue]: ...
    async def create_issue(self, cred: Credential, repo: RemoteRepo, fields: Dict[str, Any]) -> RemoteIssue: ...
    async def update_issue(self, cred: Credential, repo: RemoteRepo, number: int,
                           fields: Dict[str, Any]) -> RemoteIssue: ...
    async def create_comment(self, cred: Credential, repo: RemoteRepo, number: int, body: str) -> RemoteComment: ...
    async def update_comment(self, cred: Credential, repo: RemoteRepo, remote_id: str, body: str) -> RemoteComment: ...
    async def delete_comment(self, cred: Credential, repo: RemoteRepo, remote_id: str) -> None: ...
    # webhooks (PR 11; providers without them do not define these)
    async def install_webhook(self, cred: Credential, repo: RemoteRepo, url: str, secret: str) -> Optional[str]: ...
    async def remove_webhook(self, cred: Credential, repo: RemoteRepo, hook_id: str) -> None: ...


def enabled_keys() -> Tuple[str, ...]:
    raw = os.getenv("TICKET_PROVIDERS", "github")
    return tuple(dict.fromkeys(k.strip().lower() for k in raw.split(",") if k.strip()))


_CACHE: Dict[str, Any] = {}


def get(key: str) -> Optional[TrackerProvider]:
    """The enabled provider for `key`, or None."""
    k = (key or "").strip().lower()
    if k not in enabled_keys():
        return None
    if k in _CACHE:
        return _CACHE[k]
    prov: Any = None
    if k == "github":
        from .github import GitHubProvider
        prov = GitHubProvider()
    else:
        try:
            from importlib.metadata import entry_points
            for ep in entry_points(group=ENTRY_POINT_GROUP):
                if ep.name == k:
                    prov = ep.load()()
                    break
        except Exception:  # noqa: BLE001 — a broken plugin disables itself, not the sync
            prov = None
    _CACHE[k] = prov
    return prov


def reset_cache() -> None:
    _CACHE.clear()


def parse_time(v: Optional[str]) -> Optional[datetime]:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
