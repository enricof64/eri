# SPDX-License-Identifier: MPL-2.0
"""Tracker sync, inbound (SPEC §68, design work-phase2 §6).

brain-assist holds the forge credentials (§54.7), eri-brain-api the data. For each
tracker link of an active work space this engine reads what changed on the
tracker since its cursor and hands every remote issue (with its comments) to
eri-brain-api's ``/v1/internal/tickets/sync/apply``, one transaction per issue: a
crash replays at most one issue, and a replay changes nothing.

Rules enforced here, before any network call:

* a tracker syncs only after an explicit import (``imported_at``), and only
  while its project is active;
* the tracker must name the project's **primary** repository (never a
  mirror, never a project whose primary is undecided) — else it is paused
  with a visible reason;
* the credential is the space connection named by ``meta.connection_id``
  (its own token, or a person's linked one read at use time) and its forge
  must be the tracker's provider; nothing is copied, nothing is logged;
* what the tracker's strangers write is gated in eri-brain-api (``TICKETS_SYNC_EXTERNAL``: quarantine by
  default); this engine only carries each author's ``author_association`` and account type, and never
  sends an edit for a ticket that came from a stranger;
* errors are stored as codes (never a response body); rate limits wait for
  their reset, a rejected token waits ``AUTH_BACKOFF_S``; other failures back
  off exponentially (with jitter) up to 15 minutes.

The first run after the import reads the open issues and those closed in
the last ``import_closed_days`` (default 30); later runs read the changes
since the cursors (issues, comments), with ETags.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ... import brain, http
from ...code import forges
from ...code.repo_inventory import repo_key
from ...errors import ApiError
from ..providers import Credential, ProviderError, RemoteIssue
from .. import providers

log = logging.getLogger("brain-assist.tickets.sync")

SYNC = "/v1/internal/tickets/sync"
IMPORT_MAX = 2000              # issues per import (the rest arrive as they change)
MAX_BACKOFF_S = 900.0
AUTH_BACKOFF_S = 900.0


class SyncError(Exception):
    """A tracker that cannot run now; `code` is shown to the space's admins."""

    def __init__(self, code: str, pause: bool = True):
        super().__init__(code)
        self.code, self.pause = code, pause


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def poll_seconds() -> float:
    return max(60.0, _num("TICKETS_SYNC_POLL_S", 120))


def enabled() -> bool:
    from ... import spaces
    return spaces.enabled() and os.getenv("TICKETS_SYNC_ENABLED", "0").strip().lower() in (
        "1", "true", "yes", "on")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── eri-brain-api (service credential) ────────────────────────────────────────────

async def mem0(method: str, path: str, *, json: Any = None, params: Optional[Dict[str, Any]] = None,
               timeout: float = 30.0) -> Any:
    try:
        r = await http.client().request(method, brain._m(path), headers=brain._h(), json=json,
                                        params=params, timeout=timeout)
    except httpx.TimeoutException:
        raise ApiError(504, "upstream.timeout", "tickets sync: timeout")
    except httpx.HTTPError as e:
        raise ApiError(502, "upstream.unreachable", type(e).__name__)
    if r.status_code >= 400:
        code = r.headers.get("X-Error-Code") or "upstream.error"
        raise ApiError(502 if r.status_code >= 500 else r.status_code, code, f"HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError:
        return {}


async def trackers() -> List[Dict[str, Any]]:
    return list((await mem0("GET", SYNC + "/trackers")).get("trackers") or [])


async def put_state(tr: Dict[str, Any], **fields: Any) -> None:
    await mem0("PUT", SYNC + "/state", json={"project_id": tr["project_id"], "link_ref": tr["ref"],
                                             "provider": provider_key(tr), **fields})


# ── the checks before any call ───────────────────────────────────────────────

def provider_key(tr: Dict[str, Any]) -> str:
    return str((tr.get("meta") or {}).get("provider") or "github").strip().lower()


def check_tracker(tr: Dict[str, Any]) -> None:
    """Raise SyncError when this tracker may not be read (no network)."""
    if (tr.get("project_status") or "active") != "active":
        raise SyncError("project_inactive", pause=False)
    ref = repo_key(str(tr.get("ref") or ""))
    if any(repo_key(m) == ref for m in tr.get("mirrors") or []):
        raise SyncError("tracker_on_mirror")
    prim = tr.get("primary")
    if not prim:
        raise SyncError("no_primary")
    if repo_key(prim) != ref:
        raise SyncError("not_primary")


def resolve(tr: Dict[str, Any]) -> Tuple[Any, Any, Credential]:
    """(provider, repo, credential) of a tracker, or SyncError."""
    check_tracker(tr)
    key = provider_key(tr)
    prov = providers.get(key)
    if prov is None:
        raise SyncError("provider_disabled")
    try:
        repo = prov.parse_ref(str(tr.get("ref") or ""))
    except ProviderError:
        raise SyncError("bad_ref")
    cid = str((tr.get("meta") or {}).get("connection_id") or "")
    from ...code import github_app
    if github_app.parse_connection(cid) is not None:
        raise SyncError("app_connection")      # minted asynchronously: resolve_async (SPEC §72)
    row = forges.space_get(str(tr.get("space_id") or ""), cid) if cid else None
    if row is None:
        raise SyncError("no_connection")
    if row.get("provider") != key:
        raise SyncError("connection_provider")
    try:
        token = forges.token_of(row)
    except ApiError as e:
        raise SyncError("connection_link_broken" if "link_broken" in e.code else "connection_secret")
    base = forges.github_api() if key == "github" else str(row.get("base_url") or "")
    return prov, repo, Credential("pat", token, base, str(row.get("login") or ""))


async def resolve_async(tr: Dict[str, Any]) -> Tuple[Any, Any, Credential]:
    """:func:`resolve`, plus trackers that sync through the install's GitHub
    App (``connection_id: app:<installation id>``, SPEC §72): an installation
    token minted now (cached until near its expiry), never stored."""
    from ...code import github_app, github_users
    cid = str((tr.get("meta") or {}).get("connection_id") or "")
    inst = github_app.parse_connection(cid)
    if inst is None:
        # SPEC §89: a GitHub App row (the space's installation, or a person's
        # «Connetti GitHub» linked to the space) gets its token now
        row = forges.space_get(str(tr.get("space_id") or ""), cid) if cid else None
        if row is not None:
            try:
                await forges.ready(row)
            except ApiError as e:
                raise SyncError(e.code.replace(".", "_")[:60])
        return resolve(tr)
    check_tracker(tr)
    if inst not in github_users.space_installations(str(tr.get("space_id") or "")):
        # SPEC §89: only an installation a space owner/admin linked to THIS space
        raise SyncError("app_not_linked")
    if provider_key(tr) != "github":
        raise SyncError("connection_provider")
    prov = providers.get("github")
    if prov is None:
        raise SyncError("provider_disabled")
    try:
        repo = prov.parse_ref(str(tr.get("ref") or ""))
    except ProviderError:
        raise SyncError("bad_ref")
    try:
        cred = await github_app.credential(inst)
    except ApiError as e:
        raise SyncError(e.code.replace(".", "_")[:60])
    return prov, repo, cred


# ── one tracker ──────────────────────────────────────────────────────────────

def _later(a: Optional[str], b: Optional[str]) -> Optional[str]:
    if not a:
        return b
    if not b:
        return a
    return max(a, b, key=lambda v: providers.parse_time(v) or datetime.min.replace(tzinfo=timezone.utc))


async def apply_issue(tr: Dict[str, Any], prov: Any, repo: Any, cred: Credential,
                      issue: RemoteIssue, *, importing: bool = False) -> Dict[str, Any]:
    comments = await prov.issue_comments(cred, repo, issue.number) if issue.comments else []
    out = await mem0("POST", SYNC + "/apply", json={
        "project_id": tr["project_id"], "provider": prov.key, "repo_key": repo.key,
        "issue": issue.as_payload(), "comments": [c.as_payload() for c in comments]})
    # SPEC §1002: issue triage works from this very payload (never from the ticket routes); it queues and returns
    from ..triage import service as triage
    triage.consider(tr, repo, cred, issue, comments, out, importing=importing)
    return out


async def run_import(tr: Dict[str, Any], prov: Any, repo: Any, cred: Credential,
                     now: datetime) -> Dict[str, int]:
    """The first read: open issues + those closed in the last N days."""
    started = _iso(now)
    days = int((tr.get("meta") or {}).get("import_closed_days") or 30)
    cutoff = now - timedelta(days=max(0, min(days, 3650)))
    stats = {"issues": 0, "created": 0, "skipped_prs": 0}
    seen = 0
    for state, since in (("open", None), ("closed", _iso(cutoff))):
        page = await prov.list_issues(cred, repo, state, since)
        for iss in page.items:
            if iss.is_pull_request:
                stats["skipped_prs"] += 1
                continue
            closed = providers.parse_time(iss.closed_at)
            if state == "closed" and closed is not None and closed < cutoff:
                continue
            if seen >= IMPORT_MAX:
                break
            seen += 1
            out = await apply_issue(tr, prov, repo, cred, iss, importing=True)
            stats["issues"] += 1
            stats["created"] += int(bool(out.get("created")))
    # changes made during the import are read again by the next run (idempotent)
    await put_state(tr, cursors={"issues_since": started, "comments_since": started}, etags={},
                    paused_reason=None, last_error=None)
    return stats


async def run_incremental(tr: Dict[str, Any], prov: Any, repo: Any, cred: Credential) -> Dict[str, int]:
    st = tr.get("state") or {}
    cur, etags = dict(st.get("cursors") or {}), dict(st.get("etags") or {})
    stats = {"issues": 0, "created": 0, "skipped_prs": 0, "comment_issues": 0}
    done: set = set()
    page = await prov.changed_issues(cred, repo, cur.get("issues_since"), etags.get("issues"))
    since = cur.get("issues_since")
    for iss in page.items:
        since = _later(since, iss.updated_at)
        if iss.is_pull_request:
            stats["skipped_prs"] += 1
            continue
        out = await apply_issue(tr, prov, repo, cred, iss)
        done.add(iss.number)
        stats["issues"] += 1
        stats["created"] += int(bool(out.get("created")))
    if not page.not_modified:
        cur["issues_since"] = since
        etags["issues"] = None if page.truncated else page.etag
    cpage = await prov.changed_comments(cred, repo, cur.get("comments_since"), etags.get("comments"))
    csince = cur.get("comments_since")
    for number in dict.fromkeys(c.issue_number for c in cpage.items):
        if number in done:
            continue
        iss = await prov.get_issue(cred, repo, number)
        done.add(number)
        if iss.is_pull_request:
            continue
        await apply_issue(tr, prov, repo, cred, iss)
        stats["comment_issues"] += 1
    for c in cpage.items:
        csince = _later(csince, c.updated_at)
    if not cpage.not_modified:
        cur["comments_since"] = csince
        etags["comments"] = None if cpage.truncated else cpage.etag
    await put_state(tr, cursors=cur, etags=etags, paused_reason=None, last_error=None)
    return stats


# ── back-off, per tracker and per connection ─────────────────────────────────

_FAILS: Dict[str, int] = {}
_NEXT: Dict[str, float] = {}
_CONN_WAIT: Dict[str, float] = {}
_LOCKS: Dict[str, asyncio.Lock] = {}


def tracker_id(tr: Dict[str, Any]) -> str:
    return f"{tr.get('project_id')}|{tr.get('ref')}"


def lock_for(tid: str) -> asyncio.Lock:
    lk = _LOCKS.get(tid)
    if lk is None:
        lk = _LOCKS[tid] = asyncio.Lock()
    return lk


def hint(tid: str) -> None:
    """A webhook said this tracker changed: due at the next pass (SPEC §70)."""
    _NEXT.pop(tid, None)
    _FAILS.pop(tid, None)


def reset() -> None:
    _LAST_WRITE.clear()
    _WRITES.clear()
    _FAILS.clear()
    _NEXT.clear()
    _CONN_WAIT.clear()
    _LOCKS.clear()


def _backoff(tid: str, now: float, floor: float = 0.0) -> float:
    n = _FAILS[tid] = _FAILS.get(tid, 0) + 1
    delay = min(MAX_BACKOFF_S, poll_seconds() * (2 ** min(n, 6)))
    delay = max(floor, delay * random.uniform(0.8, 1.2))
    _NEXT[tid] = now + delay
    return delay


async def run_tracker(tr: Dict[str, Any], *, now: Optional[float] = None,
                      force: bool = False) -> Dict[str, Any]:
    """Run one tracker if it is due. Never raises: the outcome is returned
    and its state written to eri-brain-api."""
    t = time.time() if now is None else now
    tid = tracker_id(tr)
    st = tr.get("state") or {}
    if not st.get("imported_at"):
        return {"skipped": "not_imported"}
    if not force and _NEXT.get(tid, 0) > t:
        return {"skipped": "backoff"}
    lk = lock_for(tid)
    if lk.locked():
        return {"skipped": "running"}
    async with lk:
        cid = str((tr.get("meta") or {}).get("connection_id") or "")
        try:
            prov, repo, cred = await resolve_async(tr)
            if _CONN_WAIT.get(cid, 0) > t:
                return {"skipped": "rate_limited"}
            if not (st.get("cursors") or {}).get("issues_since"):
                out = await run_import(tr, prov, repo, cred, datetime.fromtimestamp(t, timezone.utc))
                out["mode"] = "import"
            else:
                out = await run_incremental(tr, prov, repo, cred)
                out["mode"] = "incremental"
            _FAILS.pop(tid, None)
            # SPEC §70: while the tracker's webhook delivers, polling is a reconcile
            from . import hooks
            _NEXT[tid] = t + hooks.interval(str(tr.get("project_id")), str(tr.get("ref")), poll_seconds())
            return out
        except SyncError as e:
            _NEXT[tid] = t + poll_seconds()
            if st.get("paused_reason") != e.code and e.pause:
                await _record(tr, paused_reason=e.code, last_error=e.code)
            return {"error": e.code}
        except ProviderError as e:
            if e.code == "rate_limited":
                _CONN_WAIT[cid] = t + max(e.retry_after, 30.0)
                _NEXT[tid] = _CONN_WAIT[cid]
                await _record(tr, last_error="rate_limited")
            elif e.code in ("auth", "forbidden"):
                # the token: every tracker of this connection waits
                _CONN_WAIT[cid] = t + AUTH_BACKOFF_S
                _NEXT[tid] = _CONN_WAIT[cid]
                await _record(tr, paused_reason=e.code, last_error=e.code)
            else:
                _backoff(tid, t)
                await _record(tr, last_error=e.code)
            return {"error": e.code}
        except ApiError as e:
            _backoff(tid, t)
            await _record(tr, last_error=("mem0." + e.code)[:200])
            return {"error": e.code}


async def _record(tr: Dict[str, Any], **fields: Any) -> None:
    try:
        await put_state(tr, **fields)
    except Exception:  # noqa: BLE001 — eri-brain-api down: the next run retries
        log.warning("tickets sync: state not recorded")


async def run_all(*, now: Optional[float] = None, outbound: bool = True) -> Dict[str, Any]:
    """One pass: every tracker's inbound changes (serial), then the outbox."""
    out: Dict[str, Any] = {}
    trs = await trackers()
    for tr in trs:
        out[tracker_id(tr)] = await run_tracker(tr, now=now)
    if outbound:
        out["outbox"] = await run_outbox(trs, now=now)
    return out


# ── outbound (PR 10, design §6.4–§6.8) ───────────────────────────────────────
# eri-brain-api queues a row in the transaction of every local change of a synced
# ticket; this drains the queue after the inbound pass (so the tracker's own
# changes are merged first), serially per connection, ≥ MIN_GAP_S apart, within
# TICKETS_SYNC_MAX_WRITES_H per connection per hour.

MIN_GAP_S = 1.0
_sleep = asyncio.sleep          # the pacing's own wait (tests replace this, not asyncio.sleep)
OUTBOX_BATCH = 20
_LAST_WRITE: Dict[str, float] = {}
_WRITES: Dict[str, List[float]] = {}


def max_writes_h() -> int:
    return max(1, int(_num("TICKETS_SYNC_MAX_WRITES_H", 300)))


def _ts_rules():
    """The pure outbound rules (`rules.py`, the same as brain_core's)."""
    from . import rules
    return rules


async def _pace(cid: str) -> bool:
    """Wait for this connection's next write slot; False when its hourly
    budget is spent."""
    now = time.time()
    win = [t for t in _WRITES.get(cid, []) if t > now - 3600]
    _WRITES[cid] = win
    if len(win) >= max_writes_h():
        return False
    gap = _LAST_WRITE.get(cid, 0) + MIN_GAP_S - now
    if gap > 0:
        await _sleep(gap)
    _LAST_WRITE[cid] = time.time()
    win.append(_LAST_WRITE[cid])
    return True


async def _fail(row: Dict[str, Any], code: str, retry_in: float = 60.0, *, final: bool = False,
                count: bool = True) -> Dict[str, Any]:
    await mem0("POST", f"{SYNC}/outbox/{int(row['id'])}/fail",
               json={"code": code, "retry_in": max(1.0, retry_in), "final": final, "count": count})
    return {"id": row["id"], "error": code}


async def _done(row: Dict[str, Any], prov: Any, repo: Any, **payload: Any) -> Dict[str, Any]:
    t = row.get("ticket") or {}
    await mem0("POST", f"{SYNC}/outbox/{int(row['id'])}/done",
               json={"provider": prov.key, "repo_key": repo.key, "space_id": t.get("space_id"), **payload})
    return {"id": row["id"], "done": row["op"]}


def _tracker_for_row(row: Dict[str, Any], trs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    t = row.get("ticket") or {}
    mine = [x for x in trs if x.get("project_id") == t.get("project_id")]
    if row["op"] == "create_issue":
        ref = (row.get("fields") or {}).get("link_ref")
        return next((x for x in mine if x.get("ref") == ref), None)
    rk = (row.get("remote") or {}).get("repo_key")
    if rk:
        return next((x for x in mine if (providers.get(provider_key(x)) is not None
                                         and _repo_key_of(x) == rk)), None)
    return mine[0] if len(mine) == 1 else None


def _repo_key_of(tr: Dict[str, Any]) -> str:
    prov = providers.get(provider_key(tr))
    try:
        return prov.parse_ref(str(tr.get("ref") or "")).key if prov else ""
    except ProviderError:
        return ""


def _issue_fields(row: Dict[str, Any], prov_key: str, names: List[str], *, create: bool) -> Dict[str, Any]:
    R = _ts_rules()
    t = row["ticket"]
    out: Dict[str, Any] = {}
    if "title" in names:
        out["title"] = t["title"]
    if "body" in names:
        out["body"] = R.with_marker(t["body"], t["id"]) if create else R.strip_marker(t["body"])
    if "labels" in names:
        out["labels"] = list(t.get("labels") or [])
    if "assignee" in names:
        login = (row.get("assignee_logins") or {}).get(prov_key)
        if login or not t.get("assignee"):
            out["assignees"] = [login] if login else []
    if "status_category" in names:
        out["state"], out["state_reason"] = R.remote_state(t["status_category"])
    return out


def _comment_body(row: Dict[str, Any], prov_key: str, cred: Credential) -> str:
    c = row["comment"]
    if (c.get("author_logins") or {}).get(prov_key, "").lower() == (cred.account or "").lower() and cred.account:
        return c["body"]
    return _ts_rules().attribution(c["body"], c.get("author_name") or c.get("author"))


async def send_row(row: Dict[str, Any], trs: List[Dict[str, Any]], *, now: Optional[float] = None
                   ) -> Dict[str, Any]:
    """Send one claimed outbox row; report done/fail to eri-brain-api. Never raises
    a provider error."""
    t_now = time.time() if now is None else now
    t, op, f = row.get("ticket"), row["op"], row.get("fields") or {}
    if t is None:
        return await _fail(row, "ticket_gone", final=True)
    tr = _tracker_for_row(row, trs)
    if tr is None:
        return await _fail(row, "no_tracker", final=True)
    from ..triage import config as tri_config, send as tri_send
    tri = tri_send.is_triage_row(row)
    # `inbound_only` stops every outbound write; a triage reply passes only when the tracker itself names a triage
    # mode (draft/auto), so the public repository's other writes stay blocked (SPEC §1002.2)
    if (tr.get("meta") or {}).get("direction") == "inbound_only" and not (
            tri and tri_config.tracker_opted_in(tr.get("meta"))):
        return await _fail(row, "inbound_only", final=True)
    # defence in depth (eri-brain-api never queues these): nothing edits a stranger's issue or
    # comment on the forge; only a comment a person published goes out
    gate = t.get("sync_gate")             # what the sync's trust gate decided; none before 0043
    stranger = gate == "external" if gate else (t.get("trust") == "external" and t.get("origin") not in (None, "native"))
    if stranger and op in ("update_issue", "update_comment"):
        return await _fail(row, "external_origin", final=True)
    if not (tr.get("state") or {}).get("imported_at"):
        return await _fail(row, "not_imported", 900, count=False)
    try:
        prov, repo, cred = await resolve_async(tr)
    except SyncError as e:
        return await _fail(row, e.code, 900, count=False)
    cid = str((tr.get("meta") or {}).get("connection_id") or "")
    if _CONN_WAIT.get(cid, 0) > t_now:
        return await _fail(row, "rate_limited", _CONN_WAIT[cid] - t_now, count=False)
    remote = row.get("remote")
    if op != "create_issue" and remote is None:
        return await _fail(row, "waiting_issue", 60, count=False)
    if op in ("create_comment", "update_comment") and row.get("comment") is None:
        return await _done(row, prov, repo)                   # deleted meanwhile: nothing to send
    if tri:
        bad = tri_send.check(row, tr, f"{repo.owner}/{repo.name}")
        if bad:
            fin = tri_send.is_final(bad)
            return await _fail(row, bad, 900, final=fin, count=fin)
    if not await _pace(cid):
        return await _fail(row, "write_budget", 600, count=False)
    try:
        if tri:
            return await _send_triage(row, tr, prov, repo, cred)
        if op == "create_issue":
            if remote is not None:
                return await _done(row, prov, repo)
            if int(row.get("attempts") or 1) > 1:             # a previous try may have landed
                since = _iso(datetime.fromtimestamp(t_now, timezone.utc) - timedelta(days=2))
                hit = await prov.find_by_marker(cred, repo, _ts_rules().marker(t["id"]), since)
                if hit is not None:
                    return await _done(row, prov, repo, issue=hit.as_payload(), fields=[])
            fields = _issue_fields(row, prov.key, list(_ts_rules().MAPPED), create=True)
            iss = await prov.create_issue(cred, repo, fields)
            return await _done(row, prov, repo, issue=iss.as_payload(), fields=sorted(fields))
        if op == "update_issue":
            names = _ts_rules().outbound_fields(t, remote.get("synced"))
            fields = _issue_fields(row, prov.key, names, create=False)
            if not fields:
                return await _done(row, prov, repo)
            iss = await prov.update_issue(cred, repo, int(remote["number"]), fields)
            return await _done(row, prov, repo, issue=iss.as_payload(), fields=sorted(fields))
        if op == "create_comment":
            c = row["comment"]
            if c.get("remote_id"):
                return await _done(row, prov, repo)
            rc = await prov.create_comment(cred, repo, int(remote["number"]), _comment_body(row, prov.key, cred))
            return await _done(row, prov, repo, comment=rc.as_payload())
        if op == "update_comment":
            c = row["comment"]
            if not c.get("remote_id"):
                return await _fail(row, "waiting_comment", 60, count=False)
            rc = await prov.update_comment(cred, repo, c["remote_id"], _comment_body(row, prov.key, cred))
            return await _done(row, prov, repo, comment=rc.as_payload())
        if op == "delete_comment":
            await prov.delete_comment(cred, repo, str(f.get("remote_id") or ""))
            return await _done(row, prov, repo)
        return await _fail(row, "bad_op", final=True)
    except ProviderError as e:
        if e.code == "rate_limited":
            _CONN_WAIT[cid] = t_now + max(e.retry_after, 30.0)
            return await _fail(row, e.code, max(e.retry_after, 30.0), count=False)
        if e.code in ("auth", "forbidden"):
            _CONN_WAIT[cid] = t_now + AUTH_BACKOFF_S
            return await _fail(row, e.code, AUTH_BACKOFF_S, count=False)
        if e.code in ("rejected", "bad_ref"):
            return await _fail(row, e.code, final=True)
        n = int(row.get("attempts") or 1)
        return await _fail(row, e.code, min(MAX_BACKOFF_S, 30.0 * (2 ** min(n, 6))))


async def _send_triage(row: Dict[str, Any], tr: Dict[str, Any], prov: Any, repo: Any, cred: Credential
                       ) -> Dict[str, Any]:
    """The one public write triage makes (SPEC §1002.6): the body as stored (it was rebuilt and checked in
    `triage.send.check`), the issue still open and not locked, and a token for THIS repository with `issues: write`."""
    from ...code import github_app
    from ...errors import ApiError as _ApiError
    c, remote = row["comment"], row["remote"]
    inst = github_app.parse_connection(str((tr.get("meta") or {}).get("connection_id") or ""))
    if inst is None:
        return await _fail(row, "triage_needs_app", final=True)
    iss = await prov.get_issue(cred, repo, int(remote["number"]))
    if iss.state != "open" or iss.locked:
        return await _fail(row, "triage_closed", final=True)
    try:
        narrow = await github_app.reply_credential(inst, repo.name)
    except _ApiError as e:
        return await _fail(row, ("triage_" + e.code.replace(".", "_"))[:60], 300)
    if int(row.get("attempts") or 1) > 1:        # a previous try may have landed before `done` was recorded
        for old in await prov.issue_comments(cred, repo, int(remote["number"])):
            if old.body == c["body"] and old.author.lower() == (narrow.account or "").lower():
                return await _done(row, prov, repo, comment=old.as_payload())
    rc = await prov.create_comment(narrow, repo, int(remote["number"]), c["body"])
    return await _done(row, prov, repo, comment=rc.as_payload())


async def run_outbox(trs: Optional[List[Dict[str, Any]]] = None, *, now: Optional[float] = None
                     ) -> List[Dict[str, Any]]:
    """Claim a batch and send it, oldest first (a ticket's create before its
    comments)."""
    trs = await trackers() if trs is None else trs
    rows = list((await mem0("POST", SYNC + "/outbox/claim", json={"limit": OUTBOX_BATCH})).get("rows") or [])
    out = []
    for row in sorted(rows, key=lambda r: int(r["id"])):
        try:
            out.append(await send_row(row, trs, now=now))
        except ApiError as e:                                  # eri-brain-api down: the lease expires
            out.append({"id": row.get("id"), "error": e.code})
    return out
