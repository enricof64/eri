# SPDX-License-Identifier: MPL-2.0
"""brain-assist's half of an erasure (GDPR art. 17): `POST /v1/internal/erase`, called by eri-brain-api's
`/v1/admin/erase` with the internal service token. Never reachable by a person.

brain-assist keeps its state in a dozen SQLite files under `DATA_DIR` (chat history, calls, notes, push devices,
feedback, follow-ups, timers, artifacts, ...), most of them keyed by a `user_id` or `owner` column. Instead of a
hand-kept list that rots whenever a store is added, this sweeps EVERY database in `DATA_DIR` and `ERI_RAW_DIR`
and removes the rows of the given scopes from every table that has such a column. Children without the column go
through their declared foreign keys (`ON DELETE CASCADE`, `foreign_keys=ON`). A list of tables that are NOT
person data is `KEEP` below, with the reason; `tests/test_erase.py` fails when a store appears that this sweep
cannot read.

Beyond the rows: the files they point to (chat attachments, call audio) go first, and `secure_delete` makes SQLite
overwrite the freed pages instead of leaving the text in the file.

Call transcripts live in a raw file of their own and carry the owner id (filled from the call row first: the only
write a dry run makes, and it adds no content).

Dry run (`dry_run: true`, the default) opens the databases read-only and only counts. The answer carries table
names and counts, never a value.
"""
from __future__ import annotations

import glob
import json
import logging
import os
import re
import sqlite3
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import datadir
from .internal import require_internal

log = logging.getLogger("brain-assist.erase")
router = APIRouter(prefix="/v1/internal")

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
#: Columns that name the person a row belongs to.
USER_COLUMNS = ("user_id", "owner", "owner_id", "person", "uid")
#: Tables with such a column that are not about the person (schema bookkeeping, audit of other people's actions).
KEEP = {"schema_migrations": "schema bookkeeping"}
_DB_GLOBS = ("*.sqlite", "*.sqlite3", "*.db")
#: Biometric voice data (speaker profile, wake-word enrolment, their version counter): ERASED with everything else, but
#: left out of the data export unless the export is asked for it (`include_voice`): docs/dev/voice-profile.md.
VOICE_TABLES = frozenset({"voice_profile", "wake_enrolment", "voice_meta"})


def _databases() -> List[str]:
    # the history store queues its writes on a thread of its own: they reach the file before it is read raw here
    from .history import store as _history_store
    _history_store.flush_all(30)
    roots = []
    for r in (datadir.data_dir(), os.getenv("ERI_RAW_DIR", "") or os.path.join(datadir.data_dir(), "raw")):
        if r and os.path.isdir(r) and r not in roots:
            roots.append(r)
    out: List[str] = []
    for root in roots:
        for pat in _DB_GLOBS:
            out += glob.glob(os.path.join(root, pat)) + glob.glob(os.path.join(root, "*", pat))
    return sorted({p for p in out if ".bak" not in p and not os.path.islink(p) and os.path.isfile(p)})


def _tables(c: sqlite3.Connection) -> Dict[str, List[str]]:
    rows = c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
    out: Dict[str, List[str]] = {}
    for (name,) in rows:
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            continue
        try:
            out[name] = [r[1] for r in c.execute(f'PRAGMA table_info("{name}")').fetchall()]
        except sqlite3.DatabaseError:
            continue
    return out


def _where(cols: Iterable[str], n: int) -> Optional[str]:
    mine = [k for k in USER_COLUMNS if k in cols]
    if not mine:
        return None
    ph = ",".join("?" * n)
    return " OR ".join(f'"{k}" IN ({ph})' for k in mine)


def _args(cols: Iterable[str], scopes: List[str]) -> List[str]:
    return scopes * len([k for k in USER_COLUMNS if k in cols])


def _files_of(c: sqlite3.Connection, tables: Dict[str, List[str]], scopes: List[str]) -> Tuple[List[str], List[str]]:
    """(attachment ids, call audio paths) that the rows about to go point to."""
    atts: List[str] = []
    audio: List[str] = []
    ph = ",".join("?" * len(scopes))
    if {"attachments", "conversations"} <= set(tables) and "owner" in tables["conversations"]:
        atts = [r[0] for r in c.execute(
            f"SELECT a.id FROM attachments a JOIN conversations v ON v.id = a.conversation_id WHERE v.owner IN ({ph})",
            scopes).fetchall()]
    if "calls" in tables and {"audio_path", "user_id"} <= set(tables["calls"]):
        audio = [r[0] for r in c.execute(
            f"SELECT audio_path FROM calls WHERE user_id IN ({ph}) AND audio_path IS NOT NULL", scopes).fetchall() if r[0]]
    return atts, audio


def _remove_files(atts: List[str], audio: List[str]) -> int:
    from . import attachment_files
    from brain_core import rawpaths
    n = attachment_files.delete(atts)
    for p in audio:
        try:
            if rawpaths.is_raw_path(p) and not os.path.islink(p):
                os.remove(p)
                n += 1
        except OSError:
            pass
    return n


# ── JSON stores (push registrations, notification prefs, jobs state...) ──────

MAX_JSON_BYTES = 50 * 1024 * 1024


def _json_files() -> List[str]:
    root = datadir.data_dir()
    if not os.path.isdir(root):
        return []
    out = []
    for p in sorted(glob.glob(os.path.join(root, "*.json"))):
        n = os.path.basename(p)
        if (".bak" in n or n.endswith(".tmp") or os.path.islink(p) or not os.path.isfile(p)
                or os.path.getsize(p) > MAX_JSON_BYTES):
            continue
        out.append(p)
    return out


def _scrub(obj: Any, scopes: set) -> Tuple[Any, int]:
    """`obj` without what belongs to `scopes`: a dict key that IS a scope id, a list entry whose user column is one.
    Returns (new object, how many were removed). Strings are never inspected: only structure."""
    n = 0
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and k in scopes:          # EXACT (ids are lowercase): a key "Name" of somebody's contact map is not an id
                n += 1
                continue
            nv, c = _scrub(v, scopes)
            out[k] = nv
            n += c
        return out, n
    if isinstance(obj, list):
        out_l = []
        for it in obj:
            if isinstance(it, dict) and any(isinstance(it.get(c), str) and it[c] in scopes for c in USER_COLUMNS):
                n += 1
                continue
            nv, c = _scrub(it, scopes)
            out_l.append(nv)
            n += c
        return out_l, n
    return obj, 0


def _erase_json(scopes: List[str], dry_run: bool) -> Dict[str, int]:
    want = set(scopes)
    found: Dict[str, int] = {}
    for path in _json_files():
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        new, n = _scrub(doc, want)
        if not n:
            continue
        found[os.path.basename(path)] = n
        if dry_run:
            continue
        tmp = f"{path}.erase.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=False)
        os.replace(tmp, path)
    return found


def _rebuild_fts(c: sqlite3.Connection) -> None:
    """The search index keeps the TOKENS of deleted rows until it is merged (`secure_delete` does not reach a segment
    that is still referenced): rebuild every FTS5 table of the database so the words of what was erased are gone from
    the file too (`optimize` where a table cannot be rebuilt)."""
    for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND sql LIKE 'CREATE VIRTUAL TABLE%' "
                             "AND lower(sql) LIKE '%fts5%'").fetchall():
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            continue
        for cmd in ("rebuild", "optimize"):
            try:
                c.execute(f'INSERT INTO "{name}"("{name}") VALUES (?)', (cmd,))
                break
            except sqlite3.DatabaseError:
                continue


def _link_call_transcripts() -> None:
    """The raw transcripts sit in a file of their own and name their call, not their owner: make sure each carries
    the owner (filled from the `calls` row) before the sweep reads `user_id`. Only touches an existing call store.
    A failure is raised: an erasure that cannot reach the transcripts must not report success."""
    from . import calls
    cfg = calls._cfg()
    if not (os.path.isfile(cfg["store"]) or os.path.isfile(cfg["raw_store"])):
        return
    try:
        calls.backfill_transcript_owners()
    except (sqlite3.DatabaseError, OSError) as e:
        raise RuntimeError(f"calls transcripts: {type(e).__name__}") from e


def erase(scopes: List[str], dry_run: bool = True) -> Dict[str, Any]:
    scopes = sorted({s.strip().lower() for s in scopes if ID_RE.match((s or "").strip().lower())})
    if not scopes:
        return {"removed": 0, "dry_run": dry_run, "stores": {}, "files": 0}
    _link_call_transcripts()
    stores: Dict[str, Dict[str, int]] = {}
    total = files = 0
    for path in _databases():
        name = os.path.basename(path)
        try:
            c = sqlite3.connect(f"file:{path}?mode={'ro' if dry_run else 'rw'}", uri=True, timeout=30)
        except sqlite3.DatabaseError:
            continue
        try:
            if not dry_run:
                c.execute("PRAGMA foreign_keys=ON")
                c.execute("PRAGMA secure_delete=ON")
            tabs = _tables(c)
            plan = [(t, cols) for t, cols in tabs.items() if t not in KEEP and _where(cols, 1)]
            if not plan:
                continue
            atts, audio = _files_of(c, tabs, scopes) if any(t in ("conversations", "calls") for t, _ in plan) else ([], [])
            counts: Dict[str, int] = {}
            for t, cols in plan:
                w = _where(cols, len(scopes))
                n = c.execute(f'SELECT count(*) FROM "{t}" WHERE {w}', _args(cols, scopes)).fetchone()[0]
                if n:
                    counts[t] = int(n)
            # the voice-profile counter row is bookkeeping, not data: it is kept (see below), not reported
            had_voice = bool(counts.get("voice_profile") or counts.get("wake_enrolment"))
            counts.pop("voice_meta", None)
            if not dry_run:
                files += _remove_files(atts, audio)
                for t, cols in plan:
                    if t == "voice_meta":
                        # the person's voice-profile counter holds no biometric data. It must NOT go back to 0:
                        # the other devices poll it, and a counter that moved forward with nothing stored is how
                        # they learn the profile was deleted (a reset would look like «never written»).
                        if had_voice and "version" in cols:
                            c.execute(f'UPDATE "{t}" SET version = version + 1, updated_at = ? '
                                      f'WHERE {_where(cols, len(scopes))}',
                                      [int(time.time() * 1000)] + _args(cols, scopes))
                    elif counts.get(t):
                        c.execute(f'DELETE FROM "{t}" WHERE {_where(cols, len(scopes))}', _args(cols, scopes))
                c.commit()
                _rebuild_fts(c)
                c.commit()
                try:
                    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.DatabaseError:
                    pass
            else:
                files += len(atts) + len(audio)
            if counts:
                stores[name] = counts
                total += sum(counts.values())
        except sqlite3.DatabaseError as e:
            raise RuntimeError(f"{name}: {type(e).__name__}") from e     # the caller keeps the raw rows and reports it
        finally:
            c.close()
    from . import voice as _voice             # SPEC §850.7: the person's voice test files
    files += _voice.erase_test_files(scopes, dry_run)
    jsons = _erase_json(scopes, dry_run)
    if jsons:
        stores.update({f"json:{k}": {"entries": v} for k, v in jsons.items()})
        total += sum(jsons.values())
    log.info("erase: dry_run=%s stores=%d rows=%d files=%d", dry_run, len(stores), total, files)
    return {"removed": total + files, "dry_run": dry_run, "stores": stores, "files": files}


# ── export (GDPR art. 15/20): the same selectors, read instead of deleted ─────────

MAX_EXPORT_ROWS = 200_000
_SECRET_COL = re.compile(r"secret|password|passwd|token|api_?key|private_?key|cookie|credential|hmac|salt", re.I)


def _cell(col: str, v: Any) -> Any:
    if _SECRET_COL.search(col):
        return "<withheld>"
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(v))} bytes>"
    return v


def _fk_children(c: sqlite3.Connection, tables: Dict[str, List[str]]) -> Dict[str, List[Tuple[str, str, str]]]:
    kids: Dict[str, List[Tuple[str, str, str]]] = {}
    for t in tables:
        try:
            for r in c.execute(f'PRAGMA foreign_key_list("{t}")').fetchall():
                # (id, seq, table, from, to, ...)
                if r[2] in tables and r[3] and re.fullmatch(r"[A-Za-z0-9_]+", r[3]):
                    kids.setdefault(r[2], []).append((t, r[3], r[4] or "rowid"))
        except sqlite3.DatabaseError:
            continue
    return kids


def export(scopes: List[str], include_voice: bool = False) -> Dict[str, Any]:
    """{store: {table: [row, ...]}} for everything that belongs to `scopes`, secrets withheld, blobs sized.
    The voice tables (`VOICE_TABLES`) are in only when `include_voice` is true."""
    scopes = sorted({s.strip().lower() for s in scopes if ID_RE.match((s or "").strip().lower())})
    out: Dict[str, Any] = {}
    if not scopes:
        return out
    _link_call_transcripts()
    for path in _databases():
        try:
            c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
        except sqlite3.DatabaseError:
            continue
        try:
            tabs = {t: cols for t, cols in _tables(c).items()
                    if t not in KEEP and (include_voice or t not in VOICE_TABLES)}
            kids = _fk_children(c, tabs)
            seen: Dict[str, List[Dict[str, Any]]] = {}

            def dump(t: str, cond: str, args: List[Any], depth: int) -> None:
                if depth > 4 or t in seen:
                    return
                cur = c.execute(f'SELECT * FROM "{t}" WHERE {cond} LIMIT {MAX_EXPORT_ROWS}', args)
                names = [d[0] for d in cur.description]
                seen[t] = [{n: _cell(n, v) for n, v in zip(names, row)} for row in cur.fetchall()]
                for child, frm, to in kids.get(t, []):
                    dump(child, f'"{frm}" IN (SELECT "{to}" FROM "{t}" WHERE {cond})', args, depth + 1)

            for t, cols in tabs.items():
                w = _where(cols, len(scopes))
                if w:
                    dump(t, w, _args(cols, scopes), 0)
            seen = {t: rows for t, rows in seen.items() if rows}
            if seen:
                out[os.path.basename(path)] = seen
        except sqlite3.DatabaseError as e:
            raise RuntimeError(f"{os.path.basename(path)}: {type(e).__name__}") from e
        finally:
            c.close()
    for path in _json_files():
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        mine = _collect(doc, set(scopes))
        if mine:
            out[f"json:{os.path.basename(path)}"] = {"entries": mine}
    return out


def _collect(obj: Any, scopes: set) -> List[Any]:
    found: List[Any] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k in scopes:
                found.append({k: v})
            else:
                found += _collect(v, scopes)
    elif isinstance(obj, list):
        for it in obj:
            if isinstance(it, dict) and any(isinstance(it.get(c), str) and it[c] in scopes for c in USER_COLUMNS):
                found.append(it)
            else:
                found += _collect(it, scopes)
    return found


class ExportIn(BaseModel):
    user_ids: List[str] = Field(min_length=1, max_length=16)
    #: the person asked for their voice data too (speaker profile, wake-word enrolment): off by default
    include_voice: bool = False


@router.post("/export")
def export_route(req: ExportIn, request: Request):
    require_internal(request)
    return {"stores": export(req.user_ids, include_voice=req.include_voice)}


class EraseIn(BaseModel):
    user_ids: List[str] = Field(min_length=1, max_length=16)
    kind: str = "user"
    slug: str = ""
    dry_run: bool = True


@router.post("/erase")
def erase_route(req: EraseIn, request: Request):
    require_internal(request)
    if req.slug:
        # a project's chats, tickets and files live in their own stores and are handled by the project delete route
        return {"removed": 0, "dry_run": req.dry_run, "stores": {}, "files": 0, "note": "project scope: nothing here"}
    return erase(req.user_ids, req.dry_run)


class ForgetPersonIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    person_id: int = Field(ge=1)
    dry_run: bool = True
    #: after the contact is gone from the address book: write today's copy again (the folder was emptied first)
    refresh_backup: bool = False


@router.post("/people/forget")
async def forget_person_route(req: ForgetPersonIn, request: Request):
    """The assistant's part of "forget this person" (called by eri-brain-api's orchestrator, service token): the contact's address
    decisions in the people-ingest store and every copy of the contacts backup (the folder is emptied, then, with `refresh_backup`,
    written again). Counts only."""
    require_internal(request)
    uid = req.user_id.strip().lower()
    if not ID_RE.match(uid):
        return {"counts": {}, "error": "user_id"}
    from . import contacts_backup
    from .people_ingest import store
    if req.refresh_backup:
        out = await contacts_backup.job({"users": [uid]})
        return {"counts": {}, "backup": out.get("users", {}).get(uid, {}).get("status", "error")}
    counts = store.forget_person(uid, req.person_id, req.dry_run)
    if not req.dry_run:
        from . import warmcache
        warmcache.invalidate()      # a warm agenda read may still hold the person (birthdays): drop it
    counts["backup_files"] = contacts_backup.forget_files(uid, req.dry_run)["files"]
    return {"dry_run": req.dry_run, "counts": counts}
