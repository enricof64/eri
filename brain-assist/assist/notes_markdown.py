# SPDX-License-Identifier: MPL-2.0
"""Notes as Markdown: export, import and a one-way mirror (SPEC §784.2b).

ERI keeps no live «Markdown folder» backend: the notes contract says a note missing from
the list was deleted, so a folder that an editor, Syncthing or git also writes could make
every phone throw its notes away. What people need is not to be locked in, and that is
this module, on top of the internal store (§243):

- **export**: one `.zip` that is an Obsidian-compatible vault. One `.md` per note,
  folders = categories, a YAML front matter (`title`, `modified`, `favorite`, `category`,
  `eri_id`), images and drawings in `_attachments/<id>/` (a visible folder: Obsidian does
  not show or resolve dot-folders), links rewritten to relative paths;
- **import**: the same shape back, and any Obsidian / plain Markdown vault: front matter
  read leniently (a YAML subset, unknown keys ignored), `![](rel/path.png)` and
  `![[image.png]]` embeds found in the zip and carried over as attachments, folders become
  the category. Dry run by default. Idempotent: a note that was already imported from the
  same vault path is reported, not duplicated;
- **mirror** (`notes-mirror` job, OFF unless `NOTES_MIRROR_ROOTS` is set): the same vault
  written nightly into a folder an admin declared, for Obsidian / Git / Syncthing users to
  READ. ERI stays the source of truth: the mirror only overwrites files it wrote itself
  (tracked in `.eri-mirror.json`), never touches any other file, and refuses to delete
  when the list looks emptied by a failure.

Only the internal store is exported or imported here. A person whose notes are in
Nextcloud Notes already has them as Markdown files in their Notes folder; migrating to
ERI's store is `assist.notes_migrate`.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import posixpath
import re
import tempfile
import unicodedata
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse

from . import notes_backend, notes_internal as ni
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.notes-markdown")
router = APIRouter(prefix="/v1/notes")

FORMAT = "eri-notes-md"
MANIFEST = ".eri-export.json"
ATTACH_DIR = "_attachments"
MAX_MEMBERS = 20_000
MAX_NOTE_BYTES = 2_000_000               # one .md, before decoding
MAX_FILE_BYTES = 10 * 1024 * 1024        # one attachment (the store's own cap)
MAX_UNPACKED = 1024 * 1024 * 1024        # sum of declared sizes of a zip
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic"}
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_BAD_FILENAME = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
_FM = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)", re.S)
_MD_LINK = re.compile(r"(!?)\[([^\]\n]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_WIKI_EMBED = re.compile(r"!\[\[([^\]|\n#]+)(?:#[^\]|\n]*)?(?:\|[^\]\n]*)?\]\]")


def max_import_bytes() -> int:
    return int(os.getenv("NOTES_IMPORT_MAX_MB", "200")) * 1024 * 1024


# ── names ───────────────────────────────────────────────────────────────────────────────
def clean_filename(text: str, fallback: str = "Untitled") -> str:
    s = unicodedata.normalize("NFC", _BAD_FILENAME.sub("-", text or ""))
    s = " ".join(s.split()).strip(" .")
    s = s[:120].strip(" .")
    return s or fallback


def clean_segment(seg: str) -> str:
    s = clean_filename(seg, "")
    if s.casefold() in (ATTACH_DIR, ".obsidian", ".trash"):
        s += "_"
    return s


def folder_of(category: str) -> str:
    return "/".join(x for x in (clean_segment(s) for s in (category or "").split("/")) if x)


def safe_attachment_name(name: str, taken: set) -> str:
    base = _SAFE_NAME.sub("-", posixpath.basename(name)).strip("-.") or "file"
    if not base[0].isalnum():
        base = "f" + base
    stem, ext = (base[:-9], ".ink.json") if base.endswith(".ink.json") else os.path.splitext(base)
    stem = stem[:150] or "file"
    out, n = stem + ext, 1
    while out.casefold() in taken:
        n += 1
        out = f"{stem}-{n}{ext}"
    taken.add(out.casefold())
    return out


# ── front matter (a YAML subset, written and read by hand: no new dependency) ──────────
def _iso(ts: int) -> str:
    return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(v: Any) -> Optional[int]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v) if v > 0 else None
    s = str(v or "").strip().strip("\"'")
    if not s:
        return None
    if re.fullmatch(r"\d{9,11}", s):
        return int(s)
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
        return int((d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp())
    return None


def render_note(n: Dict[str, Any], body: str) -> str:
    fm = ["---",
          f"title: {json.dumps(str(n.get('title') or ''), ensure_ascii=False)}",
          f"modified: {_iso(n.get('modified') or 0)}",
          f"favorite: {'true' if n.get('favorite') else 'false'}"]
    if n.get("category"):
        fm.append(f"category: {json.dumps(n['category'], ensure_ascii=False)}")
    fm += [f"eri_id: {int(n['id'])}", "---", ""]
    return "\n".join(fm) + body


def _scalar(raw: str) -> Any:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        try:
            return json.loads(s)
        except ValueError:
            return s[1:-1]
    if len(s) >= 2 and s[0] == s[-1] == "'":
        return s[1:-1].replace("''", "'")
    low = s.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("", "null", "~"):
        return None
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if s.startswith("[") and s.endswith("]"):
        return [_scalar(x) for x in s[1:-1].split(",") if x.strip()]
    return s


def parse_note(text: str) -> Tuple[Dict[str, Any], str]:
    """(front matter, body). No front matter, or one that is not `key: value` lines: ({}, text)."""
    m = _FM.match(text)
    if not m:
        return {}, text
    front: Dict[str, Any] = {}
    key: Optional[str] = None
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if re.match(r"\s+-\s", line) and key and isinstance(front.get(key), list):
            front[key].append(_scalar(line.split("-", 1)[1]))
            continue
        km = re.match(r"([A-Za-z_][\w -]*):(?:\s+(.*)|\s*)$", line)
        if not km or line[0] in " \t":
            key = None                      # nested map or something we do not read: skipped
            continue
        key = km.group(1).strip().lower()
        val = km.group(2) or ""
        front[key] = [] if not val.strip() else _scalar(val)
    return front, text[m.end():]


# ── reading the store ────────────────────────────────────────────────────────────────────
class InternalIO:
    """The internal store through brain-assist's own client (service credential, as the person)."""

    def __init__(self, user: str):
        self.user = user

    async def _j(self, r) -> Any:
        if r.status_code >= 300:
            try:
                code = (r.json().get("error") or {}).get("code")
            except ValueError:
                code = None
            raise ApiError(502 if r.status_code >= 500 else r.status_code, code or "notes.provider_error",
                           f"the notes store answered HTTP {r.status_code}")
        return r.json()

    async def list_all(self) -> List[Dict[str, Any]]:
        d = await self._j(await ni.call("GET", "", self.user))
        return [n for n in d.get("notes", []) if isinstance(n, dict) and "content" in n]

    async def files(self, nid: int) -> List[Dict[str, Any]]:
        return (await self._j(await ni.call("GET", f"/{nid}/files", self.user))).get("files", [])

    async def read(self, nid: int, name: str) -> bytes:
        r = await ni.call("GET", f"/{nid}/file", self.user, params={"name": name})
        if r.status_code != 200:
            raise ApiError(502, "notes.provider_error", f"file {name}: HTTP {r.status_code}")
        return r.content

    async def import_note(self, ref: str, meta: Dict[str, Any]) -> Dict[str, Any]:
        return await self._j(await ni.call("POST", "/import", self.user, json={"source_ref": ref, **meta}))

    async def put_file(self, nid: int, name: str, data: bytes) -> Optional[str]:
        r = await ni.call("PUT", f"/{nid}/file", self.user, params={"name": name}, content=data)
        if r.status_code == 200:
            return None
        try:
            return (r.json().get("error") or {}).get("code") or f"HTTP {r.status_code}"
        except ValueError:
            return f"HTTP {r.status_code}"

    async def set_content(self, nid: int, content: str) -> None:
        await self._j(await ni.call("PUT", f"/{nid}/content", self.user, json={"content": content}))


# ── export ───────────────────────────────────────────────────────────────────────────────
@dataclass
class VaultFile:
    path: str
    data: bytes
    note_id: int = 0


def vault_paths(notes: List[Dict[str, Any]]) -> Dict[int, str]:
    """note id -> its `.md` path in the vault. Deterministic (by id), so a mirror run and an
    export agree, and a title that two notes share gets the id on the later one."""
    used: set = set()
    out: Dict[int, str] = {}
    for n in sorted(notes, key=lambda x: int(x["id"])):
        nid = int(n["id"])
        folder = folder_of(n.get("category") or "")
        stem = clean_filename(n.get("title") or "", f"Note {nid}")
        path = posixpath.join(folder, stem + ".md")
        if path.casefold() in used:
            path = posixpath.join(folder, f"{stem} ({nid}).md")
        used.add(path.casefold())
        out[nid] = path
    return out


async def note_files(io, n: Dict[str, Any], path: str) -> AsyncIterator[VaultFile]:
    """The note's `.md` first, then its attachments, read one by one."""
    nid = int(n["id"])
    body = str(n.get("content") or "")
    files = await io.files(nid)
    if files:
        up = "../" * len([s for s in posixpath.dirname(path).split("/") if s])
        body = body.replace(f".attachments.{nid}/", f"{up}{ATTACH_DIR}/{nid}/")
    yield VaultFile(path, render_note(n, body).encode("utf-8"), nid)
    for f in files:
        yield VaultFile(f"{ATTACH_DIR}/{nid}/{f['name']}", await io.read(nid, f["name"]), nid)


def manifest_bytes(vault_id: str, count: int) -> bytes:
    return json.dumps({"format": FORMAT, "version": 1, "vault_id": vault_id, "notes": count,
                       "exported_at": _iso(int(dt.datetime.now(dt.timezone.utc).timestamp())),
                       "about": "One .md per note, folders are categories, images in _attachments/<id>/. "
                                "Import it back in ERI Note, or open it as an Obsidian vault."},
                      indent=2).encode()


async def export_zip(io, dest) -> Dict[str, int]:
    """Write the vault into the file object `dest`. Returns {notes, files}."""
    notes = await io.list_all()
    paths = vault_paths(notes)
    n_files = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, manifest_bytes(uuid.uuid4().hex[:16], len(notes)))
        for n in sorted(notes, key=lambda x: int(x["id"])):
            async for vf in note_files(io, n, paths[int(n["id"])]):
                z.writestr(vf.path, vf.data)
                n_files += 1
    return {"notes": len(notes), "files": n_files}


# ── import ───────────────────────────────────────────────────────────────────────────────
@dataclass
class Incoming:
    path: str                                   # inside the zip
    title: str
    category: str
    content: str                                # links already pointing at `.attachments.@ID@/<name>`
    favorite: bool
    modified: Optional[int]
    ref: str
    attachments: Dict[str, zipfile.ZipInfo] = field(default_factory=dict)       # safe name -> zip member
    problems: List[str] = field(default_factory=list)


def _norm_members(z: zipfile.ZipFile) -> Dict[str, zipfile.ZipInfo]:
    infos = [i for i in z.infolist() if not i.is_dir()]
    if len(infos) > MAX_MEMBERS:
        raise ApiError(413, "notes.import_too_big", f"more than {MAX_MEMBERS} files in the archive")
    if sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise ApiError(413, "notes.import_too_big", "the archive unpacks to more than 1 GiB")
    out: Dict[str, zipfile.ZipInfo] = {}
    for i in infos:
        p = posixpath.normpath(i.filename.replace("\\", "/")).lstrip("/")
        if p.startswith("../") or p == ".." or "\x00" in p:
            continue                                  # never reachable: nothing is written to disk
        out[p] = i
    return out


def _resolve(members: Dict[str, Any], base_dir: str, target: str) -> Optional[str]:
    t = unquote(target.split("#", 1)[0].split("?", 1)[0]).replace("\\", "/")
    if not t or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", t) or t.startswith("//"):
        return None
    cand = posixpath.normpath(posixpath.join(base_dir, t)) if not t.startswith("/") else t.lstrip("/")
    if cand in members:
        return cand
    low = {m.casefold(): m for m in members}
    if cand.casefold() in low:
        return low[cand.casefold()]
    return None


def _by_basename(members: Dict[str, Any], name: str) -> Optional[str]:
    base = posixpath.basename(unquote(name)).casefold()
    hits = [m for m in members if posixpath.basename(m).casefold() == base]
    return hits[0] if len(hits) == 1 else None


def _is_attachment(path: str) -> bool:
    low = path.lower()
    return low.endswith(".ink.json") or os.path.splitext(low)[1] in IMAGE_EXT


def plan_import(z: zipfile.ZipFile) -> Tuple[List[Incoming], Dict[str, Any]]:
    members = _norm_members(z)
    vault_id = "vault"
    if MANIFEST in members:
        try:
            m = json.loads(z.read(MANIFEST)[:65536])
            if m.get("format") == FORMAT:
                vault_id = re.sub(r"[^a-z0-9]", "", str(m.get("vault_id") or "").lower())[:16] or vault_id
        except ValueError:
            pass
    plans: List[Incoming] = []
    skipped: List[Dict[str, str]] = []
    for path in sorted(members):
        low = path.lower()
        top = path.split("/", 1)[0].casefold()
        if not low.endswith(".md"):
            continue
        if top in (".obsidian", ".trash") or any(s.startswith(".") for s in path.split("/")[:-1]):
            continue
        info = members[path]
        if info.file_size > MAX_NOTE_BYTES:
            skipped.append({"path": path, "why": "too_large"})
            continue
        raw = z.read(info)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            skipped.append({"path": path, "why": "not_utf8"})
            continue
        front, body = parse_note(text)
        folder = posixpath.dirname(path)
        stem = posixpath.splitext(posixpath.basename(path))[0]
        category = front.get("category") if isinstance(front.get("category"), str) else None
        if category is None:
            category = folder if folder != "." else ""
        category = "/".join(s.strip() for s in category.split("/") if s.strip() and s not in (".", ".."))
        title = front.get("title") if isinstance(front.get("title"), str) and front.get("title").strip() else stem
        modified = _ts(front.get("modified") or front.get("updated") or front.get("date modified")
                       or front.get("last_modified"))
        fav = next((front[k] for k in ("favorite", "favourite", "pinned", "starred") if isinstance(front.get(k), bool)),
                   False)
        eri_id = front.get("eri_id")
        key = f"eri:{int(eri_id)}" if isinstance(eri_id, int) else f"path:{path}"
        ref = "md:" + hashlib.sha1(f"{vault_id}|{key}".encode()).hexdigest()[:24]
        inc = Incoming(path=path, title=title[:200], category=category, content=body, favorite=bool(fav),
                       modified=modified, ref=ref)
        taken: set = set()
        refs: Dict[str, str] = {}                  # zip member -> safe name (one name per member)

        def attach(member: str) -> str:
            if member not in refs:
                refs[member] = safe_attachment_name(member, taken)
                inc.attachments[refs[member]] = members[member]
            return refs[member]

        def md_link(mm: "re.Match[str]") -> str:
            bang, label, target = mm.group(1), mm.group(2), mm.group(3)
            member = _resolve(members, folder if folder != "." else "", target)
            if member and _is_attachment(member):
                if members[member].file_size > MAX_FILE_BYTES:
                    inc.problems.append(f"{posixpath.basename(member)}: over 10 MB, left out")
                    return mm.group(0)
                return f"{bang}[{label}](.attachments.@ID@/{attach(member)})"
            return mm.group(0)

        def wiki(mm: "re.Match[str]") -> str:
            member = _by_basename(members, mm.group(1)) or _resolve(members, folder if folder != "." else "", mm.group(1))
            if member and _is_attachment(member) and members[member].file_size <= MAX_FILE_BYTES:
                return f"![{posixpath.splitext(posixpath.basename(member))[0]}](.attachments.@ID@/{attach(member)})"
            return mm.group(0)

        inc.content = _WIKI_EMBED.sub(wiki, _MD_LINK.sub(md_link, body))
        if isinstance(eri_id, int):
            # An ERI export: everything in the note's own folder travels with it, also what no
            # link names (the strokes `.ink.json` behind a drawing's picture).
            pre = f"{ATTACH_DIR}/{eri_id}/"
            for member in sorted(m for m in members if m.startswith(pre) and "/" not in m[len(pre):]):
                if _is_attachment(member) and members[member].file_size <= MAX_FILE_BYTES:
                    attach(member)
        plans.append(inc)
    return plans, {"vault_id": vault_id, "skipped": skipped, "members": len(members)}


async def import_zip(io, zf: zipfile.ZipFile, *, apply: bool, log=lambda *_: None) -> Dict[str, Any]:
    plans, info = plan_import(zf)
    rep: Dict[str, Any] = {"apply": apply, "notes": len(plans), "created": 0, "already_there": 0, "files": 0,
                           "files_skipped": [], "skipped": list(info["skipped"]), "errors": []}
    for p in plans:
        for why in p.problems:
            rep["files_skipped"].append({"note": p.path, "file": "", "why": why})
        if not apply:
            rep["files"] += len(p.attachments)
            continue
        try:
            imp = await io.import_note(p.ref, {"title": p.title, "content": p.content.replace("@ID@", "0"),
                                                "category": p.category, "favorite": p.favorite,
                                                **({"modified": p.modified} if p.modified else {})})
            if not imp.get("created"):
                rep["already_there"] += 1
                log(f"  = {p.path}: already imported")
                continue
            nid = int(imp["note"]["id"])
            rep["created"] += 1
            for name, member in p.attachments.items():
                why = await io.put_file(nid, name, zf.read(member))
                if why:
                    rep["files_skipped"].append({"note": p.path, "file": name, "why": why})
                else:
                    rep["files"] += 1
            final = p.content.replace("@ID@", str(nid))
            if final != imp["note"].get("content"):
                await io.set_content(nid, final)
            log(f"  + {p.path}: {len(p.attachments)} file(s)")
        except ApiError as e:
            rep["errors"].append({"path": p.path, "code": e.code})
    return rep


# ── mirror ───────────────────────────────────────────────────────────────────────────────
MIRROR_MANIFEST = ".eri-mirror.json"


class LocalDirSink:
    """A folder an admin declared. Writes stay inside it (realpath), never through a symlink,
    atomically, and only over files the mirror itself wrote."""

    def __init__(self, root: str):
        self.root = os.path.realpath(root)
        if not os.path.isdir(self.root):
            raise ApiError(500, "notes.mirror_root", "the mirror folder does not exist")

    def _path(self, rel: str) -> str:
        parts = [p for p in rel.split("/") if p]
        if not parts or any(p in (".", "..") for p in parts):
            raise ApiError(500, "notes.mirror_path", "bad path")
        cur = self.root
        for p in parts[:-1]:
            cur = os.path.join(cur, p)
            if os.path.islink(cur):
                raise ApiError(500, "notes.mirror_path", "a symlink inside the mirror folder")
        full = os.path.join(cur, parts[-1])
        if os.path.islink(full) or not os.path.realpath(full).startswith(self.root + os.sep):
            raise ApiError(500, "notes.mirror_path", "path outside the mirror folder")
        return full

    def exists(self, rel: str) -> bool:
        return os.path.lexists(self._path(rel))

    def read(self, rel: str) -> Optional[bytes]:
        p = self._path(rel)
        if not os.path.isfile(p):
            return None
        with open(p, "rb") as f:
            return f.read()

    def put(self, rel: str, data: bytes) -> None:
        p = self._path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".eri-tmp-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def delete(self, rel: str) -> None:
        p = self._path(rel)
        if os.path.isfile(p):
            os.unlink(p)
            d = os.path.dirname(p)
            while d != self.root:
                try:
                    os.rmdir(d)
                except OSError:
                    break
                d = os.path.dirname(d)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


async def mirror(io, sink: LocalDirSink, *, dry_run: bool = False) -> Dict[str, Any]:
    """One pass. Per note, written again only when its ETag changed. Deletes only what the
    manifest says the mirror wrote, and not at all when the list looks wrong."""
    raw = sink.read(MIRROR_MANIFEST)
    try:
        man = json.loads(raw) if raw else {}
    except ValueError:
        raise ApiError(500, "notes.mirror_manifest", "the mirror manifest is unreadable: not touching the folder")
    prev: Dict[str, Dict[str, Any]] = man.get("notes", {}) if isinstance(man, dict) else {}
    files_sha: Dict[str, str] = man.get("files", {}) if isinstance(man, dict) else {}
    notes = await io.list_all()
    rep = {"notes": len(notes), "written": 0, "unchanged": 0, "deleted": 0, "conflicts": [], "refused": ""}
    gone = [k for k in prev if k not in {str(n["id"]) for n in notes}]
    if prev and not notes and len(prev) > 3:
        rep["refused"] = "the store returned no notes while the mirror holds some: nothing deleted"
        gone = []
    elif len(prev) >= 10 and len(gone) * 2 > len(prev):
        rep["refused"] = "more than half of the mirrored notes would be deleted: nothing deleted"
        gone = []
    new_prev = dict(prev)
    new_files = dict(files_sha)
    paths_of = vault_paths(notes)
    for n in sorted(notes, key=lambda x: int(x["id"])):
        nid = str(n["id"])
        md = paths_of[int(n["id"])]
        have = prev.get(nid) or {}
        old_paths: List[str] = have.get("paths", [])
        if have.get("etag") == n.get("etag") and old_paths[:1] == [md] and all(sink.exists(p) for p in old_paths):
            rep["unchanged"] += 1
            continue
        pending = [(vf.path, vf.data) async for vf in note_files(io, n, md)]
        # a file that is there and the mirror never wrote is somebody's: not overwritten
        clash = [p for p, _ in pending if sink.exists(p) and p not in old_paths and p not in files_sha]
        if clash:
            rep["conflicts"].extend(clash)
            continue
        for p, data in pending:
            if files_sha.get(p) == _sha(data) and sink.exists(p):
                continue
            if not dry_run:
                sink.put(p, data)
            new_files[p] = _sha(data)
        new_paths = [p for p, _ in pending]
        for old in old_paths:
            if old not in new_paths:
                if not dry_run:
                    sink.delete(old)
                new_files.pop(old, None)
        new_prev[nid] = {"etag": n.get("etag"), "paths": new_paths}
        rep["written"] += 1
    for nid in gone:
        for old in prev[nid].get("paths", []):
            if not dry_run:
                sink.delete(old)
            new_files.pop(old, None)
        new_prev.pop(nid, None)
        rep["deleted"] += 1
    if not dry_run:
        sink.put(MIRROR_MANIFEST, json.dumps({"format": "eri-notes-mirror", "version": 1,
                                              "notes": new_prev, "files": new_files}, indent=1).encode())
        sink.put("README-ERI.txt", b"Written by ERI every night, one way: ERI Note is the source of truth.\n"
                                  b"Edits made here are NOT read back and are overwritten when the note changes.\n"
                                  b"Files ERI did not write are never touched. To copy notes back, use import.\n")
    return rep


def mirror_roots() -> Dict[str, str]:
    """`NOTES_MIRROR_ROOTS="alice=/srv/alice/notes;bob=/srv/bob/notes"` (admin config). Empty = off."""
    out: Dict[str, str] = {}
    for part in (os.getenv("NOTES_MIRROR_ROOTS") or "").split(";"):
        if "=" in part:
            u, p = part.split("=", 1)
            if u.strip() and p.strip():
                out[u.strip().lower()] = p.strip()
    return out


async def job(params: Dict[str, Any]) -> Dict[str, Any]:
    """`notes-mirror`: for each person with a declared root, mirror their internal notes. Off by default."""
    roots = mirror_roots()
    if not roots:
        return {"status": "ok", "delivered": 0, "detail": "disabled (NOTES_MIRROR_ROOTS is empty)"}
    results, bad = {}, 0
    for user, root in sorted(roots.items()):
        try:
            sink = LocalDirSink(root)
            results[user] = await mirror(InternalIO(user), sink, dry_run=bool(params.get("dry_run")))
            if results[user]["refused"] or results[user]["conflicts"]:
                bad += 1
        except ApiError as e:
            results[user] = {"error": e.code}
            bad += 1
        except OSError as e:
            results[user] = {"error": type(e).__name__}
            bad += 1
    return {"status": "ok" if not bad else "error", "delivered": 0,
            "detail": f"{len(roots) - bad}/{len(roots)} mirrored", "users": results}


# ── routes ───────────────────────────────────────────────────────────────────────────────
async def _internal_user(p: Principal, write: bool = False) -> str:
    b = await notes_backend.resolve(p)
    if b.kind is None:
        raise ApiError(409, "notes.not_configured", "this profile has no notes")
    if b.kind != "internal":
        raise ApiError(409, "notes.internal_only",
                       "your notes are in Nextcloud Notes, where they already are Markdown files in your Notes "
                       "folder; to use this, move them to ERI's own store first (assist.notes_migrate)")
    if write and b.read_only:
        raise ApiError(403, "notes.read_only", "you can read this space's notes, not change them")
    return p.user_id


@router.get("/export")
async def export_notes(p: Principal = Depends(notes_backend.require_notes_principal)):
    """The whole notes store as an Obsidian-compatible `.zip` (front matter, folders, attachments)."""
    user = await _internal_user(p)
    tmp = tempfile.NamedTemporaryFile(prefix="eri-notes-", suffix=".zip", delete=False)
    try:
        await export_zip(InternalIO(user), tmp)
        tmp.close()
    except BaseException:
        tmp.close()
        os.unlink(tmp.name)
        raise
    from starlette.background import BackgroundTask
    name = f"eri-notes-{dt.datetime.now(dt.timezone.utc):%Y%m%d}.zip"
    return FileResponse(tmp.name, media_type="application/zip", filename=name,
                        background=BackgroundTask(os.unlink, tmp.name))


@router.post("/import")
async def import_notes(request: Request, apply: bool = Query(False), p: Principal = Depends(notes_backend.require_notes_principal)):
    """Body: a `.zip` (an ERI export or any Markdown / Obsidian vault). Dry run unless `apply=true`."""
    user = await _internal_user(p, write=apply)
    limit = max_import_bytes()
    tmp = tempfile.NamedTemporaryFile(prefix="eri-import-", suffix=".zip", delete=False)
    try:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise ApiError(413, "notes.import_too_big", f"the archive is over {limit // (1024 * 1024)} MB")
            tmp.write(chunk)
        tmp.close()
        if not zipfile.is_zipfile(tmp.name):
            raise ApiError(422, "notes.import_not_zip", "the body is not a .zip archive")
        with zipfile.ZipFile(tmp.name) as zf:
            return await import_zip(InternalIO(user), zf, apply=apply)
    finally:
        try:
            tmp.close()
        finally:
            os.unlink(tmp.name)


# ── command line ─────────────────────────────────────────────────────────────────────────
def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Export / import a person's internal notes as Markdown.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--user", required=True)
    e.add_argument("--out", required=True)
    i = sub.add_parser("import")
    i.add_argument("--user", required=True)
    i.add_argument("zip")
    i.add_argument("--apply", action="store_true", help="write (default: dry run)")
    a = ap.parse_args(argv)
    io = InternalIO(a.user.strip().lower())

    async def run() -> Dict[str, Any]:
        if a.cmd == "export":
            with open(a.out, "wb") as f:
                return await export_zip(io, f)
        with zipfile.ZipFile(a.zip) as zf:
            return await import_zip(io, zf, apply=a.apply, log=print)

    print(json.dumps(asyncio.run(run()), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
