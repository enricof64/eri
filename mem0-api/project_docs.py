# SPDX-License-Identifier: AGPL-3.0-only
"""Decisions and documents of a work-space project, and its memories for the hub
(Second Brain Work Phase 2 PR 3, SPEC §61).

Design: ``docs/design/work-phase2.md`` §9. A project document is a
**decision** (ADR-style: ``proposed · accepted · superseded · rejected``,
numbered ``1, 2…`` per project) or a **doc** (``draft · published``). Like
tickets (SPEC §58), its space is its project's.

Routes (work spaces only, ``SPACES_ENABLED`` on; errors carry ``X-Error-Code``):

  GET    /v1/spaces/{sid}/projects/{pid}/docs?kind=&status=&q=&limit=   list (no body)
  POST   /v1/spaces/{sid}/projects/{pid}/docs                           create
  GET    /v1/spaces/{sid}/projects/{pid}/docs/{doc_id}                  one, with body
  PATCH  /v1/spaces/{sid}/projects/{pid}/docs/{doc_id}                  edit (If-Match / version)
  DELETE /v1/spaces/{sid}/projects/{pid}/docs/{doc_id}                  author, or owner/admin
  GET    /v1/spaces/{sid}/projects/{pid}/memories?limit=                the project's memories

The same routes under ``/v1/internal/…?as_user=`` for brain-assist (the hub),
with the person's rules (``tickets.internal_actor``).

Capabilities (§3.1): reading needs ``projects.read`` in the project, writing
``projects.write`` (a project-scoped member with role ``member``, not
``guest_readonly``), deleting someone else's document ``links.write``
(owner/admin). The project's memories need ``memory.read`` there and are the
space's memories tagged with the project's slug — the same rule as
``spaces.project_visible``.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from brain_core.scopes import spaces as sp
from brain_core.scopes import tickets as tk

MIGRATION_VERSION = "0008_project_docs"
TABLES = ("brain_project_docs", "brain_ticket_attachments")
KINDS = ("decision", "doc")
STATUSES = {"decision": ("proposed", "accepted", "superseded", "rejected"),
            "doc": ("draft", "published")}
DEFAULT_STATUS = {"decision": "proposed", "doc": "draft"}
MAX_BODY_BYTES = 262144
DOC_PREFIX = "pd_"


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


def migration_path() -> Path:
    import brain_core
    return Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{MIGRATION_VERSION}.sql"


def ensure_docs_tables(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0008 when missing (the §49.4 pattern). Needs 0007 (brain_tickets)."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT " + " AND ".join(f"to_regclass('public.{t}') IS NOT NULL"
                                                 for t in TABLES))
            row = cur.fetchone()
            present = bool(row and row[0])
            cur.execute("SELECT to_regclass('public.brain_tickets') IS NOT NULL")
            r2 = cur.fetchone()
            ready = bool(r2 and r2[0])
        conn.rollback()
        if present:
            return "present"
        if not ready:
            log("project docs: schema 0008 waits for 0007 (brain_tickets missing)")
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
        log(f"project docs: schema {MIGRATION_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


DOC_FIELDS = ("id", "project_id", "kind", "number", "title", "body", "status", "supersedes",
              "author", "updated_by", "version", "created_at", "updated_at")
_SELECT = ("SELECT " + ", ".join(f"d.{c}" for c in DOC_FIELDS) + ", p.space_id "
           "FROM brain_project_docs d JOIN brain_projects p ON p.id = d.project_id ")


def _doc(r) -> Dict[str, Any]:
    d = dict(zip(DOC_FIELDS, r[:len(DOC_FIELDS)]))
    d["created_at"], d["updated_at"] = _iso(d["created_at"]), _iso(d["updated_at"])
    d["space_id"] = r[len(DOC_FIELDS)]
    return d


class PgDocStore:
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

    def doc_count(self, project_id: str) -> int:
        try:
            r = self._q("SELECT count(*) FROM brain_project_docs WHERE project_id=%s", (project_id,),
                        one=True)
        except Exception:  # noqa: BLE001 — table missing (0008 not applied): none
            return 0
        return int(r[0]) if r else 0

    def list_docs(self, space_id: str, project_id: str, kind: Optional[str], status: Optional[str],
                  q: Optional[str], limit: int) -> List[Dict[str, Any]]:
        where, args = ["p.space_id=%s", "d.project_id=%s"], [space_id, project_id]
        if kind:
            where.append("d.kind=%s")
            args.append(kind)
        if status:
            where.append("d.status=%s")
            args.append(status)
        if q:
            where.append("d.search @@ plainto_tsquery('simple', %s)")
            args.append(q)
        return [_doc(r) for r in self._q(_SELECT + "WHERE " + " AND ".join(where) +
                                         " ORDER BY d.updated_at DESC, d.id DESC LIMIT %s",
                                         (*args, int(limit)))]

    def get_doc(self, space_id: str, doc_id: str) -> Optional[Dict[str, Any]]:
        r = self._q(_SELECT + "WHERE p.space_id=%s AND d.id=%s", (space_id, doc_id), one=True)
        return _doc(r) if r else None

    def create_doc(self, row: Mapping[str, Any]) -> str:
        def run(cur):
            # one number per (project, kind): serialise the creators of that pair
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))",
                        (f"pd:{row['project_id']}:{row['kind']}",))
            cur.execute("SELECT COALESCE(max(number), 0) + 1 FROM brain_project_docs "
                        "WHERE project_id=%s AND kind=%s", (row["project_id"], row["kind"]))
            number = cur.fetchone()[0]
            cur.execute("INSERT INTO brain_project_docs (id, project_id, kind, number, title, body, "
                        "status, supersedes, author) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (row["id"], row["project_id"], row["kind"], number, row["title"],
                         row["body"], row["status"], row.get("supersedes"), row["author"]))
            if row.get("supersedes") and row["status"] == "accepted":
                cur.execute("UPDATE brain_project_docs SET status='superseded', version=version+1, "
                            "updated_at=now(), updated_by=%s WHERE id=%s AND kind='decision'",
                            (row["author"], row["supersedes"]))
            return row["id"]
        return self._tx(run)

    def update_doc(self, doc_id: str, version: int, fields: Mapping[str, Any], who: str,
                   supersede: Optional[str] = None) -> bool:
        def run(cur):
            sets = [f"{k}=%s" for k in fields] + ["version=version+1", "updated_at=now()",
                                                  "updated_by=%s"]
            cur.execute(f"UPDATE brain_project_docs SET {', '.join(sets)} WHERE id=%s AND version=%s "
                        "RETURNING id", (*fields.values(), who, doc_id, int(version)))
            if not cur.fetchone():
                return False
            if supersede:
                cur.execute("UPDATE brain_project_docs SET status='superseded', version=version+1, "
                            "updated_at=now(), updated_by=%s WHERE id=%s AND kind='decision'",
                            (who, supersede))
            return True
        return bool(self._tx(run))

    def delete_doc(self, doc_id: str) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_project_docs WHERE id=%s", (doc_id,))
            return cur.rowcount
        return bool(self._tx(run))


# ── bodies ───────────────────────────────────────────────────────────────────

class DocCreate(BaseModel):
    kind: str
    title: str = Field(max_length=400)
    body: str = ""
    status: Optional[str] = None
    supersedes: Optional[str] = None


class DocPatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=400)
    body: Optional[str] = None
    status: Optional[str] = None
    supersedes: Optional[str] = None
    version: Optional[int] = None


def _view(d: Mapping[str, Any], with_body: bool = True) -> Dict[str, Any]:
    out = {k: d.get(k) for k in DOC_FIELDS if with_body or k != "body"}
    if not with_body:
        b = " ".join(str(d.get("body") or "").split())
        out["excerpt"] = b[:200] + ("…" if len(b) > 200 else "")
    out["key"] = ("ADR-" if d["kind"] == "decision" else "DOC-") + str(d["number"])
    return out


# ── the router ───────────────────────────────────────────────────────────────

def make_router(*, get_store: Callable[[], Any], get_space_store: Callable[[], Any], any_actor,
                spaces_router, list_memories: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None,
                env: Optional[Mapping[str, str]] = None, internal: bool = False) -> APIRouter:
    """`internal=True`: under ``/v1/internal`` with `any_actor` =
    ``tickets.internal_actor`` (brain-assist's hub, as the person)."""
    router = APIRouter()
    B = "/v1/internal" if internal else "/v1"
    load_space = spaces_router.load_space
    space_audit = spaces_router.space_audit

    def enabled() -> bool:
        return sp.spaces_enabled(os.environ if env is None else env)

    def ensure(ms, cap: str, pid: str) -> None:
        try:
            sp.ensure(ms, cap, pid)
        except sp.SpaceError as e:
            raise _err(e.status, e.code, str(e))

    def load(space_id: str, act, pid: str):
        if not enabled():
            raise _err(404, "spaces.disabled", "spaces are not enabled on this server")
        s, ms = load_space(space_id, act)          # bound tokens, membership (404)
        # fence-removal plan: project documents exist in the personal space too (its owner only;
        # `load_space` 404s everybody else)
        p = get_space_store().get_project(s["id"], str(pid or ""))
        if not p or not sp.can(ms, sp.C_PROJECTS_READ, p["id"]):
            raise _err(404, "project.not_found", "project not found")
        return s, ms, p

    def doc_of(s, p, doc_id: str) -> Dict[str, Any]:
        d = get_store().get_doc(s["id"], str(doc_id or ""))
        if not d or d["project_id"] != p["id"]:
            raise _err(404, "docs.not_found", "document not found")
        return d

    def clean_title(v: Any) -> str:
        try:
            return tk.clean_title(v)
        except tk.TicketError:
            raise _err(422, "docs.bad_title", "title: 1-200 characters")

    def clean_body(v: Any) -> str:
        b = str(v or "")
        if len(b.encode("utf-8")) > MAX_BODY_BYTES:
            raise _err(422, "docs.bad_body", "body: at most 256 KiB")
        return b

    def clean_status(kind: str, v: Any) -> str:
        s = str(v or "").strip().lower()
        if s not in STATUSES[kind]:
            raise _err(422, "docs.bad_status", f"status of a {kind}: {', '.join(STATUSES[kind])}")
        return s

    def check_supersedes(s, p, v: Any, self_id: str = "") -> Optional[str]:
        x = str(v or "").strip()
        if not x:
            return None
        other = get_store().get_doc(s["id"], x)
        if not other or other["project_id"] != p["id"] or other["kind"] != "decision" or x == self_id:
            raise _err(422, "docs.bad_supersedes", "supersedes: another decision of this project")
        return x

    @router.get(B + "/spaces/{space_id}/projects/{project_id}/docs")
    def list_docs(space_id: str, project_id: str, kind: Optional[str] = None,
                  status: Optional[str] = None, q: Optional[str] = Query(default=None, max_length=200),
                  limit: int = 50, act=Depends(any_actor)):
        s, ms, p = load(space_id, act, project_id)
        k = str(kind or "").strip().lower() or None
        if k is not None and k not in KINDS:
            raise _err(422, "docs.bad_kind", "kind: decision or doc")
        rows = get_store().list_docs(s["id"], p["id"], k, (status or "").strip().lower() or None,
                                     (q or "").strip() or None, max(1, min(int(limit), 200)))
        return {"project_id": p["id"], "docs": [_view(d, with_body=False) for d in rows],
                "can_write": sp.can(ms, sp.C_PROJECTS_WRITE, p["id"])}

    @router.post(B + "/spaces/{space_id}/projects/{project_id}/docs", status_code=201)
    def create_doc(space_id: str, project_id: str, req: DocCreate, act=Depends(any_actor)):
        s, ms, p = load(space_id, act, project_id)
        ensure(ms, sp.C_PROJECTS_WRITE, p["id"])
        kind = str(req.kind or "").strip().lower()
        if kind not in KINDS:
            raise _err(422, "docs.bad_kind", "kind: decision or doc")
        status = clean_status(kind, req.status or DEFAULT_STATUS[kind])
        sup = check_supersedes(s, p, req.supersedes) if kind == "decision" else None
        if req.supersedes and kind != "decision":
            raise _err(422, "docs.bad_supersedes", "only a decision supersedes another")
        row = {"id": DOC_PREFIX + sp.new_ulid(), "project_id": p["id"], "kind": kind,
               "title": clean_title(req.title), "body": clean_body(req.body), "status": status,
               "supersedes": sup, "author": act.user_id}
        get_store().create_doc(row)
        space_audit(s["id"], act, "doc.create", row["id"], project=p["id"], kind=kind)
        return _view(get_store().get_doc(s["id"], row["id"]) or row)

    @router.get(B + "/spaces/{space_id}/projects/{project_id}/docs/{doc_id}")
    def get_doc(space_id: str, project_id: str, doc_id: str, act=Depends(any_actor)):
        s, ms, p = load(space_id, act, project_id)
        d = doc_of(s, p, doc_id)
        return {**_view(d), "can_write": sp.can(ms, sp.C_PROJECTS_WRITE, p["id"]),
                "can_delete": (d["author"] == act.user_id and sp.can(ms, sp.C_PROJECTS_WRITE, p["id"]))
                or sp.can(ms, sp.C_LINKS_WRITE, p["id"])}

    @router.patch(B + "/spaces/{space_id}/projects/{project_id}/docs/{doc_id}")
    def patch_doc(space_id: str, project_id: str, doc_id: str, req: DocPatch,
                  if_match: Optional[str] = Header(default=None, alias="If-Match"),
                  act=Depends(any_actor)):
        s, ms, p = load(space_id, act, project_id)
        ensure(ms, sp.C_PROJECTS_WRITE, p["id"])
        d = doc_of(s, p, doc_id)
        version = req.version
        if version is None and if_match:
            try:
                version = int(if_match.strip().lstrip("W/").strip('"'))
            except ValueError:
                raise _err(422, "docs.bad_version", "If-Match: the document's version number")
        if version is None:
            raise _err(428, "docs.version_required", "send the document's version")
        given = req.model_fields_set - {"version"}
        fields: Dict[str, Any] = {}
        if "title" in given:
            fields["title"] = clean_title(req.title)
        if "body" in given:
            fields["body"] = clean_body(req.body)
        if "status" in given:
            fields["status"] = clean_status(d["kind"], req.status)
        supersede = None
        if "supersedes" in given:
            if d["kind"] != "decision":
                raise _err(422, "docs.bad_supersedes", "only a decision supersedes another")
            fields["supersedes"] = check_supersedes(s, p, req.supersedes, d["id"])
        if (fields.get("status", d["status"]) == "accepted"
                and fields.get("supersedes", d.get("supersedes"))):
            supersede = fields.get("supersedes", d.get("supersedes"))
        if not fields:
            return _view(d)
        if not get_store().update_doc(d["id"], version, fields, act.user_id, supersede):
            cur = get_store().get_doc(s["id"], d["id"])
            raise HTTPException(409, detail={"message": "the document changed meanwhile",
                                             "current": _view(cur) if cur else None},
                                headers={"X-Error-Code": "docs.conflict"})
        space_audit(s["id"], act, "doc.update", d["id"], project=p["id"], fields=sorted(fields))
        return _view(get_store().get_doc(s["id"], d["id"]) or d)

    @router.delete(B + "/spaces/{space_id}/projects/{project_id}/docs/{doc_id}")
    def delete_doc(space_id: str, project_id: str, doc_id: str, act=Depends(any_actor)):
        s, ms, p = load(space_id, act, project_id)
        d = doc_of(s, p, doc_id)
        if d["author"] == act.user_id:
            ensure(ms, sp.C_PROJECTS_WRITE, p["id"])
        else:
            ensure(ms, sp.C_LINKS_WRITE, p["id"])
        get_store().delete_doc(d["id"])
        space_audit(s["id"], act, "doc.delete", d["id"], project=p["id"], kind=d["kind"])
        return {"status": "deleted", "id": d["id"]}

    @router.get(B + "/spaces/{space_id}/projects/{project_id}/memories")
    def project_memories(space_id: str, project_id: str, limit: int = 20, act=Depends(any_actor)):
        """The space's memories tagged with this project (the hub's «Memoria»)."""
        s, ms, p = load(space_id, act, project_id)
        ensure(ms, sp.C_MEMORY_READ, p["id"])
        lim = max(1, min(int(limit), 100))
        rows = list_memories(s["scope_id"], 1000) if list_memories is not None else []
        slug = p["slug"]
        out = [m for m in rows
               if (m.get("project") or (m.get("metadata") or {}).get("project")) == slug][:lim]
        return {"project_id": p["id"], "slug": slug, "memories": out}

    return router
