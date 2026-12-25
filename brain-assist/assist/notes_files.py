# SPDX-License-Identifier: MPL-2.0
"""The `files` notes provider (SPEC 1001, slice N1): a person's notes are plain Markdown files in their ERI Files space `notes`.

`/v1/notes/*` stays the contract (`notes.py`, `notes_internal.py` and `tests/test_notes_contract.py` run this provider like the other two).
This module answers what `notes_internal.call` would ask eri-brain-api, in the same JSON, but the notes live in ERI Files:

    <Category>/<Title>.md          a category is a folder; no category = `Inbox/`
    _attachments/<id>/<file>       pictures and drawings (a visible folder: editors do not resolve dot-folders)
    .eri-trash/<id>.md             a deleted note, waiting out the retention (front matter `deleted:`)
    .eri-notes.json                {"next_id": N}: ids are never handed out twice, even after a purge

A note file is the export format of `notes_markdown.py` (front matter `title`, `modified`, `favorite`, `category`, `eri_id`, plus `updated`), so
an editor can open the space. `eri_id` IS the id the apps already know: it is kept, and a migration never renumbers.

How the hazards of SPEC 1001.3 are met:

- the server (this module, as the PERSON, with a short-lived Files session) is the only writer; an edit made elsewhere is a Files commit;
- the list comes from an INDEX (`Index`), never from a live directory walk, and the index advances only when the Files `changes` feed says something
  happened (or after `MAX_AGE_S`); a full rescan reads again only the files whose etag moved;
- a rescan that would drop more than `ERI_NOTES_STALE_MAX_RATIO` of the notes (and more than `ERI_NOTES_STALE_MAX_COUNT`), or that met an unlistable
  folder, is NOT applied: the list fails (the provider answers 503, the route says 502 `notes.provider_error`), never an emptied list (a phone would delete its notes);
- a save names the version it read (`If-Match` on the Files commit): a lost race is the contract's 412 with the current note;
- the record `files` is never written on first use, only by `assist.notes_migrate --to files`.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import contextvars
import hashlib
import json
import os
import posixpath
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx

from . import http, notes_markdown as md, share_eri
from .auth import Principal

CONTENT_MAX = 1_000_000
TITLE_MAX = 200
CATEGORY_MAX = 300
IMAGE_MAX_BYTES = 10 * 1024 * 1024
INK_MAX_BYTES = 2 * 1024 * 1024
FIELDS = ("id", "etag", "readonly", "title", "category", "content", "favorite", "modified")
IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "image/heic": "heic"}
EXT_MIME = {v: k for k, v in IMAGE_TYPES.items()} | {"jpeg": "image/jpeg", "json": "application/json"}
INK_FORMAT = "eri-ink"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"}
_ATTACH_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_TRASH_ITEM = re.compile(r"^([0-9]{1,18})\.d([0-9]{1,12})$")
_DRAWING_NAME = re.compile(r"^drawing-[0-9a-f]{16}\.(png|ink\.json)$")
INBOX = "Inbox"
TRASH_DIR = ".eri-trash"
STATE_FILE = ".eri-notes.json"
ATTACH_DIR = md.ATTACH_DIR
MAX_AGE_S = 60.0


class NoteError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


class FilesErr(Exception):
    """The Files server's refusal, as a code (`precondition`, `exists`, `parent_missing`, `not_found`, ...). Never carries a name."""

    def __init__(self, status: int, code: str):
        super().__init__(f"{status} {code}")
        self.status, self.code = status, code


clock = lambda: int(time.time())  # noqa: E731 - replaced by the tests


def space_name_for(user: str) -> List[str]:
    """Candidate names of the person's notes space, best first. `NOTES_FILES_SPACES=alice=notes-alice,bob=bob-notes` overrides."""
    for part in (os.getenv("NOTES_FILES_SPACES") or "").split(","):
        k, _, v = part.partition("=")
        if k.strip().lower() == user and v.strip():
            return [v.strip()]
    return ["notes", f"notes-{user}", f"{user}-notes"]


def files_url() -> str:
    return (os.getenv("NOTES_FILES_URL") or "").strip().rstrip("/") or share_eri.files_url()


def configured() -> bool:
    return files_url().startswith(("http://", "https://"))


def stale_limits() -> Tuple[float, int]:
    try:
        ratio = float(os.getenv("ERI_NOTES_STALE_MAX_RATIO", "") or 0.2)
    except ValueError:
        ratio = 0.2
    try:
        count = int(os.getenv("ERI_NOTES_STALE_MAX_COUNT", "") or 3)
    except ValueError:
        count = 3
    return ratio, count


# ── the Files API, as this provider needs it ──────────────────────────────────────────────

class FilesIO:
    """One person's calls to their notes space. Paths are lists of names below the space root."""

    def __init__(self, user: str, token: str, base: Optional[str] = None):
        self.user, self.token, self.base = user, token, (base or files_url()).rstrip("/")
        self.space: str = ""
        self.root: str = ""

    async def req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            extra = kw.pop("headers", None) or {}
            r = await http.client().request(method, self.base + path, timeout=kw.pop("timeout", 60.0),
                                            headers={**extra, "Authorization": f"Bearer {self.token}"}, **kw)
        except httpx.TimeoutException:
            raise NoteError(504, "notes.timeout", "the notes space did not answer in time") from None
        except httpx.HTTPError as e:
            raise NoteError(502, "notes.provider_error", f"the notes space is unreachable ({type(e).__name__})") from None
        return r

    @staticmethod
    def _code(r: httpx.Response) -> str:
        try:
            return str(((r.json() or {}).get("error") or {}).get("code") or "")
        except (ValueError, AttributeError):
            return ""

    def _ok(self, r: httpx.Response) -> httpx.Response:
        if r.status_code < 300:
            return r
        code = self._code(r)
        if r.status_code == 412:
            raise FilesErr(412, "precondition")
        if r.status_code in (401, 403):
            raise NoteError(502, "notes.provider_error", "the notes space refused this person's session")
        if r.status_code == 404:
            raise FilesErr(404, code or "not_found")
        if r.status_code == 409:
            raise FilesErr(409, code or "conflict")
        if r.status_code == 410:
            raise FilesErr(410, "resync")
        if r.status_code == 507:
            raise NoteError(507, "notes.storage_full", "the notes storage quota is full")
        raise NoteError(502, "notes.provider_error", f"the notes space answered HTTP {r.status_code}")

    async def open(self) -> "FilesIO":
        r = self._ok(await self.req("GET", "/v1/files/spaces"))
        spaces = [s for s in (r.json().get("spaces") or []) if isinstance(s, dict)]
        for name in space_name_for(self.user):
            sp = next((s for s in spaces if s.get("name") == name and s.get("scope") == self.user and s.get("root")), None)
            if sp is not None:
                self.space, self.root = str(sp["name"]), str(sp["root"])
                return self
        raise NoteError(503, "notes.not_configured", "this person has no notes space in ERI Files")

    def _rel(self, parts: List[str]) -> str:
        return "/".join(parts)

    async def children(self, parent: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        after: Optional[str] = None
        for _ in range(200):
            q: Dict[str, Any] = {"limit": 500, "parent": parent}
            if after:
                q["after"] = after
            page = self._ok(await self.req("GET", f"/v1/files/{self.space}/tree", params=q)).json()
            out.extend(x for x in page.get("items") or [] if isinstance(x, dict))
            after = page.get("next")
            if not after:
                return out
        raise NoteError(503, "notes.unavailable", "a folder of the notes space is too large to list")

    async def read(self, uid: str) -> bytes:
        return self._ok(await self.req("GET", f"/v1/files/{self.space}/items/{uid}/content")).content

    async def put(self, parts: List[str], data: bytes, *, if_match: str = "", create_only: bool = False) -> Dict[str, Any]:
        h = {"X-Op-Id": uuid.uuid4().hex, "Content-Type": "application/octet-stream"}
        if if_match:
            h["If-Match"] = if_match
        elif create_only:
            h["If-None-Match"] = "*"
        r = self._ok(await self.req("PUT", f"/v1/files/{self.space}/content", params={"path": self._rel(parts)}, content=data, headers=h))
        return r.json() if r.content else {}

    async def op(self, body: Dict[str, Any]) -> Dict[str, Any]:
        r = self._ok(await self.req("POST", f"/v1/files/{self.space}/ops", json={"ops": [{**body, "op_id": uuid.uuid4().hex}]}))
        res = (r.json().get("results") or [{}])[0]
        if not res.get("ok"):
            e = res.get("error") or {}
            st = int(res.get("status") or 500)
            if st == 404:
                raise FilesErr(404, "not_found")
            if st == 412:
                raise FilesErr(412, "precondition")
            if st == 409:
                raise FilesErr(409, str(e.get("code") or "conflict"))
            raise NoteError(502, "notes.provider_error", f"the notes space refused an operation (HTTP {st})")
        return res.get("item") or {}

    async def mkdirs(self, parts: List[str]) -> None:
        for i in range(1, len(parts) + 1):
            try:
                await self.op({"op": "mkdir", "path": self._rel(parts[:i])})
            except FilesErr as e:
                if e.code not in ("exists", "conflict", "name_taken", "not_a_directory_exists"):
                    raise

    async def move(self, src: List[str], dst: List[str]) -> Dict[str, Any]:
        await self.mkdirs(dst[:-1])
        return await self.op({"op": "move", "from": self._rel(src), "to": self._rel(dst)})

    async def delete(self, parts: List[str], dir_rev: Optional[int] = None) -> None:
        """A file, or (with the folder revision just read) a folder."""
        try:
            await self.op({"op": "delete", "path": self._rel(parts), **({"base_dir_rev": dir_rev} if dir_rev is not None else {})})
        except FilesErr as e:
            if e.code not in ("not_found",):
                raise

    async def cursor(self, since: str = "") -> Tuple[str, bool]:
        """(cursor now, anything happened since `since`). A 410 counts as «something happened»."""
        q: Dict[str, Any] = {"limit": 1}
        if since:
            q["cursor"] = since
        r = await self.req("GET", f"/v1/files/{self.space}/changes", params=q)
        if r.status_code == 410:
            j = r.json()
            return str(j.get("cursor") or ""), True
        j = self._ok(r).json()
        head = f"{j.get('epoch')}.{j.get('head')}"
        return head, bool(j.get("changes")) if since else True


# ── validation: the same rules as the other two stores ────────────────────────────────────

def sniff_image(data: bytes) -> Optional[str]:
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
        if not isinstance(c, str) or len(c) > CATEGORY_MAX or any(s in (".", "..") for s in c.split("/")) or any(ord(ch) < 32 for ch in c):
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
    for line in (content or "").splitlines():
        t = " ".join(line.lstrip("# \t").replace("/", "-").replace("\\", "-").split())
        if t:
            return t[:100]
    return "New note"


def ink_doc(raw: bytes) -> Dict[str, Any]:
    try:
        d = json.loads(raw)
    except ValueError:
        raise NoteError(422, "notes.ink_invalid", "ink must be JSON")
    if not isinstance(d, dict) or d.get("format") != INK_FORMAT or not isinstance(d.get("version"), int) or not isinstance(d.get("strokes"), list):
        raise NoteError(422, "notes.ink_invalid", "ink must be an eri-ink document")
    return d


def _quoted(e: str) -> str:
    e = (e or "").strip()
    if e.startswith("W/"):
        e = e[2:]
    return e.strip('"')


def _same_etag(a: str, b: str) -> bool:
    return bool(a) and bool(b) and _quoted(a) == _quoted(b)


# ── a note as a file ──────────────────────────────────────────────────────────────────────

def folder_parts(category: str) -> List[str]:
    f = md.folder_of(category or "")
    return [s for s in f.split("/") if s] or [INBOX]


def to_file_body(content: str, nid: int, folder: List[str]) -> str:
    up = "../" * len(folder)
    return content.replace(f".attachments.{nid}/", f"{up}{ATTACH_DIR}/{nid}/")


def from_file_body(body: str, nid: int) -> str:
    return re.sub(rf"(?:\.\./)*{re.escape(ATTACH_DIR)}/{nid}/", f".attachments.{nid}/", body)


def render(row: Dict[str, Any], deleted: Optional[int] = None) -> bytes:
    body = to_file_body(row["content"], int(row["id"]), folder_parts(row["category"]))
    text = md.render_note(row, body)
    extra = f"updated: {int(row['updated'])}\n" + (f"deleted: {int(deleted)}\n" if deleted else "")
    text = text.replace(f"eri_id: {int(row['id'])}\n---", f"eri_id: {int(row['id'])}\n{extra}---", 1)
    return text.encode("utf-8")


@dataclass
class Row:
    id: int
    uid: str
    path: List[str]
    etag: str
    title: str
    content: str
    category: str
    favorite: bool
    modified: int
    updated: int
    deleted_at: int = 0
    size: int = 0

    def public(self) -> Dict[str, Any]:
        return {"id": self.id, "etag": self.etag, "readonly": False, "title": self.title, "category": self.category,
                "content": self.content, "favorite": self.favorite, "modified": self.modified}

    def asdict(self) -> Dict[str, Any]:
        return {"id": self.id, "title": self.title, "content": self.content, "category": self.category,
                "favorite": self.favorite, "modified": self.modified, "updated": self.updated}


def parse_file(raw: bytes, path: List[str], item: Dict[str, Any]) -> Tuple[Optional[Row], Dict[str, Any]]:
    """(the row, its front matter). `row.id` is 0 when the file has no `eri_id`: it is not a note yet."""
    text = raw.decode("utf-8", "replace")
    front, body = md.parse_note(text)
    stem = path[-1][:-3] if path[-1].lower().endswith(".md") else path[-1]
    folder = [p for p in path[:-1]]
    cat = front.get("category")
    if not isinstance(cat, str):
        cat = "" if (not folder or folder == [INBOX] or folder[0] == TRASH_DIR) else "/".join(folder)
    nid = front.get("eri_id")
    mtime = int(item.get("mtime") or 0)
    modified = md._ts(front.get("modified")) or mtime or 0
    updated = md._ts(front.get("updated")) or max(modified, mtime)
    deleted = int(front.get("deleted") or 0) if isinstance(front.get("deleted"), int) else 0
    title = str(front.get("title") or "").strip() or stem
    nid_i = int(nid) if isinstance(nid, int) and not isinstance(nid, bool) and nid > 0 else 0
    row = Row(id=nid_i, uid=str(item.get("id") or ""), path=list(path), etag=str(item.get("etag") or ""), title=title,
              content=from_file_body(body, nid_i) if nid_i else body, category=cat,
              favorite=bool(front.get("favorite")), modified=modified, updated=updated, deleted_at=deleted,
              size=int(item.get("size") or len(raw)))
    return row, front


@dataclass
class Index:
    rows: Dict[int, Row] = field(default_factory=dict)
    cursor: str = ""
    at: float = 0.0
    next_id: int = 1
    cache: Dict[Tuple[str, str], Row] = field(default_factory=dict)       # (uid, etag) -> parsed
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    unlinked: List[Dict[str, Any]] = field(default_factory=list)          # .md files with no eri_id: {path, item}

    def live(self) -> List[Row]:
        return sorted((r for r in self.rows.values() if not r.deleted_at), key=lambda r: r.id)

    def trashed(self) -> List[Row]:
        return sorted((r for r in self.rows.values() if r.deleted_at), key=lambda r: r.id)


_INDEX: Dict[str, Index] = {}
_NOW: contextvars.ContextVar[Optional[Principal]] = contextvars.ContextVar("notes_files_principal", default=None)


def reset() -> None:
    _INDEX.clear()


def bind(p: Principal) -> None:
    """Called by the notes routes once `notes_backend.resolve` said `files`: the calls that follow, in this request, are answered here."""
    _NOW.set(p)


def bound(user: str) -> bool:
    p = _NOW.get()
    return p is not None and p.user_id == user


# ── the service ───────────────────────────────────────────────────────────────────────────

class Service:
    def __init__(self, user: str, io: FilesIO):
        self.user, self.io = user, io
        self.ix = _INDEX.setdefault(user, Index())

    # -- scan -------------------------------------------------------------------------
    async def _walk(self, parent: str, path: List[str], out: List[Tuple[List[str], Dict[str, Any]]]) -> None:
        for k in await self.io.children(parent):
            name = str(k.get("name") or "")
            if not name:
                continue
            if k.get("is_dir"):
                if name == ATTACH_DIR or (name.startswith(".") and name != TRASH_DIR):
                    continue
                await self._walk(str(k["id"]), path + [name], out)
            elif name.lower().endswith(".md") and (not name.startswith(".")):
                out.append((path + [name], k))
            elif name == STATE_FILE and not path:
                out.append((path + [name], k))

    async def scan(self) -> None:
        ix = self.ix
        cursor, _ = await self.io.cursor()
        found: List[Tuple[List[str], Dict[str, Any]]] = []
        await self._walk(self.io.root, [], found)
        rows: Dict[int, Row] = {}
        state_next = 1
        unlinked: List[Dict[str, Any]] = []
        for path, item in sorted(found, key=lambda t: "/".join(t[0]).casefold()):
            key = (str(item.get("id")), str(item.get("etag")))
            if path == [STATE_FILE]:
                try:
                    state_next = max(state_next, int(json.loads(await self.io.read(key[0])).get("next_id") or 1))
                except (ValueError, TypeError, AttributeError):
                    pass
                continue
            row = ix.cache.get(key)
            if row is None:
                raw = await self.io.read(key[0])
                row, _front = parse_file(raw, path, item)
                if not row.id:
                    unlinked.append({"path": path, "item": item, "size": len(raw),
                                     "hash": hashlib.sha256(raw).hexdigest()})
                    continue
                ix.cache[key] = row
            else:
                row = Row(**{**row.__dict__, "path": path})
            if path[0] == TRASH_DIR and not row.deleted_at:
                row.deleted_at = row.updated or clock()
            if path[0] != TRASH_DIR and row.deleted_at:
                row.deleted_at = 0
            if row.id in rows:                        # two files claim one id: the first keeps it, the second is reported as unlinked
                unlinked.append({"path": path, "item": item, "size": row.size, "hash": "", "duplicate_of": row.id})
                continue
            rows[row.id] = row
        if ix.rows:
            ratio, count = stale_limits()
            gone = [i for i, r in ix.rows.items() if not r.deleted_at and i not in rows]
            if len(gone) > count and len(gone) > ratio * max(1, len(ix.live())):
                raise NoteError(503, "notes.unavailable", "the notes space changed too much at once: not applied, ask the administrator")
        ix.rows, ix.cursor, ix.at, ix.unlinked = rows, cursor, time.monotonic(), unlinked
        ix.next_id = max(state_next, max(rows, default=0) + 1, ix.next_id)
        ix.cache = {k: v for k, v in ix.cache.items() if k[0] in {str(i.get("id")) for _p, i in found}}

    async def adopt_unlinked(self) -> None:
        """`ERI_NOTES_ADOPT_FILES=1`: a `.md` file with no `eri_id` (written by an editor, or copied in) gets the next id and is rewritten in place
        with its front matter, as SPEC 1001.3 says. Off by default: a space that already holds a copy of the old notes would turn it into
        duplicate notes. The migration adopts what it can match; this takes the rest, deliberately."""
        if os.getenv("ERI_NOTES_ADOPT_FILES", "").strip().lower() not in ("1", "true", "yes", "on") or not self.ix.unlinked:
            return
        left: List[Dict[str, Any]] = []
        for u in self.ix.unlinked:
            if u.get("duplicate_of") or u["path"][0] == TRASH_DIR:
                left.append(u)
                continue
            raw = await self.io.read(str(u["item"]["id"]))
            row, _front = parse_file(raw, list(u["path"]), u["item"])
            row.id = await self._alloc()
            row.content = from_file_body(row.content, row.id)
            if not row.updated:
                row.updated = clock()
            try:
                item = await self.io.put(row.path, render(row.asdict() | {"id": row.id}), if_match=row.etag)
            except FilesErr as e:
                if e.code != "precondition":
                    raise
                left.append(u)                                  # it changed meanwhile: the next scan sees it again
                continue
            row.etag = str(item.get("etag") or row.etag)
            self.ix.rows[row.id] = row
        self.ix.unlinked = left
        await self._touched()

    async def fresh(self) -> Index:
        ix = self.ix
        if not ix.at or time.monotonic() - ix.at > MAX_AGE_S:
            await self.scan()
        else:
            _cur, changed = await self.io.cursor(ix.cursor)
            if changed:
                await self.scan()
        await self.adopt_unlinked()
        return ix

    async def _touched(self) -> None:
        self.ix.cursor, _ = await self.io.cursor()
        self.ix.at = time.monotonic()

    # -- helpers ----------------------------------------------------------------------
    def _used_paths(self, skip: int = 0, unlinked: bool = True) -> set:
        """Names taken in the space: notes, and (unless `unlinked=False`) files that are not notes yet and must not be overwritten."""
        used = {"/".join(r.path).casefold() for r in self.ix.rows.values() if r.id != skip}
        if unlinked:
            used |= {"/".join(u["path"]).casefold() for u in self.ix.unlinked}
        return used

    def _target(self, row: Row, deleted: bool = False, unlinked: bool = True) -> List[str]:
        if deleted:
            return [TRASH_DIR, f"{row.id}.md"]
        stem = md.clean_filename(row.title, f"Note {row.id}")
        folder = folder_parts(row.category)
        used, n, path = self._used_paths(row.id, unlinked), 1, folder + [stem + ".md"]
        while "/".join(path).casefold() in used:             # a title that is taken gets -2, -3, ... and keeps its id
            n += 1
            path = folder + [f"{stem}-{n}.md"]
        return path

    async def _alloc(self) -> int:
        n = self.ix.next_id
        self.ix.next_id = n + 1
        await self.io.put([STATE_FILE], json.dumps({"next_id": n + 1}).encode())
        return n

    def _live(self, note_id: str) -> Row:
        if not note_id.isdigit() or len(note_id) > 18:
            raise NoteError(404, "notes.not_found", "note not found")
        r = self.ix.rows.get(int(note_id))
        if r is None or r.deleted_at:
            raise NoteError(404, "notes.not_found", "note not found")
        return r

    async def _write(self, row: Row, *, create: bool, deleted: Optional[int] = None) -> None:
        """Commit `row` to its file (new or in place, moving it when its title or category changed)."""
        want = self._target(row, bool(deleted))
        data = render(row.asdict() | {"id": row.id}, deleted)
        if create:
            await self.io.mkdirs(want[:-1])
            item = await self.io.put(want, data, create_only=True)
        else:
            etag = row.etag
            if want != row.path:
                await self.io.mkdirs(want[:-1])
                moved = await self.io.move(row.path, want)
                etag = str(moved.get("etag") or etag)
            try:
                item = await self.io.put(want, data, if_match=etag)
            except FilesErr as e:
                if e.code == "precondition":
                    raise NoteError(412, "notes.conflict", "the note changed on the server meanwhile") from None
                raise
        row.path, row.uid = want, str(item.get("id") or row.uid)
        row.etag, row.size = str(item.get("etag") or row.etag), len(data)
        self.ix.rows[row.id] = row
        await self._touched()

    # -- notes ------------------------------------------------------------------------
    @staticmethod
    def _list_etag(rows: List[Row]) -> str:
        return '"' + hashlib.md5("".join(sorted(f"{r.id}:{r.etag}" for r in rows)).encode()).hexdigest() + '"'

    async def list(self, prune_before: int = 0, category: Optional[str] = None, exclude: str = "", if_none_match: str = "") -> Optional[Dict[str, Any]]:
        ix = await self.fresh()
        rows = ix.live()
        etag = self._list_etag(rows)
        if if_none_match and _same_etag(if_none_match, etag):
            return None
        drop = {f for f in (exclude or "").split(",") if f in FIELDS and f != "id"}
        out = []
        for r in rows:
            if category is not None and r.category != category:
                continue
            if prune_before and r.modified < prune_before and r.updated < prune_before:
                out.append({"id": r.id})
            else:
                out.append({k: v for k, v in r.public().items() if k not in drop})
        return {"notes": out, "last_modified": clock(), "etag": etag}

    async def categories(self) -> Dict[str, Any]:
        counts: Dict[str, int] = {}
        for r in (await self.fresh()).live():
            counts[r.category] = counts.get(r.category, 0) + 1
        return {"categories": [{"name": k, "count": v} for k, v in sorted(counts.items(), key=lambda kv: (kv[0].casefold(), kv[0]))]}

    async def get(self, note_id: str) -> Dict[str, Any]:
        await self.fresh()
        return self._live(note_id).public()

    async def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        f = clean(payload, create=True)
        await self.fresh()
        if len(self.ix.live()) >= max_notes():
            raise NoteError(507, "notes.storage_full", "too many notes")
        now = clock()
        row = Row(id=await self._alloc(), uid="", path=[], etag="", title=f.get("title") or derive_title(f["content"]), content=f["content"],
                  category=f.get("category", ""), favorite=f.get("favorite", False), modified=f.get("modified", now), updated=now)
        await self._write(row, create=True)
        return row.public()

    async def update(self, note_id: str, payload: Dict[str, Any], if_match: str = "") -> Dict[str, Any]:
        f = clean(payload, create=False)
        await self.fresh()
        cur = self._live(note_id)
        if if_match and not _same_etag(if_match, cur.etag):
            raise NoteError(412, "notes.conflict", "the note changed on the server meanwhile", {"note": cur.public()})
        now = clock()
        new = Row(**cur.__dict__)
        for k in ("content", "category", "favorite"):
            if k in f:
                setattr(new, k, f[k])
        if "title" in f:
            new.title = f["title"]
        elif "content" in f:
            new.title = derive_title(f["content"])
        new.modified, new.updated = f.get("modified") or max(now, cur.modified + 1), now
        try:
            await self._write(new, create=False)
        except NoteError as e:
            if e.status == 412:
                await self.scan()
                latest = self.ix.rows.get(cur.id)
                raise NoteError(412, "notes.conflict", "the note changed on the server meanwhile",
                                {"note": latest.public() if latest else None}) from None
            raise
        return new.public()

    async def delete(self, note_id: str) -> None:
        await self.fresh()
        cur = self._live(note_id)
        now = clock()
        new = Row(**cur.__dict__)
        new.deleted_at = now
        await self._write(new, create=False, deleted=now)

    # -- trash ------------------------------------------------------------------------
    def _item(self, item: str) -> Row:
        m = _TRASH_ITEM.match(item or "")
        r = self.ix.rows.get(int(m.group(1))) if m else None
        if r is None or not r.deleted_at or r.deleted_at != int(m.group(2)):
            raise NoteError(404, "notes.not_found", "not in the trash")
        return r

    async def _drop(self, row: Row) -> None:
        await self.io.delete(row.path)
        try:
            root = next((k for k in await self.io.children(self.io.root) if k.get("is_dir") and k.get("name") == ATTACH_DIR), None)
            d = next((k for k in await self.io.children(str(root["id"])) if k.get("is_dir") and k.get("name") == str(row.id)), None) if root else None
            if d is not None:                      # a folder is deleted against the revision just read
                await self.io.delete([ATTACH_DIR, str(row.id)], int(d.get("dir_rev") or 0))
        except FilesErr:
            pass
        self.ix.rows.pop(row.id, None)
        await self._touched()

    async def trash(self, days: int) -> Dict[str, Any]:
        await self.fresh()
        now, items = clock(), []
        for r in self.ix.trashed():
            if r.deleted_at + days * 86400 < now:
                await self._drop(r)
                continue
            items.append({"id": f"{r.id}.d{r.deleted_at}", "title": r.title, "category": r.category, "deleted_at": r.deleted_at,
                          "purge_after": r.deleted_at + days * 86400, "size": len(r.content.encode("utf-8"))})
        items.sort(key=lambda n: (-n["deleted_at"], n["id"]))
        return {"available": True, "retention_days": days, "items": items}

    async def restore(self, item: str, days: int) -> Dict[str, Any]:
        await self.fresh()
        row = self._item(item)
        new = Row(**row.__dict__)
        new.deleted_at, new.updated = 0, clock()            # `updated` moves: a phone that pruned the note gets it in full
        await self._write(new, create=False)
        return {"restored": item, "title": row.title, "category": row.category}

    async def purge_item(self, item: str, days: int) -> Dict[str, Any]:
        await self.fresh()
        await self._drop(self._item(item))
        return {"purged": item}

    async def empty_trash(self) -> Dict[str, Any]:
        await self.fresh()
        n = 0
        for r in self.ix.trashed():
            await self._drop(r)
            n += 1
        return {"purged": n}

    # -- attachments ------------------------------------------------------------------
    async def _att_children(self, nid: int) -> List[Dict[str, Any]]:
        try:
            root = next((k for k in await self.io.children(self.io.root) if k.get("is_dir") and k.get("name") == ATTACH_DIR), None)
            if root is None:
                return []
            d = next((k for k in await self.io.children(str(root["id"])) if k.get("is_dir") and k.get("name") == str(nid)), None)
            return [k for k in await self.io.children(str(d["id"])) if not k.get("is_dir")] if d else []
        except FilesErr:
            return []

    async def _att_usage(self) -> int:
        total = 0
        root = next((k for k in await self.io.children(self.io.root) if k.get("is_dir") and k.get("name") == ATTACH_DIR), None)
        if root is None:
            return 0
        for d in await self.io.children(str(root["id"])):
            if d.get("is_dir"):
                total += sum(int(k.get("size") or 0) for k in await self.io.children(str(d["id"])) if not k.get("is_dir"))
        return total

    async def _put_att(self, row: Row, name: str, data: bytes) -> bool:
        await self.io.mkdirs([ATTACH_DIR, str(row.id)])
        try:
            await self.io.put([ATTACH_DIR, str(row.id), name], data, create_only=True)
        except FilesErr as e:
            if e.code in ("exists", "conflict", "name_taken", "precondition"):
                return False
            raise
        return True

    async def add_image(self, note_id: str, declared: str, data: bytes) -> Dict[str, Any]:
        declared = (declared or "").split(";")[0].strip().lower()
        ext = IMAGE_TYPES.get(declared)
        if ext is None:
            raise NoteError(415, "notes.image_type", "only JPEG, PNG, WebP, GIF or HEIC images")
        if not data:
            raise NoteError(422, "notes.image_empty", "empty image")
        if len(data) > IMAGE_MAX_BYTES:
            raise NoteError(413, "notes.image_too_large", "image over 10 MB")
        await self.fresh()
        row = self._live(note_id)
        if sniff_image(data) != declared:
            raise NoteError(415, "notes.image_type", "the file is not the image it says it is")
        if await self._att_usage() + len(data) > quota_bytes():
            raise NoteError(507, "notes.storage_full", "the notes storage quota is full")
        for _ in range(5):
            name = f"{uuid.uuid4().hex[:16]}.{ext}"
            if await self._put_att(row, name, data):
                path = f".attachments.{row.id}/{name}"
                return {"path": path, "markdown": f"![]({path})"}
        raise NoteError(409, "notes.name_taken", "could not find a free name")

    async def save_drawing(self, note_id: str, png: bytes, ink: bytes) -> Dict[str, Any]:
        if not png.startswith(_PNG_MAGIC):
            raise NoteError(422, "notes.image_empty", "not a PNG")
        if len(png) > IMAGE_MAX_BYTES:
            raise NoteError(413, "notes.image_too_large", "image over 10 MB")
        if len(ink) > INK_MAX_BYTES:
            raise NoteError(413, "notes.ink_too_large", "ink over 2 MB")
        ink_doc(ink)
        await self.fresh()
        row = self._live(note_id)
        if await self._att_usage() + len(png) + len(ink) > quota_bytes():
            raise NoteError(507, "notes.storage_full", "the notes storage quota is full")
        for _ in range(5):
            stem = f"drawing-{uuid.uuid4().hex[:16]}"
            if not await self._put_att(row, f"{stem}.ink.json", ink):       # the strokes first: a PNG that exists always has them
                continue
            if not await self._put_att(row, f"{stem}.png", png):
                continue
            path = f".attachments.{row.id}/{stem}.png"
            return {"path": path, "ink_path": f".attachments.{row.id}/{stem}.ink.json", "markdown": f"![drawing]({path})"}
        raise NoteError(409, "notes.name_taken", "could not find a free name for the drawing")

    async def _file(self, note_id: str, name: str) -> Tuple[str, bytes]:
        await self.fresh()
        row = self._live(note_id)
        if not _ATTACH_NAME.match(name or "") or name in (".", ".."):
            raise NoteError(404, "notes.not_found", "attachment not found")
        k = next((k for k in await self._att_children(row.id) if k.get("name") == name), None)
        if k is None:
            raise NoteError(404, "notes.not_found", "attachment not found")
        ext = name.rsplit(".", 1)[-1].lower()
        return EXT_MIME.get(ext, "application/octet-stream"), await self.io.read(str(k["id"]))

    async def get_image(self, note_id: str, name: str) -> Tuple[str, bytes]:
        mime, data = await self._file(note_id, name)
        if mime not in IMAGE_TYPES:
            raise NoteError(415, "notes.image_type", "not an image")
        return mime, data

    async def get_drawing(self, note_id: str, name: str) -> bytes:
        if not _DRAWING_NAME.match(name or "") or not name.endswith(".ink.json"):
            raise NoteError(404, "notes.not_found", "drawing not found")
        return (await self._file(note_id, name))[1]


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


# ── the same wire as eri-brain-api's /v1/internal/notes/* ─────────────────────────────────

def _err(e: NoteError) -> httpx.Response:
    return httpx.Response(e.status, json={"error": {"code": e.code, "message": e.message}, **e.extra})


def _b64(d: Dict[str, Any], key: str) -> bytes:
    try:
        return base64.b64decode(str(d.get(key) or ""), validate=True)
    except (binascii.Error, ValueError):
        raise NoteError(422, "notes.invalid", f"{key} must be base64")


async def open_service(p: Principal) -> Service:
    if not configured():
        raise NoteError(503, "notes.not_configured", "ERI Files is not set up on this server")
    try:
        token = share_eri.session_token(p)
    except share_eri.ShareError:
        raise NoteError(503, "notes.not_configured", "this profile cannot reach its notes space") from None
    return Service(p.user_id, await FilesIO(p.user_id, token).open())


async def handle(method: str, path: str, user: str, *, params: Optional[dict] = None, json: Any = None,
                 content: Optional[bytes] = None) -> httpx.Response:
    p = _NOW.get()
    params = params or {}
    try:
        svc = await open_service(p)
        async with svc.ix.lock:
            return await _dispatch(svc, method, path, params, json, content)
    except NoteError as e:
        return _err(e)
    except FilesErr as e:
        return _err(NoteError(502, "notes.provider_error", f"the notes space refused the request ({e.code})"))


async def _dispatch(svc: Service, method: str, path: str, q: Dict[str, Any], body: Any, raw: Optional[bytes]) -> httpx.Response:
    days = int(q.get("retention_days") or 30)
    parts = [s for s in path.split("/") if s]
    ok = lambda d, status=200: httpx.Response(status, json=d)  # noqa: E731
    if not parts:
        if method == "GET":
            out = await svc.list(int(q.get("prune_before") or 0), q.get("category"), str(q.get("exclude") or ""), str(q.get("if_none_match") or ""))
            return httpx.Response(304) if out is None else ok(out)
        if method == "POST":
            return ok(await svc.create(body or {}), 201)
    elif parts == ["categories"] and method == "GET":
        return ok(await svc.categories())
    elif parts[0] == "trash":
        if len(parts) == 1 and method == "GET":
            return ok(await svc.trash(days))
        if len(parts) == 1 and method == "DELETE":
            return ok(await svc.empty_trash())
        if len(parts) == 3 and parts[2] == "restore" and method == "POST":
            return ok(await svc.restore(parts[1], days))
        if len(parts) == 2 and method == "DELETE":
            return ok(await svc.purge_item(parts[1], days))
    elif len(parts) == 1:
        if method == "GET":
            return ok(await svc.get(parts[0]))
        if method == "PUT":
            b = body or {}
            return ok(await svc.update(parts[0], b, str(q.get("if_match") or "") or str(b.get("etag") or "").strip()))
        if method == "DELETE":
            await svc.delete(parts[0])
            return httpx.Response(204)
    elif len(parts) == 2:
        nid, what = parts
        if what == "attachments" and method == "POST":
            return ok(await svc.add_image(nid, str(q.get("mime") or ""), raw or b""), 201)
        if what == "drawings" and method == "POST":
            return ok(await svc.save_drawing(nid, _b64(body or {}, "png"), _b64(body or {}, "ink")), 201)
        if what == "attachment" and method == "GET":
            mime, data = await svc.get_image(nid, str(q.get("name") or ""))
            return httpx.Response(200, content=data, headers={"content-type": mime})
        if what == "drawing" and method == "GET":
            return httpx.Response(200, content=await svc.get_drawing(nid, str(q.get("name") or "")), headers={"content-type": "application/json"})
    raise NoteError(404, "notes.not_found", "not available on the files provider")
