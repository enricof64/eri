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
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET

import httpx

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


class StoreError(Exception):
    """Error readable by the model (already in Italian, without secrets)."""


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
class NextcloudConf:
    url: str
    user: str
    password: str
    root: str = ""          # mandatory subfolder (fallback for whoever has no account)

    def dav(self, path: str = "") -> str:
        segs = [s for s in (self.root + "/" + path).split("/") if s]
        return (f"{self.url}/remote.php/dav/files/{quote(self.user)}/"
                + "/".join(quote(s) for s in segs))

    def display(self, path: str) -> str:
        """Path as the user sees it in the Files app (with the mandatory root)."""
        return "/" + "/".join(s for s in (self.root + "/" + path).split("/") if s)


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


async def nextcloud_conf(user_id: str) -> Optional[NextcloudConf]:
    return await _nextcloud_conf_in(await _connection("nextcloud"), user_id)


async def nextcloud_conf_strict(user_id: str) -> Optional[NextcloudConf]:
    """Like `nextcloud_conf`, but an unreadable registry raises instead of reading as «none»."""
    return await _nextcloud_conf_in(await connection_strict("nextcloud"), user_id)


async def _nextcloud_conf_in(d: Dict[str, Any], user_id: str) -> Optional[NextcloudConf]:
    users = d.get("users") or {}

    def mk(c: dict, root: str = "") -> Optional[NextcloudConf]:
        if c and c.get("url") and c.get("user") and c.get("password"):
            return NextcloudConf(str(c["url"]).rstrip("/"), str(c["user"]), str(c["password"]), root)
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


def _auth(c: NextcloudConf) -> httpx.BasicAuth:
    return httpx.BasicAuth(c.user, c.password)


async def _dav(c: NextcloudConf, method: str, url: str, *, timeout: float = 20.0,
               **kw) -> httpx.Response:
    try:
        return await http.client().request(method, url, auth=_auth(c), timeout=timeout, **kw)
    except httpx.TimeoutException:
        raise StoreError("Nextcloud non risponde (timeout).")
    except httpx.HTTPError as e:
        raise StoreError(f"Nextcloud non raggiungibile ({type(e).__name__}).")


_PROPFIND = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/>'
             b'</d:prop></d:propfind>')


def _fold(s: str) -> str:
    """Name comparison: case- and accent-insensitive, spaces collapsed."""
    s = unicodedata.normalize("NFKD", (s or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u02bc", "'"))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().casefold()


async def list_dir(c: NextcloudConf, path: str) -> Optional[List[Tuple[str, bool]]]:
    """[(name, is_folder)] of the children of `path`; None if the folder does not exist."""
    r = await _dav(c, "PROPFIND", c.dav(path).rstrip("/") + "/", headers={"Depth": "1"},
                   content=_PROPFIND)
    if r.status_code == 404:
        return None
    if r.status_code == 401:
        raise StoreError("Nextcloud ha rifiutato le credenziali del connettore.")
    if r.status_code != 207:
        raise StoreError(f"Nextcloud: elenco della cartella non riuscito (HTTP {r.status_code}).")
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError:
        raise StoreError("Nextcloud: risposta WebDAV illeggibile.")
    self_path = urlsplit(c.dav(path)).path.rstrip("/")
    out = []
    for resp in root.findall("{DAV:}response"):
        href = unquote(urlsplit((resp.findtext("{DAV:}href") or "").strip()).path).rstrip("/")
        if not href or href == unquote(self_path):
            continue
        is_dir = resp.find(".//{DAV:}resourcetype/{DAV:}collection") is not None
        out.append((href.rsplit("/", 1)[-1], is_dir))
    return out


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


async def resolve_folder(c: NextcloudConf, folder: str) -> FolderMatch:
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


async def make_folders(c: NextcloudConf, base: str, missing: List[str]) -> None:
    cur = [s for s in base.split("/") if s][: len([s for s in base.split("/") if s]) - len(missing)]
    for seg in missing:
        cur.append(seg)
        r = await _dav(c, "MKCOL", c.dav("/".join(cur)))
        if r.status_code not in (201, 405):          # 405 = esiste gia'
            raise StoreError(f"Nextcloud: cartella «{seg}» non creata (HTTP {r.status_code}).")


async def exists(c: NextcloudConf, path: str) -> bool:
    r = await _dav(c, "PROPFIND", c.dav(path), headers={"Depth": "0"}, content=_PROPFIND)
    if r.status_code in (207, 200):
        return True
    if r.status_code == 404:
        return False
    raise StoreError(f"Nextcloud: controllo del file non riuscito (HTTP {r.status_code}).")


def _variant(name: str, n: int) -> str:
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem or len(ext) > 10:
        return f"{name} ({n})"
    return f"{stem} ({n}).{ext}"


async def free_name(c: NextcloudConf, folder: str, name: str,
                    known: Optional[List[str]] = None) -> str:
    """A free name in the folder: «x.pdf», then «x (2).pdf», «x (3).pdf»…
    Never overwrite. `known` = names already listed (avoids a PROPFIND per name)."""
    taken = {_fold(n) for n in (known or [])}
    for n in range(1, 100):
        cand = name if n == 1 else _variant(name, n)
        if known is not None:
            if _fold(cand) not in taken:
                return cand
            continue
        if not await exists(c, f"{folder}/{cand}"):
            return cand
    raise StoreError("Troppi file con lo stesso nome in quella cartella.")


async def put_new(c: NextcloudConf, folder: str, name: str, data: bytes, mime: str) -> str:
    """PUT that does NOT overwrite: `If-None-Match: *` (412 if the file already exists,
    e.g. created by another client in the meantime) → move on to the next name."""
    for _ in range(5):
        r = await _dav(c, "PUT", c.dav(f"{folder}/{name}"), timeout=UPLOAD_TIMEOUT_S,
                       content=data, headers={"If-None-Match": "*",
                                              "Content-Type": mime or "application/octet-stream"})
        if r.status_code in (201, 204):
            return name
        if r.status_code == 412:
            name = await free_name(c, folder, name)
            continue
        if r.status_code == 507:
            raise StoreError("Nextcloud: spazio esaurito.")
        raise StoreError(f"Nextcloud: caricamento non riuscito (HTTP {r.status_code}).")
    raise StoreError("Nextcloud: il nome continua a risultare occupato, caricamento annullato.")


async def put_replace(c: NextcloudConf, folder: str, name: str, data: bytes, mime: str) -> str:
    """PUT that REPLACES the file (Nextcloud keeps the previous ones in its own
    file versions): for a backup that always has the same name."""
    r = await _dav(c, "PUT", c.dav(f"{folder}/{name}"), timeout=UPLOAD_TIMEOUT_S, content=data,
                   headers={"Content-Type": mime or "application/octet-stream"})
    if r.status_code in (200, 201, 204):
        return name
    if r.status_code == 507:
        raise StoreError("Nextcloud: spazio esaurito.")
    raise StoreError(f"Nextcloud: caricamento non riuscito (HTTP {r.status_code}).")


def nextcloud_link(c: NextcloudConf, folder: str, name: str) -> Optional[str]:
    base = _pub("PUBLIC_NEXTCLOUD_URL")
    if not base:
        return None
    d = c.display(folder)
    return f"{base}/index.php/apps/files/?dir={quote(d)}&scrollto={quote(name)}"
