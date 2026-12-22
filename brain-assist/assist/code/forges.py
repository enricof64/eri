# SPDX-License-Identifier: MPL-2.0
"""Git hosting connections of ERI Code: GitHub and Forgejo (SPEC §25.13).

The owner pastes a token (GitHub fine-grained PAT, Forgejo access token) in
the dashboard; it is stored ENCRYPTED with the same Fernet key as the MCP
secrets (`MCP_SECRET_KEY_FILE`, §19) and never returned by the API (only a
short prefix, the login it authenticates as and, when the forge says so, its
scopes and expiry). brain-assist decrypts it only to hand it to code-runner
for ONE approved push / PR / repo creation (`forge` in the finish request);
the approval payload stores the connection id, never the token.

Rules:
- owner only (`CODE_OWNERS`, never an unrestricted token);
- writes (add / remove a connection) only from the dashboard session
  (principal `web:<user>`), never with a bearer token — same rule as
  `/v1/ops-devices`: an agent holding one of the owner's tokens must not be
  able to plant a forge token of its choosing;
- SSRF guard on the Forgejo base URL: `https` and a public address, unless
  the host is listed in `CODE_FORGE_HOSTS` (e.g. the internal `forgejo`
  container), which may also use plain `http`. Redirects are never followed.

Configuration: `CODE_GITHUB_API` (default https://api.github.com),
`CODE_GITHUB_WEB` (https://github.com), `CODE_FORGE_HOSTS` (comma list of
hostnames allowed to be private/http), `CODE_FORGE_DEFAULT_URL` /
`CODE_FORGE_DEFAULT_PUBLIC_URL` (prefill for the Forgejo card, optional),
`CODE_FORGE_HOST_ALIASES` (other names of a forge host in remotes, §28.1).
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import socket
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

import httpx

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import http
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..mcp_client import crypto, netguard
from . import service as svc

log = logging.getLogger("brain-assist.code.forges")

PROVIDERS = ("github", "forgejo")
NAME_RX = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
PR_KIND = {"github": "draft", "forgejo": "wip"}


# ── configuration ───────────────────────────────────────────────────────────

def _csv(name: str) -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip())


def github_api() -> str:
    return (os.getenv("CODE_GITHUB_API") or "https://api.github.com").rstrip("/")


def github_web() -> str:
    return (os.getenv("CODE_GITHUB_WEB") or "https://github.com").rstrip("/")


def allowed_hosts() -> Tuple[str, ...]:
    return _csv("CODE_FORGE_HOSTS")


# ── URL validation (SSRF guard) ─────────────────────────────────────────────

def _resolve(host: str) -> List[str]:
    return list({ai[4][0] for ai in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})


def _syntax(url: str, field: str) -> Tuple[str, Any]:
    url = (url or "").strip().rstrip("/")
    try:
        p = urlsplit(url)
        p.port  # noqa: B018 - raises on a bad port
    except ValueError:
        raise ApiError(422, "code.connection_url", f"{field}: not a valid URL")
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ApiError(422, "code.connection_url", f"{field}: use an http(s) URL")
    if p.username or p.password or p.query or p.fragment:
        raise ApiError(422, "code.connection_url", f"{field}: no credentials, query or fragment in the URL")
    return url, p


async def validate_base_url(url: str) -> str:
    """The Forgejo base URL the SERVER will call. Allowed: hosts listed in
    `CODE_FORGE_HOSTS` (http or https), otherwise https to public addresses."""
    url, p = _syntax(url, "base_url")
    host = p.hostname.lower()
    if host in allowed_hosts():
        return url
    if p.scheme != "https":
        raise ApiError(422, "code.connection_url",
                       "base_url: plain http is allowed only for hosts in CODE_FORGE_HOSTS")
    await _vet_public(host)
    return url


async def _vet_public(host: str) -> List[str]:
    """Resolve [host] and require EVERY address to be global; returns the vetted addresses.
    Raises ApiError (the same two errors the Forgejo card shows)."""
    try:
        addrs = [host.strip("[]")] if _is_ip(host) else await asyncio.to_thread(_resolve, host)
    except OSError:
        raise ApiError(422, "code.connection_url", "base_url: host not found")
    for a in addrs:
        # BOTH checks must pass: `is_global` (what this function always asked, it also refuses the local-use NAT64
        # prefix 64:ff9b:1::/48) and the shared guard (NAT64 / IPv4-mapped judged by the IPv4 inside, metadata never,
        # IPv4-compatible and site-local refused). Never looser than before.
        ip = ipaddress.ip_address(a.split("%")[0])
        try:
            if not ip.is_global:
                raise netguard.BlockedURL("not public")
            netguard.check_ip(a, host, allowlist=False)
        except netguard.BlockedURL:
            raise ApiError(422, "code.connection_private",
                           "base_url points to a private address: add the host to CODE_FORGE_HOSTS")
    return addrs


def _trusted_host(host: str) -> bool:
    """Hosts the operator configured (CODE_FORGE_HOSTS, the GitHub API/web): not pinned, by design."""
    names = {urlsplit(u).hostname for u in (github_api(), github_web())}
    return host in allowed_hosts() or host in names


async def forge_get(url: str, *, headers: Dict[str, str], params: Optional[Dict[str, Any]] = None,
                    timeout: float = 20) -> httpx.Response:
    """GET [url] without a second DNS lookup between the SSRF check and the connection (rebinding).
    For a user-supplied host: resolve once, require every address to be global, then connect to the
    vetted IP, keeping the original `Host` header and TLS SNI/certificate name. A DEDICATED client per
    call, so the connection pool (keyed by the IP) never mixes two hosts behind one address.
    Redirects are never followed."""
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    if not host or _trusted_host(host):
        return await http.client().get(url, headers=headers, params=params, timeout=timeout,
                                       follow_redirects=False)
    addrs = sorted((x.split("%")[0] for x in await _vet_public(host)), key=lambda x: (":" in x, x))   # IPv4 first
    host_header = f"{host}:{p.port}" if p.port else host
    last: Optional[Exception] = None
    for ip in addrs:                  # every address is vetted: falling back to the next one stays safe
        ip_host = f"[{ip}]" if ":" in ip else ip
        netloc = f"{ip_host}:{p.port}" if p.port else ip_host
        pinned = urlunsplit((p.scheme, netloc, p.path, p.query, ""))
        try:
            async with httpx.AsyncClient(transport=http.TRANSPORT, follow_redirects=False,
                                         timeout=httpx.Timeout(timeout, connect=5.0)) as c:
                return await c.get(pinned, headers={**headers, "Host": host_header}, params=params,
                                   extensions={"sni_hostname": host})
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            last = e
    raise last or httpx.ConnectError("no address")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def validate_public_url(url: str) -> str:
    """Shown in links and matched against remotes; never fetched."""
    return _syntax(url, "public_url")[0] if (url or "").strip() else ""


# ── store ───────────────────────────────────────────────────────────────────

_SCHEMA = """CREATE TABLE IF NOT EXISTS code_connections (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, provider TEXT NOT NULL, label TEXT,
  base_url TEXT, public_url TEXT, token_enc TEXT NOT NULL, token_hint TEXT,
  login TEXT, check_json TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, updated REAL NOT NULL)"""


# SPEC §54.7: a connection of a WORK space (`space_id`; its `owner` is the
# work scope). It is either the space's own or a LINK to a person's saved
# connection (`linked_from` = that row, `linked_by` = the person): the token
# is never copied, it is read from the person's row at use time, and the link
# goes when either side does. NULL `space_id` = a personal connection, as before.
# SPEC §89: `kind` NULL = a pasted token; `app_user` = the person's
# «Connetti GitHub» (token read from github_users at use time, never copied
# here); `app_installation` = an installation of the App linked to a work
# space (`app_installation` = its id, token minted at use time).
_ADDED = (("space_id", "TEXT"), ("linked_from", "TEXT"), ("linked_by", "TEXT"), ("kind", "TEXT"),
          ("app_installation", "INTEGER"))
APP_KINDS = ("app_user", "app_installation")
_MIGRATED: set = set()


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = svc._db()
    try:
        c.execute(_SCHEMA)
        key = svc.cfg()["store"]
        if key not in _MIGRATED:
            have = {r[1] for r in c.execute("PRAGMA table_info(code_connections)").fetchall()}
            for col, decl in _ADDED:
                if col not in have:
                    c.execute(f"ALTER TABLE code_connections ADD COLUMN {col} {decl}")
            c.commit()
            _MIGRATED.add(key)
        with c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def rows(owner: str) -> List[Dict[str, Any]]:
    """A person's own connections (the personal space)."""
    return _q("SELECT * FROM code_connections WHERE owner=? AND space_id IS NULL "
              "ORDER BY provider, created", (owner,))


def get(owner: str, cid: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM code_connections WHERE owner=? AND id=? AND space_id IS NULL", (owner, cid))
    return r[0] if r else None


def space_rows(space_id: str) -> List[Dict[str, Any]]:
    """The connections of a work space (its own and the linked ones)."""
    return _q("SELECT * FROM code_connections WHERE space_id=? ORDER BY provider, created", (space_id,))


def space_get(space_id: str, cid: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM code_connections WHERE space_id=? AND id=?", (space_id, cid))
    return r[0] if r else None


def space_link_of(space_id: str, uid: str, personal_cid: str) -> Optional[Dict[str, Any]]:
    """The space's link of `uid`'s personal connection `personal_cid` (§54.7),
    so a client may name the connection by the id it knows (SPEC §126)."""
    r = _q("SELECT * FROM code_connections WHERE space_id=? AND linked_from=? AND linked_by=?",
           (space_id, personal_cid, uid))
    return r[0] if r else None


def hint(token: str) -> str:
    """A recognisable prefix, never enough to use: at most a quarter, max 12."""
    return token[:min(12, len(token) // 4)] + "…"


def public(r: Dict[str, Any]) -> Dict[str, Any]:
    check = json.loads(r.get("check_json") or "{}")
    out = {k: r.get(k) for k in ("id", "provider", "label", "login", "token_hint", "created", "updated")}
    out["base_url"] = r.get("base_url") if r["provider"] == "forgejo" else github_api()
    out["web_url"] = web_url(r)
    # the commit identity (SPEC §124.4) is for the runner, not for the screens
    # of a space the connection is linked to
    out["check"] = {k: v for k, v in check.items() if k not in ("email", "user_id")}
    if r.get("space_id"):              # SPEC §54.7 (personal rows: shape unchanged)
        out.update(space_id=r["space_id"], linked=bool(r.get("linked_from")),
                   linked_by=r.get("linked_by"))
    if r.get("kind") in APP_KINDS:     # SPEC §89: through the GitHub App, nothing pasted
        out.update(kind=r["kind"], app=True)
    return out


def web_url(r: Dict[str, Any]) -> str:
    if r["provider"] == "github":
        return github_web()
    return (r.get("public_url") or r.get("base_url") or "").rstrip("/")


def source_of(r: Dict[str, Any]) -> Dict[str, Any]:
    """The row a link reads its token from (itself when it is not a link)."""
    if r.get("linked_from"):
        src = get(str(r.get("linked_by") or ""), str(r["linked_from"]))
        if src is None:
            raise ApiError(409, "code.connection_link_broken",
                           "the linked connection was removed by its owner")
        return source_of(src)
    return r


def author_of(r: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The git commit author (`name`, `email`) for a connection row, when one
    can be determined: never fabricated, never raises. For an `app_user` row
    (SPEC §89) the person's own GitHub identity (`github_users.author`);
    otherwise the forge's /user answer stored by :func:`check_token` in
    `check_json`, with a GitHub noreply email synthesised when the forge did
    not give one but a numeric id and login are known."""
    try:
        src = source_of(r)
        if src.get("kind") == "app_user":
            from . import github_users
            return github_users.author(str(src.get("owner") or ""))
        check = json.loads(src.get("check_json") or "{}")
        name = str(check.get("name") or check.get("login") or "").strip()
        if not name:
            return None
        email = str(check.get("email") or "").strip()
        if not email and src.get("provider") == "github":
            uid, login = check.get("user_id"), str(check.get("login") or "")
            if isinstance(uid, int) and login:
                email = f"{uid}+{login}@users.noreply.github.com"
        if not email:
            return None
        return {"name": name, "email": email}
    except Exception:  # noqa: BLE001 - never block a push over author lookup
        return None


async def ready(r: Dict[str, Any]) -> None:
    """Before :func:`token_of` / :func:`forge_for` on a GitHub App row (SPEC
    §89): refresh the person's user token, or mint the installation's token.
    Nothing to do for a pasted token."""
    src = source_of(r)
    if src.get("kind") == "app_user":
        from . import github_users
        if await github_users.user_token(str(src["owner"])) is None:
            raise ApiError(409, "github.reconnect", "GitHub is not connected any more: connect GitHub again")
    elif src.get("kind") == "app_installation":
        from . import github_app
        await github_app.installation_token(int(src.get("app_installation") or 0))


def token_of(r: Dict[str, Any]) -> str:
    if r.get("kind") == "app_user":
        from . import github_users
        return github_users.cached_token(str(r["owner"]))
    if r.get("kind") == "app_installation":
        from . import github_app
        return github_app.cached_installation_token(int(r.get("app_installation") or 0))
    if r.get("linked_from"):
        # SPEC §54.7: a space's link reads the person's saved token, never a copy
        src = get(str(r.get("linked_by") or ""), str(r["linked_from"]))
        if src is None:
            raise ApiError(409, "code.connection_link_broken",
                           "the linked connection was removed by its owner")
        return token_of(src)
    try:
        tok = crypto.decrypt(r.get("token_enc"))
    except crypto.SecretError as e:
        raise ApiError(503, "code.connection_secret", str(e))
    if not tok:
        raise ApiError(503, "code.connection_secret", "stored token missing")
    return tok


# ── test a token against the forge ──────────────────────────────────────────

async def check_token(provider: str, base_url: str, token: str) -> Dict[str, Any]:
    """Who the token authenticates as. Never returns or logs the token."""
    if provider == "github":
        url = f"{github_api()}/user"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
    else:
        url = f"{base_url.rstrip('/')}/api/v1/user"
        headers = {"Authorization": f"token {token}", "Accept": "application/json"}
    out: Dict[str, Any] = {"ok": False, "checked": time.time()}
    try:
        r = await forge_get(url, headers=headers, timeout=15)
    except ApiError:
        raise                          # refused by the SSRF guard: say so, not "unreachable"
    except Exception as e:  # noqa: BLE001
        out["error"] = f"unreachable ({type(e).__name__})"
        return out
    out["status"] = r.status_code
    if 300 <= r.status_code < 400:
        out["error"] = "the server answered with a redirect (check the base URL)"
        return out
    if r.status_code in (401, 403):
        out["error"] = "token rejected (invalid, expired or missing permissions)"
        return out
    if r.status_code >= 400:
        out["error"] = f"HTTP {r.status_code}"
        return out
    try:
        d = r.json()
    except ValueError:
        out["error"] = "not a forge API answer (check the base URL)"
        return out
    login = str((d or {}).get("login") or (d or {}).get("username") or "")
    if not login:
        out["error"] = "not a forge API answer (check the base URL)"
        return out
    out.update(ok=True, login=login)
    try:
        out["user_id"] = int((d or {}).get("id"))
    except (TypeError, ValueError):
        pass
    name = str((d or {}).get("name") or (d or {}).get("full_name") or "").strip()
    if name:
        out["name"] = name
    email = str((d or {}).get("email") or "").strip()
    if email:
        out["email"] = email
    if provider == "github":
        scopes = r.headers.get("x-oauth-scopes")
        out["kind"] = ("fine_grained" if token.startswith("github_pat_")
                       else "classic" if token.startswith("ghp_") else "other")
        if scopes is not None:
            out["scopes"] = [s.strip() for s in scopes.split(",") if s.strip()]
        exp = r.headers.get("github-authentication-token-expiration")
        if exp:
            out["expires"] = exp
    return out


# ── remotes ↔ connections ───────────────────────────────────────────────────

_SCP_RX = re.compile(r"^[A-Za-z0-9._-]+@([A-Za-z0-9.-]+):(.+)$")


def parse_remote(url: str) -> Optional[Tuple[str, str, str]]:
    """(host, owner, repo) of a remote URL (https, ssh://, scp-like)."""
    url = (url or "").strip()
    m = _SCP_RX.match(url)
    if m:
        host, path = m.group(1), m.group(2)
    elif "://" in url:
        try:
            p = urlsplit(url)
        except ValueError:
            return None
        host, path = p.hostname or "", p.path
    else:
        return None
    parts = [x for x in path.strip("/").split("/") if x]
    if len(parts) < 2 or not host:
        return None
    owner, repo = parts[-2], re.sub(r"\.git$", "", parts[-1])
    if not (NAME_RX.match(owner) and NAME_RX.match(repo)):
        return None
    return host.lower(), owner, repo


def host_aliases() -> Dict[str, str]:
    """`CODE_FORGE_HOST_ALIASES` ("192.0.2.5=forgejo.example.org,…"): remote
    hosts that are another name of a forge (an ssh remote by LAN IP, say), so
    the catalog and the PR targets recognise them (SPEC §28.1)."""
    out: Dict[str, str] = {}
    for part in os.getenv("CODE_FORGE_HOST_ALIASES", "").split(","):
        a, _, b = part.partition("=")
        if a.strip() and b.strip():
            out[a.strip().lower()] = b.strip().lower()
    return out


def canon_host(host: str) -> str:
    h = (host or "").lower()
    return host_aliases().get(h, h)


def _hosts(r: Dict[str, Any]) -> set:
    urls = [github_web()] if r["provider"] == "github" else [r.get("base_url") or "", r.get("public_url") or ""]
    return {canon_host(urlsplit(u).hostname or "") for u in urls if u}


def targets(owner: str, remotes: List[Dict[str, Any]],
            conns: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Every (remote, connection) pair whose host matches: where the session
    can push. `origin` first (the runner sends it first)."""
    conns = rows(owner) if conns is None else conns
    out = []
    for rem in remotes or []:
        parsed = parse_remote(str(rem.get("url") or ""))
        if not parsed:
            continue
        host, o, repo = parsed
        host = canon_host(host)
        for c in conns:
            if host in _hosts(c):
                out.append({"connection_id": c["id"], "provider": c["provider"], "label": c.get("label") or "",
                            "remote": rem.get("name"), "owner": o, "repo": repo,
                            "url": f"{web_url(c)}/{o}/{repo}"})
    return out


def choose(owner: str, remotes: List[Dict[str, Any]], connection_id: Optional[str] = None,
           remote: Optional[str] = None) -> Optional[Dict[str, Any]]:
    return pick(targets(owner, remotes), connection_id, remote)


def pick(ts: List[Dict[str, Any]], connection_id: Optional[str] = None,
         remote: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The first target matching the chosen connection / remote."""
    if connection_id:
        ts = [t_ for t_ in ts if t_["connection_id"] == connection_id]
    if remote:
        ts = [t_ for t_ in ts if t_["remote"] == remote]
    return ts[0] if ts else None


def forge_for(r: Dict[str, Any], owner: str, repo: str, private: bool = True) -> Dict[str, Any]:
    """The `forge` object code-runner gets for one approved call (with the token)."""
    if r["provider"] == "github":
        api, git_url, pub = github_api(), github_web(), github_web()
    else:
        base = (r.get("base_url") or "").rstrip("/")
        api, git_url, pub = f"{base}/api/v1", base, web_url(r)
    # an App token (user or installation) authenticates git as x-access-token
    user = "x-access-token" if source_of(r).get("kind") in APP_KINDS else r.get("login") or ""
    out = {"provider": r["provider"], "api_url": api, "git_url": git_url, "public_url": pub,
           "token": token_of(r), "username": user, "owner": owner, "repo": repo,
           "private": bool(private)}
    author = author_of(r)
    if author is not None:
        out["author"] = author
    return out


def capabilities(owner: str, conns: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    conns = rows(owner) if conns is None else conns
    out: Dict[str, Any] = {}
    for prov in PROVIDERS:
        mine = [c for c in conns if c["provider"] == prov]
        usable = [c for c in mine if json.loads(c.get("check_json") or "{}").get("ok")]
        # SPEC §89: the App cannot create repositories (no Administration permission)
        pasted = [c for c in usable if c.get("kind") not in APP_KINDS]
        out[prov] = {"connected": bool(mine), "usable": bool(usable), "push": bool(usable), "pr": bool(usable),
                     "create_repo": bool(pasted), "pr_kind": PR_KIND[prov],
                     "connections": [{"id": c["id"], "label": c.get("label") or "", "login": c.get("login"),
                                      "web_url": web_url(c), **({"app": True} if c.get("kind") in APP_KINDS
                                                               else {})} for c in mine]}
    return out


# ── API ─────────────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/code")


def _is_web(p: Principal) -> bool:
    return not p.unrestricted and p.token_name == f"web:{p.user_id}"


def _web_only(p: Principal) -> None:
    if not _is_web(p):
        raise ApiError(403, "code.web_only",
                       "forge connections can only be changed from the dashboard, not with a token")


class ConnectionIn(BaseModel):
    provider: str = Field(pattern="^(github|forgejo)$")
    token: str = Field(min_length=8, max_length=400, repr=False)
    base_url: str = Field("", max_length=300)
    public_url: str = Field("", max_length=300)
    label: str = Field("", max_length=60)


async def _space_role(p: Principal, space_id: str) -> Dict[str, Any]:
    """The person's membership of a work space named in the request (404 for a
    non-member, like every space route)."""
    from .. import spaces
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "code.connection_from_personal",
                       "manage forge connections from the personal profile")
    return await spaces.context_of(space_id, p.user_id)


async def _audit(space_id: str, who: str, action: str, target: str, **detail: Any) -> None:
    """A row in the space's audit (names only, never a token)."""
    from .. import brain
    try:
        await brain.space_audit(space_id, who, action, target, detail)
    except ApiError as e:
        log.warning("code: space audit %s not written (%s)", action, e.code)


@router.get("/connections")
async def list_connections(space_id: str = "", p: Principal = Depends(require_principal)):
    sp = getattr(p, "space", None)
    if sp is not None and not space_id:
        # SPEC §55: inside a work space, the connections its sessions push
        # through (managed from the personal profile, §54.7)
        svc.require_code(p)
        return {"connections": [public(r) for r in space_rows(sp.id)], "space_id": sp.id,
                "can_manage": False, "encryption": crypto.available()}
    svc.require_owner(p)
    if space_id:
        # SPEC §54.7: the connections a work space's repos may use
        ctx = await _space_role(p, space_id)
        return {"connections": [public(r) for r in space_rows(space_id)],
                "space_id": space_id,
                "can_manage": _is_web(p) and ctx.get("role") in ("owner", "admin"),
                "encryption": crypto.available()}
    return {"connections": [public(r) for r in rows(p.user_id)],
            "can_manage": _is_web(p), "encryption": crypto.available(),
            "defaults": {"github_api": github_api(), "github_web": github_web(),
                         "forgejo_url": os.getenv("CODE_FORGE_DEFAULT_URL", ""),
                         "forgejo_public_url": os.getenv("CODE_FORGE_DEFAULT_PUBLIC_URL", ""),
                         "forgejo_hosts": list(allowed_hosts())}}


@router.post("/connections")
async def create_connection(req: ConnectionIn, p: Principal = Depends(require_principal)):
    svc.require_owner(p)
    _web_only(p)
    if not crypto.available():
        raise ApiError(503, "code.connection_secret",
                       "no encryption key configured (MCP_SECRET_KEY / MCP_SECRET_KEY_FILE)")
    token = req.token.strip()
    if any(ch.isspace() for ch in token):
        raise ApiError(422, "code.connection_token", "the token contains spaces")
    base = public_url = ""
    if req.provider == "forgejo":
        base = await validate_base_url(req.base_url)
        public_url = validate_public_url(req.public_url)
    check = await check_token(req.provider, base, token)
    if not check.get("ok"):
        raise ApiError(422, "code.connection_test_failed", f"connection test failed: {check.get('error')}")
    now = time.time()
    cid = uuid.uuid4().hex[:12]
    _q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, token_hint,"
       " login, check_json, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
       (cid, p.user_id, req.provider, req.label.strip(), base, public_url, crypto.encrypt(token), hint(token),
        check.get("login"), json.dumps(check), now, now))
    log.info("code: %s connection %s added for %s (as %s)", req.provider, cid, p.user_id, check.get("login"))
    return public(get(p.user_id, cid) or {})


@router.post("/connections/{cid}/test")
async def test_connection(cid: str, p: Principal = Depends(require_principal)):
    svc.require_owner(p)
    r = get(p.user_id, cid)
    if r is None:
        raise ApiError(404, "code.connection_not_found", "no such connection")
    base = ""
    if r["provider"] == "forgejo":
        base = await validate_base_url(r.get("base_url") or "")
    await ready(r)
    check = await check_token(r["provider"], base, token_of(r))
    login = check.get("login") or r.get("login")
    _q("UPDATE code_connections SET check_json=?, login=?, updated=? WHERE id=?",
       (json.dumps(check), login, time.time(), cid))
    return public(get(p.user_id, cid) or {})


@router.delete("/connections/{cid}")
async def delete_connection(cid: str, p: Principal = Depends(require_principal)):
    svc.require_owner(p)
    _web_only(p)
    if (get(p.user_id, cid) or {}).get("kind") == "app_user":
        raise ApiError(409, "code.connection_app", "this is «Connetti GitHub»: disconnect it in Settings → GitHub")
    n = len(_q("SELECT 1 FROM code_connections WHERE owner=? AND id=? AND space_id IS NULL",
               (p.user_id, cid)))
    if n:
        # its links into work spaces go with it (they never held the token)
        for link in _q("SELECT id, space_id FROM code_connections WHERE linked_from=? AND linked_by=?",
                       (cid, p.user_id)):
            _q("DELETE FROM code_connections WHERE id=?", (link["id"],))
            log.info("code: link %s of connection %s to %s removed with it", link["id"], cid,
                     link["space_id"])
            await _audit(link["space_id"], p.user_id, "connection.unlink", link["id"],
                         reason="source_deleted")
    _q("DELETE FROM code_connections WHERE owner=? AND id=? AND space_id IS NULL", (p.user_id, cid))
    return {"deleted": bool(n)}


class LinkIn(BaseModel):
    space_id: str = Field(min_length=3, max_length=64)


@router.post("/connections/{cid}/spaces", status_code=201)
async def link_connection(cid: str, req: LinkIn, p: Principal = Depends(require_principal)):
    """Use a saved GitHub/Forgejo connection in a work space (SPEC §54.7,
    owner decision 4: «reuse a saved connection»). The space gets a LINK,
    never a copy of the token; audited in the space."""
    svc.require_owner(p)
    _web_only(p)
    ctx = await _space_role(p, req.space_id)
    if ctx.get("role") not in ("owner", "admin"):
        raise ApiError(403, "code.connection_space_role", "only a space owner or admin can add its tools")
    src = get(p.user_id, cid)
    if src is None:
        raise ApiError(404, "code.connection_not_found", "no such connection")
    if _q("SELECT 1 FROM code_connections WHERE linked_from=? AND space_id=?", (cid, req.space_id)):
        raise ApiError(409, "code.connection_linked", "this connection is already linked to the space")
    scope = str((ctx.get("space") or {}).get("scope_id") or "")
    if not scope:
        raise ApiError(503, "code.connection_space", "the space has no scope")
    lid, now = uuid.uuid4().hex[:12], time.time()
    _q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
       "token_hint, login, check_json, created, updated, space_id, linked_from, linked_by) "
       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
       (lid, scope, src["provider"], src.get("label") or "", src.get("base_url") or "",
        src.get("public_url") or "", "", src.get("token_hint"), src.get("login"),
        src.get("check_json") or "{}", now, now, req.space_id, cid, p.user_id))
    log.info("code: %s connection %s of %s linked to %s as %s", src["provider"], cid, p.user_id,
             req.space_id, lid)
    await _audit(req.space_id, p.user_id, "connection.link", lid, provider=src["provider"],
                 login=src.get("login") or "")
    return public(space_get(req.space_id, lid) or {})


@router.delete("/connections/{cid}/spaces/{space_id}")
async def unlink_connection(cid: str, space_id: str, p: Principal = Depends(require_principal)):
    """Remove a work space's link (by the person who linked it, or a space
    owner/admin); the person's own connection stays."""
    svc.require_owner(p)
    _web_only(p)
    ctx = await _space_role(p, space_id)
    r = space_get(space_id, cid)
    if r is None or not r.get("linked_from"):
        raise ApiError(404, "code.connection_not_found", "no such connection")
    if r.get("linked_by") != p.user_id and ctx.get("role") not in ("owner", "admin"):
        raise ApiError(403, "code.connection_space_role", "only who linked it or a space admin")
    _q("DELETE FROM code_connections WHERE id=? AND space_id=?", (cid, space_id))
    log.info("code: link %s removed from %s by %s", cid, space_id, p.user_id)
    await _audit(space_id, p.user_id, "connection.unlink", cid, provider=r["provider"])
    return {"deleted": True}


@router.get("/capabilities")
async def get_capabilities(p: Principal = Depends(require_principal)):
    """What ERI Chat's Code UI may offer at the end of a session."""
    sp = getattr(p, "space", None)
    if sp is not None:
        # SPEC §55: a work session pushes to its project's primary through the
        # space's connections; no new repositories, no in-place edits
        svc.require_code(p)
        return {"providers": capabilities("", space_rows(sp.id)), "can_manage": False,
                "space_id": sp.id,
                "finish_actions": {"worktree": ["keep", "discard", "pr"]}}
    svc.require_owner(p)
    caps = capabilities(p.user_id)
    from . import github_app
    app = await github_app.offer(p.user_id)
    if app is not None:
        # SPEC §88: the install's GitHub App, a target of a draft PR (not of a new repository)
        gh = caps["github"]
        gh.update(usable=True, push=True, pr=True)
        gh["connections"] = gh["connections"] + [app]
    return {"providers": caps, "can_manage": _is_web(p),
            "finish_actions": {"worktree": ["keep", "discard", "pr"], "new": ["keep", "discard", "publish"],
                               "direct": ["keep", "discard"]}}
