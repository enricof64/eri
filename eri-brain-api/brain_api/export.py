# SPDX-License-Identifier: MPL-2.0
"""One export of a person's data (GDPR art. 15 access, art. 20 portability; audit 2026-12-04 P-4).

    GET /v1/me/export                        the signed-in person, their own data
    GET /v1/admin/export/{kind}/{id}         an administrator, for a person (`user`) or a workspace scope (`space`)

The answer is a ZIP of JSON Lines (one record per line, UTF-8) plus `MANIFEST.json` and `README.txt`:
profile, memories, journal, coding sessions, the graph's entities, every indexed document chunk (text and
metadata), notes, calls and chats (brain-assist's stores), phone SMS, insights, settings. Left out, and said in
the README: embeddings (derived numbers), secrets and tokens (a column that names one is "<withheld>"), the
sources themselves (Paperless, Nextcloud, Monica... are exported from there), backups.

Two routes on purpose. «Configura come» (impersonation) blocks every `/export` path for the person it acts as, so
an administrator cannot pull a person's data out through their session; the admin route is the administrator's
own, as themselves, audited unconditionally (`export.self` / `export.admin`: layer names and counts only).
A layer that cannot be read (another service down) is listed in `MANIFEST.json` under `errors`; the archive is
still delivered, with the gap stated, because refusing a data-access request for an outage would be worse.
"""
from __future__ import annotations

import io
import json
import logging
import tempfile
import time
import zipfile
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from brain_core.auth.deps import require_actor as any_actor, require_admin as admin_only
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from .config import RAG_API, _REST_H
from .erase import ASSIST_ABSENT, ID_RE, PIM_ABSENT, Unreachable, assist_base, module_enabled, _assist_token, _audit_row, _call, _err, resolve_target
from .identity import _lc, registry
from .store import get_pg_conn

router = APIRouter()
log = logging.getLogger("brain.export")

PAGE = 500
MAX_ROWS = 2_000_000

README = """ERI data export
================

What is here
  MANIFEST.json   what each file holds, the counts, and any part that could not be read (`errors`).
  profile.json    your registry record (name, e-mail addresses, kind, persona text).
  memories.jsonl  the facts remembered about you.   journal.jsonl  diary entries, spoken diary text included.
  sessions.jsonl  coding-session journal.            graph.jsonl    entities and relations read out of your memories.
  documents.jsonl every indexed document chunk: source, id, title, date, text.
  notes.jsonl, sms.jsonl, proposals.jsonl, insights.jsonl, capture.jsonl, settings.json
  assist.json     the assistant's own stores: chats, calls, push registrations, preferences...
  pim/            your contacts and calendars: every card as a vCard (and one combined file), every event as iCalendar,
                  and pim/brain-data/<you>.json with the people, their notes, the timeline, commitments, photo links,
                  relations, reminders and special dates (machine-readable JSON). Device passwords are not in it.

What is NOT here
  - Embeddings (vectors): numbers derived from the text above, not readable data.
  - Secrets: any column that names a token, password or key is written as "<withheld>".
  - The source systems themselves (Paperless, Nextcloud, AFFiNE, SiYuan, Monica, Immich, mail): export from there.
  - Backups: copies kept for a limited time (see docs/privacy/retention-and-erasure.md).
  - Facts you wrote into a SHARED scope (family, a project): they belong to that scope.

Format: JSON Lines, UTF-8, one record per line. Dates are ISO 8601.
"""


def _rows(sql: str, params: tuple) -> Iterator[Tuple]:
    conn = get_pg_conn()
    try:
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql, params)
                for r in cur.fetchall():
                    yield r
        except Exception as e:
            if getattr(e, "pgcode", None) == "42P01":      # a module that was never migrated
                return
            raise
    finally:
        conn.close()


def _json_rows(table: str, where: str, params: tuple) -> Iterator[Dict[str, Any]]:
    for (row,) in _rows(f"SELECT row_to_json(t) FROM {table} t WHERE {where} LIMIT {MAX_ROWS}", params):
        yield row if isinstance(row, dict) else json.loads(row)


def _memories(scopes: List[str]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {"memories": [], "journal": [], "sessions": []}
    for mid, payload in _rows("SELECT id::text, payload FROM mem0_memories WHERE payload->>'user_id' = ANY(%s) "
                              "ORDER BY payload->>'created_at'", (scopes,)):
        p = payload if isinstance(payload, dict) else json.loads(payload)
        kind = {"journal": "journal", "coding_session": "sessions"}.get(p.get("type") or "memory", "memories")
        out[kind].append({"id": mid, **p})
    return out


def _documents(scopes: List[str]) -> Iterator[Dict[str, Any]]:
    for s in scopes:
        offset: Optional[int] = 0
        while offset is not None:
            d = _call(RAG_API, "/v1/admin/export-scope", _REST_H, {"user_id": s, "offset": offset, "limit": 500},
                      "the document index")
            for row in d.get("rows") or []:
                yield row
            offset = d.get("next")


def _assist(scopes: List[str]) -> Dict[str, Any]:
    base = assist_base()
    tok = _assist_token()
    if not tok:
        raise Unreachable("brain-assist: ASSIST_INTERNAL_TOKEN is not configured on eri-brain-api")
    return _call(base, "/v1/internal/export", {"Authorization": f"Bearer {tok}"}, {"user_ids": scopes},
                 "brain-assist").get("stores") or {}


def _pim_files(scopes: List[str]) -> List[Tuple[str, bytes]]:
    """The scopes' data in eri-pim as `(path, bytes)` in the mirror's own layout, or raises Skipped/Unreachable."""
    from . import pim_client as _pim
    if not _pim.configured():
        raise Unreachable(PIM_ABSENT)
    from .erase import PIM_OFF
    try:
        blob = _pim.call_bytes_sync(_pim.system_actor(), "POST", "/v1/pim/admin/export-scope", body={"scopes": scopes})
    except HTTPException as e:
        raise Unreachable(PIM_OFF if (e.status_code == 404 and str(e.detail) == "pim.disabled")
                          else f"eri-pim answered HTTP {e.status_code}") from e
    out: List[Tuple[str, bytes]] = []
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for name in z.namelist():
            if name.endswith("/") or ".." in name.split("/") or name.startswith("/"):
                continue
            out.append((name, z.read(name)))
    return out


def _jsonl(zf: zipfile.ZipFile, name: str, rows: Iterable[Dict[str, Any]]) -> int:
    n = 0
    with zf.open(name, "w") as f:
        for r in rows:
            f.write((json.dumps(r, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
            n += 1
    return n


def build_zip(person: str, scopes: List[str]):
    """The archive as a rewound temporary file, plus its manifest."""
    spool = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    manifest: Dict[str, Any] = {"person": person, "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                "scopes": scopes, "files": {}, "errors": {}, "skipped": {}}
    S = (scopes,)

    def layer(name: str, fn):
        try:
            fn()
        except Exception as e:             # noqa: BLE001 - a gap is reported, the archive is still delivered
            manifest["errors"][name] = str(e) if isinstance(e, Unreachable) else type(e).__name__
            log.warning("export: layer %s failed (%s)", name, type(e).__name__)

    with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README.txt", README)

        def prof():
            rows = list(_rows("SELECT user_id, display_name, kind, emails, persona_prompt, assistant_name, created_at FROM brain_users "
                              "WHERE user_id = ANY(%s)", S))
            zf.writestr("profile.json", json.dumps(
                [dict(zip(("user_id", "display_name", "kind", "emails", "persona_prompt",
                                  "assistant_name", "created_at"), r)) for r in rows],
                ensure_ascii=False, default=str, indent=1))
            manifest["files"]["profile.json"] = len(rows)
        layer("profile", prof)

        def mems():
            parts = _memories(scopes)
            for k, fname in (("memories", "memories.jsonl"), ("journal", "journal.jsonl"), ("sessions", "sessions.jsonl")):
                manifest["files"][fname] = _jsonl(zf, fname, parts[k])
        layer("memories", mems)

        def simple(table: str, fname: str, where: str):
            def go():
                manifest["files"][fname] = _jsonl(zf, fname, _json_rows(table, where, S))
            layer(fname, go)
        # graph: entities and relations, not who they were extracted from by id alone
        simple("mem_graph_cache", "graph.jsonl", "user_id = ANY(%s)")
        layer("documents", lambda: manifest["files"].__setitem__("documents.jsonl", _jsonl(zf, "documents.jsonl", _documents(scopes))))
        simple("brain_notes", "notes.jsonl", "owner = ANY(%s)")
        simple("brain_phone_sms", "sms.jsonl", "user_id = ANY(%s)")
        simple("people_summary", "people_summary.jsonl", "user_id = ANY(%s)")
        simple("memory_proposals", "proposals.jsonl", "user_id = ANY(%s)")
        simple("memory_extract_queue", "extract_queue.jsonl", "user_id = ANY(%s)")
        simple("brain_insights", "insights.jsonl", "user_id = ANY(%s)")
        simple("capture_sessions", "capture.jsonl", "user_id = ANY(%s)")

        def settings():
            rows = [{"key": k, "value": v} for k, v in _rows(
                "SELECT key, value FROM brain_settings WHERE split_part(key, ':', 2) = ANY(%s) AND key NOT LIKE 'erased:%%'", S)]
            zf.writestr("settings.json", json.dumps(rows, ensure_ascii=False, default=str, indent=1))
            manifest["files"]["settings.json"] = len(rows)
        layer("settings", settings)

        def pim():
            from . import pim_client as _pim
            if not _pim.configured():
                manifest["skipped"]["pim"] = PIM_ABSENT
                return
            from .erase import PIM_OFF
            try:
                files = _pim_files(scopes)
            except Unreachable as e:
                if str(e) == PIM_OFF:               # switched off: nothing there to export, said as a skip, not a failure
                    manifest["skipped"]["pim"] = PIM_OFF
                    return
                raise
            for name, data in files:
                zf.writestr("pim/" + name, data)
            manifest["files"]["pim"] = len(files)
        layer("pim", pim)

        def assist():
            if not module_enabled("assist"):
                manifest["skipped"]["assist"] = ASSIST_ABSENT
                return
            stores = _assist(scopes)
            zf.writestr("assist.json", json.dumps(stores, ensure_ascii=False, default=str))
            manifest["files"]["assist.json"] = sum(len(t) for s in stores.values() for t in (s.values() if isinstance(s, dict) else []))
        layer("assist", assist)

        zf.writestr("MANIFEST.json", json.dumps(manifest, indent=1, ensure_ascii=False))
    spool.seek(0)
    return spool, manifest


def _stream(spool) -> Iterator[bytes]:
    try:
        while True:
            chunk = spool.read(1 << 20)
            if not chunk:
                break
            yield chunk
    finally:
        spool.close()


def _respond(person: str, scopes: List[str], actor: str, via: str, action: str) -> StreamingResponse:
    spool, manifest = build_zip(person, scopes)
    _audit_row(actor, via, person, action, {"files": manifest["files"], "errors": sorted(manifest["errors"])})
    stamp = time.strftime("%Y%m%d", time.gmtime())
    return StreamingResponse(_stream(spool), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="eri-export-{stamp}.zip"',
                                      "Cache-Control": "no-store"})


@router.get("/v1/me/export")
def export_me(act=Depends(any_actor)):
    """The signed-in person's own data. Blocked under «configura come» (impersonation.py) by design."""
    # OIDC sign-in only: the LAN actor is the primary user with NO authentication, and an MCP token belongs to a client
    # (an external connector), not to a person's decision. An administrator uses /v1/admin/export.
    if getattr(act, "impersonator", "") or act.via != "oidc":
        raise _err(403, "export.not_self", "sign in as yourself to export your own data")
    uid = _lc(act.user_id)
    d = registry()["users"].get(uid) or {}
    if d.get("kind") != "human":
        raise _err(422, "export.not_a_person", "this credential does not belong to a person")
    return _respond(uid, [uid], uid, act.via, "export.self")


@router.get("/v1/admin/export/{kind}/{ident}")
def export_admin(kind: str, ident: str, act=Depends(admin_only)):
    """An administrator exporting for a person (access request on their behalf) or a workspace scope. As
    themselves, never while impersonating; audited as `export.admin`."""
    if getattr(act, "impersonator", ""):
        raise _err(403, "export.impersonation", "not available while acting as somebody else")
    if kind not in ("user", "space"):
        raise _err(422, "export.kind", "kind must be user or space")
    t = resolve_target(kind, ident, for_export=True)
    return _respond(t.id, t.scopes, act.user_id, act.via, "export.admin")
