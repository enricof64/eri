# SPDX-License-Identifier: MPL-2.0
"""A GitHub App for the install, opt-in — scaffold (SPEC §72, design
work-phase2 §6.8, docs/design/github-app.md).

Why: a personal access token signs as a person and lives as long as they
leave it. An App signs as ``<slug>[bot]``, is installed per organisation or
repository with only the permissions it asks for, and gets **installation
tokens that expire after one hour**, minted when needed and never stored.

What this scaffold does (``GITHUB_APP_ENABLED=1``, administrators only):

* the **manifest flow**: build the manifest, the person posts it to GitHub
  from their browser, GitHub sends them back with a one-time ``code`` that
  the server converts into the App's id, private key and secrets — stored
  encrypted (``MCP_SECRET_KEY``), never shown;
* the App's **JWT** (RS256, 9 minutes) and **installation tokens** (cached in
  memory until 5 minutes before they expire);
* the list of installations, and a :class:`Credential` for the tracker sync:
  a tracker whose ``meta.connection_id`` is ``app:<installation id>`` syncs
  through the App instead of a PAT. Nothing else in the engine changes.

* **ERI Code pushes through the App** (SPEC §88): at push/PR time code-runner
  asks ``POST /v1/code/github-app/token`` (its own bearer, ``CODE_RUNNER_TOKEN``)
  for a token scoped to the one repository of the session, with
  ``contents``/``pull_requests: write`` only. It is minted for that call, not
  cached here, never logged; the runner keeps it in memory for the one git /
  API call. Only for a session whose owner set up the App or is an
  administrator; personal sessions only (a work space pushes through its own
  connections, SPEC §55).

* **One App for everyone** (SPEC §89): the operator's App can come from env
  (``GITHUB_APP_ID`` …, no manifest); ``github_users`` lets every person
  connect their GitHub to it, a work space link an installation, and the
  App's webhook keep both in step.

* **Fallback to saved connections** (SPEC §88): when the App cannot be used,
  ERI Code falls back to the session owner's saved GitHub connection (personal
  sessions) or the space's linked connections (work sessions, SPEC §55, §88).
"""
from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlsplit

import httpx
from fastapi import APIRouter, Body, Depends, Request

from .. import authz, http
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..mcp_client import crypto
from . import forges

log = logging.getLogger("brain-assist.code.github_app")
router = APIRouter(prefix="/v1/code/github-app")
_lock = threading.Lock()
_TOKENS: Dict[int, Tuple[str, float]] = {}
_MIGRATED: set = set()
STATE_TTL_S = 3600
TOKEN_MARGIN_S = 300
# SPEC §88: ERI Code pushes the session branch and opens its draft PR as the App
PERMISSIONS = {"issues": "write", "metadata": "read", "pull_requests": "write", "contents": "write"}
CODE_PERMISSIONS = {"contents": "write", "pull_requests": "write", "metadata": "read"}
_LEVEL = {"none": 0, "read": 1, "write": 2, "admin": 3}
EVENTS = ["issues", "issue_comment", "label", "pull_request"]


def enabled() -> bool:
    """On when asked (`GITHUB_APP_ENABLED`) or when the operator configured an
    existing App through env (SPEC §89): configuring it IS the opt-in."""
    return (os.getenv("GITHUB_APP_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")
            or env_configured())


# ── the operator's App, from env (SPEC §89) ──────────────────────────────────
# A public instance has ONE App, created once by the operator on GitHub and
# given to the server through env / mounted files; the manifest flow below
# stays for self-hosters. Users never see «create an App».

def _env_secret(name: str) -> str:
    """`NAME_FILE` (a mounted secret) first, then `NAME`. Never logged."""
    f = os.getenv(f"{name}_FILE", "").strip()
    if f:
        try:
            with open(f, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            log.warning("github_app: %s_FILE cannot be read", name)
            return ""
    return os.getenv(name, "").strip()


def env_configured() -> bool:
    return os.getenv("GITHUB_APP_ID", "").strip().isdigit() and bool(_env_secret("GITHUB_APP_PRIVATE_KEY"))


def _env_row() -> Optional[Dict[str, Any]]:
    if not env_configured():
        return None
    slug = os.getenv("GITHUB_APP_SLUG", "").strip()
    return {"app_id": int(os.getenv("GITHUB_APP_ID", "0").strip()), "slug": slug,
            "client_id": os.getenv("GITHUB_APP_CLIENT_ID", "").strip(),
            "html_url": f"{_web()}/apps/{quote(slug)}" if slug else "",
            "owner": os.getenv("GITHUB_APP_OWNER", "").strip(), "created_by": None, "created": None,
            "callback_url": os.getenv("GITHUB_APP_CALLBACK_URL", "").strip(), "source": "env"}


def secret(row: Dict[str, Any], which: str) -> str:
    """The App's `pem`, `webhook_secret` or `client_secret` in clear, for the
    one call that needs it: env for the operator's App, else decrypted."""
    if row.get("source") == "env":
        return _env_secret({"pem": "GITHUB_APP_PRIVATE_KEY", "webhook_secret": "GITHUB_APP_WEBHOOK_SECRET",
                            "client_secret": "GITHUB_APP_CLIENT_SECRET"}[which])
    try:
        return crypto.decrypt(row.get(f"{which}_enc")) or ""
    except crypto.SecretError:
        return ""


def _web() -> str:
    return forges.github_web().rstrip("/")


def _api() -> str:
    return forges.github_api().rstrip("/")


# ── store ────────────────────────────────────────────────────────────────────

def _path() -> str:
    explicit = os.getenv("GITHUB_APP_STORE", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "github_app.sqlite")


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with _lock:
        c = sqlite3.connect(_path(), timeout=5)
        c.row_factory = sqlite3.Row
        try:
            c.execute("CREATE TABLE IF NOT EXISTS app (one INTEGER PRIMARY KEY CHECK (one = 1), app_id INTEGER "
                      "NOT NULL, slug TEXT, client_id TEXT, html_url TEXT, owner TEXT, pem_enc TEXT NOT NULL, "
                      "webhook_secret_enc TEXT, client_secret_enc TEXT, created_by TEXT, created REAL)")
            c.execute("CREATE TABLE IF NOT EXISTS states (state TEXT PRIMARY KEY, who TEXT, created REAL)")
            if _path() not in _MIGRATED:
                # SPEC §89: the App's OAuth callback (the page that finishes «Connetti GitHub»)
                if "callback_url" not in {r[1] for r in c.execute("PRAGMA table_info(app)").fetchall()}:
                    c.execute("ALTER TABLE app ADD COLUMN callback_url TEXT")
                if "redirect" not in {r[1] for r in c.execute("PRAGMA table_info(states)").fetchall()}:
                    c.execute("ALTER TABLE states ADD COLUMN redirect TEXT")
                c.commit()
                _MIGRATED.add(_path())
            with c:
                return [dict(r) for r in c.execute(sql, args).fetchall()]
        finally:
            c.close()


def app_row() -> Optional[Dict[str, Any]]:
    """The App: the operator's (env) when configured, else the one made here
    with the manifest flow."""
    env = _env_row()
    if env is not None:
        return env
    r = _q("SELECT * FROM app WHERE one=1")
    return {**r[0], "source": "manifest"} if r else None


def reset() -> None:
    _TOKENS.clear()


# ── JWT and installation tokens ──────────────────────────────────────────────

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def app_jwt(now: Optional[float] = None) -> str:
    """The App's own token (RS256): issued a minute in the past for clock
    skew, valid 9 minutes (GitHub accepts at most 10)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    row = app_row()
    if row is None:
        raise ApiError(409, "github_app.not_configured", "no GitHub App on this install")
    pem = secret(row, "pem")
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
    except (ValueError, TypeError):
        raise ApiError(503, "github_app.bad_key", "the stored private key cannot be read")
    t = int(time.time() if now is None else now)
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps({"iat": t - 60, "exp": t + 540, "iss": str(row["app_id"])},
                           separators=(",", ":")).encode())
    sig = key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{head}.{body}.{_b64(sig)}"


def _app_headers() -> Dict[str, str]:
    return {"Authorization": f"Bearer {app_jwt()}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


async def _call(method: str, path: str, headers: Optional[Dict[str, str]] = None,
                body: Optional[Dict[str, Any]] = None) -> Any:
    try:
        r = await http.client().request(method, _api() + path, headers=headers or _app_headers(),
                                        json=body, timeout=20.0, follow_redirects=False)
    except httpx.HTTPError as e:
        raise ApiError(502, "github_app.unreachable", type(e).__name__)
    if r.status_code in (401, 403):
        raise ApiError(409, "github_app.rejected", f"GitHub refused the App's credentials ({r.status_code})")
    if r.status_code == 404:
        raise ApiError(404, "github_app.not_found", "not found on GitHub")
    if r.status_code == 422:      # e.g. a token asking for permissions the installation has not accepted
        raise ApiError(409, "github_app.permissions",
                       "GitHub refused: accept the App's new permissions on GitHub")
    if r.status_code >= 300:
        raise ApiError(502, "github_app.upstream", f"HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise ApiError(502, "github_app.upstream", "not JSON")


async def installation_token(installation_id: int, now: Optional[float] = None) -> str:
    """A token for one installation: minted when missing or within 5 minutes
    of its expiry, kept in memory only."""
    t = time.time() if now is None else now
    hit = _TOKENS.get(int(installation_id))
    if hit and hit[1] - TOKEN_MARGIN_S > t:
        return hit[0]
    d = await _call("POST", f"/app/installations/{int(installation_id)}/access_tokens")
    token = str(d.get("token") or "")
    if not token:
        raise ApiError(502, "github_app.upstream", "no token in the answer")
    _TOKENS[int(installation_id)] = (token, _expiry(d, t))
    return token


def cached_installation_token(installation_id: int) -> str:
    """The installation's token minted by :func:`installation_token` just
    before (``forges.ready``), for the sync callers of ``forges.token_of``."""
    hit = _TOKENS.get(int(installation_id))
    if not hit or hit[1] - 60 < time.time():
        raise ApiError(503, "github_app.token_not_ready", "no fresh installation token: try again")
    return hit[0]


def _expiry(d: Dict[str, Any], t: float) -> float:
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(d.get("expires_at")).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return t + 3600


async def repo_token(owner: str, repo: str, allowed: Optional[set] = None) -> Tuple[str, float]:
    """ERI Code (SPEC §88): a token for ONE repository, with only what a push
    and a draft PR need. The installation is the one covering `owner/repo`
    (404 `github_app.not_installed` otherwise). Minted per call, never cached
    nor logged: the runner holds it for one git push / one API call."""
    if not (forges.NAME_RX.match(owner or "") and forges.NAME_RX.match(repo or "")):
        raise ApiError(422, "github_app.bad_repo", "owner/repo: GitHub names")
    try:
        inst = await _call("GET", f"/repos/{quote(owner)}/{quote(repo)}/installation")
    except ApiError as e:
        if e.status_code == 404:
            raise ApiError(404, "github_app.not_installed",
                           f"the GitHub App is not installed on {owner}/{repo}")
        raise
    iid = int((inst or {}).get("id") or 0)
    if not iid:
        raise ApiError(502, "github_app.upstream", "no installation id")
    if allowed is not None and iid not in allowed:
        raise ApiError(403, "github_app.space_session",
                       f"the installation covering {owner}/{repo} is not linked to this space")
    t = time.time()
    d = await _call("POST", f"/app/installations/{iid}/access_tokens",
                    body={"repositories": [repo], "permissions": dict(CODE_PERMISSIONS)})
    token = str((d or {}).get("token") or "")
    if not token:
        raise ApiError(502, "github_app.upstream", "no token in the answer")
    return token, _expiry(d, t)


REPLY_PERMISSIONS = {"issues": "write"}


async def reply_credential(installation_id: int, repo: str):
    """Issue triage (SPEC §1002.6): an installation token for ONE repository with ``issues: write`` and nothing else
    (GitHub adds the read-only metadata itself). Minted per reply, never cached, never logged; the sync's own token
    (broader) is not used to write. Raises ApiError when the App refuses."""
    from ..tickets.providers import Credential
    if not enabled():
        raise ApiError(409, "github_app.disabled", "GitHub App support is off (GITHUB_APP_ENABLED)")
    row = app_row()
    if row is None:
        raise ApiError(409, "github_app.not_configured", "no GitHub App on this install")
    if not forges.NAME_RX.match(repo or ""):
        raise ApiError(422, "github_app.bad_repo", "a GitHub repository name")
    iid = int(installation_id)
    d = await _call("POST", f"/app/installations/{iid}/access_tokens",
                    body={"repositories": [repo], "permissions": dict(REPLY_PERMISSIONS)})
    token = str((d or {}).get("token") or "")
    if not token:
        raise ApiError(502, "github_app.upstream", "no token in the answer")
    return Credential("app", token, _api(), f"{row.get('slug') or 'app'}[bot]")


def permissions_ok(perms: Any) -> bool:
    """`perms` (GitHub's {name: level}) grant at least what ERI Code needs."""
    perms = perms if isinstance(perms, dict) else {}
    return all(_LEVEL.get(str(perms.get(k) or "none"), 0) >= _LEVEL[v] for k, v in CODE_PERMISSIONS.items())


async def credential(installation_id: int):
    """The tracker sync's Credential for ``app:<installation id>``."""
    from ..tickets.providers import Credential
    if not enabled():
        raise ApiError(409, "github_app.disabled", "GitHub App support is off (GITHUB_APP_ENABLED)")
    row = app_row()
    if row is None:
        raise ApiError(409, "github_app.not_configured", "no GitHub App on this install")
    tok = await installation_token(int(installation_id))
    return Credential("app", tok, _api(), f"{row.get('slug') or 'app'}[bot]")


def parse_connection(cid: str) -> Optional[int]:
    """``app:<installation id>`` → the id; anything else → None."""
    if not str(cid or "").startswith("app:"):
        return None
    tail = cid[4:]
    return int(tail) if tail.isdigit() and 0 < len(tail) <= 15 else None


async def _connection_token(r: Dict[str, Any], owner: str, repo: str) -> Optional[Dict[str, Any]]:
    """A saved GitHub connection (pasted token or «Connetti GitHub») for a
    session: the person's own for a personal session, the space's for a work
    session (SPEC §55, §88). Returns {token, expires_at, login} or None."""
    conns = forges.space_rows(r["space_id"]) if r.get("space_id") else forges.rows(r["owner"])
    for c in conns:
        if c["provider"] != "github":
            continue
        try:
            await forges.ready(c)
            tok = forges.token_of(c)
            log.info("github_app: saved connection %s for %s/%s, session %s",
                     c["id"], owner, repo, r.get("id"))
            out = {"token": tok, "expires_at": None, "login": c.get("label") or "github"}
            author = forges.author_of(c)
            if author is not None:
                out["author"] = author
            return out
        except ApiError:
            continue
    return None


# ── the manifest flow (administrators) ───────────────────────────────────────

def manifest(name: str, redirect_url: str, hook_url: Optional[str]) -> Dict[str, Any]:
    """What GitHub needs to create the App: the least permissions the sync
    uses, the events of the tracker webhook, private to its owner."""
    m: Dict[str, Any] = {"name": name, "url": redirect_url.split("/v1/", 1)[0] or redirect_url,
                         "redirect_url": redirect_url, "public": False,
                         "default_permissions": dict(PERMISSIONS), "default_events": list(EVENTS),
                         # SPEC §89: «Connetti GitHub» comes back to this same page, after
                         # the sign-in (callback) and after choosing repositories (setup).
                         # The installation events reach the webhook without asking.
                         "callback_urls": [redirect_url], "setup_url": redirect_url,
                         "setup_on_update": True, "request_oauth_on_install": False}
    m["hook_attributes"] = {"url": hook_url, "active": True} if hook_url else {"url": "https://example.invalid/",
                                                                               "active": False}
    return m


async def _admin(p: Principal) -> str:
    if not enabled():
        raise ApiError(404, "github_app.disabled", "GitHub App support is off (GITHUB_APP_ENABLED)")
    if not await authz.is_admin(p):
        raise ApiError(403, "github_app.admin_only", "administrators set up the GitHub App")
    return p.user_id


def _https(url: str, field: str) -> str:
    u = str(url or "").strip()
    s = urlsplit(u)
    if s.scheme != "https" or not s.hostname or len(u) > 300:
        raise ApiError(422, "github_app.bad_url", f"{field}: an https URL")
    return u


@router.get("")
async def status(p: Principal = Depends(require_principal)):
    """Admin's «Collega GitHub» card: the App, whether its permissions are
    enough for ERI Code, where it is installed (how many repositories) and the
    GitHub pages to change that. GitHub being unreachable is reported in
    `error`, never an error answer: the card still draws."""
    await _admin(p)
    row = app_row()
    out: Dict[str, Any] = {"enabled": True, "configured": row is not None, "app": None, "installations": [],
                           "permissions_ok": None, "error": None}
    if row is None:
        return out
    out["app"] = {"app_id": row["app_id"], "slug": row["slug"], "html_url": row["html_url"],
                  "owner": row["owner"], "created": row["created"], "source": row.get("source"),
                  "install_url": f"{(row['html_url'] or '').rstrip('/')}/installations/new"}
    try:
        await _live(row, out)
    except ApiError as e:
        out["error"] = e.code
    return out


async def _live(row: Dict[str, Any], out: Dict[str, Any]) -> None:
    app = await _call("GET", "/app") or {}
    out["permissions_ok"] = permissions_ok(app.get("permissions"))
    owner = (app.get("owner") or {})
    slug = quote(str(row.get("slug") or app.get("slug") or ""))
    out["app"]["permissions_url"] = (
        f"{_web()}/organizations/{quote(str(owner.get('login') or ''))}/settings/apps/{slug}/permissions"
        if owner.get("type") == "Organization" else f"{_web()}/settings/apps/{slug}/permissions")
    insts = await _call("GET", "/app/installations")
    for i in (insts if isinstance(insts, list) else [])[:20]:
        iid = int(i.get("id") or 0)
        repos: Optional[int] = None
        if i.get("repository_selection") == "selected" and iid:
            try:      # how many: one page of one, GitHub gives the total
                tok = await installation_token(iid)
                d = await _call("GET", "/installation/repositories?per_page=1",
                                headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                                         "X-GitHub-Api-Version": "2022-11-28"})
                repos = int((d or {}).get("total_count") or 0)
            except (ApiError, TypeError, ValueError):
                repos = None
        out["installations"].append({
            "id": iid, "account": (i.get("account") or {}).get("login"),
            "repository_selection": i.get("repository_selection"), "repos": repos,
            "html_url": i.get("html_url"), "permissions_ok": permissions_ok(i.get("permissions"))})


async def may_use(owner: str) -> bool:
    """ERI Code may push as the App for `owner`'s sessions: the App is on and
    set up here, and `owner` set it up or is an administrator."""
    if not enabled():
        return False
    row = app_row()
    if row is None or not owner:
        return False
    if owner == row.get("created_by"):
        return True
    from .. import brain
    try:
        return authz.is_admin_user(owner, await brain.registry())
    except Exception:  # noqa: BLE001 - registry down: fail closed
        return False


async def offer(owner: str) -> Optional[Dict[str, Any]]:
    """The App as a GitHub «connection» of ERI Code's end-of-session choice
    (`connection_id: "app"`), or None when `owner` cannot use it."""
    if not await may_use(owner):
        return None
    row = app_row() or {}
    return {"id": "app", "label": "GitHub App", "login": f"{row.get('slug') or 'app'}[bot]",
            "web_url": _web()}


@router.post("/token")
async def runner_token(request: Request, body: Dict[str, Any] = Body(default={})):
    """code-runner only (bearer `CODE_RUNNER_TOKEN`): a token for the one
    repository of a live personal session, at push/PR time (SPEC §88). The
    phone approval happened before the runner asks (SPEC §83.3, §25.10).

    When the App cannot be used (off, not set up, not installed, not this
    owner's) the session's saved GitHub connection is used: the person's own
    for a personal session, the space's for a work session (SPEC §55, §88)."""
    from . import service as svc
    want = svc.cfg().get("token") or ""
    got = request.headers.get("authorization") or ""
    if not want or not hmac.compare_digest(got.encode(), f"Bearer {want}".encode()):
        raise ApiError(401, "github_app.runner_only", "code-runner's bearer required")
    sid = str(body.get("session_id") or "")
    owner, repo = str(body.get("owner") or ""), str(body.get("repo") or "")
    r = svc.row(sid) if sid else None
    if r is None or r.get("status") in svc.CLOSED:
        raise ApiError(404, "github_app.no_session", "no live ERI Code session with this id")
    from . import github_users
    app_enabled = enabled()
    app_configured = app_row() is not None
    if r.get("space_id"):
        # SPEC §89: a work session pushes as the App only through an
        # installation a space owner/admin linked to THIS space — never through
        # a member's personal connection
        if app_enabled and app_configured:
            try:
                token, exp = await repo_token(owner, repo, allowed=github_users.space_installations(r["space_id"]))
                log.info("github_app: space repository token for %s/%s, session %s", owner, repo, sid)
                return {"token": token, "expires_at": exp, "login": f"{(app_row() or {}).get('slug') or 'app'}[bot]"}
            except ApiError as e:
                if e.status_code not in (403, 404):
                    raise
                tok = await _connection_token(r, owner, repo)
                if tok:
                    return tok
                raise
        tok = await _connection_token(r, owner, repo)
        if tok:
            return tok
        raise ApiError(409, "github_app.not_configured",
                       "no GitHub App installation on this space, and no saved GitHub connection")
    # SPEC §89: the owner's own «Connetti GitHub» first — the push and the PR
    # are theirs («via <App>» on GitHub); else the install's App (§88)
    user = await github_users.user_token(r["owner"])
    if user is not None:
        log.info("github_app: %s's own GitHub token for %s/%s, session %s", r["owner"], owner, repo, sid)
        out = {"token": user[0], "expires_at": user[1], "login": user[2]}
        author = github_users.author(r["owner"])
        if author is not None:
            out["author"] = author
        return out
    if not (app_enabled and app_configured):
        tok = await _connection_token(r, owner, repo)
        if tok:
            return tok
        raise ApiError(409, "github_app.not_configured",
                       "no GitHub App on this install, and no saved GitHub connection")
    if not await may_use(r["owner"]):
        raise ApiError(403, "github_app.not_for_owner", "this session's owner cannot push as the App")
    try:
        token, exp = await repo_token(owner, repo)
        log.info("github_app: repository token for %s/%s, session %s", owner, repo, sid)
        out = {"token": token, "expires_at": exp, "login": f"{(app_row() or {}).get('slug') or 'app'}[bot]"}
        # SPEC §88: a PERSONAL session's App token still pushes as the person
        # when they connected GitHub (their commits, not the App's bot)
        author = github_users.author(r["owner"])
        if author is not None:
            out["author"] = author
        return out
    except ApiError as e:
        if e.status_code in (403, 404):
            tok = await _connection_token(r, owner, repo)
            if tok:
                return tok
        raise


@router.post("/manifest")
async def start(body: Dict[str, Any] = Body(default={}), p: Principal = Depends(require_principal)):
    """The manifest and where the browser posts it (a form with one field,
    `manifest`). `org` creates it in an organisation instead of the person's
    account; `redirect_url` is the page of the app that receives `code`."""
    who = await _admin(p)
    if app_row() is not None:
        raise ApiError(409, "github_app.exists", "this install already has a GitHub App: remove it first")
    redirect = _https(body.get("redirect_url"), "redirect_url")
    org = str(body.get("org") or "").strip()
    if org and not forges.NAME_RX.match(org):
        raise ApiError(422, "github_app.bad_org", "org: a GitHub organisation name")
    name = " ".join(str(body.get("name") or "ERI Brain").split())[:34] or "ERI Brain"
    try:                       # the tracker webhooks (SPEC §70), when this install has them on
        from ..tickets.sync import hooks
        hook = f"{hooks.base_url()}/hooks/github/app" if hooks.enabled() else None
    except ImportError:
        hook = None
    state = secrets.token_urlsafe(24)
    _q("DELETE FROM states WHERE created < ?", (time.time() - STATE_TTL_S,))
    _q("INSERT INTO states (state, who, created, redirect) VALUES (?,?,?,?)", (state, who, time.time(), redirect))
    base = f"{_web()}/organizations/{quote(org)}/settings/apps/new" if org else f"{_web()}/settings/apps/new"
    return {"post_url": f"{base}?state={state}", "manifest": manifest(name, redirect, hook), "state": state}


@router.post("/convert")
async def convert(body: Dict[str, Any] = Body(default={}), p: Principal = Depends(require_principal)):
    """GitHub sent the browser back with `code` and our `state`: exchange the
    code (one time, an hour) for the App's credentials and keep them."""
    who = await _admin(p)
    state, code = str(body.get("state") or ""), str(body.get("code") or "")
    rows = _q("SELECT * FROM states WHERE state=?", (state,)) if state else []
    if not rows or rows[0]["who"] != who or time.time() - float(rows[0]["created"]) > STATE_TTL_S:
        raise ApiError(403, "github_app.bad_state", "this setup link is not yours or has expired")
    if not code or len(code) > 100 or not code.replace("-", "").replace("_", "").isalnum():
        raise ApiError(422, "github_app.bad_code", "code from GitHub's redirect")
    _q("DELETE FROM states WHERE state=?", (state,))
    d = await _call("POST", f"/app-manifests/{quote(code)}/conversions",
                    headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    try:
        app_id, pem = int(d["id"]), str(d["pem"])
    except (KeyError, TypeError, ValueError):
        raise ApiError(502, "github_app.upstream", "incomplete answer")
    enc = lambda v: crypto.encrypt(v) if v else None  # noqa: E731
    _q("INSERT INTO app (one, app_id, slug, client_id, html_url, owner, pem_enc, webhook_secret_enc, "
       "client_secret_enc, created_by, created, callback_url) VALUES (1,?,?,?,?,?,?,?,?,?,?,?)",
       (app_id, d.get("slug"), d.get("client_id"), d.get("html_url"), (d.get("owner") or {}).get("login"),
        crypto.encrypt(pem), enc(d.get("webhook_secret")), enc(d.get("client_secret")), who, time.time(),
        rows[0].get("redirect")))
    reset()
    return await status(p)


@router.get("/installations")
async def installations(p: Principal = Depends(require_principal)):
    await _admin(p)
    d = await _call("GET", "/app/installations")
    return {"installations": [
        {"id": i.get("id"), "account": (i.get("account") or {}).get("login"),
         "repository_selection": i.get("repository_selection"), "connection_id": f"app:{i.get('id')}"}
        for i in (d if isinstance(d, list) else [])]}


@router.delete("")
async def forget(p: Principal = Depends(require_principal)):
    """Forget the App here (credentials and cached tokens). The App itself is
    deleted on GitHub by its owner (Settings → Developer settings)."""
    await _admin(p)
    if env_configured():
        raise ApiError(409, "github_app.env", "the operator's App is configured through env (GITHUB_APP_ID)")
    _q("DELETE FROM app")
    reset()
    return {"configured": False}
