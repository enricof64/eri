# SPDX-License-Identifier: MPL-2.0
"""External share links through the operator's own Pingvin Share X (SPEC §861): the client and the ownership ledger.

Pingvin facts this module depends on (read from the v2.1.1 source; `docs/operate/share-links.md` has the list):

- Authentication is COOKIE ONLY: the JWT strategy reads `req.cookies.access_token` and ignores `Authorization`.
  The token comes back in the JSON body of `POST /api/auth/signIn`; it is sent as a `Cookie` header built here
  (a cookie jar would drop a `Secure` cookie over an internal http URL). A TOTP account answers `loginToken`
  instead of `accessToken`: refused (fail closed). signIn is throttled (20 per 5 minutes), so the token is cached
  per process and renewed once on a 401.
- A share is created with `POST /api/shares`, every file is uploaded in raw `application/octet-stream` chunks of
  EXACTLY the server's `share.chunkSize` (public `GET /api/configs`) to `POST /api/shares/{id}/files`, and nothing is
  reachable until `POST /api/shares/{id}/complete` succeeds. A failed upload deletes the share: no half shares.
- ONE service account owns every share ERI creates, so Pingvin cannot tell people apart. The OWNERSHIP LEDGER below
  (id, ERI person, expiry, file names; never the password, never content) is what scopes `share_list` and
  `share_revoke` to the caller. It is the only place a share is attributed to a person.

Secrets: the password comes from `PINGVIN_PASSWORD_FILE` (or `PINGVIN_PASSWORD`), is never logged, and the share
password a person asks for is returned once, in the answer, and not stored.
"""
from __future__ import annotations

import json
import logging
import math
import os
import secrets
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from brain_core import sqlite_migrate as _sqlite_migrate

import httpx

from . import datadir, http
from . import instance as _inst

log = logging.getLogger("brain-assist.share-links")

MAX_DAYS_DEFAULT = 30
DEFAULT_DAYS = 7
CONFIG_TTL_S = 600.0
SHARE_NAME_DEFAULT = "Shared files"


class PingvinError(Exception):
    """A Pingvin failure with a message that is safe to show (never a token or a password)."""


# ── configuration ───────────────────────────────────────────────────────────

def base_url() -> str:
    return (os.getenv("PINGVIN_URL") or "").strip().rstrip("/")


def public_url() -> str:
    """The base of the link a recipient opens (the public name), else the internal URL."""
    return (os.getenv("PINGVIN_PUBLIC_URL") or "").strip().rstrip("/") or base_url()


def _user() -> str:
    return (os.getenv("PINGVIN_USER") or "").strip()


def _password() -> str:
    path = (os.getenv("PINGVIN_PASSWORD_FILE") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return (os.getenv("PINGVIN_PASSWORD") or "").strip()


def configured() -> bool:
    return bool(base_url() and _user() and _password())


def provider() -> str:
    """Who makes the public links: `external` (default: the external share service of this module) or `eri` (ERI Share, through
    the Files server: `share_eri.py`). Anything else is `external`, so an unset or mistyped value changes nothing."""
    v = (os.getenv("SHARE_PROVIDER") or "").strip().lower()
    if v and v not in ("eri", "external"):
        log.warning("SHARE_PROVIDER=%r is not eri or external: using external", v[:20])
    return "eri" if v == "eri" else "external"


def available() -> bool:
    """Is the selected provider set up? (The tools are offered only then.)"""
    if provider() == "eri":
        from . import share_eri
        return share_eri.configured()
    return configured()


@dataclass(frozen=True)
class Account:
    """The Pingvin account a share is made with. `key` names the token cache entry (never the password)."""
    key: str
    base: str
    user: str
    password: str = field(repr=False, default="")
    public: str = ""


def eri_account() -> Optional[Account]:
    """The operator's service account (SPEC §861): shares «as ERI»."""
    if not configured():
        return None
    return Account("eri", base_url(), _user(), _password(), public_url())


def person_account(person: str, conf: Dict[str, Any]) -> Optional[Account]:
    """A person's OWN Pingvin account, from the `pingvin` connector (SPEC §863): shares «as me». Administrator accounts
    are accepted (the person's own choice); ERI still applies its own expiry cap and never makes a permanent link."""
    if not conf or not conf.get("url") or not conf.get("username") or not conf.get("password"):
        return None
    base = str(conf["url"]).strip().rstrip("/")
    pub = str(conf.get("public_url") or "").strip().rstrip("/") or base
    return Account("me:" + person, base, str(conf["username"]).strip(), str(conf["password"]), pub)


def max_days() -> int:
    try:
        return max(1, int(_inst.getenv("SHARE_MAX_EXPIRY_DAYS", "") or MAX_DAYS_DEFAULT))
    except ValueError:
        return MAX_DAYS_DEFAULT


def _mb(var: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(var, "") or default)) * 1024 * 1024
    except ValueError:
        return default * 1024 * 1024


def max_file_bytes() -> int:
    return _mb("SHARE_MAX_FILE_MB", 100)


def max_total_bytes() -> int:
    return _mb("SHARE_MAX_TOTAL_MB", 300)


def max_files() -> int:
    try:
        return max(1, min(int(os.getenv("SHARE_MAX_FILES", "") or 20), 100))
    except ValueError:
        return 20


def link_for(share_id: str, acct: Optional["Account"] = None) -> str:
    return f"{(acct.public if acct else public_url())}/s/{share_id}"


# ── the client ──────────────────────────────────────────────────────────────

_SESSIONS: Dict[str, Dict[str, Any]] = {}       # account key -> {"token"}
_CHUNK: Dict[str, Any] = {"size": 0, "at": 0.0, "base": ""}


def reset() -> None:
    _SESSIONS.clear()
    _CHUNK.update(size=0, at=0.0, base="")


def _acct(acct: Optional[Account]) -> Account:
    a = acct or eri_account()
    if a is None:
        raise PingvinError("The share service is not set up.")
    return a


async def _login(acct: Account) -> str:
    try:
        r = await http.client().post(f"{acct.base}/api/auth/signIn", timeout=20.0,
                                     json={"username": acct.user, "password": acct.password})
    except httpx.HTTPError as e:
        raise PingvinError(f"The share service is unreachable ({type(e).__name__}).")
    who = "service account" if acct.key == "eri" else "account"
    if r.status_code == 429:
        raise PingvinError("The share service refused the sign-in (too many attempts): try again in a few minutes.")
    if r.status_code != 200:
        raise PingvinError(f"The share service refused the {who} (HTTP {r.status_code}).")
    try:
        j = r.json()
    except ValueError:
        raise PingvinError("The share service sent an unreadable sign-in answer.")
    tok = j.get("accessToken") if isinstance(j, dict) else None
    if not tok:
        # `loginToken` = the account has TOTP: ERI cannot answer it, and it must not pretend to
        raise PingvinError(f"The share service {who} needs a second factor (TOTP): use an account without one.")
    _SESSIONS[acct.key] = {"token": str(tok)}
    return str(tok)


async def _call(method: str, path: str, *, timeout: float = 30.0, acct: Optional[Account] = None, **kw) -> httpx.Response:
    """One authenticated call; a 401 signs in again ONCE. Never raises for an HTTP status."""
    a = _acct(acct)
    extra = kw.pop("headers", None) or {}
    for attempt in (0, 1):
        tok = (_SESSIONS.get(a.key) or {}).get("token") or await _login(a)
        try:
            r = await http.client().request(method, f"{a.base}/api{path}", timeout=timeout,
                                            headers={**extra, "Cookie": f"access_token={tok}"},
                                            **kw)
        except httpx.TimeoutException:
            raise PingvinError("The share service did not answer in time.")
        except httpx.HTTPError as e:
            raise PingvinError(f"The share service is unreachable ({type(e).__name__}).")
        if r.status_code == 401 and attempt == 0:
            _SESSIONS.pop(a.key, None)
            continue
        return r
    return r  # pragma: no cover


def _why(r: httpx.Response) -> str:
    """A short, safe reason from a Pingvin error body (its own `message`, no data of ours)."""
    try:
        j = r.json()
        m = j.get("message") if isinstance(j, dict) else None
        if isinstance(m, list):
            # validation errors echo the REQUEST (password included) as objects: keep only plain strings
            m = "; ".join(x for x in m if isinstance(x, str)) or "the request was refused as invalid"
        if m:
            return f"HTTP {r.status_code}: {str(m)[:160]}"
    except ValueError:
        pass
    return f"HTTP {r.status_code}"


async def chunk_size(acct: Optional[Account] = None) -> int:
    """`share.chunkSize` of the server (public config, cached): every non-final chunk must be exactly this long."""
    a = _acct(acct)
    if _CHUNK["size"] and _CHUNK["base"] == a.base and time.time() - _CHUNK["at"] < CONFIG_TTL_S:
        return int(_CHUNK["size"])
    try:
        r = await http.client().get(f"{a.base}/api/configs", timeout=20.0)
        r.raise_for_status()
        rows = r.json()
        val = next((x.get("value") for x in rows if isinstance(x, dict) and x.get("key") == "share.chunkSize"), None)
        size = int(val)
    except (httpx.HTTPError, ValueError, TypeError):
        raise PingvinError("Could not read the share service's upload settings.")
    if size < 1:
        raise PingvinError("The share service reports an unusable chunk size.")
    _CHUNK.update(size=size, at=time.time(), base=a.base)
    return size


@dataclass
class Created:
    id: str
    link: str
    expires: float


async def delete_share(share_id: str, acct: Optional[Account] = None) -> bool:
    """True when the share is gone (a share that is already missing counts)."""
    r = await _call("DELETE", f"/shares/{share_id}", acct=acct)
    if r.status_code in (200, 204, 404):
        return True
    raise PingvinError(f"The share could not be deleted ({_why(r)}).")


async def create_share(files: List[Tuple[str, bytes]], *, days: int, password: str = "", max_views: int = 0,
                       title: str = "", acct: Optional[Account] = None) -> Created:
    """Create, upload and complete one share. On ANY failure the share is deleted and `PingvinError` is raised."""
    if not files:
        raise PingvinError("No file to share.")
    acct = _acct(acct)
    if not 1 <= int(days) <= max_days():          # ERI's own cap, whatever the account (an admin has none): never permanent
        raise PingvinError(f"A link can last 1 to {max_days()} days.")
    chunk = await chunk_size(acct)
    share_id = secrets.token_urlsafe(12)          # the id IS the secret of the link: 16 URL-safe chars, 96 bits
    name = (title or SHARE_NAME_DEFAULT).strip()
    if not 3 <= len(name) <= 30:
        name = SHARE_NAME_DEFAULT
    security: Dict[str, Any] = {}
    if password:
        security["password"] = password
    if max_views > 0:
        security["maxViews"] = int(max_views)
    body: Dict[str, Any] = {"id": share_id, "name": name, "expiration": f"{int(days)}-days",
                            "recipients": [], "size": sum(len(d) for _n, d in files)}
    if security:
        body["security"] = security
    r = await _call("POST", "/shares", json=body, acct=acct)
    if r.status_code not in (200, 201):
        raise PingvinError(f"The share service did not create the share ({_why(r)}).")
    try:
        for fname, data in files:
            fid = str(uuid.uuid4())
            total = max(1, math.ceil(len(data) / chunk))
            for i in range(total):
                r = await _call("POST", f"/shares/{share_id}/files", timeout=120.0, acct=acct, content=data[i * chunk:(i + 1) * chunk],
                                params={"id": fid, "name": fname, "chunkIndex": i, "totalChunks": total},
                                headers={"Content-Type": "application/octet-stream"})
                if r.status_code not in (200, 201):
                    raise PingvinError(f"Uploading «{fname[:60]}» failed ({_why(r)}).")
        r = await _call("POST", f"/shares/{share_id}/complete", acct=acct)
        if r.status_code not in (200, 201, 202):          # 202 = several files: the zip is built in the background
            raise PingvinError(f"The share service did not complete the share ({_why(r)}).")
    except BaseException:
        try:
            await delete_share(share_id, acct)
        except Exception:  # noqa: BLE001 — the first error is the one to report
            log.warning("share cleanup failed (id kept out of the log)")
        raise
    return Created(share_id, link_for(share_id, acct), time.time() + days * 86400)


async def views_of(ids: List[str], acct: Optional[Account] = None) -> Dict[str, Dict[str, Any]]:
    """{id: {views, max_views}} from Pingvin's own list, best effort ({} when it cannot be read)."""
    try:
        r = await _call("GET", "/shares", acct=acct)
        rows = r.json() if r.status_code == 200 else []
    except (PingvinError, ValueError):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for s in rows if isinstance(rows, list) else []:
        if isinstance(s, dict) and s.get("id") in ids:
            sec = s.get("security") or {}
            out[s["id"]] = {"views": s.get("views"), "max_views": (sec.get("maxViews") if isinstance(sec, dict) else None)}
    return out


# ── the ownership ledger ────────────────────────────────────────────────────

_MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql="""
CREATE TABLE IF NOT EXISTS share_links (
    id TEXT PRIMARY KEY, person TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
    files_json TEXT NOT NULL, protected INTEGER NOT NULL DEFAULT 0, revoked REAL
);
CREATE INDEX IF NOT EXISTS ix_share_links_person ON share_links(person, expires);
"""),
    # SPEC §863: which Pingvin account holds the share (a ledger made before it has no column)
    _sqlite_migrate.Migration(2, "acct", fn=lambda c: _sqlite_migrate.add_column(
        c, "share_links", "acct", "TEXT NOT NULL DEFAULT 'eri'")),
]
_EXPECT = {"share_links": ("id", "person", "created", "expires", "files_json", "protected", "revoked", "acct")}


def _path() -> str:
    return os.getenv("SHARE_LINKS_STORE", "").strip() or os.path.join(datadir.data_dir(), "share_links.sqlite")


def _conn() -> sqlite3.Connection:
    p = _path()
    d = os.path.dirname(p)
    if d:
        os.makedirs(d, exist_ok=True)
    c = sqlite3.connect(p, timeout=10)
    c.row_factory = sqlite3.Row
    _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)
    return c


def ledger_add(share_id: str, person: str, expires: float, names: List[str], protected: bool,
               acct: str = "eri") -> None:
    """`acct` is "eri" or "me" (which Pingvin account holds the share): never a credential."""
    with _conn() as c:
        c.execute("INSERT INTO share_links(id, person, created, expires, files_json, protected, acct) VALUES(?,?,?,?,?,?,?)",
                  (share_id, person, time.time(), expires, json.dumps(names[:100]), 1 if protected else 0,
                   "me" if acct == "me" else "eri"))


def ledger_active(person: str) -> List[Dict[str, Any]]:
    """The caller's own live shares, newest first. Another person's rows are never selected."""
    with _conn() as c:
        rows = c.execute("SELECT * FROM share_links WHERE person=? AND revoked IS NULL AND expires>? ORDER BY created DESC",
                         (person, time.time())).fetchall()
    return [{"id": r["id"], "created": r["created"], "expires": r["expires"], "protected": bool(r["protected"]), "acct": r["acct"],
             "files": json.loads(r["files_json"])} for r in rows]


def ledger_get(share_id: str, person: str) -> Optional[Dict[str, Any]]:
    """The share ONLY if `person` created it (and it is not revoked), else None: not found and not yours look the same."""
    for r in ledger_active(person):
        if r["id"] == share_id:
            return r
    return None


def ledger_revoked(share_id: str, person: str) -> None:
    with _conn() as c:
        c.execute("UPDATE share_links SET revoked=? WHERE id=? AND person=?", (time.time(), share_id, person))


def id_from(text: str) -> str:
    """The share id out of an id or a full link (`…/s/<id>`)."""
    t = (text or "").strip().rstrip("/")
    return t.rsplit("/", 1)[-1] if t else ""
