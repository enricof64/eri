# SPDX-License-Identifier: MPL-2.0
"""Paperless-ngx and Nextcloud (WebDAV) client for «Condividi con ERI».

Credentials: from eri-brain-api's connector registry
(`GET /v1/internal/connections/{paperless|nextcloud}`, service token,
10 min cache) — the same ones eri-brain-ingest uses. Paperless is `shared` (one
instance, one token), Nextcloud is `per_user` (each person has their own account).
Fallbacks from brain-assist environment variables: `PAPERLESS_URL` +
`PAPERLESS_TOKEN`; for Nextcloud `NEXTCLOUD_FALLBACK_ROOTS` (e.g.
`bob=Bob`): whoever has no account of their own writes into the
primary user's account, but ONLY under that folder.

No secrets in the logs or in the messages to the model.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx

from brain_core import files as _files
from brain_core.files import StoreError          # the one error type of the file layer (re-exported: callers import it from here)

from . import brain, http
from .errors import ApiError

log = logging.getLogger("brain-assist.docstores")

UPLOAD_TIMEOUT_S = 120.0
_CONN: Dict[str, Tuple[float, Any]] = {}
CONN_TTL = 600.0
# the strict lookup (notes: where a person's notes live): successes only, briefly
_STRICT: Dict[str, Tuple[float, Dict[str, Any], float]] = {}   # (fresh until, answer, answered at)
STRICT_TTL = 30.0


def reset_cache() -> None:
    _CONN.clear()
    _STRICT.clear()


async def _connection(service: str) -> Dict[str, Any]:
    hit = _CONN.get(service)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        d = await brain._req("GET", brain._m(f"/v1/internal/connections/{service}"), timeout=10)
    except ApiError as e:
        log.warning("registro connettori %s non disponibile (%s)", service, e.code)
        d = {}
    _CONN[service] = (time.time() + CONN_TTL, d or {})
    return d or {}


def _pub(name: str) -> str:
    return (os.getenv(name) or "").strip().rstrip("/")


# `StoreError` (brain_core.files): readable by the model, already in Italian, without secrets. Its subclasses
# (NotFound, AccessDenied, Exists, NoSpace, TooLarge, Unavailable, Unsupported...) say what happened.


# ── Paperless-ngx ───────────────────────────────────────────────────────────

@dataclass
class PaperlessConf:
    url: str
    token: str


async def paperless_conf() -> Optional[PaperlessConf]:
    d = await _connection("paperless")
    c = d.get("config") or {}
    url = (c.get("url") or os.getenv("PAPERLESS_URL") or "").strip().rstrip("/")
    tok = (c.get("token") or os.getenv("PAPERLESS_TOKEN") or "").strip()
    return PaperlessConf(url, tok) if (url and tok) else None


def _pl_headers(c: PaperlessConf) -> dict:
    return {"Authorization": f"Token {c.token}", "Accept": "application/json"}


async def _pl(c: PaperlessConf, method: str, path: str, *, timeout: float = 15.0, **kw) -> httpx.Response:
    try:
        return await http.client().request(method, f"{c.url}{path}", headers=_pl_headers(c),
                                           timeout=timeout, **kw)
    except httpx.TimeoutException:
        raise StoreError("Paperless non risponde (timeout).")
    except httpx.HTTPError as e:
        raise StoreError(f"Paperless non raggiungibile ({type(e).__name__}).")


def paperless_user_tag(user_id: str) -> Optional[str]:
    """The user's routing tag (same rule as eri-brain-ingest,
    `PAPERLESS_TAG_USERS=bob=bob;family=family,famiglia`): so the
    document uploaded by Bob is attributed to her by the ingest."""
    for rule in (os.getenv("PAPERLESS_TAG_USERS") or "").split(";"):
        if "=" not in rule:
            continue
        uid, tags = rule.split("=", 1)
        if uid.strip().lower() == user_id:
            first = [t.strip() for t in tags.split(",") if t.strip()]
            return first[0] if first else None
    return None


async def paperless_find(c: PaperlessConf, kind: str, name: str) -> Optional[Tuple[int, str]]:
    """(id, name) of a tag/correspondent with the given name (case-insensitive);
    for correspondents also «contains», but only if the result is unique."""
    name = name.strip()
    if not name:
        return None
    r = await _pl(c, "GET", f"/api/{kind}/", params={"name__iexact": name, "page_size": 5})
    if r.status_code == 200:
        res = (r.json() or {}).get("results") or []
        if res:
            return int(res[0]["id"]), str(res[0].get("name") or name)
    if kind == "correspondents":
        r = await _pl(c, "GET", f"/api/{kind}/", params={"name__icontains": name, "page_size": 5})
        if r.status_code == 200:
            res = (r.json() or {}).get("results") or []
            if len(res) == 1:
                return int(res[0]["id"]), str(res[0].get("name") or name)
    return None


async def paperless_tag_ids(c: PaperlessConf, names: List[str]) -> Tuple[List[int], List[str], List[str]]:
    """(id, used, created). A tag that does not exist is created (it is like typing it
    by hand in the Paperless form); at most 6."""
    ids, used, created = [], [], []
    for n in names[:6]:
        n = re.sub(r"\s+", " ", n).strip()[:60]
        if not n:
            continue
        hit = await paperless_find(c, "tags", n)
        if hit is None:
            r = await _pl(c, "POST", "/api/tags/", json={"name": n})
            if r.status_code not in (200, 201):
                raise StoreError(f"Paperless: tag «{n}» non creato (HTTP {r.status_code}).")
            hit = (int(r.json()["id"]), n)
            created.append(n)
        if hit[0] not in ids:
            ids.append(hit[0])
            used.append(hit[1])
    return ids, used, created


async def paperless_upload(c: PaperlessConf, data: bytes, filename: str, mime: str,
                           title: str = "", tag_ids: Optional[List[int]] = None,
                           correspondent_id: Optional[int] = None) -> str:
    """`POST /api/documents/post_document/` → id of the consume task."""
    # dict (with lists for repeated fields): that is what httpx wants for async multipart
    form: Dict[str, Any] = {}
    if title:
        form["title"] = title[:128]
    if tag_ids:
        form["tags"] = [str(t) for t in tag_ids]
    if correspondent_id is not None:
        form["correspondent"] = str(correspondent_id)
    r = await _pl(c, "POST", "/api/documents/post_document/", timeout=UPLOAD_TIMEOUT_S,
                  data=form, files={"document": (filename, data, mime or "application/octet-stream")})
    if r.status_code not in (200, 201, 202):
        detail = ""
        try:
            detail = str(r.json())[:160]
        except ValueError:
            pass
        raise StoreError(f"Paperless ha rifiutato il file (HTTP {r.status_code}) {detail}".strip())
    try:
        task = r.json()
    except ValueError:
        task = r.text
    task = task.get("task_id") if isinstance(task, dict) else task
    return str(task or "").strip().strip('"')


async def paperless_task(c: PaperlessConf, task_id: str) -> Dict[str, Any]:
    """`{status: PENDING|STARTED|SUCCESS|FAILURE, document_id?, result?}`."""
    r = await _pl(c, "GET", "/api/tasks/", params={"task_id": task_id})
    if r.status_code != 200:
        return {"status": "UNKNOWN"}
    d = r.json()
    items = d if isinstance(d, list) else (d.get("results") or [])
    if not items:
        return {"status": "PENDING"}
    t = items[0]
    out = {"status": str(t.get("status") or "UNKNOWN").upper(),
           "result": str(t.get("result") or "")[:300]}
    if t.get("related_document"):
        out["document_id"] = str(t["related_document"])
    return out


def paperless_link(document_id: str) -> Optional[str]:
    base = _pub("PUBLIC_PAPERLESS_URL")
    return f"{base}/documents/{document_id}/details" if (base and document_id) else None


async def paperless_wait(c: PaperlessConf, task_id: str, budget_s: float) -> Dict[str, Any]:
    """Wait for consumption up to `budget_s` (Paperless does OCR: even minutes)."""
    end = time.monotonic() + budget_s
    st: Dict[str, Any] = {"status": "PENDING"}
    delay = 0.5
    while time.monotonic() < end:
        st = await paperless_task(c, task_id)
        if st["status"] in ("SUCCESS", "FAILURE", "REVOKED"):
            return st
        await asyncio.sleep(min(delay, max(0.0, end - time.monotonic())))
        delay = min(delay * 1.6, 5.0)
    return st


# ── Nextcloud (WebDAV) ──────────────────────────────────────────────────────

@dataclass
class FilesConf:
    """Where ONE person's files are: a connection to a file provider, as the registry describes it.

    `provider` is `nextcloud` (the layout `<url>/remote.php/dav/files/<user>/`), `webdav` (any server, `url` is the
    person's WebDAV root as the server shows it) or `local` (a folder of the server, `local_root`). Everything that
    touches files goes through `store` (a `brain_core.files.FileStore`); `dav`/`display` stay for the code that is
    Nextcloud-specific by nature (notes, trash, previews). The old name `FilesConf` is an alias."""
    url: str
    user: str
    password: str
    root: str = ""          # mandatory subfolder (fallback for whoever has no account)
    provider: str = "nextcloud"
    flavor: str = ""        # webdav only: generic | nextcloud | owncloud
    local_root: str = ""
    writable: bool = False
    _store: Any = field(default=None, repr=False, compare=False)

    @property
    def store(self) -> "_files.FileStore":
        if self._store is None:
            if self.provider == "local":
                self._store = _files.LocalDirStore(self.local_root, writable=self.writable)
            else:
                cfg = {"url": self.url, "user": self.user, "password": self.password, "flavor": self.flavor}
                self._store = _files.make_store(self.provider, cfg, client=http.client, root=self.root)
        return self._store

    @property
    def caps(self) -> "_files.Capabilities":
        return self.store.capabilities

    def dav(self, path: str = "") -> str:
        if self.provider == "local":
            raise _files.Unsupported("WebDAV", self.store.label)
        return self.store.dav(path)

    def display(self, path: str) -> str:
        """Path as the user sees it in the Files app (with the mandatory root)."""
        return "/" + "/".join(s for s in (self.root + "/" + path).split("/") if s)


NextcloudConf = FilesConf          # the old name: still imported by the Nextcloud-specific code


def _fallback_root(user_id: str) -> Optional[str]:
    for rule in (os.getenv("NEXTCLOUD_FALLBACK_ROOTS") or "").split(";"):
        if "=" in rule:
            uid, folder = rule.split("=", 1)
            if uid.strip().lower() == user_id and folder.strip().strip("/"):
                return folder.strip().strip("/")
    return None


async def connection_strict(service: str) -> Dict[str, Any]:
    """The connector registry, or an ApiError when it cannot be read.

    `_connection` turns a failure into "nobody has linked anything" and caches
    that for a while: fine for a feature that is merely absent, wrong for a
    decision that picks where a person's notes live (a lookup that failed must
    never read as «not linked»)."""
    hit = _STRICT.get(service)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        d = await brain._req("GET", brain._m(f"/v1/internal/connections/{service}"), timeout=10)
    except ApiError as e:
        if hit and time.time() - hit[2] < CONN_TTL:
            return hit[1]          # a past SUCCESS stands in while eri-brain-api restarts, as the plain lookup always did
        raise ApiError(503, "notes.unavailable", f"the connector registry is unreachable ({e.code})")
    d = d if isinstance(d, dict) else {}
    _STRICT[service] = (time.time() + STRICT_TTL, d, time.time())   # a failure is never cached as an answer
    return d


async def pingvin_conf(user_id: str) -> Dict[str, Any]:
    """The person's OWN Pingvin credentials (connector `pingvin`, SPEC §863): only their row, never somebody else's."""
    users = (await _connection("pingvin")).get("users") or {}
    c = users.get(user_id)
    return dict(c) if isinstance(c, dict) else {}


async def nextcloud_conf(user_id: str) -> Optional[FilesConf]:
    """The person's Nextcloud account (notes, trash, previews and the `nextcloud:` references need exactly this)."""
    return await _nextcloud_conf_in(await _connection("nextcloud"), user_id)


async def nextcloud_conf_strict(user_id: str) -> Optional[FilesConf]:
    """Like `nextcloud_conf`, but an unreadable registry raises instead of reading as «none»."""
    return await _nextcloud_conf_in(await connection_strict("nextcloud"), user_id)


async def _nextcloud_conf_in(d: Dict[str, Any], user_id: str) -> Optional[FilesConf]:
    users = d.get("users") or {}

    def mk(c: dict, root: str = "") -> Optional[FilesConf]:
        if c and c.get("url") and c.get("user") and c.get("password"):
            return FilesConf(str(c["url"]).rstrip("/"), str(c["user"]), str(c["password"]), root)
        return None
    own = mk(users.get(user_id) or {})
    if own is not None:
        return own
    root = _fallback_root(user_id)
    if root:
        reg = await brain.registry()
        primary = reg.get("primary") or ""
        return mk(users.get(primary) or {}, root)
    return None


# ── which file provider a person has (SPEC §784, block B) ────────────────────

def files_provider_order() -> List[str]:
    """The order in which a person's providers are tried: `FILES_PROVIDER_ORDER`, default `nextcloud,webdav,local`
    (a person who already has Nextcloud keeps it)."""
    raw = [x.strip().lower() for x in (os.getenv("FILES_PROVIDER_ORDER") or "").split(",") if x.strip()]
    order = [x for x in raw if x in _files.PROVIDERS]
    return order or ["nextcloud", "webdav", "local"]


async def webdav_conf(user_id: str) -> Optional[FilesConf]:
    """The person's generic WebDAV connection (connector `webdav`)."""
    c = ((await _connection("webdav")).get("users") or {}).get(user_id) or {}
    if c.get("url") and c.get("user") and c.get("password"):
        flavor = str(c.get("flavor") or "generic").strip().lower()
        flavor = flavor if flavor in _files.FLAVORS else "generic"
        return FilesConf(str(c["url"]).rstrip("/"), str(c["user"]), str(c["password"]), "",
                         provider="webdav", flavor=flavor)
    return None


def local_files_conf(user_id: str) -> Optional[FilesConf]:
    """A folder of the server declared by the operator for this person: `FILES_LOCAL_ROOTS="alice=/srv/alice;family=/srv/f"`,
    writable only for the ids listed in `FILES_LOCAL_RW` (default read-only)."""
    for rule in (os.getenv("FILES_LOCAL_ROOTS") or "").split(";"):
        if "=" in rule:
            uid, folder = rule.split("=", 1)
            if uid.strip().lower() == (user_id or "").lower() and folder.strip():
                rw = {x.strip().lower() for x in (os.getenv("FILES_LOCAL_RW") or "").split(",") if x.strip()}
                return FilesConf("", "", "", "", provider="local", local_root=folder.strip(),
                                 writable=(user_id or "").lower() in rw)
    return None


async def files_conf(user_id: str, *, remote_only: bool = False, writable: bool = False) -> Optional[FilesConf]:
    """The person's file provider, whichever it is (what «save to my cloud», project folders, agent backups and the
    `file:` references use). Nextcloud-specific code keeps calling `nextcloud_conf`. `remote_only`: skip a local folder. `writable`: skip a read-only one (what saving, backups and uploads need)."""
    for prov in files_provider_order():
        if remote_only and prov == "local":
            continue
        c = (await nextcloud_conf(user_id) if prov == "nextcloud"
             else await webdav_conf(user_id) if prov == "webdav" else local_files_conf(user_id))
        if c is not None and (not writable or c.caps.write):
            return c
    return None


async def _dav(c: FilesConf, method: str, url: str, *, timeout: float = 20.0, **kw) -> httpx.Response:
    """A raw WebDAV request for the code that is Nextcloud-specific (notes, previews). Errors are typed StoreErrors."""
    if c.provider == "local":
        raise _files.Unsupported("WebDAV", c.store.label)
    return await c.store.request(method, url, timeout=timeout, **kw)


def _fold(s: str) -> str:
    """Name comparison: case- and accent-insensitive, spaces collapsed."""
    return _files.fold(s)


async def list_dir(c: FilesConf, path: str) -> Optional[List[Tuple[str, bool]]]:
    """[(name, is_folder)] of the children of `path`; None if the folder does not exist."""
    kids = await c.store.children(path)
    return None if kids is None else [(e.name, e.is_dir) for e in kids]


@dataclass
class FolderMatch:
    path: str                     # resolved path (with the real capitalization), relative to the root
    missing: List[str]            # segmenti da creare (vuoto = esiste tutta)
    suggestions: List[str]        # similar folders, if a segment is missing


def _segments(folder: str) -> List[str]:
    segs = [s.strip() for s in re.split(r"[/\\]+", folder or "") if s.strip()]
    for s in segs:
        if s in (".", "..") or len(s) > 120 or re.search(r"[\x00-\x1f\x7f]", s):
            raise StoreError(f"Nome di cartella non valido: «{s[:40]}».")
    return segs


async def resolve_folder(c: FilesConf, folder: str) -> FolderMatch:
    """Resolve `folder` segment by segment against the EXISTING folders,
    ignoring case/accents («lavoro» → «Lavoro»). The first segment that is missing and
    the following ones end up in `missing` (to be created only with confirmation)."""
    import difflib
    segs = _segments(folder)
    cur: List[str] = []
    for i, seg in enumerate(segs):
        kids = await list_dir(c, "/".join(cur))
        dirs = [n for n, d in (kids or []) if d]
        hit = next((n for n in dirs if _fold(n) == _fold(seg)), None)
        if hit is None:
            folded = {_fold(n): n for n in dirs}
            near = difflib.get_close_matches(_fold(seg), list(folded), n=3, cutoff=0.6)
            near += [n for k, n in folded.items() if _fold(seg) in k and n not in near]
            return FolderMatch("/".join(cur + segs[i:]), segs[i:],
                               [folded.get(k, k) for k in near][:3])
        cur.append(hit)
    return FolderMatch("/".join(cur), [], [])


async def make_folders(c: FilesConf, base: str, missing: List[str]) -> None:
    cur = [s for s in base.split("/") if s][: len([s for s in base.split("/") if s]) - len(missing)]
    for seg in missing:
        cur.append(seg)
        await c.store.mkdir("/".join(cur))


async def exists(c: FilesConf, path: str) -> bool:
    return await c.store.exists(path)


_variant = _files.variant


async def free_name(c: FilesConf, folder: str, name: str,
                    known: Optional[List[str]] = None) -> str:
    """A free name in the folder: «x.pdf», then «x (2).pdf», «x (3).pdf»…
    Never overwrite. `known` = names already listed (avoids a PROPFIND per name)."""
    return await c.store.free_name(folder, name, known)


async def put_new(c: FilesConf, folder: str, name: str, data: bytes, mime: str) -> str:
    """Upload that does NOT overwrite (`If-None-Match: *`, a free name when it is taken meanwhile)."""
    return await c.store.write_new(folder, name, data, mime)


async def put_replace(c: FilesConf, folder: str, name: str, data: bytes, mime: str) -> str:
    """Upload that REPLACES the file (the provider may keep the previous versions): for a backup with a fixed name."""
    return await c.store.write_replace(folder, name, data, mime)


def nextcloud_link(c: FilesConf, folder: str, name: str) -> Optional[str]:
    """A link that opens the file in the provider's own web UI, or None when the provider has none."""
    return c.store.deep_link(folder, name) if c.caps.deep_link else None
