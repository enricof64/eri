# SPDX-License-Identifier: MPL-2.0
"""«Connetti GitHub» for every person of the install (SPEC §89,
docs/design/github-app.md §7).

One GitHub App per instance — the operator's (env, ``GITHUB_APP_*``) or the
one an administrator made with the manifest flow (§72). Every person taps
«Connetti GitHub», signs in on GitHub, picks all or some repositories, comes
back: from then on ERI Chat, Lavoro and ERI Code reach GitHub as them. No token
is ever pasted.

Two kinds of token, chosen by who the action belongs to:

* **user-to-server** (``ghu_…``, 8 h, refreshed with a 6-month refresh token):
  what a PERSON does — their ERI Code push and draft PR, ERI Chat reading their
  issues and PRs. GitHub shows «<person> via <App>», and it can never see more
  than the person can.
* **installation** (``ghs_…``, 1 h, minted on demand, never stored): what a
  WORK SPACE does as a bot — its tracker sync, its ERI Code sessions. Only an
  installation a space owner/admin linked to that space, and only if that
  person can access it on GitHub.

Rules:

* the sign-in is GitHub's OAuth web flow with a ``state`` that is random,
  single-use, 10 minutes, and bound to the person who started it; the
  callback is accepted only from that person's dashboard session (an agent
  holding one of their tokens cannot link a GitHub account of its choosing);
* the user token and its refresh token are encrypted at rest (``MCP_SECRET_KEY``)
  and never returned, logged or put in a URL;
* «Disconnetti» revokes the grant on GitHub, then forgets everything here
  (the person's links into work spaces go with it);
* the DEVICE FLOW (SPEC §996) is the second way in, for installs that have only
  the App's public client id: no client secret, no callback URL, no private key;
* the App's webhook keeps this in step: an uninstalled installation is
  unlinked everywhere, a revoked authorization disconnects the person.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote, urlencode

import httpx
from fastapi import APIRouter, Body, Depends

from .. import authz, http
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..mcp_client import crypto
from . import forges
from . import github_app as ga

log = logging.getLogger("brain-assist.code.github_users")
router = APIRouter(prefix="/v1/github")

STATE_TTL_S = 600
# The public client id of the shared "ERI" GitHub App (docs/operate/github-app.md), the default of every
# instance that does not set GITHUB_APP_CLIENT_ID. A client id is public by design (no secret). EMPTY until the
# maintainer has created the App: nothing is invented here.
DEFAULT_CLIENT_ID = ""
DEFAULT_SLUG = ""
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
DEVICE_START_MAX = 5           # flows a person may start ...
DEVICE_START_WINDOW_S = 600    # ... in this window
DEVICE_FAILS_MAX = 4           # consecutive unreachable polls before the flow is an error
DEVICE_KEEP_S = 3600
REVOKE_URL = "https://github.com/settings/apps/authorizations"
REFRESH_MARGIN_S = 600         # refresh a user token this long before it expires
STATE_PREFIX = "gh1."          # tells the dashboard's return page which flow came back
_LOCKS: Dict[str, asyncio.Lock] = {}
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS gh_users (user_id TEXT PRIMARY KEY, gh_id INTEGER, login TEXT, "
    "access_enc TEXT, access_exp REAL, refresh_enc TEXT, refresh_exp REAL, broken TEXT, "
    "created REAL, updated REAL)",
    "CREATE TABLE IF NOT EXISTS gh_user_installs (user_id TEXT NOT NULL, installation_id INTEGER NOT NULL, "
    "account TEXT, account_type TEXT, repository_selection TEXT, html_url TEXT, updated REAL, "
    "PRIMARY KEY (user_id, installation_id))",
    "CREATE TABLE IF NOT EXISTS gh_states (state TEXT PRIMARY KEY, who TEXT NOT NULL, created REAL NOT NULL)",
    # device flow (SPEC §996): `device_enc` is the device_code, encrypted, never returned
    "CREATE TABLE IF NOT EXISTS gh_device (id TEXT PRIMARY KEY, who TEXT NOT NULL, device_enc TEXT, user_code TEXT, "
    "verification_uri TEXT, expires_at REAL, interval_s REAL, next_poll REAL, state TEXT, fails INTEGER DEFAULT 0, "
    "created REAL)",
)
_ADDED = (("flow", "TEXT"), ("name", "TEXT"), ("avatar", "TEXT"))     # gh_users: how it was obtained, who
_MIGRATED: set = set()


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    import sqlite3
    with ga._lock:
        c = sqlite3.connect(ga._path(), timeout=5)
        c.row_factory = sqlite3.Row
        try:
            for s in _SCHEMA:
                c.execute(s)
            if ga._path() not in _MIGRATED:
                have = {r[1] for r in c.execute("PRAGMA table_info(gh_users)").fetchall()}
                for col, decl in _ADDED:
                    if col not in have:
                        c.execute(f"ALTER TABLE gh_users ADD COLUMN {col} {decl}")
                c.commit()
                _MIGRATED.add(ga._path())
            with c:
                return [dict(r) for r in c.execute(sql, args).fetchall()]
        finally:
            c.close()


# ── configuration ────────────────────────────────────────────────────────────

def oauth() -> Optional[Dict[str, str]]:
    """What the sign-in needs, or None when this install cannot offer it: the
    App, its client id and secret, the page GitHub sends people back to, and
    the encryption key for the tokens."""
    if not ga.enabled():
        return None
    row = ga.app_row()
    if row is None:
        return None
    cid, sec = str(row.get("client_id") or ""), ga.secret(row, "client_secret")
    cb = str(row.get("callback_url") or "")
    if not (cid and sec and cb.startswith("https://") and row.get("slug") and crypto.available()):
        return None
    return {"client_id": cid, "client_secret": sec, "callback_url": cb, "slug": str(row["slug"])}


def device_cfg() -> Optional[Dict[str, str]]:
    """What the DEVICE FLOW needs (SPEC §996): the App's public client id and the key that encrypts the
    tokens. No secret, no callback, no private key. The slug (for the installation link) is optional."""
    cid = os.getenv("GITHUB_APP_CLIENT_ID", "").strip() or DEFAULT_CLIENT_ID
    if not cid or not crypto.available():
        return None
    return {"client_id": cid, "slug": os.getenv("GITHUB_APP_SLUG", "").strip() or DEFAULT_SLUG}


def installation_links() -> bool:
    """A work space can use an installation only when this install holds the App's private key (it mints
    the installation tokens): never on a device-only install."""
    return bool(ga.enabled() and ga.app_row())


def available() -> bool:
    """This install offers «Connetti GitHub»: the web sign-in or the device flow."""
    return oauth() is not None or device_cfg() is not None


def _slug() -> str:
    return str((oauth() or device_cfg() or {}).get("slug") or "")


def install_url(slug: str) -> str:
    return f"{forges.github_web()}/apps/{quote(slug)}/installations/new"


# ── who may ──────────────────────────────────────────────────────────────────

def _person(p: Principal) -> str:
    """A person, in their personal space: never a service token, a shared
    conversation or a work-space principal."""
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "github.personal_only", "connect GitHub from the personal profile")
    if authz.is_service(p) or getattr(p, "speaker", ""):
        raise ApiError(403, "github.person_only", "a person connects their own GitHub")
    return p.user_id


def _is_web(p: Principal) -> bool:
    return not p.unrestricted and p.token_name == f"web:{p.user_id}"


# ── GitHub calls ─────────────────────────────────────────────────────────────

def _headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


async def api(method: str, path: str, token: str, body: Optional[Dict[str, Any]] = None) -> Any:
    """One GitHub API call with a user or installation token. Errors never
    carry the token (only the status)."""
    try:
        r = await http.client().request(method, forges.github_api() + path, headers=_headers(token),
                                        json=body, timeout=20.0, follow_redirects=False)
    except httpx.HTTPError as e:
        raise ApiError(502, "github.unreachable", type(e).__name__)
    if r.status_code == 401:
        raise ApiError(409, "github.reconnect", "GitHub refused the token: connect GitHub again")
    if r.status_code in (403, 404):
        raise ApiError(404, "github.not_found", "not found on GitHub, or not shared with the App")
    if r.status_code == 422:
        raise ApiError(422, "github.invalid", "GitHub refused the request (422)")
    if r.status_code >= 300:
        raise ApiError(502, "github.upstream", f"HTTP {r.status_code}")
    if r.status_code == 204 or not r.content:
        return {}
    try:
        return r.json()
    except ValueError:
        raise ApiError(502, "github.upstream", "not JSON")


async def _oauth_token(cfg: Dict[str, str], fields: Dict[str, str]) -> Dict[str, Any]:
    """GitHub's token endpoint (code or refresh). It answers 200 with `error`
    on failure; neither the code nor any token is ever logged. `client_secret`
    is sent only when the install has one (a device-flow token refreshes without)."""
    data = {"client_id": cfg["client_id"], **fields}
    if cfg.get("client_secret"):
        data["client_secret"] = cfg["client_secret"]
    try:
        r = await http.client().post(f"{forges.github_web()}/login/oauth/access_token",
                                     headers={"Accept": "application/json"}, timeout=20.0,
                                     follow_redirects=False,
                                     data=data)
    except httpx.HTTPError as e:
        raise ApiError(502, "github.unreachable", type(e).__name__)
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code >= 300 or not isinstance(d, dict) or d.get("error") or not d.get("access_token"):
        err = str((d or {}).get("error") or f"HTTP {r.status_code}")[:60] if isinstance(d, dict) else "bad answer"
        raise ApiError(409, "github.oauth", f"GitHub refused the sign-in ({err})")
    return d


def _expiries(d: Dict[str, Any], now: float) -> Tuple[Optional[float], Optional[float]]:
    """(access, refresh) expiry; None when the App issues non-expiring tokens."""
    def one(k: str) -> Optional[float]:
        try:
            v = int(d.get(k) or 0)
        except (TypeError, ValueError):
            v = 0
        return now + v if v > 0 else None
    return one("expires_in"), one("refresh_token_expires_in")


# ── the person's GitHub ──────────────────────────────────────────────────────

def user_row(user_id: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM gh_users WHERE user_id=?", (user_id,))
    return r[0] if r else None


def author(user_id: str) -> Optional[Dict[str, str]]:
    """The git commit author (`name`, `email`) for a person connected through
    «Connetti GitHub», from the row's `gh_id`/`login` (a GitHub noreply
    address, like GitHub itself uses); None when they are not connected."""
    r = user_row(user_id)
    gh_id, login = (r or {}).get("gh_id"), str((r or {}).get("login") or "")
    if not r or not gh_id or not login:
        return None
    return {"name": login, "email": f"{gh_id}+{login}@users.noreply.github.com"}


def cached_token(user_id: str) -> str:
    """The person's user token if it is still good, for the sync callers of
    ``forges.token_of`` (``forges.ready`` refreshed it just before)."""
    r = user_row(user_id)
    if r is None or r.get("broken"):
        raise ApiError(409, "github.reconnect", "GitHub is not connected: connect GitHub again")
    exp = r.get("access_exp")
    if exp is not None and float(exp) - 60 < time.time():
        raise ApiError(409, "github.token_expired", "the GitHub token expired: try again")
    try:
        tok = crypto.decrypt(r.get("access_enc")) or ""
    except crypto.SecretError as e:
        raise ApiError(503, "github.secret", str(e))
    if not tok:
        raise ApiError(409, "github.reconnect", "GitHub is not connected: connect GitHub again")
    return tok


async def user_token(user_id: str) -> Optional[Tuple[str, float, str]]:
    """(token, expiry, login) of the person's GitHub, refreshed when it is
    near its expiry; None when they have not connected GitHub, or the
    connection broke (they are then asked to connect again). Refresh tokens
    are single use: one refresh per person at a time."""
    if not user_id or user_row(user_id) is None:
        return None
    lock = _LOCKS.setdefault(user_id, asyncio.Lock())
    async with lock:
        r = user_row(user_id)
        if r is None or r.get("broken"):
            return None
        now = time.time()
        exp = r.get("access_exp")
        if exp is None or float(exp) - REFRESH_MARGIN_S > now:
            try:
                tok = crypto.decrypt(r.get("access_enc")) or ""
            except crypto.SecretError:
                return None
            return (tok, float(exp or 0), str(r.get("login") or "")) if tok else None
        cfg = oauth()
        if r.get("flow") == "device":           # refreshed with the client id alone (docs: no secret needed)
            cfg = device_cfg()
        rexp = r.get("refresh_exp")
        if cfg is None or not r.get("refresh_enc") or (rexp is not None and float(rexp) < now):
            _mark_broken(user_id, "expired")
            return None
        try:
            ref = crypto.decrypt(r.get("refresh_enc")) or ""
            d = await _oauth_token(cfg, {"grant_type": "refresh_token", "refresh_token": ref})
        except crypto.SecretError:
            _mark_broken(user_id, "secret")
            return None
        except ApiError as e:
            if e.code == "github.oauth":        # bad_refresh_token: revoked or already used
                _mark_broken(user_id, "refresh_refused")
            log.warning("github: refreshing %s's token failed (%s)", user_id, e.code)
            return None
        _save_tokens(user_id, d, now)
        log.info("github: %s's user token refreshed", user_id)
        return str(d["access_token"]), float(_expiries(d, now)[0] or 0), str(r.get("login") or "")


def _save_tokens(user_id: str, d: Dict[str, Any], now: float) -> None:
    aexp, rexp = _expiries(d, now)
    ref = str(d.get("refresh_token") or "")
    _q("UPDATE gh_users SET access_enc=?, access_exp=?, refresh_enc=?, refresh_exp=?, broken=NULL, updated=? "
       "WHERE user_id=?", (crypto.encrypt(str(d["access_token"])), aexp, crypto.encrypt(ref) if ref else None,
                           rexp, now, user_id))


def _mark_broken(user_id: str, why: str) -> None:
    _q("UPDATE gh_users SET broken=?, access_enc=NULL, refresh_enc=NULL, updated=? WHERE user_id=?",
       (why, time.time(), user_id))
    _conn_check(user_id, False, why)


def installations_of(user_id: str) -> List[Dict[str, Any]]:
    return _q("SELECT * FROM gh_user_installs WHERE user_id=? ORDER BY account", (user_id,))


async def sync_installations(user_id: str) -> List[Dict[str, Any]]:
    """The App's installations the person can access, from GitHub (their
    token decides), saved for the card and the space links."""
    got = await user_token(user_id)
    if got is None:
        return installations_of(user_id)
    d = await api("GET", "/user/installations?per_page=100", got[0])
    app_id = (ga.app_row() or {}).get("app_id")
    now = time.time()
    seen = []
    for i in (d or {}).get("installations") or []:
        if app_id and i.get("app_id") and int(i["app_id"]) != int(app_id):
            continue
        iid = int(i.get("id") or 0)
        if not iid:
            continue
        acc = i.get("account") or {}
        seen.append(iid)
        _q("INSERT OR REPLACE INTO gh_user_installs (user_id, installation_id, account, account_type, "
           "repository_selection, html_url, updated) VALUES (?,?,?,?,?,?,?)",
           (user_id, iid, str(acc.get("login") or "")[:100], str(acc.get("type") or "")[:20],
            str(i.get("repository_selection") or "")[:20], str(i.get("html_url") or "")[:300], now))
    if seen:          # `NOT IN (NULL)` would match nothing: no installation left = delete all
        marks = ",".join("?" * len(seen))
        _q(f"DELETE FROM gh_user_installs WHERE user_id=? AND installation_id NOT IN ({marks})", (user_id, *seen))
    else:
        _q("DELETE FROM gh_user_installs WHERE user_id=?", (user_id,))
    return installations_of(user_id)


# ── the personal connection row of ERI Code (forges) ─────────────────────────

def _conn_row(user_id: str) -> Optional[Dict[str, Any]]:
    r = forges._q("SELECT * FROM code_connections WHERE owner=? AND space_id IS NULL AND kind='app_user'",
                  (user_id,))
    return r[0] if r else None


def _ensure_conn(user_id: str, login: str) -> None:
    """The person's GitHub as one of their ERI Code connections: every place
    that takes a GitHub connection (clone, PR, repositories, links to a work
    space) takes this one too. The token is never copied there: it is read
    from here at use time (``forges.token_of`` → :func:`cached_token`)."""
    now = time.time()
    check = json.dumps({"ok": True, "login": login, "kind": "app_user", "checked": now})
    r = _conn_row(user_id)
    if r is None:
        forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
                  "token_hint, login, check_json, created, updated, kind) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (uuid.uuid4().hex[:12], user_id, "github", "GitHub", "", "", "", "", login, check, now, now,
                   "app_user"))
    else:
        forges._q("UPDATE code_connections SET login=?, check_json=?, updated=? WHERE id=?",
                  (login, check, now, r["id"]))


def _conn_check(user_id: str, ok: bool, why: str = "") -> None:
    r = _conn_row(user_id)
    if r is not None:
        check = {"ok": ok, "login": r.get("login"), "kind": "app_user", "checked": time.time()}
        if not ok:
            check["error"] = why
        forges._q("UPDATE code_connections SET check_json=? WHERE id=?", (json.dumps(check), r["id"]))


async def _forget(user_id: str, reason: str) -> None:
    """Everything of the person's GitHub here: tokens, installations, their
    ERI Code connection and its links into work spaces."""
    r = _conn_row(user_id)
    if r is not None:
        for link in forges._q("SELECT id, space_id FROM code_connections WHERE linked_from=? AND linked_by=?",
                              (r["id"], user_id)):
            forges._q("DELETE FROM code_connections WHERE id=?", (link["id"],))
            await forges._audit(link["space_id"], user_id, "connection.unlink", link["id"], reason=reason)
        forges._q("DELETE FROM code_connections WHERE id=?", (r["id"],))
    _q("DELETE FROM gh_user_installs WHERE user_id=?", (user_id,))
    _q("DELETE FROM gh_users WHERE user_id=?", (user_id,))
    _LOCKS.pop(user_id, None)


# ── work spaces: an installation linked to a space ───────────────────────────

def space_rows(space_id: str) -> List[Dict[str, Any]]:
    return forges._q("SELECT * FROM code_connections WHERE space_id=? AND kind='app_installation' "
                     "ORDER BY created", (space_id,))


def space_installations(space_id: str) -> Set[int]:
    return {int(r["app_installation"]) for r in space_rows(space_id) if r.get("app_installation")}


def _space_public(r: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": r["id"], "installation_id": r.get("app_installation"), "account": r.get("label"),
            "login": r.get("login"), "linked_by": r.get("linked_by"), "created": r.get("created")}


# ── API ──────────────────────────────────────────────────────────────────────

def _public_installs(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"id": i["installation_id"], "account": i.get("account"), "account_type": i.get("account_type"),
             "repository_selection": i.get("repository_selection"), "manage_url": i.get("html_url") or None}
            for i in rows]


async def _status(who: str, p: Principal, live: bool = True) -> Dict[str, Any]:
    cfg = oauth()
    slug = _slug()
    out: Dict[str, Any] = {"available": available(), "connected": False, "login": None, "broken": None,
                           "installations": [], "install_url": install_url(slug) if slug else None,
                           "app": slug or None, "can_connect": _is_web(p), "error": None,
                           "methods": {"web": cfg is not None, "device": device_cfg() is not None},
                           "name": None, "avatar_url": None, "flow": None, "revoke_url": REVOKE_URL}
    r = user_row(who)
    if r is None:
        return out
    out.update(connected=not r.get("broken"), login=r.get("login"), broken=r.get("broken"),
               name=r.get("name") or None, avatar_url=r.get("avatar") or None, flow=r.get("flow") or "web")
    if live and not r.get("broken"):
        try:
            await sync_installations(who)
        except ApiError as e:
            out["error"] = e.code
    out["installations"] = _public_installs(installations_of(who))
    return out


@router.get("")
async def status(p: Principal = Depends(require_principal)):
    """«Connetti GitHub» card: whether this install offers it, the person's
    GitHub login, the App's installations they can reach (and where to change
    the repositories). GitHub down is `error`, never an error answer."""
    return await _status(_person(p), p)


@router.post("/connect")
async def connect(p: Principal = Depends(require_principal)):
    """Where to send the browser: GitHub's sign-in for this App, with a state
    that only this person can bring back (10 minutes, once)."""
    who = _person(p)
    cfg = oauth()
    if cfg is None:
        raise ApiError(409, "github.unavailable", "this install does not offer «Connetti GitHub»")
    state = STATE_PREFIX + secrets.token_urlsafe(24)
    _q("DELETE FROM gh_states WHERE created < ?", (time.time() - STATE_TTL_S,))
    _q("INSERT INTO gh_states (state, who, created) VALUES (?,?,?)", (state, who, time.time()))
    url = f"{forges.github_web()}/login/oauth/authorize?" + urlencode(
        {"client_id": cfg["client_id"], "redirect_uri": cfg["callback_url"], "state": state})
    return {"url": url, "state": state, "install_url": install_url(cfg["slug"])}


# ── the device flow (SPEC §996): no client secret, no callback ───────────────
# start → the person types the one-time code on github.com/login/device → the
# client asks `poll` (the SERVER talks to GitHub, never faster than GitHub's
# `interval`, +5 s on `slow_down`) → tokens saved encrypted. The device_code never
# leaves the server; the flow id is the only handle the client gets.

_DEV_LOCKS: Dict[str, asyncio.Lock] = {}
AVATAR_MAX = 60_000


async def _avatar(url: str) -> str:
    """The person's GitHub avatar as a small `data:` URI (the dashboard's CSP allows no third-party image
    host, and the browser never contacts GitHub's CDN for it). Best effort: '' on anything odd."""
    import base64
    from urllib.parse import urlsplit
    try:
        u = urlsplit(url)
        web = urlsplit(forges.github_web()).hostname or ""
        host = u.hostname or ""
        if u.scheme != "https" or not (host.endswith(".githubusercontent.com") or host.endswith("." + web)):
            return ""
        r = await http.client().get(url + ("&" if u.query else "?") + "s=80", timeout=10.0,
                                    follow_redirects=False)
        ct = str(r.headers.get("content-type") or "").split(";")[0].strip().lower()
        if r.status_code != 200 or ct not in ("image/png", "image/jpeg") or len(r.content) > AVATAR_MAX:
            return ""
        return f"data:{ct};base64," + base64.b64encode(r.content).decode()
    except Exception:  # noqa: BLE001 - a missing picture never blocks the connection
        return ""


def _audit_line(event: str, who: str, **kv: Any) -> None:
    """One audit line: names and outcomes, never a code or a token."""
    extra = " ".join(f"{k}={v}" for k, v in kv.items())
    log.info("github.audit %s user=%s %s", event, who, extra)


def _device_public(r: Dict[str, Any], now: float) -> Dict[str, Any]:
    left = max(0, int(float(r["expires_at"]) - now))
    return {"flow_id": r["id"], "state": r["state"], "user_code": r["user_code"],
            "verification_uri": r["verification_uri"], "expires_in": left,
            "interval": int(float(r["interval_s"])), "retry_in": max(0, int(float(r["next_poll"]) - now + 0.999))}


def _device_fail(r: Dict[str, Any], state: str, code: str) -> Dict[str, Any]:
    _q("UPDATE gh_device SET state=? WHERE id=?", (state, r["id"]))
    out = _device_public({**r, "state": state}, time.time())
    out["error"] = code
    return out


@router.post("/device/start")
async def device_start(p: Principal = Depends(require_principal)):
    """Begin «Connetti GitHub» with the device flow: the one-time code to show, where to type it.
    Dashboard session only (like `/callback`: an agent holding a token cannot start a flow for
    a person). Five starts per person per ten minutes; a new start cancels the previous flow."""
    who = _person(p)
    if not _is_web(p):
        raise ApiError(403, "github.web_only", "finish «Connetti GitHub» in the dashboard")
    cfg = device_cfg()
    if cfg is None:
        raise ApiError(409, "github.unavailable", "this install does not offer «Connetti GitHub»")
    now = time.time()
    _q("DELETE FROM gh_device WHERE created < ?", (now - DEVICE_KEEP_S,))
    if len(_q("SELECT 1 FROM gh_device WHERE who=? AND created >= ?", (who, now - DEVICE_START_WINDOW_S))) \
            >= DEVICE_START_MAX:
        _audit_line("device.rate_limited", who)
        raise ApiError(429, "github.rate_limited", "too many attempts: wait a few minutes")
    _q("UPDATE gh_device SET state='cancelled' WHERE who=? AND state='pending'", (who,))
    try:
        resp = await http.client().post(f"{forges.github_web()}/login/device/code",
                                        headers={"Accept": "application/json"}, timeout=20.0,
                                        follow_redirects=False,
                                        data={"client_id": cfg["client_id"], "scope": "offline_access"})
    except httpx.HTTPError as e:
        raise ApiError(502, "github.unreachable", type(e).__name__)
    try:
        d = resp.json()
    except ValueError:
        d = {}
    if not isinstance(d, dict) or d.get("error") or not d.get("device_code") or not d.get("user_code"):
        err = str(d.get("error") or "") if isinstance(d, dict) else ""
        if err == "device_flow_disabled":
            raise ApiError(409, "github.device_disabled",
                           "the GitHub App has «Enable Device Flow» off: the maintainer must turn it on")
        raise ApiError(409, "github.oauth", f"GitHub refused to start the sign-in ({err[:60] or resp.status_code})")
    web = forges.github_web()
    uri = str(d.get("verification_uri") or "")
    if not uri.startswith(web + "/"):          # only ever GitHub's own page
        uri = f"{web}/login/device"
    try:
        ttl = max(60, min(int(d.get("expires_in") or 900), 1800))
        interval = max(1, min(int(d.get("interval") or 5), 60))
    except (TypeError, ValueError):
        ttl, interval = 900, 5
    fid = "gd1." + secrets.token_urlsafe(18)
    _q("INSERT INTO gh_device (id, who, device_enc, user_code, verification_uri, expires_at, interval_s, "
       "next_poll, state, fails, created) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
       (fid, who, crypto.encrypt(str(d["device_code"])), str(d["user_code"])[:20], uri, now + ttl, interval,
        now + interval, "pending", 0, now))
    _audit_line("device.start", who)
    out = _device_public(_q("SELECT * FROM gh_device WHERE id=?", (fid,))[0], now)
    out["install_url"] = install_url(cfg["slug"]) if cfg.get("slug") else None
    return out


def _own_flow(fid: str, who: str) -> Dict[str, Any]:
    rows = _q("SELECT * FROM gh_device WHERE id=?", (fid,)) if fid.startswith("gd1.") else []
    if not rows or rows[0]["who"] != who:
        raise ApiError(404, "github.no_flow", "no such sign-in: start again")
    return rows[0]


@router.post("/device/{fid}/poll")
async def device_poll(fid: str, p: Principal = Depends(require_principal)):
    """Ask GitHub whether the person entered the code. The client may call as often as it likes: the
    server contacts GitHub at most once per `interval` and answers `pending` with `retry_in` otherwise.
    States: pending, done (+ the status), denied, expired, cancelled, error (+ `error` code)."""
    who = _person(p)
    if not _is_web(p):
        raise ApiError(403, "github.web_only", "finish «Connetti GitHub» in the dashboard")
    cfg = device_cfg()
    if cfg is None:
        raise ApiError(409, "github.unavailable", "this install does not offer «Connetti GitHub»")
    async with _DEV_LOCKS.setdefault(fid, asyncio.Lock()):
        r = _own_flow(fid, who)
        now = time.time()
        if r["state"] != "pending":
            return _device_public(r, now)
        if now >= float(r["expires_at"]):
            _audit_line("device.expired", who)
            return _device_fail(r, "expired", "expired")
        if now < float(r["next_poll"]):
            return _device_public(r, now)
        try:
            device = crypto.decrypt(r["device_enc"]) or ""
        except crypto.SecretError:
            return _device_fail(r, "error", "secret")
        try:
            resp = await http.client().post(
                f"{forges.github_web()}/login/oauth/access_token", headers={"Accept": "application/json"},
                timeout=20.0, follow_redirects=False,
                data={"client_id": cfg["client_id"], "device_code": device, "grant_type": DEVICE_GRANT})
            d = resp.json()
        except (httpx.HTTPError, ValueError):
            fails = int(r.get("fails") or 0) + 1
            if fails >= DEVICE_FAILS_MAX:
                return _device_fail(r, "error", "github.unreachable")
            _q("UPDATE gh_device SET fails=?, next_poll=? WHERE id=?",
               (fails, now + float(r["interval_s"]), fid))
            return _device_public(_q("SELECT * FROM gh_device WHERE id=?", (fid,))[0], now)
        err = str(d.get("error") or "") if isinstance(d, dict) else "bad_answer"
        if err == "authorization_pending":
            _q("UPDATE gh_device SET next_poll=?, fails=0 WHERE id=?", (now + float(r["interval_s"]), fid))
            return _device_public(_q("SELECT * FROM gh_device WHERE id=?", (fid,))[0], now)
        if err == "slow_down":
            try:
                iv = int(d.get("interval") or 0)
            except (TypeError, ValueError):
                iv = 0
            iv = max(iv, int(float(r["interval_s"])) + 5)      # GitHub: «add 5 seconds»
            _q("UPDATE gh_device SET interval_s=?, next_poll=? WHERE id=?", (iv, now + iv, fid))
            return _device_public(_q("SELECT * FROM gh_device WHERE id=?", (fid,))[0], now)
        if err in ("expired_token",):
            _audit_line("device.expired", who)
            return _device_fail(r, "expired", "expired")
        if err == "access_denied":
            _audit_line("device.denied", who)
            return _device_fail(r, "denied", "denied")
        if err:
            _audit_line("device.error", who, code=err[:40])
            code = "github.device_disabled" if err == "device_flow_disabled" else "github.oauth"
            return _device_fail(r, "error", code)
        if not isinstance(d, dict) or not d.get("access_token"):
            return _device_fail(r, "error", "github.oauth")
        try:
            me = await api("GET", "/user", str(d["access_token"]))
        except ApiError as e:
            return _device_fail(r, "error", e.code)
        login, gh_id = str((me or {}).get("login") or "")[:100], int((me or {}).get("id") or 0)
        if not login or not gh_id:
            return _device_fail(r, "error", "github.upstream")
        _q("INSERT INTO gh_users (user_id, gh_id, login, created, updated) VALUES (?,?,?,?,?) "
           "ON CONFLICT(user_id) DO UPDATE SET gh_id=excluded.gh_id, login=excluded.login, "
           "updated=excluded.updated", (who, gh_id, login, now, now))
        _save_tokens(who, d, now)
        _q("UPDATE gh_users SET flow='device', name=?, avatar=? WHERE user_id=?",
           (str((me or {}).get("name") or "")[:100], await _avatar(str((me or {}).get("avatar_url") or "")), who))
        _ensure_conn(who, login)
        _q("UPDATE gh_device SET state='done', device_enc=NULL WHERE id=?", (fid,))
        _audit_line("device.connected", who, login=login)
        out = _device_public(_q("SELECT * FROM gh_device WHERE id=?", (fid,))[0], now)
        out["status"] = await _status(who, p)
        return out


@router.delete("/device/{fid}")
async def device_cancel(fid: str, p: Principal = Depends(require_principal)):
    who = _person(p)
    r = _own_flow(fid, who)
    if r["state"] == "pending":
        _q("UPDATE gh_device SET state='cancelled', device_enc=NULL WHERE id=?", (fid,))
        _audit_line("device.cancelled", who)
    return {"cancelled": True}


@router.post("/callback")
async def callback(body: Dict[str, Any] = Body(default={}), p: Principal = Depends(require_principal)):
    """GitHub sent the browser back with `code` and our `state`: from the
    person's own dashboard session only. Exchanges the code, keeps the tokens
    encrypted, reads who they are and which installations they reach. With no
    installation yet, `next` is where to pick the repositories."""
    who = _person(p)
    if not _is_web(p):
        raise ApiError(403, "github.web_only", "finish «Connetti GitHub» in the dashboard")
    cfg = oauth()
    if cfg is None:
        raise ApiError(409, "github.unavailable", "this install does not offer «Connetti GitHub»")
    state, code = str(body.get("state") or ""), str(body.get("code") or "")
    rows = _q("SELECT * FROM gh_states WHERE state=?", (state,)) if state else []
    if not rows or rows[0]["who"] != who or time.time() - float(rows[0]["created"]) > STATE_TTL_S:
        raise ApiError(403, "github.bad_state", "this sign-in is not yours or has expired: start again")
    _q("DELETE FROM gh_states WHERE state=?", (state,))
    if not code or len(code) > 100 or not code.replace("-", "").replace("_", "").isalnum():
        raise ApiError(422, "github.bad_code", "code from GitHub's redirect")
    now = time.time()
    d = await _oauth_token(cfg, {"code": code, "redirect_uri": cfg["callback_url"]})
    me = await api("GET", "/user", str(d["access_token"]))
    login, gh_id = str((me or {}).get("login") or "")[:100], int((me or {}).get("id") or 0)
    if not login or not gh_id:
        raise ApiError(502, "github.upstream", "GitHub did not say who signed in")
    _q("INSERT INTO gh_users (user_id, gh_id, login, created, updated) VALUES (?,?,?,?,?) "
       "ON CONFLICT(user_id) DO UPDATE SET gh_id=excluded.gh_id, login=excluded.login, updated=excluded.updated",
       (who, gh_id, login, now, now))
    _save_tokens(who, d, now)
    # a web sign-in replaces a device one: its tokens refresh WITH the secret (GitHub), so the row says so
    _q("UPDATE gh_users SET flow='web', name=?, avatar=? WHERE user_id=?",
       (str((me or {}).get("name") or "")[:100], "", who))
    _ensure_conn(who, login)
    log.info("github: %s connected GitHub as %s", who, login)
    out = await _status(who, p)
    if not out["installations"]:
        out["next"] = install_url(cfg["slug"])
    return out


@router.post("/sync")
async def sync(p: Principal = Depends(require_principal)):
    """After «Gestisci repo» / installing on GitHub: read the installations again."""
    return await _status(_person(p), p)


@router.delete("")
async def disconnect(p: Principal = Depends(require_principal)):
    """«Disconnetti»: revoke the grant on GitHub (every token of this person
    for the App), then forget it here. The installations stay on GitHub: they
    belong to the account or organisation that installed them."""
    who = _person(p)
    r = user_row(who)
    if r is None:
        return {"connected": False, "revoked": False}
    revoked = False
    cfg = oauth()
    tok = ""
    try:
        tok = crypto.decrypt(r.get("access_enc")) or "" if r.get("access_enc") else ""
    except crypto.SecretError:
        tok = ""
    if cfg is not None and tok:
        try:
            resp = await http.client().request(
                "DELETE", f"{forges.github_api()}/applications/{quote(cfg['client_id'])}/grant",
                auth=(cfg["client_id"], cfg["client_secret"]), json={"access_token": tok},
                headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
                timeout=20.0, follow_redirects=False)
            revoked = resp.status_code in (204, 404, 422)     # 404/422: already gone on GitHub
        except httpx.HTTPError as e:
            log.warning("github: revoking %s's grant failed (%s)", who, type(e).__name__)
    await _forget(who, "github_disconnected")
    log.info("github: %s disconnected GitHub (revoked on GitHub: %s)", who, revoked)
    return {"connected": False, "revoked": revoked, **({} if revoked else {"revoke_url": REVOKE_URL})}


async def _space_manager(p: Principal, space_id: str) -> Tuple[str, Dict[str, Any]]:
    from .. import spaces
    who = _person(p)
    ctx = await spaces.context_of(space_id, who)
    return who, ctx


@router.get("/spaces/{space_id}")
async def space_status(space_id: str, p: Principal = Depends(require_principal)):
    """A work space's GitHub: the installations linked to it, and — for its
    owners/admins — the person's own installations they could link."""
    who, ctx = await _space_manager(p, space_id)
    manage = ctx.get("role") in ("owner", "admin") and installation_links()
    linked = space_rows(space_id)
    have = {int(r["app_installation"]) for r in linked}
    mine = [i for i in _public_installs(installations_of(who)) if i["id"] not in have] if manage else []
    return {"space_id": space_id, "installations": [_space_public(r) for r in linked], "available": mine,
            "can_manage": bool(manage) and _is_web(p)}


@router.post("/spaces/{space_id}/installations", status_code=201)
async def space_link(space_id: str, body: Dict[str, Any] = Body(default={}),
                     p: Principal = Depends(require_principal)):
    """Link one of the App's installations to a work space (its owner/admin,
    from the dashboard). The person must reach that installation on GitHub
    right now: nobody links an organisation they are not part of."""
    who, ctx = await _space_manager(p, space_id)
    if not _is_web(p):
        raise ApiError(403, "github.web_only", "link GitHub to a space from the dashboard")
    if ctx.get("role") not in ("owner", "admin"):
        raise ApiError(403, "github.space_role", "only a space owner or admin links GitHub")
    if not installation_links():
        raise ApiError(409, "github.no_app_key", "linking an installation needs the App's private key, which this "
                       "install does not have (it only uses the device flow)")
    try:
        iid = int(body.get("installation_id") or 0)
    except (TypeError, ValueError):
        iid = 0
    if iid <= 0:
        raise ApiError(422, "github.bad_installation", "installation_id")
    live = await sync_installations(who)
    inst = next((i for i in live if int(i["installation_id"]) == iid), None)
    if inst is None:
        raise ApiError(403, "github.not_your_installation", "you cannot access this installation on GitHub")
    if iid in space_installations(space_id):
        raise ApiError(409, "github.already_linked", "this installation is already linked to the space")
    scope = str((ctx.get("space") or {}).get("scope_id") or "")
    if not scope:
        raise ApiError(503, "github.space", "the space has no scope")
    slug = (ga.app_row() or {}).get("slug") or "app"
    lid, now = uuid.uuid4().hex[:12], time.time()
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
              "token_hint, login, check_json, created, updated, space_id, linked_by, kind, app_installation) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (lid, scope, "github", inst.get("account") or "GitHub", "", "", "", "", f"{slug}[bot]",
               json.dumps({"ok": True, "kind": "app_installation", "checked": now}), now, now, space_id, who,
               "app_installation", iid))
    log.info("github: installation %s linked to %s by %s", iid, space_id, who)
    await forges._audit(space_id, who, "github.link", lid, installation=iid, account=inst.get("account") or "")
    r = forges.space_get(space_id, lid) or {}
    return _space_public(r)


@router.delete("/spaces/{space_id}/installations/{installation_id}")
async def space_unlink(space_id: str, installation_id: int, p: Principal = Depends(require_principal)):
    """Unlink: who linked it, or a space owner/admin."""
    who, ctx = await _space_manager(p, space_id)
    rows = [r for r in space_rows(space_id) if int(r.get("app_installation") or 0) == int(installation_id)]
    if not rows:
        raise ApiError(404, "github.not_linked", "this installation is not linked to the space")
    if rows[0].get("linked_by") != who and ctx.get("role") not in ("owner", "admin"):
        raise ApiError(403, "github.space_role", "only who linked it or a space admin")
    forges._q("DELETE FROM code_connections WHERE id=?", (rows[0]["id"],))
    await forges._audit(space_id, who, "github.unlink", rows[0]["id"], installation=int(installation_id))
    return {"deleted": True}


# ── the App's webhook (SPEC §89): installations and authorizations ──────────

async def on_event(event: str, payload: Dict[str, Any]) -> None:
    """A verified delivery of the App's webhook. Installation events keep the
    links in step; issue events are a trigger for the trackers syncing
    through that installation. Nothing in a payload is trusted beyond ids."""
    action = str(payload.get("action") or "")
    inst = payload.get("installation") or {}
    iid = int(inst.get("id") or 0) if isinstance(inst, dict) else 0
    if event == "installation" and iid:
        if action in ("deleted", "suspend"):
            ga._TOKENS.pop(iid, None)
        if action == "deleted":
            for r in forges._q("SELECT id, space_id FROM code_connections WHERE kind='app_installation' "
                               "AND app_installation=?", (iid,)):
                forges._q("DELETE FROM code_connections WHERE id=?", (r["id"],))
                await forges._audit(r["space_id"], "github", "github.unlink", r["id"], installation=iid,
                                    reason="uninstalled")
            _q("DELETE FROM gh_user_installs WHERE installation_id=?", (iid,))
            log.info("github: installation %s removed on GitHub, unlinked", iid)
        return
    if event == "installation_repositories" and iid:
        ga._TOKENS.pop(iid, None)            # the next token sees the new repository list
        return
    if event == "github_app_authorization" and action == "revoked":
        gid = int(((payload.get("sender") or {}).get("id")) or 0)
        for r in _q("SELECT user_id FROM gh_users WHERE gh_id=?", (gid,)) if gid else []:
            await _forget(r["user_id"], "github_revoked")
            log.info("github: %s revoked the App on GitHub, disconnected", r["user_id"])
        return
    if event in ("issues", "issue_comment", "label", "pull_request") and iid:
        await _kick_trackers(iid, str(((payload.get("repository") or {}).get("full_name")) or "").lower())


async def _kick_trackers(iid: int, full: str) -> None:
    from ..tickets.sync import engine, worker
    from ..tickets import providers
    if not full or not engine.enabled():
        return
    prov = providers.get("github")
    if prov is None:
        return
    rows = {r["id"] for r in forges._q("SELECT id FROM code_connections WHERE kind='app_installation' "
                                       "AND app_installation=?", (iid,))}
    for tr in await engine.trackers():
        cid = str((tr.get("meta") or {}).get("connection_id") or "")
        if cid != f"app:{iid}" and cid not in rows:
            continue
        try:
            repo = prov.parse_ref(str(tr.get("ref") or ""))
        except Exception:  # noqa: BLE001
            continue
        if f"{repo.owner}/{repo.name}".lower() == full:
            engine.hint(f"{tr['project_id']}|{tr['ref']}")
            worker.kick()
