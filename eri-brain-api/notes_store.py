# SPDX-License-Identifier: MPL-2.0
"""ERI Note's own store (SPEC §243): notes for a person who has no Nextcloud.

`/v1/internal/notes/*`, service credential only, container to container. The
public routes stay brain-assist's `/v1/notes/*` (SPEC §24): it picks the backend
(Nextcloud or this store) and forwards here as the person, with `user_id`. This
module therefore reproduces what Nextcloud Notes gives the apps, byte for byte in
the parts the apps rely on:

- ids are integers; `etag` is a per-note strong version token; the list has its
  own ETag (a delete, a restore or a purge changes it, so a stale
  `If-None-Match` is never a 304) and `last_modified` (server clock);
- `prune_before`: a note unchanged since then travels as `{id}` only, one that is
  not in the list was deleted;
- an update names the version it read: another version answers 412 with the
  current note, nothing is overwritten;
- deleting moves to the trash (`deleted_at`), items are `<id>.d<deleted>`, a
  restore keeps the id; attachments live and die with the note;
- images and drawings are `.attachments.<id>/<name>` relative paths.

Isolation: every statement takes the owner. A note id of somebody else is a 404,
exactly as a missing one. Notes are personal: only a registry user of kind
`human` has them (`is_personal`), a shared group or an agent gets 403, with ONE
exception (SPEC §989): the scope of a WORK SPACE (`w-xxxxxxxx`, a shape only the
spaces module produces) owns the notes of that space's projects. It is the same
column and the same code, the owner is just the space's scope; who may read or
write them is brain-assist's call (membership, role), not this store's.

No psycopg2 / mem0 import at module level: brain-assist's tests run the real
router over `MemoryNoteStore`, `PgNoteStore` only gets a connection factory.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response

CONTENT_MAX = 1_000_000          # characters of one note
TITLE_MAX = 200
CATEGORY_MAX = 300
IMAGE_MAX_BYTES = 10 * 1024 * 1024
INK_MAX_BYTES = 2 * 1024 * 1024
BODY_MAX = 20 * 1024 * 1024        # a 10 MB PNG and 2 MB of strokes, base64 in one JSON body
FEED_EXCLUDED = "nobrain"
IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
               "image/heic": "heic"}
INK_FORMAT = "eri-ink"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"}
_ATTACH_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_TRASH_ITEM = re.compile(r"^([0-9]{1,18})\.d([0-9]{1,12})$")
_DRAWING_NAME = re.compile(r"^drawing-[0-9a-f]{16}\.(png|ink\.json)$")
FIELDS = ("id", "etag", "readonly", "title", "category", "content", "favorite", "modified")


def quota_bytes() -> int:
    try:
        return max(1, int(os.getenv("NOTES_QUOTA_MB", "") or 512)) * 1024 * 1024
    except ValueError:
        return 512 * 1024 * 1024


def max_notes() -> int:
    try:
        return max(1, int(os.getenv("NOTES_MAX_PER_USER", "") or 20000))
    except ValueError:
        return 20000


class NoteError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


def sniff_image(data: bytes) -> Optional[str]:
    """The image type the BYTES say they are (never the declared one)."""
    if data.startswith(_PNG_MAGIC):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS:
        return "image/heic"
    return None


# ── validation: the same rules as the Nextcloud path (brain-assist notes.py) ─

def clean(payload: Dict[str, Any], *, create: bool) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if "content" in payload or create:
        c = payload.get("content", "")
        if not isinstance(c, str) or len(c) > CONTENT_MAX:
            raise NoteError(422, "notes.invalid", "content must be a string up to 1,000,000 characters")
        out["content"] = c
    if "title" in payload and payload["title"] is not None:
        t = payload["title"]
        if not isinstance(t, str):
            raise NoteError(422, "notes.invalid", "title must be a string")
        out["title"] = " ".join(t.replace("/", "-").replace("\\", "-").split())[:TITLE_MAX]
    if "category" in payload and payload["category"] is not None:
        c = payload["category"]
        if not isinstance(c, str) or len(c) > CATEGORY_MAX or any(
                s in (".", "..") for s in c.split("/")) or any(ord(ch) < 32 for ch in c):
            raise NoteError(422, "notes.invalid", "invalid category")
        out["category"] = "/".join(s.strip() for s in c.split("/") if s.strip())
    if "favorite" in payload and payload["favorite"] is not None:
        if not isinstance(payload["favorite"], bool):
            raise NoteError(422, "notes.invalid", "favorite must be a boolean")
        out["favorite"] = payload["favorite"]
    if "modified" in payload and payload["modified"] is not None:
        m = payload["modified"]
        if not isinstance(m, int) or isinstance(m, bool) or m < 0:
            raise NoteError(422, "notes.invalid", "modified must be a Unix timestamp (seconds)")
        out["modified"] = m
    return out


def derive_title(content: str) -> str:
    """A note without a title is named by its first line, as Nextcloud Notes does."""
    for line in (content or "").splitlines():
        t = " ".join(line.lstrip("# \t").replace("/", "-").replace("\\", "-").split())
        if t:
            return t[:100]
    return "New note"


def _etag(row: Dict[str, Any]) -> str:
    raw = json.dumps([row["rev"], row["title"], row["content"], row["category"],
                      row["favorite"], row["modified"]], ensure_ascii=False)
    return hashlib.md5(raw.encode()).hexdigest()


def public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": int(row["id"]), "etag": row["etag"], "readonly": False, "title": row["title"],
            "category": row["category"], "content": row["content"], "favorite": bool(row["favorite"]),
            "modified": int(row["modified"])}


def _quoted(e: str) -> str:
    e = (e or "").strip()
    if e.startswith("W/"):
        e = e[2:]
    return e if (len(e) >= 2 and e[0] == e[-1] == '"') else f'"{e}"'


def _same_etag(a: str, b: str) -> bool:
    return bool(a) and bool(b) and _quoted(a).strip('"') == _quoted(b).strip('"')


# ── stores ──────────────────────────────────────────────────────────────────
# Rows are dicts: id owner title content category favorite modified updated rev
# etag deleted_at archived_at migrated_to source_ref import_rev. `updated` is the server
# clock of the last change (what the pull window compares), `modified` the time
# the client says. `archived_at` = migrated to Nextcloud: kept, never listed, fed
# or counted.

class MemoryNoteStore:
    """In-memory store (tests and the contract suite)."""

    def __init__(self):
        self.rows: Dict[int, Dict[str, Any]] = {}
        self.files: Dict[Tuple[int, str], Dict[str, Any]] = {}
        self.choices: Dict[str, Dict[str, Any]] = {}
        self._next = 1

    def insert(self, owner: str, f: Dict[str, Any]) -> Dict[str, Any]:
        row = {"id": self._next, "owner": owner, "deleted_at": None, "archived_at": None,
               "migrated_to": None, "source_ref": None, "import_rev": None, **f}
        self._next += 1
        self.rows[row["id"]] = row
        return dict(row)

    def get(self, owner: str, nid: int) -> Optional[Dict[str, Any]]:
        r = self.rows.get(nid)
        return dict(r) if r and r["owner"] == owner and not r["archived_at"] else None

    def update(self, owner: str, nid: int, expected_rev: int, f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        r = self.rows.get(nid)
        if not r or r["owner"] != owner or r["rev"] != expected_rev or r["deleted_at"] or r["archived_at"]:
            return None
        r.update(f)
        return dict(r)

    def live(self, owner: str) -> List[Dict[str, Any]]:
        return [dict(r) for r in sorted(self.rows.values(), key=lambda x: x["id"])
                if r["owner"] == owner and not r["deleted_at"] and not r["archived_at"]]

    def trashed(self, owner: str) -> List[Dict[str, Any]]:
        return [dict(r) for r in sorted(self.rows.values(), key=lambda x: x["id"])
                if r["owner"] == owner and r["deleted_at"] and not r["archived_at"]]

    def set_fields(self, owner: str, nid: int, f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        r = self.rows.get(nid)
        if not r or r["owner"] != owner:
            return None
        r.update(f)
        return dict(r)

    def purge(self, owner: str, nid: int) -> bool:
        r = self.rows.get(nid)
        if not r or r["owner"] != owner:
            return False
        del self.rows[nid]
        for k in [k for k in self.files if k[0] == nid]:
            del self.files[k]
        return True

    def find_source(self, owner: str, ref: str) -> Optional[Dict[str, Any]]:
        for r in self.rows.values():
            if r["owner"] == owner and r["source_ref"] == ref:
                return dict(r)
        return None

    def pending_migration(self, owner: str) -> List[Dict[str, Any]]:
        return [dict(r) for r in sorted(self.rows.values(), key=lambda x: x["id"])
                if r["owner"] == owner and not r["archived_at"] and not r["deleted_at"]]

    def count(self, owner: str) -> int:
        return sum(1 for r in self.rows.values() if r["owner"] == owner and not r["archived_at"])

    # attachments
    def att_put(self, nid: int, name: str, mime: str, data: bytes, now: int) -> bool:
        if (nid, name) in self.files:
            return False
        self.files[(nid, name)] = {"mime": mime, "data": bytes(data), "created": now}
        return True

    def att_get(self, nid: int, name: str) -> Optional[Tuple[str, bytes]]:
        f = self.files.get((nid, name))
        return (f["mime"], f["data"]) if f else None

    def att_list(self, nid: int) -> List[Dict[str, Any]]:
        return [{"name": n, "mime": f["mime"], "size": len(f["data"])}
                for (i, n), f in sorted(self.files.items()) if i == nid]

    def att_usage(self, owner: str) -> int:
        return sum(len(f["data"]) for (i, _), f in self.files.items()
                   if self.rows.get(i, {}).get("owner") == owner and not self.rows[i]["archived_at"])

    # which store a person's notes are in
    def choice_get(self, user: str) -> Optional[Dict[str, Any]]:
        c = self.choices.get(user)
        return dict(c) if c else None

    def choice_switch_if_empty(self, user: str, to: str, now: int) -> bool:
        """internal -> `to` only while the person has no note at all (trash and archive count)."""
        cur = self.choices.get(user)
        if not cur or cur["backend"] == to or any(r["owner"] == user for r in self.rows.values()):
            return False
        self.choices[user] = {"backend": to, "since": now}
        return True

    def choice_set(self, user: str, backend: str, now: int, *, only_if_absent: bool) -> Dict[str, Any]:
        cur = self.choices.get(user)
        if cur and only_if_absent:
            return dict(cur)
        self.choices[user] = {"backend": backend, "since": now}
        return dict(self.choices[user])


_ROW = ("id, owner, title, content, category, favorite, modified, updated, rev, etag, "
        "deleted_at, archived_at, migrated_to, source_ref, import_rev")
_COLS = [c.strip() for c in _ROW.split(",")]


def _row(r) -> Dict[str, Any]:
    return dict(zip(_COLS, r))


class PgNoteStore:
    """Postgres store (migration 0014): one connection per call, one
    transaction per change. Every statement names the owner."""

    def __init__(self, get_pg_conn: Callable[[], Any]):
        self._conn = get_pg_conn

    def _run(self, fn):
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

    def insert(self, owner: str, f: Dict[str, Any]) -> Dict[str, Any]:
        def run(cur):
            cur.execute("INSERT INTO brain_notes (owner, title, content, category, favorite, modified, "
                        "updated, rev, etag, source_ref) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                        f"RETURNING {_ROW}",
                        (owner, f["title"], f["content"], f["category"], f["favorite"], f["modified"],
                         f["updated"], f["rev"], f["etag"], f.get("source_ref")))
            return _row(cur.fetchone())
        return self._run(run)

    def get(self, owner: str, nid: int) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {_ROW} FROM brain_notes WHERE id=%s AND owner=%s AND archived_at IS NULL",
                        (nid, owner))
            r = cur.fetchone()
            return _row(r) if r else None
        return self._run(run)

    def update(self, owner: str, nid: int, expected_rev: int, f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute("UPDATE brain_notes SET title=%s, content=%s, category=%s, favorite=%s, "
                        "modified=%s, updated=%s, rev=%s, etag=%s WHERE id=%s AND owner=%s AND rev=%s "
                        f"AND deleted_at IS NULL AND archived_at IS NULL RETURNING {_ROW}",
                        (f["title"], f["content"], f["category"], f["favorite"], f["modified"],
                         f["updated"], f["rev"], f["etag"], nid, owner, expected_rev))
            r = cur.fetchone()
            return _row(r) if r else None
        return self._run(run)

    def live(self, owner: str) -> List[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {_ROW} FROM brain_notes WHERE owner=%s AND deleted_at IS NULL "
                        "AND archived_at IS NULL ORDER BY id", (owner,))
            return [_row(r) for r in cur.fetchall()]
        return self._run(run)

    def trashed(self, owner: str) -> List[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {_ROW} FROM brain_notes WHERE owner=%s AND deleted_at IS NOT NULL "
                        "AND archived_at IS NULL ORDER BY id", (owner,))
            return [_row(r) for r in cur.fetchall()]
        return self._run(run)

    _SETTABLE = ("deleted_at", "updated", "archived_at", "migrated_to", "content", "etag", "rev", "import_rev")

    def set_fields(self, owner: str, nid: int, f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        keys = [k for k in f if k in self._SETTABLE]
        if not keys:
            return self.get(owner, nid)

        def run(cur):
            sets = ", ".join(f"{k}=%s" for k in keys)
            cur.execute(f"UPDATE brain_notes SET {sets} WHERE id=%s AND owner=%s RETURNING {_ROW}",
                        [f[k] for k in keys] + [nid, owner])
            r = cur.fetchone()
            return _row(r) if r else None
        return self._run(run)

    def purge(self, owner: str, nid: int) -> bool:
        def run(cur):
            cur.execute("DELETE FROM brain_notes WHERE id=%s AND owner=%s", (nid, owner))
            return cur.rowcount > 0
        return self._run(run)

    def find_source(self, owner: str, ref: str) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute(f"SELECT {_ROW} FROM brain_notes WHERE owner=%s AND source_ref=%s", (owner, ref))
            r = cur.fetchone()
            return _row(r) if r else None
        return self._run(run)

    def count(self, owner: str) -> int:
        def run(cur):
            cur.execute("SELECT count(*) FROM brain_notes WHERE owner=%s AND archived_at IS NULL", (owner,))
            return int(cur.fetchone()[0])
        return self._run(run)

    def att_put(self, nid: int, name: str, mime: str, data: bytes, now: int) -> bool:
        def run(cur):
            cur.execute("INSERT INTO brain_note_files (note_id, name, mime, size, data, created) "
                        "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (note_id, name) DO NOTHING",
                        (nid, name, mime, len(data), bytes(data), now))
            return cur.rowcount > 0
        return self._run(run)

    def att_get(self, nid: int, name: str) -> Optional[Tuple[str, bytes]]:
        def run(cur):
            cur.execute("SELECT mime, data FROM brain_note_files WHERE note_id=%s AND name=%s", (nid, name))
            r = cur.fetchone()
            return (r[0], bytes(r[1])) if r else None
        return self._run(run)

    def att_list(self, nid: int) -> List[Dict[str, Any]]:
        def run(cur):
            cur.execute("SELECT name, mime, size FROM brain_note_files WHERE note_id=%s ORDER BY name", (nid,))
            return [{"name": r[0], "mime": r[1], "size": int(r[2])} for r in cur.fetchall()]
        return self._run(run)

    def att_usage(self, owner: str) -> int:
        def run(cur):
            cur.execute("SELECT COALESCE(sum(f.size), 0) FROM brain_note_files f "
                        "JOIN brain_notes n ON n.id = f.note_id WHERE n.owner=%s AND n.archived_at IS NULL", (owner,))
            return int(cur.fetchone()[0])
        return self._run(run)

    def choice_get(self, user: str) -> Optional[Dict[str, Any]]:
        def run(cur):
            cur.execute("SELECT backend, since FROM brain_notes_backend WHERE user_id=%s", (user,))
            r = cur.fetchone()
            return {"backend": r[0], "since": int(r[1])} if r else None
        return self._run(run)

    def choice_switch_if_empty(self, user: str, to: str, now: int) -> bool:
        def run(cur):
            cur.execute("UPDATE brain_notes_backend SET backend=%s, since=%s WHERE user_id=%s AND backend <> %s "
                        "AND NOT EXISTS (SELECT 1 FROM brain_notes WHERE owner=%s)", (to, now, user, to, user))
            return cur.rowcount > 0
        return self._run(run)

    def choice_set(self, user: str, backend: str, now: int, *, only_if_absent: bool) -> Dict[str, Any]:
        def run(cur):
            if only_if_absent:
                cur.execute("INSERT INTO brain_notes_backend (user_id, backend, since) VALUES (%s,%s,%s) "
                            "ON CONFLICT (user_id) DO NOTHING", (user, backend, now))
            else:
                cur.execute("INSERT INTO brain_notes_backend (user_id, backend, since) VALUES (%s,%s,%s) "
                            "ON CONFLICT (user_id) DO UPDATE SET backend=EXCLUDED.backend, since=EXCLUDED.since",
                            (user, backend, now))
            cur.execute("SELECT backend, since FROM brain_notes_backend WHERE user_id=%s", (user,))
            r = cur.fetchone()
            return {"backend": r[0], "since": int(r[1])}
        return self._run(run)


# ── the service: what the routes call ───────────────────────────────────────

class NoteService:
    def __init__(self, store, clock: Optional[Callable[[], int]] = None):
        self.store = store
        self.clock = clock or (lambda: int(time.time()))

    # -- helpers
    def _live(self, owner: str, note_id: str) -> Dict[str, Any]:
        if not note_id.isdigit() or len(note_id) > 18:
            raise NoteError(404, "notes.not_found", "note not found")
        row = self.store.get(owner, int(note_id))
        if row is None or row["deleted_at"]:
            raise NoteError(404, "notes.not_found", "note not found")
        return row

    @staticmethod
    def _list_etag(rows: List[Dict[str, Any]]) -> str:
        return '"' + hashlib.md5("".join(sorted(f"{r['id']}:{r['etag']}" for r in rows)).encode()
                                 ).hexdigest() + '"'

    # -- notes
    def list(self, owner: str, prune_before: int = 0, category: Optional[str] = None,
             exclude: str = "", if_none_match: str = "") -> Optional[Dict[str, Any]]:
        """None = 304."""
        rows = self.store.live(owner)
        etag = self._list_etag(rows)
        if if_none_match and _same_etag(if_none_match, etag):
            return None
        drop = {f for f in (exclude or "").split(",") if f in FIELDS and f != "id"}
        out = []
        for r in rows:
            if category is not None and r["category"] != category:
                continue
            if prune_before and r["modified"] < prune_before and r["updated"] < prune_before:
                out.append({"id": int(r["id"])})
            else:
                out.append({k: v for k, v in public(r).items() if k not in drop})
        return {"notes": out, "last_modified": self.clock(), "etag": etag}

    def categories(self, owner: str) -> Dict[str, Any]:
        counts: Dict[str, int] = {}
        for r in self.store.live(owner):
            counts[r["category"]] = counts.get(r["category"], 0) + 1
        return {"categories": [{"name": k, "count": v} for k, v in
                               sorted(counts.items(), key=lambda kv: (kv[0].casefold(), kv[0]))]}

    def get(self, owner: str, note_id: str) -> Dict[str, Any]:
        return public(self._live(owner, note_id))

    def create(self, owner: str, payload: Dict[str, Any], source_ref: Optional[str] = None) -> Dict[str, Any]:
        f = clean(payload, create=True)
        if self.store.count(owner) >= max_notes():
            raise NoteError(507, "notes.storage_full", "too many notes")
        now = self.clock()
        row = {"title": f.get("title") or derive_title(f["content"]), "content": f["content"],
               "category": f.get("category", ""), "favorite": f.get("favorite", False),
               "modified": f.get("modified", now), "updated": now, "rev": 1, "source_ref": source_ref}
        row["etag"] = _etag(row)
        return public(self.store.insert(owner, row))

    def update(self, owner: str, note_id: str, payload: Dict[str, Any], if_match: str = "") -> Dict[str, Any]:
        f = clean(payload, create=False)
        cur = self._live(owner, note_id)
        if if_match and not _same_etag(if_match, cur["etag"]):
            raise NoteError(412, "notes.conflict", "the note changed on the server meanwhile",
                            {"note": public(cur)})
        now = self.clock()
        new = dict(cur)
        for k in ("content", "category", "favorite"):
            if k in f:
                new[k] = f[k]
        if "title" in f:
            new["title"] = f["title"]
        elif "content" in f:
            new["title"] = derive_title(f["content"])
        new["modified"] = f.get("modified") or max(now, cur["modified"] + 1)
        new["updated"] = now
        new["rev"] = cur["rev"] + 1
        new["etag"] = _etag(new)
        row = self.store.update(owner, int(cur["id"]), cur["rev"], new)
        if row is None:                                     # lost a race: someone else saved first
            now_cur = self.store.get(owner, int(cur["id"]))
            raise NoteError(412, "notes.conflict", "the note changed on the server meanwhile",
                            {"note": public(now_cur) if now_cur else None})
        return public(row)

    def delete(self, owner: str, note_id: str) -> None:
        cur = self._live(owner, note_id)
        self.store.set_fields(owner, int(cur["id"]), {"deleted_at": self.clock()})

    # -- trash
    def _item(self, owner: str, item: str, days: int) -> Dict[str, Any]:
        m = _TRASH_ITEM.match(item or "")
        if not m:
            raise NoteError(404, "notes.not_found", "not in the trash")
        row = self.store.get(owner, int(m.group(1)))
        if row is None or not row["deleted_at"] or int(row["deleted_at"]) != int(m.group(2)):
            raise NoteError(404, "notes.not_found", "not in the trash")
        return row

    def trash(self, owner: str, days: int) -> Dict[str, Any]:
        now, items = self.clock(), []
        for r in self.store.trashed(owner):
            d = int(r["deleted_at"])
            if d + days * 86400 < now:
                self.store.purge(owner, int(r["id"]))        # past the retention: gone for good
                continue
            items.append({"id": f"{r['id']}.d{d}", "title": r["title"], "category": r["category"],
                          "deleted_at": d, "purge_after": d + days * 86400,
                          "size": len(r["content"].encode("utf-8"))})
        items.sort(key=lambda n: (-n["deleted_at"], n["id"]))
        return {"available": True, "retention_days": days, "items": items}

    def restore(self, owner: str, item: str, days: int) -> Dict[str, Any]:
        row = self._item(owner, item, days)
        # `updated` moves: a phone that pruned the note out of its list gets it in full
        self.store.set_fields(owner, int(row["id"]), {"deleted_at": None, "updated": self.clock()})
        return {"restored": item, "title": row["title"], "category": row["category"]}

    def purge_item(self, owner: str, item: str, days: int) -> Dict[str, Any]:
        row = self._item(owner, item, days)
        self.store.purge(owner, int(row["id"]))
        return {"purged": item}

    def empty_trash(self, owner: str) -> Dict[str, Any]:
        n = 0
        for r in self.store.trashed(owner):
            if self.store.purge(owner, int(r["id"])):
                n += 1
        return {"purged": n}

    # -- attachments
    def _store_file(self, owner: str, row: Dict[str, Any], name_fn, mime: str, data: bytes) -> str:
        if self.store.att_usage(owner) + len(data) > quota_bytes():
            raise NoteError(507, "notes.storage_full", "the notes storage quota is full")
        for _ in range(5):
            name = name_fn()
            if self.store.att_put(int(row["id"]), name, mime, data, self.clock()):
                return name
        raise NoteError(409, "notes.name_taken", "could not find a free name")

    def add_image(self, owner: str, note_id: str, declared: str, data: bytes) -> Dict[str, Any]:
        declared = (declared or "").split(";")[0].strip().lower()
        ext = IMAGE_TYPES.get(declared)
        if ext is None:
            raise NoteError(415, "notes.image_type", "only JPEG, PNG, WebP, GIF or HEIC images")
        if not data:
            raise NoteError(422, "notes.image_empty", "empty image")
        if len(data) > IMAGE_MAX_BYTES:
            raise NoteError(413, "notes.image_too_large", "image over 10 MB")
        row = self._live(owner, note_id)
        if sniff_image(data) != declared:                    # the bytes decide, not the header
            raise NoteError(415, "notes.image_type", "the file is not the image it says it is")
        name = self._store_file(owner, row, lambda: f"{uuid.uuid4().hex[:16]}.{ext}", declared, data)
        path = f".attachments.{int(row['id'])}/{name}"
        return {"path": path, "markdown": f"![]({path})"}

    def save_drawing(self, owner: str, note_id: str, png: bytes, ink: bytes) -> Dict[str, Any]:
        if not png.startswith(_PNG_MAGIC):
            raise NoteError(422, "notes.image_empty", "not a PNG")
        if len(png) > IMAGE_MAX_BYTES:
            raise NoteError(413, "notes.image_too_large", "image over 10 MB")
        if len(ink) > INK_MAX_BYTES:
            raise NoteError(413, "notes.ink_too_large", "ink over 2 MB")
        ink_doc(ink)
        row = self._live(owner, note_id)
        nid = int(row["id"])
        if self.store.att_usage(owner) + len(png) + len(ink) > quota_bytes():
            raise NoteError(507, "notes.storage_full", "the notes storage quota is full")
        for _ in range(5):
            stem = f"drawing-{uuid.uuid4().hex[:16]}"
            # the strokes first: a PNG that exists always has them
            if not self.store.att_put(nid, f"{stem}.ink.json", "application/json", ink, self.clock()):
                continue
            if not self.store.att_put(nid, f"{stem}.png", "image/png", png, self.clock()):
                continue
            path = f".attachments.{nid}/{stem}.png"
            return {"path": path, "ink_path": f".attachments.{nid}/{stem}.ink.json",
                    "markdown": f"![drawing]({path})"}
        raise NoteError(409, "notes.name_taken", "could not find a free name for the drawing")

    def _file(self, owner: str, note_id: str, name: str) -> Tuple[str, bytes]:
        row = self._live(owner, note_id)
        if not _ATTACH_NAME.match(name or "") or name in (".", ".."):
            raise NoteError(404, "notes.not_found", "attachment not found")
        f = self.store.att_get(int(row["id"]), name)
        if f is None:
            raise NoteError(404, "notes.not_found", "attachment not found")
        return f

    def get_image(self, owner: str, note_id: str, name: str) -> Tuple[str, bytes]:
        mime, data = self._file(owner, note_id, name)
        if mime not in IMAGE_TYPES:
            raise NoteError(415, "notes.image_type", "not an image")
        return mime, data

    def get_drawing(self, owner: str, note_id: str, name: str) -> bytes:
        if not _DRAWING_NAME.match(name or "") or not name.endswith(".ink.json"):
            raise NoteError(404, "notes.not_found", "drawing not found")
        return self._file(owner, note_id, name)[1]

    def attachments(self, owner: str, note_id: str) -> Dict[str, Any]:
        return {"files": self.store.att_list(int(self._live(owner, note_id)["id"]))}

    # -- RAG feed and migration
    def feed(self, owner: str) -> Dict[str, Any]:
        out = []
        for r in self.store.live(owner):
            segs = [s.casefold() for s in r["category"].split("/")]
            if FEED_EXCLUDED in segs:
                continue
            out.append({"id": int(r["id"]), "title": r["title"], "category": r["category"],
                        "content": r["content"], "modified": int(r["modified"]),
                        "source_ref": r.get("source_ref") or "",
                        # a copy of a Nextcloud note is changed once somebody edits it here
                        "edited": r.get("import_rev") is None or r["rev"] > r["import_rev"]})
        return {"notes": out}

    def import_note(self, owner: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Idempotent by `source_ref` (the id on the other side): a second call returns the same note."""
        ref = str(payload.get("source_ref") or "").strip()
        if not re.fullmatch(r"[a-z]{2,20}:[A-Za-z0-9._-]{1,120}", ref):
            raise NoteError(422, "notes.invalid", "source_ref must look like nextcloud:<id>")
        have = self.store.find_source(owner, ref)
        if have is not None and have["archived_at"]:
            # it went to Nextcloud and the Nextcloud note is being copied back: the same
            # note comes back (the source ref is unique), with the text Nextcloud has now
            self.store.set_fields(owner, int(have["id"]), {"archived_at": None, "migrated_to": None,
                                                           "import_rev": None, "updated": self.clock()})
            note = self.rewrite_content(owner, str(have["id"]), clean(payload, create=True)["content"])
            return {"created": False, "revived": True, "note": note}
        if have is not None:
            return {"created": False, "note": public(have)}
        return {"created": True, "note": self.create(owner, payload, source_ref=ref)}

    def mark_imported(self, owner: str, note_id: str) -> Dict[str, Any]:
        """The import of this note is complete: later edits are the person's own (see `feed`)."""
        row = self._live(owner, note_id)
        self.store.set_fields(owner, int(row["id"]), {"import_rev": row["rev"]})
        return {"id": int(row["id"]), "import_rev": row["rev"]}

    def import_file(self, owner: str, note_id: str, name: str, mime: str, data: bytes) -> Dict[str, Any]:
        """A file that came with an imported note, under its own name (no overwrite: False = already there)."""
        row = self._live(owner, note_id)
        if not (_ATTACH_NAME.match(name or "")):
            raise NoteError(422, "notes.invalid", "bad file name")
        if len(data) > IMAGE_MAX_BYTES:
            raise NoteError(413, "notes.image_too_large", "file over 10 MB")
        if name.endswith(".ink.json"):
            ink_doc(data)
            mime = "application/json"
        else:
            mime = sniff_image(data) or ""
            if mime not in IMAGE_TYPES:
                raise NoteError(415, "notes.image_type", "not an image")
        if self.store.att_usage(owner) + len(data) > quota_bytes():
            raise NoteError(507, "notes.storage_full", "the notes storage quota is full")
        return {"created": bool(self.store.att_put(int(row["id"]), name, mime, data, self.clock()))}

    def rewrite_content(self, owner: str, note_id: str, content: str) -> Dict[str, Any]:
        """Replace the text without touching the version window (used after an import
        rewrote `.attachments.<old>/` to the new id)."""
        row = self._live(owner, note_id)
        if not isinstance(content, str) or len(content) > CONTENT_MAX:
            raise NoteError(422, "notes.invalid", "content must be a string up to 1,000,000 characters")
        if content == row["content"]:
            return public(row)
        new = {**row, "content": content, "rev": row["rev"] + 1}
        new["etag"] = _etag(new)
        out = self.store.update(owner, int(row["id"]), row["rev"],
                                {**new, "updated": self.clock()})
        return public(out or row)

    def migrate_mark(self, owner: str, note_id: str, *, target: Optional[str], archive: bool) -> Dict[str, Any]:
        """Leaving for Nextcloud: remember the target id first (`archive: false`), archive once everything
        arrived. Archived notes drop out of the list, the trash, the feed and the counts, and are kept."""
        row = self._live(owner, note_id)
        f: Dict[str, Any] = {"migrated_to": target}
        if archive:
            f["archived_at"] = self.clock()
        self.store.set_fields(owner, int(row["id"]), f)
        return {"id": int(row["id"]), "migrated_to": target, "archived": archive}

    def migration_state(self, owner: str) -> Dict[str, Any]:
        return {"notes": [{"id": int(r["id"]), "migrated_to": r.get("migrated_to"),
                           "source_ref": r.get("source_ref") or "",
                           "edited": r.get("import_rev") is None or r["rev"] > r["import_rev"]}
                          for r in self.store.live(owner)]}


def ink_doc(raw: bytes) -> Dict[str, Any]:
    try:
        d = json.loads(raw)
    except ValueError:
        raise NoteError(422, "notes.ink_invalid", "ink must be JSON")
    if not isinstance(d, dict) or d.get("format") != INK_FORMAT or not isinstance(d.get("version"), int) \
            or not isinstance(d.get("strokes"), list):
        raise NoteError(422, "notes.ink_invalid", "ink must be an eri-ink document")
    return d


# ── routes ──────────────────────────────────────────────────────────────────

def _err(e: NoteError) -> JSONResponse:
    return JSONResponse({"error": {"code": e.code, "message": e.message}, **e.extra}, status_code=e.status)


def _b64(d: Dict[str, Any], key: str) -> bytes:
    try:
        return base64.b64decode(str(d.get(key) or ""), validate=True)
    except (binascii.Error, ValueError):
        raise NoteError(422, "notes.invalid", f"{key} must be base64")


async def _json(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    if len(raw) > BODY_MAX:
        raise NoteError(413, "notes.too_large", "request too large")
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        raise NoteError(422, "notes.invalid", "body must be JSON")
    if not isinstance(d, dict):
        raise NoteError(422, "notes.invalid", "body must be a JSON object")
    return d


def make_router(*, get_service: Callable[[], NoteService], require_service,
                is_personal: Callable[[str], bool]) -> APIRouter:
    """`/v1/internal/notes/*`. `require_service` is the dependency that lets only a
    service credential through; `is_personal(user_id)` says whether that registry
    user may have notes (a human, not a shared group or an agent)."""
    router = APIRouter(prefix="/v1/internal/notes", dependencies=[Depends(require_service)])
    user_re = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")

    def is_space_scope(u: str) -> bool:
        from brain_core.scopes import spaces as _spaces      # the one place that knows the shape
        return _spaces.is_work_scope_id(u)

    def owner_of(user_id: str, *, allow_other: bool = False) -> str:
        u = (user_id or "").strip().lower()
        if not user_re.match(u):
            raise NoteError(422, "notes.invalid", "user_id is required")
        if not allow_other and not is_personal(u) and not is_space_scope(u):
            raise NoteError(403, "notes.personal_only", "notes are personal: this profile cannot have them")
        return u

    def guarded(fn):
        import functools

        @functools.wraps(fn)
        async def wrap(*a, **kw):
            try:
                return await fn(*a, **kw)
            except NoteError as e:
                return _err(e)
            except Exception as e:  # noqa: BLE001
                if getattr(e, "pgcode", None) == "42P01":      # UndefinedTable: 0014 did not apply (yet)
                    # nobody was ever recorded here: callers read 404 as «no notes store»
                    # and keep Nextcloud people on Nextcloud (brain-assist, eri-brain-ingest)
                    return _err(NoteError(404, "notes.unavailable", "the notes store is not set up yet"))
                raise
        return wrap

    @router.get("/choice")
    @guarded
    async def choice_get(user_id: str = Query(...)):
        u = owner_of(user_id, allow_other=True)
        svc = get_service()
        c = svc.store.choice_get(u)
        return {"user_id": u, "personal": bool(is_personal(u)), "space": is_space_scope(u), "backend": c["backend"] if c else None,
                "since": c["since"] if c else None, "count": svc.store.count(u)}

    @router.put("/choice")
    @guarded
    async def choice_put(request: Request, user_id: str = Query(...)):
        u, d = owner_of(user_id), await _json(request)
        backend = d.get("backend")
        if backend not in ("internal", "nextcloud", "files"):
            raise NoteError(422, "notes.invalid", "backend must be internal, nextcloud or files")
        svc = get_service()
        if d.get("if_empty"):
            # a person who opened ERI Note before linking Nextcloud and has written nothing: follow the connector
            svc.store.choice_switch_if_empty(u, backend, svc.clock())
            c = svc.store.choice_get(u) or {"backend": None, "since": None}
            return {"user_id": u, "backend": c["backend"], "since": c["since"]}
        have = svc.store.choice_get(u)
        if have and have["backend"] != backend and not d.get("force"):
            raise NoteError(409, "notes.backend_fixed",
                            f"this person's notes are in the {have['backend']} store; "
                            "switching goes through the migration")
        c = svc.store.choice_set(u, backend, svc.clock(), only_if_absent=not d.get("force"))
        return {"user_id": u, "backend": c["backend"], "since": c["since"]}

    @router.get("/feed")
    @guarded
    async def feed(user_id: str = Query(...)):
        u = owner_of(user_id, allow_other=True)
        return get_service().feed(u) if is_personal(u) else {"notes": []}

    @router.get("/categories")
    @guarded
    async def categories(user_id: str = Query(...)):
        return get_service().categories(owner_of(user_id))

    @router.get("/migration")
    @guarded
    async def migration(user_id: str = Query(...)):
        return get_service().migration_state(owner_of(user_id))

    @router.post("/import")
    @guarded
    async def import_note(request: Request, user_id: str = Query(...)):
        u, d = owner_of(user_id), await _json(request)
        out = get_service().import_note(u, d)
        return JSONResponse(out, status_code=201 if out["created"] else 200)

    @router.get("/trash")
    @guarded
    async def trash(user_id: str = Query(...), retention_days: int = Query(30, ge=1, le=3650)):
        return get_service().trash(owner_of(user_id), retention_days)

    @router.post("/trash/{item}/restore")
    @guarded
    async def restore(item: str, user_id: str = Query(...), retention_days: int = Query(30, ge=1, le=3650)):
        return get_service().restore(owner_of(user_id), item, retention_days)

    @router.delete("/trash/{item}")
    @guarded
    async def purge_item(item: str, user_id: str = Query(...), retention_days: int = Query(30, ge=1, le=3650)):
        return get_service().purge_item(owner_of(user_id), item, retention_days)

    @router.delete("/trash")
    @guarded
    async def empty_trash(user_id: str = Query(...)):
        return get_service().empty_trash(owner_of(user_id))

    @router.get("")
    @guarded
    async def list_notes(user_id: str = Query(...), prune_before: int = Query(0, ge=0),
                         category: Optional[str] = Query(None, max_length=CATEGORY_MAX),
                         exclude: str = Query("", max_length=100), if_none_match: str = Query("")):
        out = get_service().list(owner_of(user_id), prune_before, category, exclude, if_none_match)
        return Response(status_code=304) if out is None else out

    @router.post("", status_code=201)
    @guarded
    async def create(request: Request, user_id: str = Query(...)):
        return get_service().create(owner_of(user_id), await _json(request))

    @router.get("/{note_id}")
    @guarded
    async def get_note(note_id: str, user_id: str = Query(...)):
        return get_service().get(owner_of(user_id), note_id)

    @router.put("/{note_id}")
    @guarded
    async def update(note_id: str, request: Request, user_id: str = Query(...), if_match: str = Query("")):
        d = await _json(request)
        return get_service().update(owner_of(user_id), note_id, d,
                                    if_match or str(d.get("etag") or "").strip())

    @router.delete("/{note_id}", status_code=204)
    @guarded
    async def delete(note_id: str, user_id: str = Query(...)):
        get_service().delete(owner_of(user_id), note_id)
        return Response(status_code=204)

    @router.post("/{note_id}/attachments", status_code=201)
    @guarded
    async def add_image(note_id: str, request: Request, user_id: str = Query(...), mime: str = Query("")):
        raw = await request.body()
        return get_service().add_image(owner_of(user_id), note_id, mime, raw)

    @router.post("/{note_id}/drawings", status_code=201)
    @guarded
    async def drawing(note_id: str, request: Request, user_id: str = Query(...)):
        d = await _json(request)
        return get_service().save_drawing(owner_of(user_id), note_id, _b64(d, "png"), _b64(d, "ink"))

    @router.get("/{note_id}/attachment")
    @guarded
    async def get_image(note_id: str, user_id: str = Query(...), name: str = Query(..., max_length=200)):
        mime, data = get_service().get_image(owner_of(user_id), note_id, name)
        return Response(content=data, media_type=mime)

    @router.get("/{note_id}/drawing")
    @guarded
    async def get_drawing(note_id: str, user_id: str = Query(...), name: str = Query(..., max_length=200)):
        return Response(content=get_service().get_drawing(owner_of(user_id), note_id, name),
                        media_type="application/json")

    @router.get("/{note_id}/files")
    @guarded
    async def files(note_id: str, user_id: str = Query(...)):
        return get_service().attachments(owner_of(user_id), note_id)

    @router.get("/{note_id}/file")
    @guarded
    async def get_file(note_id: str, user_id: str = Query(...), name: str = Query(..., max_length=200)):
        mime, data = get_service()._file(owner_of(user_id), note_id, name)
        return Response(content=data, media_type=mime)

    @router.put("/{note_id}/file")
    @guarded
    async def put_file(note_id: str, request: Request, user_id: str = Query(...),
                       name: str = Query(..., max_length=200)):
        return get_service().import_file(owner_of(user_id), note_id, name, "", await request.body())

    @router.put("/{note_id}/content")
    @guarded
    async def put_content(note_id: str, request: Request, user_id: str = Query(...)):
        d = await _json(request)
        return get_service().rewrite_content(owner_of(user_id), note_id, d.get("content"))

    @router.post("/{note_id}/imported")
    @guarded
    async def imported(note_id: str, user_id: str = Query(...)):
        return get_service().mark_imported(owner_of(user_id), note_id)

    @router.post("/{note_id}/migrated")
    @guarded
    async def migrated(note_id: str, request: Request, user_id: str = Query(...)):
        d = await _json(request)
        return get_service().migrate_mark(owner_of(user_id), note_id,
                                          target=str(d.get("target") or "") or None,
                                          archive=bool(d.get("archive")))

    return router


# ── schema mirror of migration 0014 (`ensure_notes_tables`) ─────────────────

MIGRATION_VERSION = "0014_notes"
TABLES = ("brain_notes", "brain_note_files", "brain_notes_backend")


def migration_path():
    from pathlib import Path
    import brain_core
    return Path(brain_core.__file__).resolve().parent / "db" / "migrations" / f"{MIGRATION_VERSION}.sql"


_SCHEMA_PROBE = "SELECT " + " AND ".join(f"to_regclass('public.{t}') IS NOT NULL" for t in TABLES)


def ensure_notes_tables(get_pg_conn: Callable[[], Any], log=print) -> str:
    """Apply 0014 when the database does not have it yet (the §49.4 pattern: a
    read-only probe first; 0014 only creates tables)."""
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(_SCHEMA_PROBE)
            row = cur.fetchone()
        conn.rollback()
        if row and row[0]:
            return "present"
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
        log(f"notes: schema {MIGRATION_VERSION} applied")
        return "applied"
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()
