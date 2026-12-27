# SPDX-License-Identifier: MPL-2.0
"""Forget ONE person for good (a contact), in every store that holds them, and the retention rule that does it for the trash.

    POST /v1/people/{id}/forget   {"confirm": "<the exact id>"}      the signed-in person, for their own contacts

Deleting a card in the address book only moves the person to the trash (`deleted_at`): their notes, timeline, commitments, photo
links and special dates stay, in the database, in the plain-file mirror and in the copies of the contacts. This is the other
operation, a hard delete:

* **A person's decision, never an agent's.** OIDC sign-in only (not the unauthenticated LAN port, not a client's MCP token, not a
  service credential, not «configure as», not a work space), and only for the person's own scope.
* **Dry run by default.** Without `confirm` nothing changes and the answer is the same report a live run gives, with counts. `confirm`
  must be the exact person id.
* **Order.** Derived copies first (the indexed documents, the short summary, the assistant's address decisions and the copies of
  the contacts), the eri-pim rows LAST: if a step fails the person is still there and the same request repeats. Nothing is reported
  as removed that is not. A last step writes today's copy of the contacts again.
* **Audit.** `person.forget.*` rows with the scope, the id and counts: never a name or a text.

The retention rule: with `PIM_TRASH_PURGE=on` the nightly retention run also forgets the people who were moved to the trash more than
`PIM_TRASH_RETENTION_DAYS` ago (default 30, `0` = keep forever). Off by default, and it only counts until `RETENTION_MODE=live`.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx
from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import pim_client as _pim
from .config import RAG_API, _REST_H
from .identity import require_service
from .erase import (ID_RE, Skipped, Unreachable, _audit_row, _call, _err, _pim_call, _run as _sql, assist_base,
                    module_enabled, _assist_token)

router = APIRouter()
log = logging.getLogger("brain.forget")

NOT_REMOVED = [
    "The offsite snapshots and database dumps keep older copies until they age out (docs/privacy/retention-and-erasure.md)",
    "The Markdown copy of the indexed contact document lives on a volume only the ingest container owns: the ids are queued "
    "durably (`GET /v1/internal/forgotten-docs`) and it removes the files at the start of its next cycle, not before",
    "What the person wrote or said about this contact elsewhere: memories, journal entries, chats and the records of calls. "
    "They are the person's own records; delete them with their own tools",
]
_LEGACY = re.compile(r"(?:^|:)crm:(\d+)$")


# ── the layers ───────────────────────────────────────────────────────────────

def _rag_chunks(doc_id: str, source: str, user: str) -> int:
    try:
        r = httpx.get(f"{RAG_API}/v1/document", params={"doc_id": doc_id, "user_id": user, "source": source},
                      headers=_REST_H, timeout=30.0)
    except httpx.HTTPError as e:
        raise Unreachable(f"the document index unreachable ({type(e).__name__})") from e
    if r.status_code == 404:
        return 0
    if r.status_code >= 400:
        raise Unreachable(f"the document index answered HTTP {r.status_code}")
    try:
        return len((r.json() or {}).get("chunks") or [])
    except ValueError:
        return 0


def _rag_delete(doc_id: str, source: str, user: str) -> int:
    try:
        r = httpx.delete(f"{RAG_API}/v1/source/{quote(doc_id, safe='')}",
                         params={"source": source, "user_id": user, "reason": "forgotten"}, headers=_REST_H, timeout=30.0)
    except httpx.HTTPError as e:
        raise Unreachable(f"the document index unreachable ({type(e).__name__})") from e
    if r.status_code == 404:
        return 0
    if r.status_code >= 400:
        raise Unreachable(f"the document index answered HTTP {r.status_code}")
    try:
        return int((r.json() or {}).get("deleted", 0) or 0)
    except (ValueError, TypeError):
        return 0


def _doc_ids(scope: str, person_id: int, legacy_ref: Optional[str]) -> List[Tuple[str, str]]:
    """`(source, doc_id)` of the indexed documents of the contact: eri-pim's own (`pim:<id>`) and the frozen copy of the old CRM
    (`<source>:<old id>`), found through the legacy reference and never through the new id."""
    docs = [("pim", f"pim:{person_id}")]
    m = _LEGACY.search(legacy_ref or "")
    if m:
        docs.append(("monica", f"monica:{int(m.group(1))}"))
    return docs


FORGOTTEN_DOC_KEY = "forgotten-doc:"   # brain_settings rows: the Markdown copy of these documents must go (ingest sweeps them)


def _queue_markdown_sweep(scope: str, docs: List[Tuple[str, str]]) -> int:
    """Durable list of forgotten document ids: the Markdown mirror is a volume only eri-brain-ingest owns, so it learns what to
    delete from `/v1/internal/forgotten-docs`, even if the document was already gone from the index."""
    n = 0
    for source, doc_id in docs:
        n += _sql("INSERT INTO brain_settings(key, value) VALUES (%s, jsonb_build_object('user', %s::text, 'source', %s::text, "
                  "'doc_id', %s::text)) ON CONFLICT (key) DO UPDATE SET updated_at = now()",
                  (f"{FORGOTTEN_DOC_KEY}{scope}:{source}:{doc_id}", scope, source, doc_id), False)
    return n


@router.get("/v1/internal/forgotten-docs")
def forgotten_docs(act=Depends(require_service)):
    """`{user, source, doc_id}` of documents whose person was forgotten: eri-brain-ingest removes their Markdown copy."""
    from .store import get_pg_conn
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT value FROM brain_settings WHERE key LIKE %s", (FORGOTTEN_DOC_KEY + "%",))
            out = []
            for (v,) in cur.fetchall():
                if isinstance(v, dict) and all(isinstance(v.get(k), str) for k in ("user", "source", "doc_id")):
                    out.append({"user": v["user"], "source": v["source"], "doc_id": v["doc_id"]})
            return {"docs": sorted(out, key=lambda d: (d["user"], d["source"], d["doc_id"]))}
    finally:
        conn.close()


def _summary_rows(scope: str, person_id: int, delete: bool) -> int:
    if delete:
        return _sql("DELETE FROM people_summary WHERE user_id = %s AND person_id = %s", (scope, person_id), False)
    return _sql("SELECT count(*) FROM people_summary WHERE user_id = %s AND person_id = %s", (scope, person_id), True)


def _forget_docs(scope: str, docs: List[Tuple[str, str]]) -> int:
    removed = sum(_rag_delete(d, s, scope) for s, d in docs)
    _queue_markdown_sweep(scope, docs)           # also when the index held nothing: the Markdown copy may still be on disk
    return removed


def _assist(path_body: Dict[str, Any]) -> Dict[str, Any]:
    if not module_enabled("assist"):
        raise Skipped("brain-assist is not installed here: its stores were skipped")
    tok = _assist_token()
    if not tok:
        raise Unreachable("brain-assist: ASSIST_INTERNAL_TOKEN is not configured on eri-brain-api")
    return _call(assist_base(), "/v1/internal/people/forget", {"Authorization": f"Bearer {tok}"}, path_body, "brain-assist")


# ── the operation ────────────────────────────────────────────────────────────

def forget(scope: str, person_id: int, live: bool, actor: str, via: str, only_if_trashed_days: int = 0) -> Dict[str, Any]:
    """The report of a dry run or the forget itself. Raises an HTTP error only for what cannot be a report (eri-pim not in use,
    the person not found, the person is the account holder)."""
    if not (ID_RE.match(scope or "") and isinstance(person_id, int) and person_id >= 1):
        raise _err(422, "forget.id", "a plain scope and a person id are needed")
    try:
        refs = _pim_call("/v1/pim/admin/person-refs", {"scope": scope, "person_id": person_id})
    except Skipped as e:
        raise _err(409, "forget.pim_required", str(e)) from e
    except Unreachable as e:
        raise _err(502, "forget.unreachable", str(e)) from e
    if not refs.get("found"):
        raise _err(404, "forget.not_found", "no such person")
    if refs.get("kind") == "self":
        raise _err(409, "forget.is_self", "this person is you: it cannot be forgotten")
    if only_if_trashed_days and not refs.get("deleted"):
        # the trash purge: the person was restored since the list was made, nothing is touched
        return {"target": {"scope": scope, "person_id": person_id, "in_trash": False}, "mode": "live" if live else "dry_run",
                "layers": {}, "failed": {}, "skipped": {"person": "no longer in the trash"}, "not_removed": [], "status": "skipped"}
    target = f"{scope}:{person_id}"
    docs = _doc_ids(scope, person_id, refs.get("legacy_ref"))
    report: Dict[str, Any] = {"target": {"scope": scope, "person_id": person_id, "in_trash": bool(refs.get("deleted"))},
                              "mode": "live" if live else "dry_run", "layers": {}, "failed": {}, "skipped": {},
                              "not_removed": list(NOT_REMOVED)}
    if live:
        _audit_row(actor, via, target, "person.forget.begin", {"scope": scope})

    def step(name: str, count, erase, external: bool = True) -> bool:
        try:
            report["layers"][name] = int((erase if live else count)() or 0)
            return True
        except Skipped as e:
            report["layers"][name] = 0
            report["skipped"][name] = str(e)
            return True
        except Unreachable as e:
            report["layers"][name] = None
            report["failed"][name] = str(e)
        except Exception as e:  # noqa: BLE001 - one failing layer is reported, never a stack with a value in it
            report["layers"][name] = None
            report["failed"][name] = type(e).__name__
            log.warning("forget: layer %s failed (%s)", name, type(e).__name__)
        return False

    ok = step("rag_documents",
              lambda: sum(_rag_chunks(d, s, scope) for s, d in docs),
              lambda: _forget_docs(scope, docs))
    ok = step("people_summary", lambda: _summary_rows(scope, person_id, False), lambda: _summary_rows(scope, person_id, True)) and ok
    had_backup = {"n": 0}

    def _assist_count() -> int:
        d = _assist({"user_id": scope, "person_id": person_id, "dry_run": True}).get("counts") or {}
        had_backup["n"] = int(d.get("backup_files", 0) or 0)
        return sum(int(v or 0) for v in d.values())

    def _assist_erase() -> int:
        d = _assist({"user_id": scope, "person_id": person_id, "dry_run": False}).get("counts") or {}
        had_backup["n"] = int(d.get("backup_files", 0) or 0)
        return sum(int(v or 0) for v in d.values())
    ok = step("assist_stores", _assist_count, _assist_erase) and ok
    # the rows of the person come LAST: with any earlier layer failed they stay, and the same request repeats
    if live and not ok:
        report["layers"]["pim_contacts"] = 0
        report["failed"]["pim_contacts"] = "held back: an earlier layer did not finish"
    else:
        def _pim_count() -> int:
            return int(_pim_call("/v1/pim/admin/forget-person", {"scope": scope, "person_id": person_id, "dry_run": True}).get("removed", 0) or 0)

        def _pim_erase() -> int:
            body = {"scope": scope, "person_id": person_id, "dry_run": False}
            if only_if_trashed_days:
                body["only_if_trashed_days"] = int(only_if_trashed_days)       # eri-pim re-checks the trash inside its transaction
            d = _pim_call("/v1/pim/admin/forget-person", body)
            if d.get("skipped"):
                report["skipped"]["pim_contacts"] = "restored from the trash: not deleted"
            return int(d.get("removed", 0) or 0)
        step("pim_contacts", _pim_count, _pim_erase)
    if live and not report["failed"] and had_backup["n"]:
        try:                                                 # the folder was emptied: write today's copy again (best effort)
            _assist({"user_id": scope, "person_id": person_id, "dry_run": False, "refresh_backup": True})
        except (Skipped, Unreachable):
            report["not_removed"].append("The copies of the contacts were removed but today's copy could not be written again; "
                                         "the nightly job writes it")
    report["status"] = "dry_run" if not live else ("erased" if not report["failed"] else "partial")
    if live and "pim_contacts" in report["skipped"] and not report["failed"]:
        report["status"] = "skipped"
    if live:
        _audit_row(actor, via, target, "person.forget.done" if not report["failed"] else "person.forget.partial",
                   {"scope": scope, "layers": report["layers"], "failed": sorted(report["failed"])})
    else:
        _audit_row(actor, via, target, "person.forget.dry_run", {"scope": scope, "layers": report["layers"]})
    log.info("forget: scope=%s status=%s layers=%s", scope, report["status"],
             ",".join(f"{k}={v}" for k, v in sorted(report["layers"].items())))
    return report


class ForgetIn(BaseModel):
    confirm: str = Field(default="", max_length=32)        # the exact person id: absent = dry run
    user_id: str = Field(default="", max_length=64)


@router.post("/v1/people/{person_id}/forget")
def forget_route(person_id: int, req: ForgetIn, act=Depends(any_actor)):
    """Dry run unless `confirm` equals the person id. The signed-in person only, for their own contacts."""
    if (getattr(act, "impersonator", "") or getattr(act, "via", "") != "oidc" or getattr(act, "service", False)
            or getattr(act, "space", None) is not None):
        raise _err(403, "forget.person_only", "forgetting a person is the signed-in person's own decision")
    scope = (act.user_id or "").strip().lower()
    asked = (req.user_id or "").strip().lower()
    if asked and asked != scope:
        raise _err(403, "forget.own_scope_only", "only your own contacts")
    live = bool(req.confirm) and req.confirm.strip() == str(person_id)
    if req.confirm and not live:
        raise _err(422, "forget.confirm_mismatch", "`confirm` must be the exact person id; leave it out for a dry run")
    return forget(scope, person_id, live, actor=act.user_id, via=act.via)


# ── the trash window ─────────────────────────────────────────────────────────

def trash_days() -> int:
    """`PIM_TRASH_RETENTION_DAYS`: how long a contact moved to the trash stays before it is forgotten for good. 30 by default,
    `0` = never (garbage and negatives read as the default)."""
    raw = os.getenv("PIM_TRASH_RETENTION_DAYS", "")
    if raw.strip() == "":
        return 30
    try:
        n = int(float(raw.strip()))
    except ValueError:
        return 30
    return 30 if n < 0 else min(n, 3650)


def trash_purge_on() -> bool:
    return os.getenv("PIM_TRASH_PURGE", "off").strip().lower() in ("on", "1", "true", "yes")


def purge_deleted_contacts(mode_: str, limit: int = 50) -> Dict[str, Any]:
    """The nightly rule, as a retention report: `eligible` people past the window, `purged` forgotten (live only), `failed` when a
    forget did not finish (repeated the next night)."""
    rep: Dict[str, Any] = {"class": "deleted_contacts", "mode": mode_, "eligible": 0, "purged": 0}
    days = trash_days()
    if not trash_purge_on() or days == 0 or mode_ == "off" or not _pim.configured():
        rep["enabled"] = False
        return rep
    try:
        d = _pim_call("/v1/pim/admin/deleted-people", {"older_than_days": days, "limit": max(1, min(int(limit), 500))})
    except (Skipped, Unreachable) as e:
        rep["error"] = type(e).__name__
        return rep
    people = [(str(p.get("scope")), int(p.get("id"))) for p in d.get("people") or [] if p.get("scope") and p.get("id")]
    rep["eligible"] = len(people)
    if mode_ != "live":
        return rep
    failed = 0
    for scope, pid in people:
        try:
            r = forget(scope, pid, True, actor="system", via="retention", only_if_trashed_days=days)
            if r["status"] == "erased":
                rep["purged"] += 1
            else:
                failed += 1
        except Exception as e:  # noqa: BLE001 - one person must not stop the others
            failed += 1
            log.warning("forget: trash purge of one person failed (%s)", type(e).__name__)
    if failed:
        rep["failed"] = failed
    return rep
