# SPDX-License-Identifier: MPL-2.0
"""Tracker sync — eri-brain-api's half (Second Brain Work Phase 2 PR 9, SPEC §68).

Design: ``docs/design/work-phase2.md`` §6. The sync engine runs in
brain-assist (it holds the forge credentials, §54.7); the data stays here,
written in ONE transaction per remote issue (ticket + comments + mapping +
events), so a crash replays at most one issue and a replay changes nothing.

Service credential only (brain-assist):

  GET  /v1/internal/tickets/sync/trackers        the tracker links of active work spaces,
                                                 with their state and the project's primary repo
  PUT  /v1/internal/tickets/sync/state           cursors, ETags, imported/paused/error of a tracker
  POST /v1/internal/tickets/sync/apply           one remote issue (+ its comments) into a project

For people (a work space's owners/admins write, members read):

  GET    /v1/spaces/{sid}/sync/identities                     remote login → member
  PUT    /v1/spaces/{sid}/sync/identities/{provider}/{login}  {user_id}
  DELETE /v1/spaces/{sid}/sync/identities/{provider}/{login}

A remote author or assignee becomes a member only through that table, and only
while they can read the project; anyone else is ``external`` (their text is
untrusted for ERI, §39) and never a member.

Trust gate (SECURITY.md «Tracker sync (public repos)»): a remote author who is not an
OWNER/MEMBER/COLLABORATOR of the repository, and not mapped in the identities table, is
*external*. ``TICKETS_SYNC_EXTERNAL`` decides what happens to their issues and comments:
``quarantine`` (default) stores them hidden from every agent-facing route until a person
approves them in the dashboard, ``accept`` stores them as before (``trust=external``),
``drop`` never stores them.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from brain_core.scopes import spaces as sp
from brain_core.scopes import ticket_sync as ts
from brain_core.scopes import tickets as tk

import spaces as _sp_api

MIGRATION_VERSION = "0010_ticket_sync"
TABLES = ("brain_ticket_remote", "brain_comment_remote", "brain_sync_state", "brain_sync_outbox",
          "brain_sync_deliveries", "brain_sync_identities")
PROVIDERS = ("github", "forgejo")
_LOGIN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,98}")
MAX_COMMENTS = 200
#: issue labels → ticket type, for a NEW ticket only (design §6.6)
TYPE_LABELS = {"bug": "bug", "enhancement": "feature", "feature": "feature", "question": "question"}


#: GitHub's ``author_association`` values that mean «has a role on the repository». CONTRIBUTOR only
#: means a merged PR once, FIRST_TIMER / NONE / MANNEQUIN are strangers: they are not in this set.
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
EXTERNAL_POLICIES = ("quarantine", "accept", "drop")


def classify(association: Any, author_type: Any, mapped: Any) -> str:
    """``trusted`` or ``external`` for one remote author. A login mapped to a member in the sync
    identities table is trusted; so is a User with a role on the repository. A Bot is trusted
    only through the mapping; a missing association (an older sync, another forge) is external."""
    if mapped:
        return "trusted"
    if str(author_type or "").strip().lower() == "bot":
        return "external"
    return "trusted" if str(association or "").strip().upper() in TRUSTED_ASSOCIATIONS else "external"


def external_policy(env: Optional[Mapping[str, str]] = None) -> str:
    """``TICKETS_SYNC_EXTERNAL``: quarantine (default, and for any garbage), accept or drop. Without
    the 0043 column the quarantine cannot hold anything, so it degrades to ``drop`` (never to accept)."""
    raw = str((os.environ if env is None else env).get("TICKETS_SYNC_EXTERNAL") or "").strip().lower()
    pol = raw if raw in EXTERNAL_POLICIES else "quarantine"
    if pol == "quarantine":
        import tickets
        if not tickets.QUARANTINE["on"]:
            return "drop"
    return pol


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


def migration_path() -> Path:
    import brain_core
    return Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{MIGRATION_VERSION}.sql"


def ensure_sync_tables(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0010 when missing (the §49.4 pattern). Needs 0007."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT " + " AND ".join(f"to_regclass('public.{t}') IS NOT NULL" for t in TABLES))
            row = cur.fetchone()
            cur.execute("SELECT to_regclass('public.brain_ticket_comments') IS NOT NULL")
            ready = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
        if not (ready and ready[0]):
            log("ticket sync: schema 0010 waits for 0007")
            return "waiting"
        sql = migration_path().read_text(encoding="utf-8")
        from brain_core.db import migrate as _mig
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL")
            has = cur.fetchone()
            if has and has[0]:
                cur.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s) "
                            "ON CONFLICT (version) DO NOTHING",
                            (MIGRATION_VERSION, _mig.compute_checksum(sql)))
        conn.commit()
        log(f"ticket sync: schema {MIGRATION_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


# ── storage ──────────────────────────────────────────────────────────────────

def _live(a: str) -> str:
    import tickets
    return tickets._live(a)


def _not_trashed(a: str) -> str:
    """SPEC §74: an outbox row waits while its ticket (or its comment) is in
    the trash — a restore resumes it, the purge drops it (cascade)."""
    import tickets
    if not tickets.TRASH["on"]:
        return ""
    return (f" AND NOT EXISTS (SELECT 1 FROM brain_tickets xt WHERE xt.id = {a}.ticket_id "
            "AND xt.deleted_at IS NOT NULL) AND NOT EXISTS (SELECT 1 FROM brain_ticket_comments xc "
            f"WHERE {a}.op IN ('create_comment', 'update_comment') AND xc.id = {a}.fields->>'comment_id' "
            "AND xc.deleted_at IS NOT NULL)")


class PgSyncStore:
    def __init__(self, get_pg_conn: Callable[[], Any]):
        self._conn = get_pg_conn

    def _q(self, sql: str, args=(), one: bool = False):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, args)
                rows = cur.fetchall()
            conn.rollback()
        finally:
            conn.close()
        return (rows[0] if rows else None) if one else rows

    def _tx(self, fn):
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                out = fn(cur)
            conn.commit()
            return out
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # trackers and state
    def trackers(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self._q(
            "SELECT l.project_id, l.ref, l.meta, p.space_id, p.key, p.slug, p.status, "
            "st.cursors, st.etags, st.imported_at, st.paused_reason, st.last_error, st.last_run_at "
            "FROM brain_project_links l JOIN brain_projects p ON p.id = l.project_id "
            "JOIN brain_spaces s ON s.id = p.space_id "
            "LEFT JOIN brain_sync_state st ON st.project_id = l.project_id AND st.link_ref = l.ref "
            "WHERE l.kind = 'tracker' AND s.kind = 'work' AND s.status = 'active' "
            "AND (%s::text IS NULL OR l.project_id = %s) "
            "ORDER BY l.project_id, l.ref", (project_id, project_id))
        prim = {}
        for pid, ref, role in self._q("SELECT project_id, ref, role FROM brain_project_links "
                                      "WHERE kind = 'repo' AND (%s::text IS NULL OR project_id = %s)",
                                      (project_id, project_id)):
            prim.setdefault(pid, []).append({"ref": ref, "role": role})
        out = []
        for r in rows:
            repos = prim.get(r[0], [])
            p = [x["ref"] for x in repos if x["role"] == "primary"]
            unc = [x["ref"] for x in repos if not x["role"]]
            out.append({"project_id": r[0], "ref": r[1], "meta": r[2] or {}, "space_id": r[3],
                        "project_key": r[4], "project_slug": r[5], "project_status": r[6],
                        "primary": p[0] if len(p) == 1 else (unc[0] if not p and len(unc) == 1 else None),
                        "mirrors": [x["ref"] for x in repos if x["role"] == "mirror"],
                        "state": {"cursors": r[7] or {}, "etags": r[8] or {},
                                  "imported_at": _iso(r[9]), "paused_reason": r[10],
                                  "last_error": r[11], "last_run_at": _iso(r[12])}})
        return out

    def set_state(self, project_id: str, link_ref: str, provider: str, d: Mapping[str, Any]) -> None:
        def run(cur):
            cur.execute("INSERT INTO brain_sync_state (project_id, link_ref, provider) VALUES (%s,%s,%s) "
                        "ON CONFLICT (project_id, link_ref) DO NOTHING", (project_id, link_ref, provider))
            sets, vals = [], []
            for k in ("cursors", "etags"):
                if k in d:
                    sets.append(f"{k}=%s")
                    vals.append(json.dumps(d[k] or {}))
            for k in ("paused_reason", "last_error"):
                if k in d:
                    sets.append(f"{k}=%s")
                    vals.append(d[k])
            if d.get("imported"):
                sets.append("imported_at=COALESCE(imported_at, now())")
            sets += ["last_run_at=now()", "updated_at=now()"]
            cur.execute(f"UPDATE brain_sync_state SET {', '.join(sets)} WHERE project_id=%s AND link_ref=%s",
                        (*vals, project_id, link_ref))
        self._tx(run)

    # identities
    def identities(self, space_id: str, provider: Optional[str] = None) -> Dict[str, str]:
        rows = self._q("SELECT provider, login, user_id FROM brain_sync_identities WHERE space_id=%s",
                       (space_id,))
        return {f"{p}:{lg.lower()}": u for p, lg, u in rows if provider is None or p == provider}

    def set_identity(self, space_id: str, provider: str, login: str, user_id: str, who: str) -> None:
        self._tx(lambda cur: cur.execute(
            "INSERT INTO brain_sync_identities (space_id, provider, login, user_id, created_by) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (space_id, provider, login) DO UPDATE "
            "SET user_id=EXCLUDED.user_id, created_by=EXCLUDED.created_by",
            (space_id, provider, login.lower(), user_id, who)))

    def delete_identity(self, space_id: str, provider: str, login: str) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_sync_identities WHERE space_id=%s AND provider=%s AND login=%s",
                        (space_id, provider, login.lower()))
            return cur.rowcount
        return bool(self._tx(run))

    # the apply
    def apply(self, project_id: str, provider: str, repo_key: str, issue: Mapping[str, Any],
              comments: List[Mapping[str, Any]], workflow, people: Mapping[str, Optional[str]],
              policy: str = "accept") -> Dict[str, Any]:
        """One remote issue and its comments, in one transaction. `people`:
        remote login (lower) → member id, or None (external). `policy`: what to do with an
        external author's text (:func:`external_policy`; the store's own default keeps the old
        behaviour, the route always passes the configured one)."""
        def run(cur):
            return _apply(cur, project_id, provider, repo_key, issue, comments, workflow, people, policy)
        return self._tx(run)

    # the outbox (PR 10)
    def claim(self, limit: int) -> List[Dict[str, Any]]:
        """Due rows, leased for 10 minutes (a crash makes them due again),
        with what the sender needs: ticket, mapping, tracker, comment."""
        def run(cur):
            cur.execute(
                "UPDATE brain_sync_outbox SET state='sending', attempts=attempts+1, "
                "next_at=now() + interval '10 minutes' WHERE id IN (SELECT ob.id FROM brain_sync_outbox ob "
                "WHERE ob.state IN ('pending','sending') AND ob.next_at <= now()" + _not_trashed("ob") +
                " ORDER BY ob.id LIMIT %s FOR UPDATE SKIP LOCKED) RETURNING id, ticket_id, op, fields, attempts",
                (int(limit),))
            rows = sorted(cur.fetchall(), key=lambda r: r[0])
            out = []
            for oid, tid, op, fields, attempts in rows:
                out.append(_enrich(cur, {"id": oid, "ticket_id": tid, "op": op, "fields": fields or {},
                                         "attempts": attempts}))
            return out
        return self._tx(run)

    def finish(self, oid: int, result: Mapping[str, Any], workflow_of, people_of) -> Dict[str, Any]:
        def run(cur):
            cur.execute("SELECT ticket_id, op, fields FROM brain_sync_outbox WHERE id=%s AND state='sending' "
                        "FOR UPDATE", (oid,))
            r = cur.fetchone()
            if not r:
                return {"ok": False}
            tid, op, fields = r[0], r[1], r[2] or {}
            cur.execute("SELECT project_id FROM brain_tickets WHERE id=%s", (tid,))
            pr = cur.fetchone()
            if pr and op in ("create_issue", "update_issue") and result.get("issue"):
                iss = result["issue"]
                people = people_of(pr[0], [*(iss.get("assignees") or []), iss.get("author") or ""])
                cur.execute("SELECT status FROM brain_tickets WHERE id=%s", (tid,))
                f = _remote_fields(iss, workflow_of(pr[0]), cur.fetchone()[0], people)
                snap, h = json.dumps(ts.snapshot(f)), ts.content_hash(f)
                if op == "create_issue":
                    cur.execute(
                        "INSERT INTO brain_ticket_remote (ticket_id, project_id, provider, repo_key, remote_id, "
                        "remote_number, remote_url, remote_updated_at, synced, last_pushed_hash) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (ticket_id) DO UPDATE SET "
                        "synced=EXCLUDED.synced, last_pushed_hash=EXCLUDED.last_pushed_hash, "
                        "remote_updated_at=EXCLUDED.remote_updated_at, updated_at=now()",
                        (tid, pr[0], result["provider"], result["repo_key"], str(iss["remote_id"]),
                         int(iss["number"]), iss.get("url"), iss.get("updated_at"), snap, h))
                    _event(cur, tid, pr[0], f"sync:{result['provider']}", "sync_out",
                           {"created": True, "remote": f"{result['repo_key']}#{iss['number']}"})
                else:
                    cur.execute("UPDATE brain_ticket_remote SET synced=%s, last_pushed_hash=%s, "
                                "remote_updated_at=%s, updated_at=now() WHERE ticket_id=%s",
                                (snap, h, iss.get("updated_at"), tid))
                    _event(cur, tid, pr[0], f"sync:{result['provider']}", "sync_out",
                           {"fields": sorted(result.get("fields") or [])})
            elif pr and op in ("create_comment", "update_comment") and result.get("comment"):
                c = result["comment"]
                h = ts.content_hash({"body": c.get("body") or ""})
                cur.execute("INSERT INTO brain_comment_remote (comment_id, ticket_id, provider, remote_id, "
                            "remote_updated_at, synced_hash) VALUES (%s,%s,%s,%s,%s,%s) "
                            "ON CONFLICT (comment_id) DO UPDATE SET synced_hash=EXCLUDED.synced_hash, "
                            "remote_updated_at=EXCLUDED.remote_updated_at",
                            (fields.get("comment_id"), tid, result["provider"], str(c["remote_id"]),
                             c.get("updated_at"), h))
            cur.execute("DELETE FROM brain_sync_outbox WHERE id=%s", (oid,))
            return {"ok": True}
        return self._tx(run)

    def fail(self, oid: int, code: str, retry_in: float, final: bool, count: bool = True) -> Dict[str, Any]:
        def run(cur):
            cur.execute("SELECT attempts FROM brain_sync_outbox WHERE id=%s AND state='sending'", (oid,))
            r = cur.fetchone()
            if not r:
                return {"ok": False}
            give_up = final or (count and r[0] >= MAX_ATTEMPTS)
            cur.execute("UPDATE brain_sync_outbox SET state=%s, last_error=%s, "
                        "attempts=attempts - %s, next_at=now() + make_interval(secs => %s) WHERE id=%s",
                        ("failed" if give_up else "pending", code[:200], 0 if count else 1,
                         max(1.0, float(retry_in)), oid))
            return {"ok": True, "state": "failed" if give_up else "pending"}
        return self._tx(run)

    def held(self, space_id: str, project_ids: Optional[List[str]]) -> List[Dict[str, Any]]:
        rows = self._q(
            "SELECT o.fields->>'comment_id', o.ticket_id, t.project_id, p.key, t.number, c.author, c.created_at "
            "FROM brain_sync_outbox o JOIN brain_tickets t ON t.id = o.ticket_id "
            "JOIN brain_projects p ON p.id = t.project_id "
            "JOIN brain_ticket_comments c ON c.id = o.fields->>'comment_id' "
            "WHERE o.state='held' AND o.op='create_comment' AND p.space_id=%s" + _live("t") + _live("c") +
            " ORDER BY o.id", (space_id,))
        return [{"comment_id": r[0], "ticket_id": r[1], "project_id": r[2],
                 "key": tk.ticket_key(r[3], r[4]), "author": r[5], "created_at": _iso(r[6])}
                for r in rows if project_ids is None or r[2] in project_ids]

    def comment_ticket(self, space_id: str, comment_id: str) -> Optional[Tuple[str, str]]:
        r = self._q("SELECT t.id, t.project_id FROM brain_ticket_comments c JOIN brain_tickets t ON t.id = c.ticket_id "
                    "JOIN brain_projects p ON p.id = t.project_id WHERE p.space_id=%s AND c.id=%s"
                    + _live("t") + _live("c"), (space_id, comment_id), one=True)
        return (r[0], r[1]) if r else None

    def publish(self, comment_id: str, who: str) -> bool:
        def run(cur):
            cur.execute("UPDATE brain_sync_outbox SET state='pending', next_at=now(), "
                        "fields = fields || jsonb_build_object('published_by', %s::text) "
                        "WHERE op='create_comment' AND state='held' AND fields->>'comment_id' = %s",
                        (who, comment_id))
            return cur.rowcount
        return bool(self._tx(run))

    def delivery_new(self, provider: str, delivery_id: str) -> bool:
        """True the first time a webhook delivery is seen (SPEC §70); deliveries
        older than 7 days are pruned on the way."""
        def run(cur):
            cur.execute("DELETE FROM brain_sync_deliveries WHERE received_at < now() - interval '7 days'")
            cur.execute("INSERT INTO brain_sync_deliveries (provider, delivery_id) VALUES (%s,%s) "
                        "ON CONFLICT DO NOTHING", (provider, delivery_id))
            return cur.rowcount
        return bool(self._tx(run))

    # issue triage (SPEC §1002): see ticket_triage.py
    def triage_state(self, tid: str) -> Optional[Dict[str, Any]]:
        import ticket_triage
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                out = ticket_triage.state(cur, tid)
            conn.rollback()
            return out
        finally:
            conn.close()

    def triage_outcome(self, tid: str, body: Mapping[str, Any], lim: Mapping[str, int]) -> Dict[str, Any]:
        import ticket_triage
        return self._tx(lambda cur: ticket_triage.outcome(cur, tid, body, lim))

    def outbox_counts(self, project_id: str) -> Dict[str, int]:
        rows = self._q("SELECT o.state, count(*) FROM brain_sync_outbox o JOIN brain_tickets t ON t.id = o.ticket_id "
                       "WHERE t.project_id=%s GROUP BY o.state", (project_id,))
        return {r[0]: int(r[1]) for r in rows}


def _enrich(cur, row: Dict[str, Any]) -> Dict[str, Any]:
    import tickets
    tid = row["ticket_id"]
    cur.execute("SELECT t.project_id, p.space_id, p.key, t.number, t.title, t.body, t.status, t.status_category, "
                "t.labels, t.assignee, t.trust, t.origin, "
                + ("t.sync_gate" if tickets.QUARANTINE["on"] else "NULL") +
                " FROM brain_tickets t JOIN brain_projects p ON p.id = t.project_id WHERE t.id=%s", (tid,))
    t = cur.fetchone()
    row["ticket"] = None if t is None else {
        "id": tid, "project_id": t[0], "space_id": t[1], "key": tk.ticket_key(t[2], t[3]), "title": t[4],
        "body": t[5], "status": t[6], "status_category": t[7], "labels": list(t[8] or []), "assignee": t[9],
        "trust": t[10], "origin": t[11], "sync_gate": t[12]}
    cur.execute("SELECT provider, repo_key, remote_id, remote_number, synced FROM brain_ticket_remote "
                "WHERE ticket_id=%s", (tid,))
    m = cur.fetchone()
    row["remote"] = None if m is None else {"provider": m[0], "repo_key": m[1], "remote_id": m[2],
                                            "number": m[3], "synced": m[4] or {}}
    if t is not None:
        cur.execute("SELECT ref, meta FROM brain_project_links WHERE project_id=%s AND kind='tracker' "
                    "ORDER BY ref", (t[0],))
        row["trackers"] = [{"ref": r[0], "meta": r[1] or {}} for r in cur.fetchall()]
        # the assignee's login on the tracker (identities of the space), if any
        login = None
        if t[9]:
            cur.execute("SELECT provider, login FROM brain_sync_identities WHERE space_id=%s AND user_id=%s "
                        "ORDER BY provider, login", (t[1], t[9]))
            login = {p: lg for p, lg in cur.fetchall()}
        row["assignee_logins"] = login or {}
    cid = (row.get("fields") or {}).get("comment_id")
    if cid and row["op"] in ("create_comment", "update_comment"):
        cur.execute("SELECT c.body, c.author, u.display_name, c.origin FROM brain_ticket_comments c "
                    "LEFT JOIN brain_users u ON u.user_id = c.author WHERE c.id=%s", (cid,))
        c = cur.fetchone()
        cur.execute("SELECT remote_id FROM brain_comment_remote WHERE comment_id=%s", (cid,))
        cr = cur.fetchone()
        author_logins = {}
        if c is not None and t is not None:
            cur.execute("SELECT provider, login FROM brain_sync_identities WHERE space_id=%s AND user_id=%s",
                        (t[1], c[1]))
            author_logins = {p: lg for p, lg in cur.fetchall()}
        row["comment"] = None if c is None else {
            "id": cid, "body": c[0], "author": c[1],
            # SPEC §85: ERI's own replies are signed «ERI» on the tracker
            "author_name": c[2] or ("ERI" if c[1] == tk.ERI_ACTOR else c[1]), "origin": c[3],
            "remote_id": cr[0] if cr else None, "author_logins": author_logins}
    return row


def _remote_fields(issue: Mapping[str, Any], workflow, current_status: Optional[str],
                   people: Mapping[str, Optional[str]]) -> Dict[str, Any]:
    target = ts.state_target(workflow, str(issue.get("state") or "open"), issue.get("state_reason"),
                             current_status)
    assignee = next((people.get(str(a).lower()) for a in issue.get("assignees") or []
                     if people.get(str(a).lower())), None)
    title = " ".join(str(issue.get("title") or "").split())[:tk.MAX_TITLE] or "(senza titolo)"
    body = ts.strip_marker(str(issue.get("body") or ""))       # our own marker never comes in
    while len(body.encode("utf-8")) > tk.MAX_BODY_BYTES:
        body = body[: int(len(body) * 0.9)]
    labels = ts.clean_remote_labels(issue.get("labels") or [])
    typ = next((TYPE_LABELS[lb.lower()] for lb in labels if lb.lower() in TYPE_LABELS), "task")
    return {"title": title, "body": body, "status": target.id, "status_category": target.category,
            "labels": labels, "assignee": assignee, "type": typ}


def _apply(cur, project_id, provider, repo_key, issue, comments, workflow, people,
           policy: str = "accept") -> Dict[str, Any]:
    rid = str(issue["remote_id"])
    cur.execute("SELECT ticket_id, synced, remote_updated_at, last_pushed_hash FROM brain_ticket_remote "
                "WHERE provider=%s AND remote_id=%s FOR UPDATE", (provider, rid))
    m = cur.fetchone()
    author = str(issue.get("author") or "").lower()
    member_author = people.get(author)
    externals = [str(a) for a in issue.get("assignees") or [] if not people.get(str(a).lower())]
    out: Dict[str, Any] = {"created": False, "changed": [], "conflicts": [], "comments": 0}
    external = classify(issue.get("author_association"), issue.get("author_type"), member_author) == "external"
    if m is None:
        if external and policy == "drop":
            return {**out, "dropped": True}                       # never stored
        f = _remote_fields(issue, workflow, None, people)
        cur.execute("INSERT INTO brain_ticket_counters (project_id, next_number) VALUES (%s, 2) "
                    "ON CONFLICT (project_id) DO UPDATE SET next_number = brain_ticket_counters.next_number + 1 "
                    "RETURNING next_number - 1", (project_id,))
        number = cur.fetchone()[0]
        tid = tk.new_ticket_id()
        cur.execute(
            "INSERT INTO brain_tickets (id, project_id, number, type, title, body, status, status_category, "
            "priority, assignee, assignee_external, reporter, reporter_external, labels, origin, trust, "
            "closed_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'none',%s,%s,%s,%s,%s,%s,%s, "
            "CASE WHEN %s THEN now() ELSE NULL END)",
            (tid, project_id, number, f["type"], f["title"], f["body"], f["status"], f["status_category"],
             f["assignee"], ",".join(f"{provider}:{a}" for a in externals) or None,
             member_author or f"sync:{provider}", None if member_author else f"{provider}:{author}",
             f["labels"], provider, "member" if member_author else "external",
             f["status_category"] in tk.CLOSED_CATEGORIES))
        import tickets
        if tickets.QUARANTINE["on"]:
            # what the gate decided stays on the row (the outbound rules read it); the hold is the policy's
            cur.execute("UPDATE brain_tickets SET sync_gate=%s" + (", quarantine='pending'" if external and policy == "quarantine" else "")
                        + " WHERE id=%s", ("external" if external else "trusted", tid))
        if external and policy == "quarantine":
            out["quarantined"] = True
        for lb in f["labels"]:
            cur.execute("INSERT INTO brain_ticket_labels (project_id, name) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                        (project_id, lb))
        cur.execute("INSERT INTO brain_ticket_remote (ticket_id, project_id, provider, repo_key, remote_id, "
                    "remote_number, remote_url, remote_updated_at, synced) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (tid, project_id, provider, repo_key, rid, int(issue["number"]), issue.get("url"),
                     issue.get("updated_at"), json.dumps(ts.snapshot(f))))
        _event(cur, tid, project_id, f"sync:{provider}", "sync_in",
               {"fields": sorted(ts.MAPPED), "remote": f"{repo_key}#{issue['number']}", "created": True})
        out.update(created=True, ticket_id=tid, number=number)
    else:
        tid, synced = m[0], m[1] or {}
        cur.execute("SELECT title, body, status, status_category, labels, assignee FROM brain_tickets "
                    "WHERE id=%s FOR UPDATE", (tid,))
        r = cur.fetchone()
        local = {"title": r[0], "body": r[1], "status": r[2], "status_category": r[3],
                 "labels": list(r[4] or []), "assignee": r[5]}
        f = _remote_fields(issue, workflow, local["status"], people)
        if m[3] and ts.content_hash(f) == m[3]:
            changes, conflicts = {}, []                  # our own write coming back (§6.4)
        else:
            changes, conflicts = ts.merge_inbound(local, synced, f)
        if "status_category" in changes:
            changes["status"] = f["status"]
        if changes:
            sets = [f"{k}=%s" for k in changes]
            vals = [changes[k] for k in changes]
            if "status_category" in changes:
                closed = changes["status_category"] in tk.CLOSED_CATEGORIES
                was = local["status_category"] in tk.CLOSED_CATEGORIES
                if closed != was:
                    sets.append("closed_at = " + ("now()" if closed else "NULL"))
            cur.execute(f"UPDATE brain_tickets SET {', '.join(sets)}, version=version+1, updated_at=now() "
                        "WHERE id=%s", (*vals, tid))
            for lb in changes.get("labels") or []:
                cur.execute("INSERT INTO brain_ticket_labels (project_id, name) VALUES (%s,%s) "
                            "ON CONFLICT DO NOTHING", (project_id, lb))
            if external and policy == "quarantine" and ({"title", "body"} & set(changes)):
                # an approved external issue whose text its author changed is held again; a
                # dismissed one stays dismissed (only NULL moves)
                cur.execute("UPDATE brain_tickets SET quarantine='pending' WHERE id=%s AND quarantine IS NULL",
                            (tid,))
            _event(cur, tid, project_id, f"sync:{provider}", "sync_in",
                   {**tk.event_diff({k: v for k, v in changes.items()}),
                    "remote": f"{repo_key}#{issue['number']}"})
        if conflicts:
            # the local loser stays in the timeline («modifica locale sostituita»)
            _event(cur, tid, project_id, f"sync:{provider}", "sync_conflict",
                   {"fields": sorted(conflicts), "local": {k: local[k] for k in conflicts}})
        cur.execute("UPDATE brain_ticket_remote SET synced=%s, remote_updated_at=%s, remote_url=%s, "
                    "updated_at=now() WHERE ticket_id=%s",
                    # the base of the next merge is the tracker's view (a local edit not
                    # pushed yet stays a local change, never reads as a remote removal)
                    (json.dumps(ts.snapshot(f)), issue.get("updated_at"),
                     issue.get("url"), tid))
        out.update(ticket_id=tid, changed=sorted(k for k in changes if k != "status"),
                   conflicts=sorted(conflicts))
    out["comments"] = _apply_comments(cur, tid, project_id, provider, comments, people, policy)
    return out


def _apply_comments(cur, tid, project_id, provider, comments, people, policy: str = "accept") -> int:
    n = 0
    for c in (comments or [])[:MAX_COMMENTS]:
        crid = str(c.get("remote_id") or "")
        body = str(c.get("body") or "").strip()
        if not crid or not body:
            continue
        while len(body.encode("utf-8")) > tk.MAX_BODY_BYTES:
            body = body[: int(len(body) * 0.9)]
        h = ts.content_hash({"body": body})
        cur.execute("SELECT comment_id, synced_hash FROM brain_comment_remote WHERE provider=%s AND remote_id=%s",
                    (provider, crid))
        m = cur.fetchone()
        author = str(c.get("author") or "").lower()
        member = people.get(author)
        external = classify(c.get("author_association"), c.get("author_type"), member) == "external"
        if m is None:
            if external and policy == "drop":
                continue                                           # never stored
            cid = tk.new_comment_id()
            cur.execute("INSERT INTO brain_ticket_comments (id, ticket_id, author, author_external, body, "
                        "origin, trust) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (cid, tid, member or f"sync:{provider}", None if member else f"{provider}:{author}",
                         body, provider, "member" if member else "external"))
            if external and policy == "quarantine":
                cur.execute("UPDATE brain_ticket_comments SET quarantine='pending' WHERE id=%s", (cid,))
            cur.execute("INSERT INTO brain_comment_remote (comment_id, ticket_id, provider, remote_id, "
                        "remote_updated_at, synced_hash) VALUES (%s,%s,%s,%s,%s,%s)",
                        (cid, tid, provider, crid, c.get("updated_at"), h))
            _event(cur, tid, project_id, f"sync:{provider}", "comment", {"comment_id": cid, "remote": True})
            n += 1
        elif m[1] != h:
            cur.execute("UPDATE brain_ticket_comments SET body=%s, edited_at=now() WHERE id=%s", (body, m[0]))
            if external and policy == "quarantine":                 # an edited stranger's comment is held again
                cur.execute("UPDATE brain_ticket_comments SET quarantine='pending' WHERE id=%s "
                            "AND quarantine IS NULL", (m[0],))
            cur.execute("UPDATE brain_comment_remote SET synced_hash=%s, remote_updated_at=%s WHERE comment_id=%s",
                        (h, c.get("updated_at"), m[0]))
            _event(cur, tid, project_id, f"sync:{provider}", "comment_edit", {"comment_id": m[0], "remote": True})
            n += 1
    if n:
        cur.execute("UPDATE brain_tickets SET updated_at=now() WHERE id=%s", (tid,))
    return n


def _event(cur, tid, pid, actor, kind, diff) -> None:
    cur.execute("INSERT INTO brain_ticket_events (ticket_id, project_id, actor, via, kind, diff) "
                "VALUES (%s,%s,%s,%s,%s,%s)", (tid, pid, actor, actor, kind, json.dumps(diff, default=str)))


# ── outbound: the outbox, written in the transaction of the local change ─────
# (PR 10, design §6.4, §6.7). tickets.PgTicketStore calls `enqueue` from its
# event writer and `before_comment_delete` before deleting a comment, once
# eri-brain-api has the 0010 tables (tickets.OUTBOX).

#: Comments by agents stay internal until a person publishes them (§8.3).
HELD_VIA = ("mcp:", "eri:")
_OUT_FIELDS = frozenset(ts.MAPPED) | {"status"}
OPS = ("create_issue", "update_issue", "create_comment", "update_comment", "delete_comment")
MAX_ATTEMPTS = 8


def tracker_of(cur, project_id: str):
    """(ref, meta) of the project's tracker that new tickets go to: the one
    marked ``meta.default``, else the only one; None otherwise."""
    cur.execute("SELECT ref, meta FROM brain_project_links WHERE project_id=%s AND kind='tracker' "
                "ORDER BY ref", (project_id,))
    rows = cur.fetchall()
    dflt = [r for r in rows if (r[1] or {}).get("default")]
    if len(dflt) == 1:
        return dflt[0]
    return rows[0] if len(rows) == 1 else None


def _pending(cur, tid: str, op: str, comment_id: Optional[str] = None) -> bool:
    cur.execute("SELECT 1 FROM brain_sync_outbox WHERE ticket_id=%s AND op=%s AND state IN "
                "('pending','held') AND (%s::text IS NULL OR fields->>'comment_id' = %s) LIMIT 1",
                (tid, op, comment_id, comment_id))
    return cur.fetchone() is not None


def _put(cur, tid: str, op: str, fields: Mapping[str, Any], state: str = "pending") -> None:
    cur.execute("INSERT INTO brain_sync_outbox (ticket_id, op, fields, state) VALUES (%s,%s,%s,%s)",
                (tid, op, json.dumps(dict(fields)), state))


def _two_way(cur, project_id: str, link_ref: Optional[str] = None) -> bool:
    cur.execute("SELECT meta FROM brain_project_links WHERE project_id=%s AND kind='tracker'",
                (project_id,))
    metas = [r[0] or {} for r in cur.fetchall()]
    return bool(metas) and all((m.get("direction") or "two_way") != "inbound_only" for m in metas)


def _external_origin(cur, tid: str) -> Tuple[bool, bool]:
    """(the ticket came from a stranger on the tracker, it is quarantined). «From a stranger» is what the
    gate decided at the sync (`sync_gate`: an unmapped OWNER/MEMBER/COLLABORATOR is trusted); a ticket synced
    before 0043 has none, and falls back to `trust=external` coming from a tracker."""
    import tickets
    if not tickets.QUARANTINE["on"]:
        cur.execute("SELECT trust, origin FROM brain_tickets WHERE id=%s", (tid,))
        r = cur.fetchone()
        return bool(r and r[0] == "external" and r[1] != "native"), False
    cur.execute("SELECT trust, origin, quarantine, sync_gate FROM brain_tickets WHERE id=%s", (tid,))
    r = cur.fetchone()
    if not r:
        return False, False
    stranger = r[3] == "external" if r[3] else (r[0] == "external" and r[1] != "native")
    return stranger, bool(r[2])


def enqueue(cur, ev: Mapping[str, Any]) -> None:
    """The outbox row a local change needs, if any (never for the sync's own
    writes). Same transaction as the change: at-least-once delivery."""
    via = str(ev.get("via") or "")
    if via.startswith("sync:") or via.startswith("triage:"):
        return                                           # the triage's internal notes never leave (SPEC §1002)
    kind, tid, pid = ev.get("kind"), ev.get("ticket_id"), ev.get("project_id")
    diff = ev.get("diff") or {}
    cur.execute("SELECT 1 FROM brain_ticket_remote WHERE ticket_id=%s", (tid,))
    mapped = cur.fetchone() is not None
    if kind == "created":
        tr = None if mapped else tracker_of(cur, pid)
        if tr is None:
            return
        meta = tr[1] or {}
        mode = str(meta.get("export") or "ask")
        if (meta.get("direction") or "two_way") == "inbound_only" or mode == "none" \
                or (mode == "ask" and not ev.get("export")):
            return
        _put(cur, tid, "create_issue", {"link_ref": tr[0], "explicit": bool(ev.get("export"))})
        return
    if not (mapped or _pending(cur, tid, "create_issue")) or not _two_way(cur, pid):
        return
    ext_origin, held_back = _external_origin(cur, tid)
    if held_back:
        return                                          # quarantined text: nothing leaves for it
    if kind in ("field", "status"):
        if ext_origin:
            return                                      # a stranger's issue is never edited on the forge by us
        if set(diff.get("fields") or ()) & _OUT_FIELDS and not _pending(cur, tid, "update_issue") \
                and not _pending(cur, tid, "create_issue"):
            _put(cur, tid, "update_issue", {})
    elif kind == "comment" and diff.get("comment_id"):
        # an external-origin ticket never auto-sends: its comments wait for a person to publish them
        _put(cur, tid, "create_comment", {"comment_id": diff["comment_id"]},
             "held" if ext_origin or via.startswith(HELD_VIA) or ev.get("bound") else "pending")
    elif kind == "comment_edit" and diff.get("comment_id"):
        if ext_origin:
            return
        cid = diff["comment_id"]
        if _pending(cur, tid, "create_comment", cid) or _pending(cur, tid, "update_comment", cid):
            return                                       # the queued write sends the current body
        cur.execute("SELECT 1 FROM brain_comment_remote r JOIN brain_ticket_comments c ON c.id = r.comment_id "
                    "WHERE r.comment_id=%s AND c.origin='native'", (cid,))
        if cur.fetchone():
            _put(cur, tid, "update_comment", {"comment_id": cid})


def before_comment_delete(cur, ticket_id: str, comment_id: str) -> None:
    """Queued writes of the comment go; a comment WE published is deleted
    remotely too (never one that came from the tracker)."""
    cur.execute("DELETE FROM brain_sync_outbox WHERE ticket_id=%s AND op IN ('create_comment','update_comment') "
                "AND state IN ('pending','held') AND fields->>'comment_id' = %s", (ticket_id, comment_id))
    cur.execute("SELECT r.remote_id FROM brain_comment_remote r JOIN brain_ticket_comments c ON c.id = r.comment_id "
                "WHERE r.comment_id=%s AND c.origin='native'", (comment_id,))
    r = cur.fetchone()
    if r:
        _put(cur, ticket_id, "delete_comment", {"comment_id": comment_id, "remote_id": r[0]})


# ── bodies ───────────────────────────────────────────────────────────────────

class RemoteIssue(BaseModel):
    remote_id: str = Field(min_length=1, max_length=100)
    number: int = Field(ge=1)
    url: Optional[str] = Field(default=None, max_length=500)
    title: str = Field(default="", max_length=2000)
    body: Optional[str] = None
    state: str = "open"
    state_reason: Optional[str] = None
    labels: List[str] = Field(default_factory=list, max_length=100)
    assignees: List[str] = Field(default_factory=list, max_length=20)
    author: str = Field(default="", max_length=100)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    #: the trust gate's inputs (GitHub ``author_association`` and user ``type``); absent = unknown = external
    author_association: Optional[str] = Field(default=None, max_length=40)
    author_type: Optional[str] = Field(default=None, max_length=40)


class RemoteComment(BaseModel):
    remote_id: str = Field(min_length=1, max_length=100)
    author: str = Field(default="", max_length=100)
    body: str = ""
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    author_association: Optional[str] = Field(default=None, max_length=40)
    author_type: Optional[str] = Field(default=None, max_length=40)


class ApplyBody(BaseModel):
    project_id: str
    provider: str
    repo_key: str = Field(min_length=3, max_length=300)
    issue: RemoteIssue
    comments: List[RemoteComment] = Field(default_factory=list, max_length=MAX_COMMENTS)


class StateBody(BaseModel):
    project_id: str
    link_ref: str = Field(min_length=1, max_length=500)
    provider: str
    cursors: Optional[Dict[str, Any]] = None
    etags: Optional[Dict[str, Any]] = None
    imported: bool = False
    paused_reason: Optional[str] = Field(default=None, max_length=100)
    last_error: Optional[str] = Field(default=None, max_length=200)


class ClaimBody(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)


class DoneBody(BaseModel):
    provider: str
    repo_key: str = Field(default="", max_length=300)
    space_id: Optional[str] = None
    issue: Optional[RemoteIssue] = None
    comment: Optional[RemoteComment] = None
    fields: List[str] = Field(default_factory=list, max_length=10)


class FailBody(BaseModel):
    code: str = Field(min_length=1, max_length=200)
    retry_in: float = Field(default=60.0, ge=1.0, le=86400.0)
    final: bool = False
    count: bool = True


class DeliveryBody(BaseModel):
    provider: str
    delivery_id: str = Field(min_length=1, max_length=100)


class IdentityBody(BaseModel):
    user_id: str = Field(min_length=2, max_length=63)


# ── router ───────────────────────────────────────────────────────────────────

def make_router(*, get_store: Callable[[], Any], get_space_store: Callable[[], Any],
                get_ticket_store: Callable[[], Any], spaces_router, any_actor, require_service,
                env: Optional[Mapping[str, str]] = None) -> APIRouter:
    router = APIRouter()
    load_space = spaces_router.load_space
    space_audit = spaces_router.space_audit

    def enabled() -> bool:
        return sp.spaces_enabled(os.environ if env is None else env)

    def need_enabled() -> None:
        if not enabled():
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")

    def provider_of(v: str) -> str:
        p = (v or "").strip().lower()
        if p not in PROVIDERS:
            raise _err(422, "sync.bad_provider", f"provider: {', '.join(PROVIDERS)}")
        return p

    def people_for(space_id: str, provider: str, project_id: str, logins) -> Dict[str, Optional[str]]:
        """remote login (lower) → a member who can read the project, else None."""
        s = get_space_store().get_space(space_id) or {}
        ids = get_store().identities(space_id, provider)
        people: Dict[str, Optional[str]] = {}
        for lg in {str(x).lower() for x in logins if x}:
            uid = ids.get(f"{provider}:{lg}")
            m = get_space_store().member(space_id, uid) if uid else None
            ms = _sp_api._membership(s, m) if m else None
            people[lg] = uid if ms is not None and not ms.expired() \
                and sp.can(ms, sp.C_TICKETS_READ, project_id) else None
        return people

    @router.get("/v1/internal/tickets/sync/trackers")
    def trackers(_svc=Depends(require_service)):
        need_enabled()
        return {"trackers": get_store().trackers()}

    @router.put("/v1/internal/tickets/sync/state")
    def put_state(req: StateBody, _svc=Depends(require_service)):
        need_enabled()
        d = {k: v for k, v in req.model_dump().items() if k in req.model_fields_set}
        get_store().set_state(req.project_id, req.link_ref, provider_of(req.provider), d)
        return {"ok": True}

    @router.post("/v1/internal/tickets/sync/apply")
    def apply(req: ApplyBody, _svc=Depends(require_service)):
        need_enabled()
        provider = provider_of(req.provider)
        tr = next(iter(get_store().trackers(req.project_id)), None)
        if tr is None:
            raise _err(404, "sync.no_tracker", "this project has no tracker in an active work space")
        people = people_for(tr["space_id"], provider, req.project_id,
                            [req.issue.author, *req.issue.assignees, *[c.author for c in req.comments]])
        wf = get_ticket_store().workflow(req.project_id)
        res = get_store().apply(req.project_id, provider, req.repo_key, req.issue.model_dump(mode="json"),
                                [c.model_dump(mode="json") for c in req.comments], wf, people,
                                external_policy(os.environ if env is None else env))
        return res

    import ticket_triage
    ticket_triage.add_routes(router, get_store=get_store, require_service=require_service,
                             need_enabled=need_enabled, env=env)

    # the outbox (PR 10): brain-assist claims, sends, then reports
    @router.post("/v1/internal/tickets/sync/outbox/claim")
    def outbox_claim(req: ClaimBody, _svc=Depends(require_service)):
        need_enabled()
        return {"rows": get_store().claim(req.limit)}

    @router.post("/v1/internal/tickets/sync/outbox/{oid}/done")
    def outbox_done(oid: int, req: DoneBody, _svc=Depends(require_service)):
        need_enabled()
        provider = provider_of(req.provider)

        def people_of(project_id: str, logins):
            return people_for(req.space_id or "", provider, project_id, logins)
        res = get_store().finish(oid, {**req.model_dump(mode="json"), "provider": provider},
                                 lambda pid: get_ticket_store().workflow(pid), people_of)
        if not res.get("ok"):
            raise _err(404, "sync.outbox_not_found", "no such row being sent")
        return res

    @router.post("/v1/internal/tickets/sync/outbox/{oid}/fail")
    def outbox_fail(oid: int, req: FailBody, _svc=Depends(require_service)):
        need_enabled()
        res = get_store().fail(oid, req.code, req.retry_in, req.final, req.count)
        if not res.get("ok"):
            raise _err(404, "sync.outbox_not_found", "no such row being sent")
        return res

    # webhook deliveries already handled (SPEC §70)
    @router.post("/v1/internal/tickets/sync/deliveries")
    def delivery(req: DeliveryBody, _svc=Depends(require_service)):
        need_enabled()
        return {"new": get_store().delivery_new(provider_of(req.provider), req.delivery_id)}

    # comments held for a person's approval (agents' comments, §8.3)
    @router.get("/v1/spaces/{space_id}/sync/held")
    def held(space_id: str, act=Depends(any_actor)):
        need_enabled()
        s, ms = manage(space_id, act)
        rows = [r for r in get_store().held(s["id"], None)
                if sp.can(ms, sp.C_COMMENTS_READ, r["project_id"])]
        return {"space_id": s["id"], "held": rows}

    @router.post("/v1/spaces/{space_id}/sync/comments/{comment_id}/publish")
    def publish(space_id: str, comment_id: str, act=Depends(any_actor)):
        need_enabled()
        s, ms = manage(space_id, act)
        # agents act through space-bound tokens (§50.4) or brain-assist's mcp:/eri: doors
        if str(getattr(act, "via", "") or "").startswith(HELD_VIA) or getattr(act, "bound_space", ""):
            raise _err(403, "sync.person_only", "a person publishes an agent's comment")
        hit = get_store().comment_ticket(s["id"], comment_id)
        if hit is None or not sp.can(ms, sp.C_COMMENTS_READ, hit[1]):
            raise _err(404, "tickets.comment_not_found", "comment not found")
        try:
            sp.ensure(ms, sp.C_COMMENTS_WRITE, hit[1])
        except sp.SpaceError as e:
            raise _err(e.status, e.code, str(e))
        if not get_store().publish(comment_id, act.user_id):
            raise _err(409, "sync.not_held", "this comment is not waiting to be published")
        space_audit(s["id"], act, "sync.comment.publish", comment_id)
        return {"comment_id": comment_id, "published": True}

    # identities, for the space's people
    def manage(space_id: str, act):
        s, ms = load_space(space_id, act)
        if s["kind"] != sp.SPACE_WORK:
            raise _err(422, "sync.work_only", "tracker sync exists in work spaces only")
        return s, ms

    @router.get("/v1/spaces/{space_id}/sync/identities")
    def list_identities(space_id: str, act=Depends(any_actor)):
        need_enabled()
        s, ms = manage(space_id, act)
        if not sp.can(ms, sp.C_MEMBERS_READ):
            raise _err(403, "space.forbidden", "members only")
        rows = get_store().identities(s["id"])
        return {"space_id": s["id"], "identities": [
            {"provider": k.split(":", 1)[0], "login": k.split(":", 1)[1], "user_id": v}
            for k, v in sorted(rows.items())]}

    @router.put("/v1/spaces/{space_id}/sync/identities/{provider}/{login}")
    def put_identity(space_id: str, provider: str, login: str, req: IdentityBody, act=Depends(any_actor)):
        need_enabled()
        s, ms = manage(space_id, act)
        try:
            sp.ensure(ms, sp.C_MEMBERS_WRITE)
        except sp.SpaceError as e:
            raise _err(e.status, e.code, str(e))
        p = provider_of(provider)
        if not _LOGIN_RE.fullmatch(login or ""):
            raise _err(422, "sync.bad_login", "a remote login")
        uid = req.user_id.strip().lower()
        if not get_space_store().member(s["id"], uid):
            raise _err(422, "space.not_member", "map a login to a member of the space")
        get_store().set_identity(s["id"], p, login, uid, act.user_id)
        space_audit(s["id"], act, "sync.identity.set", uid, provider=p)
        return list_identities(space_id, act=act)

    @router.delete("/v1/spaces/{space_id}/sync/identities/{provider}/{login}")
    def delete_identity(space_id: str, provider: str, login: str, act=Depends(any_actor)):
        need_enabled()
        s, ms = manage(space_id, act)
        try:
            sp.ensure(ms, sp.C_MEMBERS_WRITE)
        except sp.SpaceError as e:
            raise _err(e.status, e.code, str(e))
        if not get_store().delete_identity(s["id"], provider_of(provider), login):
            raise _err(404, "sync.identity_not_found", "not mapped")
        space_audit(s["id"], act, "sync.identity.delete", "", provider=provider)
        return list_identities(space_id, act=act)

    return router
