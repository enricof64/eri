# SPDX-License-Identifier: MPL-2.0
"""Share anything with a public link through ERI Share: the source adapters and `materialize_and_share`.

The gateway (`eri-share`) only ever serves read-only bundles that the Files server made from items of ERI Files. It holds no credential of
any other service and fetches no URL. So whatever is NOT in ERI Files yet (an artifact of a chat, a Brain document, later a mail attachment
or a photo) is first COPIED into the person's own Files, then shared like any other file. That is the whole design:

    ShareSource.resolve(principal, ref, options)  ->  Resolved(payloads, title, source_ref)      (bytes, authorised as the person)
    materialize_and_share(principal, kind, ref, ...)  ->  PUT the bytes into <personal space>/<folder>/ with the person's own
                                                          Files session, then POST /v1/share-links on those files.

Rules that hold for every adapter (docs/dev/share-sources.md has the contract):

- authorised with the person's OWN access, never broader (`resolve` gets the principal and must apply the same checks as reading the thing);
- size-capped (`SHARE_SOURCE_MAX_MB`, default 50, per payload; the adapter's policy may lower it);
- never overwrites: a name that exists gets ` (2)`, ` (3)`...; the same source with the same bytes shared again REUSES the file it saved before;
- the virus scan is the Files server's (it scans every snapshot, fail closed); nothing is scanned or served here;
- `mode` is always `download`: a link never renders a page on the share host;
- the password is returned once and never stored. The ledger keeps ids, names and paths only.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Tuple

import httpx
from brain_core import sqlite_migrate as _sqlite_migrate

from . import authz, datadir, share_eri, share_links
from .artifacts import spec
from .errors import ApiError

log = logging.getLogger("brain-assist.share-sources")

DEFAULT_FOLDER = "Condivisi dalla chat"
PW_MIN = share_eri.PW_MIN
NAME_TRIES = 30
CONFIG_TTL_S = 60.0


# ── the contract ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Policy:
    """What a producer allows. `default_days`/`max_days` are enforced here. `zip_allowed` and `scan_required` are DECLARED so an adapter states
    its intent in one place, but are NOT enforced yet: every link made through this layer is a `files` link, so the gateway's and the Files
    server's own rules for that producer apply (the scan is always required, fail closed). They become real when a producer of its own exists."""
    default_days: int = 7
    max_days: int = 90
    zip_allowed: bool = True
    scan_required: bool = True
    max_bytes: int = 0                  # 0 = the global cap


@dataclass
class Payload:
    name: str
    data: bytes
    mime: str = "application/octet-stream"


@dataclass
class Resolved:
    payloads: List[Payload]
    title: str
    source_ref: str                     # stable: the same thing shared twice has the same source_ref
    extras: List[str] = field(default_factory=list)      # things left out that the person should know (e.g. «pdf unavailable»)


class ShareSource(Protocol):
    kind: str
    policy: Policy
    materializes: bool

    async def resolve(self, principal: Any, ref: str, options: Dict[str, Any]) -> Resolved: ...


REGISTRY: Dict[str, ShareSource] = {}


def register(src: ShareSource) -> None:
    REGISTRY[src.kind] = src


def source(kind: str) -> ShareSource:
    s = REGISTRY.get(kind)
    if s is None:
        raise ApiError(422, "share.source", "this kind of item cannot be shared with a link")
    return s


def max_bytes(policy: Policy) -> int:
    try:
        cap = max(1, int(float(os.getenv("SHARE_SOURCE_MAX_MB", "") or 50) * 1024 * 1024))
    except ValueError:
        cap = 50 * 1024 * 1024
    return min(cap, policy.max_bytes) if policy.max_bytes else cap


def folder_segments() -> List[str]:
    raw = (os.getenv("SHARE_SOURCE_FOLDER") or "").strip() or DEFAULT_FOLDER
    segs = [spec.clean_filename(s, "") for s in raw.replace("\\", "/").split("/")]
    return [s for s in segs if s][:4] or [DEFAULT_FOLDER]


# ── who may, and whether the server has links on ────────────────────────────

def gate(principal: Any) -> str:
    """"" when this person may make links here, else the reason code."""
    if share_links.provider() != "eri" or not share_eri.configured():
        return "not_configured"
    uid = (getattr(principal, "user_id", "") or "").strip().lower()
    if not uid or uid not in authz.owners("SHARE_OWNERS") or str(getattr(principal, "token_name", "")).startswith("channel:"):
        return "not_allowed"
    return ""


_PROBE: Dict[str, Tuple[float, str]] = {}


def reset() -> None:
    _PROBE.clear()


async def config(principal: Any) -> Dict[str, Any]:
    """What a client needs to show or hide the action: `enabled`, and a `reason` when not. Public links switched off on the Files server
    only show up as a 404 of `GET /v1/share-links`, so it is probed once a minute per person."""
    out: Dict[str, Any] = {"enabled": False, "reason": "", "max_days": share_eri.MAX_DAYS, "default_days": 7,
                           "folder": "/".join(folder_segments()), "password_min": PW_MIN}
    why = gate(principal)
    if why:
        out["reason"] = why
        return out
    uid = principal.user_id
    hit = _PROBE.get(uid)
    if hit and time.time() - hit[0] < CONFIG_TTL_S:
        why = hit[1]
    else:
        try:
            r = await share_eri.Client(principal).req("GET", "/v1/share-links", timeout=15.0)
            why = "links_off" if r.status_code == 404 else ""
        except (share_eri.ShareError, ApiError):
            why = ""                    # unknown (the Files server is down): do not hide the action over a blip
        _PROBE[uid] = (time.time(), why)
    out["enabled"], out["reason"] = not why, why
    return out


# ── Files server errors, with stable codes ──────────────────────────────────

def _code_of(r: httpx.Response) -> str:
    try:
        return str(((r.json() or {}).get("error") or {}).get("code") or "")
    except (ValueError, AttributeError):
        return ""


_STATUS = {"scan_unavailable": 503, "unscanned": 422, "blocked": 422, "quota": 409, "too_large": 413, "too_many_files": 413,
           "bad_name": 422, "changed": 409, "no_space": 507, "forbidden": 403, "lifetime_cap": 409, "not_active": 409}


def fail(r: httpx.Response) -> ApiError:
    """A Files server refusal as an ApiError with a code a client can localise (`share.<code>`); the text is ours, never the server's."""
    code = _code_of(r)
    if r.status_code == 404 or code == "not_found":
        return ApiError(409, "share.disabled", share_eri._TEXT["not_found"])
    if code in _STATUS:
        return ApiError(_STATUS[code], "share." + code, share_eri._TEXT[code])
    if r.status_code == 503:
        return ApiError(503, "share.scan_unavailable", share_eri._TEXT["scan_unavailable"])
    if r.status_code == 507:
        return ApiError(507, "share.no_space", share_eri._TEXT["no_space"])
    if code == "bad_request":
        return ApiError(400, "share.bad_request", share_eri.explain(r))
    return ApiError(502, "share.files_error", f"The Files server could not do it (HTTP {r.status_code}).")


def _shared(e: share_eri.ShareError) -> ApiError:
    return ApiError(502, "share.files_unreachable", str(e))


# ── the ledger: what was copied, and which links belong to which thing ──────

_MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql="""
CREATE TABLE IF NOT EXISTS copies (
    person TEXT NOT NULL, kind TEXT NOT NULL, source_ref TEXT NOT NULL, sha256 TEXT NOT NULL, name TEXT NOT NULL,
    space TEXT NOT NULL, folder TEXT NOT NULL, file_id TEXT NOT NULL, final_name TEXT NOT NULL, created REAL NOT NULL,
    PRIMARY KEY (person, kind, source_ref, sha256, name)
);
CREATE TABLE IF NOT EXISTS links (
    share_id TEXT PRIMARY KEY, person TEXT NOT NULL, kind TEXT NOT NULL, source_ref TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0,
    names_json TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, protected INTEGER NOT NULL DEFAULT 1, revoked REAL
);
CREATE INDEX IF NOT EXISTS ix_links_src ON links(person, kind, source_ref);
"""),
]
_EXPECT = {"copies": ("person", "kind", "source_ref", "sha256", "name", "space", "folder", "file_id", "final_name", "created"),
           "links": ("share_id", "person", "kind", "source_ref", "version", "names_json", "created", "expires", "protected", "revoked")}


def _path() -> str:
    return os.getenv("SHARE_SOURCES_STORE", "").strip() or os.path.join(datadir.data_dir(), "share_sources.sqlite")


def _conn() -> sqlite3.Connection:
    p = _path()
    if os.path.dirname(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
    c = sqlite3.connect(p, timeout=10)
    c.row_factory = sqlite3.Row
    _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)
    return c


def _ledger_link(share_id: str, person: str, kind: str, ref: str, version: int, names: List[str], expires: float) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO links(share_id, person, kind, source_ref, version, names_json, created, expires) VALUES(?,?,?,?,?,?,?,?)",
                  (share_id, person, kind, ref, version, json.dumps(names[:50]), time.time(), expires))


def ledger_links(person: str, kind: str, ref: str) -> List[Dict[str, Any]]:
    """The person's own links for ONE thing, newest first (another person's rows are never selected)."""
    with _conn() as c:
        rows = c.execute("SELECT * FROM links WHERE person=? AND kind=? AND source_ref=? AND revoked IS NULL AND expires>? ORDER BY created DESC",
                         (person, kind, ref, time.time())).fetchall()
    return [{"id": r["share_id"], "version": r["version"], "names": json.loads(r["names_json"]), "created": r["created"],
             "expires": r["expires"]} for r in rows]


def _ledger_revoked(share_id: str, person: str) -> None:
    with _conn() as c:
        c.execute("UPDATE links SET revoked=? WHERE share_id=? AND person=?", (time.time(), share_id, person))


def _copy_get(person: str, kind: str, ref: str, sha: str, name: str) -> Optional[sqlite3.Row]:
    with _conn() as c:
        return c.execute("SELECT * FROM copies WHERE person=? AND kind=? AND source_ref=? AND sha256=? AND name=?",
                         (person, kind, ref, sha, name)).fetchone()


def _copy_put(person: str, kind: str, ref: str, sha: str, name: str, space: str, folder: str, file_id: str, final: str) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO copies VALUES(?,?,?,?,?,?,?,?,?,?)", (person, kind, ref, sha, name, space, folder, file_id, final, time.time()))


def _copy_drop(person: str, kind: str, ref: str, sha: str, name: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM copies WHERE person=? AND kind=? AND source_ref=? AND sha256=? AND name=?", (person, kind, ref, sha, name))


# ── writing into the person's Files ─────────────────────────────────────────

def _quote_path(segs: List[str]) -> str:
    return "/".join(segs)


async def _personal_space(cl: "share_eri.Client") -> Dict[str, Any]:
    for s in await cl.spaces():
        if s.get("kind") == "personal" and s.get("root") and s.get("role") in ("owner", "write"):
            return s
    raise ApiError(409, "share.no_space_of_yours", "You have no personal space in ERI Files to save the file in.")


async def _ensure_folder(cl: "share_eri.Client", space: Dict[str, Any], segs: List[str]) -> str:
    """The uid of `segs` under the space root, creating what is missing. Lists first: mkdir is not relied on to be idempotent."""
    name, cur = str(space["name"]), str(space["root"])
    for i, seg in enumerate(segs):
        for attempt in (0, 1):
            kids = await cl.children(name, cur)
            hit = next((k for k in kids if k.get("is_dir") and k.get("name") == seg), None)
            if hit:
                cur = str(hit["id"])
                break
            if attempt:
                raise ApiError(502, "share.files_error", "The Files server did not create the folder.")
            r = await cl.req("POST", f"/v1/files/{name}/ops", json={"ops": [{"op": "mkdir", "path": _quote_path(segs[:i + 1]),
                                                                             "op_id": uuid.uuid4().hex}]})
            if r.status_code >= 400 and r.status_code != 409:
                raise fail(r)
    return cur


def _numbered(name: str, n: int) -> str:
    if n <= 1:
        return name
    stem, dot, ext = name.rpartition(".")
    return f"{stem} ({n}).{ext}" if dot and stem else f"{name} ({n})"


async def _put_new(cl: "share_eri.Client", space: str, segs: List[str], name: str, data: bytes) -> Tuple[str, str]:
    """(file id, final name). Never overwrites: `If-None-Match: *`, and the next free ` (n)` on a clash."""
    for n in range(1, NAME_TRIES + 1):
        final = _numbered(name, n)
        r = await cl.req("PUT", f"/v1/files/{space}/content", params={"path": _quote_path(segs + [final])}, content=data, timeout=300.0,
                         headers={"X-Op-Id": uuid.uuid4().hex, "If-None-Match": "*", "Content-Type": "application/octet-stream"})
        if r.status_code in (409, 412):
            continue
        if r.status_code >= 400:
            raise fail(r)
        try:
            return str((r.json() or {})["id"]), final
        except (ValueError, KeyError, TypeError):
            raise ApiError(502, "share.files_error", "The Files server sent an unreadable answer.") from None
    raise ApiError(409, "share.name_taken", "Too many files with this name in the folder: rename or remove some.")


async def _still_there(cl: "share_eri.Client", space: str, folder_uid: str, file_id: str) -> bool:
    return any(str(k.get("id")) == file_id and not k.get("is_dir") for k in await cl.children(space, folder_uid))


def _days(policy: Policy, days: Optional[int]) -> int:
    top = min(policy.max_days, share_eri.MAX_DAYS)
    d = policy.default_days if days in (None, 0) else days
    if not isinstance(d, int) or isinstance(d, bool) or d < 1 or d > top:
        raise ApiError(422, "share.days", f"The link can last from 1 to {top} days.")
    return d


def new_password(chosen: Optional[str]) -> Tuple[str, bool]:
    """(password, generated). A chosen one must be at least `PW_MIN` characters (the Files server's own rule)."""
    if chosen:
        if len(chosen) < PW_MIN or len(chosen) > 200:
            raise ApiError(422, "share.password", f"The password needs at least {PW_MIN} characters.")
        return chosen, False
    return secrets.token_urlsafe(12), True


async def materialize_and_share(principal: Any, kind: str, ref: str, *, days: Optional[int] = None, password: Optional[str] = None,
                                max_downloads: int = 0, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Save what `kind`/`ref` names into the person's Files (not for `files`, which already lives there) and make the link.
    Returns {share, password, generated, saved: [{name, path, reused}], extras, version}. A failure AFTER the copy keeps the saved
    file and says where it is (`ApiError.message` ends with the path)."""
    why = gate(principal)
    if why:
        raise ApiError(403 if why == "not_allowed" else 409, "share." + why, "Public links are not available for this profile or server.")
    src = source(kind)
    options = dict(options or {})
    d = _days(src.policy, days)
    pw, generated = new_password(password)
    if max_downloads < 0 or max_downloads > share_eri.MAX_VIEWS:
        raise ApiError(422, "share.max_downloads", "The download limit is out of range.")
    try:
        cl = share_eri.Client(principal)
        res = await src.resolve(principal, ref, options)
        cap = max_bytes(src.policy)
        for p in res.payloads:
            if len(p.data) > cap:
                raise ApiError(413, "share.too_large", "This is bigger than the limit for a link.")
        saved: List[Dict[str, Any]] = []
        segs = folder_segments()
        space = await _personal_space(cl)
        sname = str(space["name"])
        folder = await _ensure_folder(cl, space, segs)
        ids: List[str] = []
        for p in res.payloads:
            sha = hashlib.sha256(p.data).hexdigest()
            row = _copy_get(principal.user_id, kind, res.source_ref, sha, p.name)
            if row is not None and row["space"] == sname and row["folder"] == folder and await _still_there(cl, sname, folder, row["file_id"]):
                ids.append(row["file_id"])
                saved.append({"name": row["final_name"], "path": "/".join(segs + [row["final_name"]]), "reused": True})
                continue
            if row is not None:
                _copy_drop(principal.user_id, kind, res.source_ref, sha, p.name)
            fid, final = await _put_new(cl, sname, segs, p.name, p.data)
            _copy_put(principal.user_id, kind, res.source_ref, sha, p.name, sname, folder, fid, final)
            ids.append(fid)
            saved.append({"name": final, "path": "/".join(segs + [final]), "reused": False})
        body: Dict[str, Any] = {"space": sname, "items": ids, "days": d, "password": pw, "mode": "download", "title": res.title[:30]}
        if max_downloads:
            body["max_downloads"] = int(max_downloads)
        r = await cl.req("POST", "/v1/share-links", json=body, timeout=900.0)
        if r.status_code >= 400:
            e = fail(r)
            raise ApiError(e.status_code, e.code, f"{e.message} The file was saved as {saved[0]['path']} in your ERI Files.")
        made = r.json() if r.content else {}
    except share_eri.ShareError as e:
        raise _shared(e) from None
    share_id = str(made.get("id") or "")
    _ledger_link(share_id, principal.user_id, kind, res.source_ref, int(options.get("version") or 0), [s["name"] for s in saved],
                 float(made.get("expires") or time.time() + d * 86400))
    log.info("SHARE_SOURCE user=%s kind=%s files=%d days=%d", principal.user_id, kind, len(saved), d)
    return {"share": {"id": share_id, "url": share_eri.link_of(made), "expires": made.get("expires"), "entries": made.get("entries"),
                      "bytes": made.get("bytes"), "scan": made.get("scan")},
            "password": pw, "generated": generated, "saved": saved, "extras": res.extras, "days": d,
            "max_downloads": int(max_downloads), "version": int(options.get("version") or 0)}


# ── the links of one thing ──────────────────────────────────────────────────

async def links_for(principal: Any, kind: str, ref: str) -> List[Dict[str, Any]]:
    """The person's own links for one thing that are STILL active at the Files server (a link revoked or expired elsewhere drops out)."""
    mine = ledger_links(principal.user_id, kind, ref)
    if not mine:
        return []
    try:
        live = {str(s.get("id")): s for s in await share_eri.Client(principal).mine_active()}
    except share_eri.ShareError as e:
        raise _shared(e) from None
    out = []
    for m in mine:
        row = live.get(m["id"])
        if row is None:
            _ledger_revoked(m["id"], principal.user_id)
            continue
        out.append({**m, "url": share_eri.link_of(row), "expires": row.get("expires") or m["expires"], "downloads": row.get("downloads"),
                    "max_downloads": row.get("max_downloads")})
    return out


async def revoke_for(principal: Any, kind: str, ref: str, share_id: str) -> None:
    if not any(m["id"] == share_id for m in ledger_links(principal.user_id, kind, ref)):
        raise ApiError(404, "share.not_found", "No such link for this item.")
    try:
        await share_eri.Client(principal).revoke(share_id)
    except share_eri.ShareError as e:
        raise _shared(e) from None
    _ledger_revoked(share_id, principal.user_id)
