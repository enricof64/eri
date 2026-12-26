# SPDX-License-Identifier: MPL-2.0
"""Talking to Google: OAuth (web flow, PKCE), token refresh, revoke, calendar list.

Rules this module keeps (SPEC: Google calendar mirror):

* The client id/secret come from the install's environment, never from the repo or the
  database: `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` or
  `GOOGLE_OAUTH_CLIENT_SECRET_FILE`. The redirect URI is `WEB_PUBLIC_URL` + "/" and
  nothing a client sends can change it.
* A token, a code or a verifier is never logged, never put in an exception message and
  never sent in a URL: revoke and refresh are POST bodies; calls use a Bearer header.
* Access tokens live in process memory only, for their short lifetime.
"""
import asyncio
import base64
import hashlib
import json
import os
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode, urlsplit

import httpx

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API_BASE = "https://www.googleapis.com/calendar/v3"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")

BASE_SCOPES = ("openid", "email")
# feature -> the scopes it needs. A new feature (e.g. "mail") adds a row here and asks
# for its scopes by incremental authorization; accounts are keyed by Google `sub`.
CAL_READ = "https://www.googleapis.com/auth/calendar.readonly"
CAL_FULL = "https://www.googleapis.com/auth/calendar"
# Gmail (SPEC §824). One consent screen asks for every Gmail capability the owner approved (2026-12-02), so the
# OAuth step is done ONCE; each write capability stays OFF in the server until it is released (GMAIL_WRITE_FEATURES,
# default empty: no code path uses a write scope today) and the Gmail client keeps only read methods. Never the
# full-mailbox scope (`https://mail.google.com/`: it adds permanent delete + IMAP; trash is recoverable 30 days) EXCEPT
# through the one separate, opt-in feature `gmail_imap` below (2026-12-23 decision: read Gmail over IMAP + OAuth instead
# of a long-lived app password). That feature is never part of the consent screen above, never re-asked by a plain
# reconnect, and behind its own operator flag (GMAIL_IMAP_FEATURES, default empty).
GMAIL_READ = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_MODIFY = "https://www.googleapis.com/auth/gmail.modify"        # labels, archive, read/unread, trash/untrash
GMAIL_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"      # drafts
GMAIL_SEND = "https://www.googleapis.com/auth/gmail.send"            # send (always behind the confirmation card)
GMAIL_SETTINGS = "https://www.googleapis.com/auth/gmail.settings.basic"   # filters, labels settings
# Full mailbox: the ONLY scope Google accepts for IMAP/XOAUTH2. Restricted, and as broad as an app password (read, send,
# permanently delete). It is requested only by `gmail_imap`, alone, on an account that already reads mail.
GMAIL_FULL = "https://mail.google.com/"
# Google Drive (SPEC §862): read only, the RESTRICTED scope `drive.readonly` (every file the person can read).
# Never `drive` (full) and never `drive.file`: see docs/connectors/google-drive.md.
DRIVE_READ = "https://www.googleapis.com/auth/drive.readonly"
FEATURES: Dict[str, Tuple[str, ...]] = {
    # read-only is enough for a one-way mirror (Google is the source of truth)
    "calendar_mirror": (CAL_READ,),
    # «Allow changes from ERI»: the full calendar scope, asked on top of the read-only one by
    # incremental authorization. Until it is granted the account keeps working read-only.
    "calendar_twoway": (CAL_FULL,),
    # «Read my Gmail» (read only): users.messages/history/labels GETs, through the person's own grant.
    "gmail_readonly": (GMAIL_READ,),
    # Write capabilities: consented now, released later (see GMAIL_WRITE_FEATURES).
    "gmail_modify": (GMAIL_MODIFY,),
    "gmail_compose": (GMAIL_COMPOSE,),
    "gmail_send": (GMAIL_SEND,),
    "gmail_settings": (GMAIL_SETTINGS,),
    # «Read my Gmail over IMAP» (ERI Mail, read only on ERI's side): the FULL-mailbox scope, nothing else. Opt-in, separate.
    "gmail_imap": (GMAIL_FULL,),
    # «Read my Google Drive» (read only): files.list/get/export and changes, through the person's own grant.
    "drive_readonly": (DRIVE_READ,),
}
# Features the person may leave unticked (granular consent) without failing the connection.
OPTIONAL_FEATURES = frozenset({"gmail_modify", "gmail_compose", "gmail_send", "gmail_settings"})
GMAIL_MAIL_FEATURES = ("gmail_readonly", "gmail_modify", "gmail_compose", "gmail_send", "gmail_settings")


def write_enabled(feature: str) -> bool:
    """True only when the operator released this write feature (env GMAIL_WRITE_FEATURES, comma list).
    Nothing in the code calls a Gmail write endpoint yet; this is the gate the future tools must pass."""
    if feature not in OPTIONAL_FEATURES:
        return False
    on = {x.strip() for x in os.getenv("GMAIL_WRITE_FEATURES", "").split(",") if x.strip()}
    return feature in on


def imap_enabled() -> bool:
    """True only when the operator released `gmail_imap` (env GMAIL_IMAP_FEATURES, comma list; default empty)."""
    on = {x.strip() for x in os.getenv("GMAIL_IMAP_FEATURES", "").split(",") if x.strip()}
    return "gmail_imap" in on


STATE_PREFIX = "gg1."


class GoogleError(Exception):
    """Carries a stable `code` and a plain message; never a token or Google's raw body."""

    def __init__(self, code: str, message: str, status: int = 502):
        super().__init__(message)
        self.code, self.status = code, status


class NeedsReauth(GoogleError):
    def __init__(self, reason: str = "invalid_grant"):
        super().__init__("google.needs_reauth", "Google no longer accepts this connection", 409)
        self.reason = reason


class RateLimited(GoogleError):
    def __init__(self, retry_after: float = 60.0):
        super().__init__("google.rate_limited", "Google asked to slow down", 429)
        self.retry_after = retry_after


class NotEditable(GoogleError):
    def __init__(self):
        super().__init__("google.not_editable", "Google does not allow changing this event", 403)


class ScopeMissing(GoogleError):
    def __init__(self):
        super().__init__("google.scope_missing", "this Google connection may not change calendars", 403)


class Precondition(GoogleError):
    def __init__(self):
        super().__init__("google.precondition", "the event changed in Google meanwhile", 412)


class Exists(GoogleError):
    def __init__(self):
        super().__init__("google.exists", "event already exists", 409)


class Gone(GoogleError):
    def __init__(self):
        super().__init__("google.gone", "event no longer exists", 404)


class SyncTokenGone(GoogleError):
    def __init__(self):
        super().__init__("google.sync_token_gone", "sync token expired", 410)


# overridable in tests: a factory returning an httpx.AsyncClient (e.g. with MockTransport)
def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, follow_redirects=False)


# ── install configuration ────────────────────────────────────────────────────

# Two Google OAuth clients may exist. The default one (calendar, Drive and, until the mail client is set, Gmail) and the
# ERI Mail client (`profile="mail"`): `GOOGLE_MAIL_OAUTH_CLIENT_ID`, `GOOGLE_MAIL_OAUTH_CLIENT_SECRET` or
# `GOOGLE_MAIL_OAUTH_CLIENT_SECRET_FILE`. It is dedicated to Gmail (every `gmail_*` feature) so that its consent screen, its
# 100-user cap and its verification state are independent of the calendar's. A refresh token belongs to ONE client: the mail
# grant's token is kept apart (`refresh_token_mail`, see google_mail.mail_refresh). With the mail variables unset every
# function below behaves exactly as before.
MAIL_PROFILE = "mail"
MAIL_FEATURE_SET = frozenset(GMAIL_MAIL_FEATURES) | {"gmail_imap"}


def _env_prefix(profile: str) -> str:
    return "GOOGLE_MAIL_OAUTH_CLIENT" if profile == MAIL_PROFILE else "GOOGLE_OAUTH_CLIENT"


def client_id(profile: str = "") -> str:
    return os.getenv(_env_prefix(profile) + "_ID", "").strip()


def client_secret(profile: str = "") -> str:
    pre = _env_prefix(profile)
    path = os.getenv(pre + "_SECRET_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return os.getenv(pre + "_SECRET", "").strip()


def mail_client_configured() -> bool:
    """The dedicated ERI Mail client is set (id and secret). Unset = everything runs on the default client."""
    return bool(client_id(MAIL_PROFILE) and client_secret(MAIL_PROFILE))


def profile_for(features: List[str]) -> str:
    """Which client a consent for these features goes through: `mail` for Gmail-only features when the mail client is
    configured, else the default (''). A mix of Gmail and other features is refused (`google.mixed_clients`, 422): one
    consent screen belongs to one client."""
    if not mail_client_configured():
        return ""
    fs = [f for f in features if f]
    mail = [f for f in fs if f in MAIL_FEATURE_SET]
    if mail and len(mail) != len(fs):
        raise GoogleError("google.mixed_clients", "ask for mail access on its own, apart from calendar or Drive access", 422)
    return MAIL_PROFILE if mail else ""


def redirect_uri() -> str:
    """`WEB_PUBLIC_URL` + "/": the dashboard's fixed return page (the same setting the
    MCP/GitHub sign-ins use). https only; http only for a loopback development address."""
    w = os.getenv("WEB_PUBLIC_URL", "").strip().rstrip("/")
    if not w:
        raise GoogleError("google.no_public_url", "WEB_PUBLIC_URL is not configured", 409)
    sp = urlsplit(w)
    loop = sp.hostname in ("localhost", "127.0.0.1", "::1")
    if sp.scheme != "https" and not (sp.scheme == "http" and loop):
        raise GoogleError("google.no_public_url", "WEB_PUBLIC_URL must be an https address", 409)
    if sp.path not in ("", "/") or sp.query or sp.fragment or sp.username:
        raise GoogleError("google.no_public_url", "WEB_PUBLIC_URL must be the bare address of the dashboard", 409)
    return w + "/"


def setup_state() -> Dict[str, Any]:
    """What an administrator needs to see (no secret): is it configured, and the exact
    redirect URI to register in Google Cloud."""
    try:
        ru, problem = redirect_uri(), ""
    except GoogleError as e:
        ru, problem = "", e.code
    return {"client_id_set": bool(client_id()), "client_secret_set": bool(client_secret()),
            "redirect_uri": ru, "problem": problem,
            "available": bool(client_id() and client_secret() and ru),
            # the dedicated ERI Mail client: only whether it is set (no value), and the same redirect URI to register on it
            "mail_client_id_set": bool(client_id(MAIL_PROFILE)), "mail_client_secret_set": bool(client_secret(MAIL_PROFILE)),
            "mail_client_available": bool(mail_client_configured() and ru),
            "scopes": sorted({s for f, v in FEATURES.items() for s in v if f != "gmail_imap" or imap_enabled()} | set(BASE_SCOPES))}


def available(profile: str = "") -> bool:
    st = setup_state()
    return st["mail_client_available"] if profile == MAIL_PROFILE else st["available"]


def scopes_for(features: List[str]) -> List[str]:
    out = list(BASE_SCOPES)
    for f in features:
        for s in FEATURES[f]:
            if s not in out:
                out.append(s)
    return out


def missing_scopes(granted: str, features: List[str]) -> List[str]:
    """Feature scopes that were NOT granted (granular consent lets the person untick).
    `openid`/`email` are identity only: Google reports `email` as its full userinfo URL
    and the id_token check below is what really proves who signed in."""
    have = set((granted or "").split())
    return [s for f in features for s in FEATURES[f] if s not in have]


# ── authorization request ────────────────────────────────────────────────────

def new_flow() -> Tuple[str, str, str]:
    """(state, verifier, challenge)."""
    state = STATE_PREFIX + secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return state, verifier, challenge


def authorize_url(state: str, challenge: str, features: List[str], login_hint: str = "") -> str:
    q = {"client_id": client_id(profile_for(features)), "redirect_uri": redirect_uri(), "response_type": "code",
         "scope": " ".join(scopes_for(features)), "state": state, "code_challenge": challenge,
         "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent",
         "include_granted_scopes": "true"}
    if login_hint:
        q["login_hint"] = login_hint
    return AUTH_URL + "?" + urlencode(q)


def _id_claims(id_token: str) -> Dict[str, Any]:
    """Claims of an ID token received directly from Google's token endpoint over TLS
    (Google's docs allow skipping the signature check in that case)."""
    try:
        body = id_token.split(".")[1]
        body += "=" * (-len(body) % 4)
        return json.loads(base64.urlsafe_b64decode(body))
    except Exception:
        return {}


async def exchange_code(code: str, verifier: str, profile: str = "") -> Dict[str, Any]:
    """{refresh_token?, access_token, scope, sub, email} or GoogleError. `profile` names the client the flow started on."""
    async with http_client() as cl:
        try:
            r = await cl.post(TOKEN_URL, data={
                "grant_type": "authorization_code", "code": code, "code_verifier": verifier,
                "client_id": client_id(profile), "client_secret": client_secret(profile), "redirect_uri": redirect_uri()})
        except httpx.HTTPError as e:
            raise GoogleError("google.unreachable", f"Google could not be reached ({type(e).__name__})")
    if r.status_code != 200:
        raise GoogleError("google.oauth", "Google refused the sign-in", 409)
    d = r.json()
    claims = _id_claims(str(d.get("id_token") or ""))
    if claims.get("iss") not in ISSUERS or claims.get("aud") != client_id(profile) or not claims.get("sub"):
        # not the token for OUR client, or no identity: do not trust it, and do not keep the grant
        await revoke(str(d.get("refresh_token") or d.get("access_token") or ""))
        raise GoogleError("google.bad_identity", "Google did not identify the account", 502)
    return {"refresh_token": str(d.get("refresh_token") or ""), "access_token": str(d.get("access_token") or ""),
            "scope": str(d.get("scope") or ""), "sub": str(claims["sub"]),
            "email": str(claims.get("email") or ""), "expires_in": int(d.get("expires_in") or 3000)}


async def revoke(token: str) -> bool:
    """POST body, never `?token=` in a URL (the HTTP client logs URLs). Revoking kills
    the whole grant for this account and client, every scope. Best effort."""
    if not token:
        return False
    try:
        async with http_client() as cl:
            r = await cl.post(REVOKE_URL, data={"token": token})
        return r.status_code == 200
    except httpx.HTTPError:
        return False


# ── access tokens (memory only) ──────────────────────────────────────────────

_ACCESS: Dict[str, Tuple[str, float]] = {}


def forget_access(account_id: str) -> None:
    for k in [k for k in _ACCESS if k == account_id or k.startswith(account_id + "|")]:
        _ACCESS.pop(k, None)


def _akey(account_id: str, scope: str, profile: str) -> str:
    """The cache key: the mail client's tokens never share a slot with the default client's (`forget_access` drops both)."""
    return account_id + ("|" + profile if profile else "") + ("|" + scope if scope else "")


def access_expiry(account_id: str, scope: str = "", profile: str = "") -> float:
    return _ACCESS.get(_akey(account_id, scope, profile), ("", time.time() + 600))[1]


async def access_token(account_id: str, refresh_token: str, scope: str = "", *, strict: bool = False, profile: str = "") -> str:
    """An access token (memory only). With `scope` the refresh asks for THAT subset of the grant (RFC 6749 §6),
    cached under its own key: the Gmail reader gets a token that, where Google honours it, holds only
    `gmail.readonly`, never the calendar write scope. If Google refuses the subset (`invalid_scope`) the
    normal token is used instead (not verified against a real Google whether it honours the subset).
    `strict` never falls back: the full-mailbox token (`gmail_imap`) is either exactly that scope or an error, and a
    caller that wants a NARROW token passes `strict` too when the account's grant holds the full scope, because an
    unscoped token would then carry it."""
    key = _akey(account_id, scope, profile)
    cached = _ACCESS.get(key)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token,
            "client_id": client_id(profile), "client_secret": client_secret(profile)}
    if scope:
        form["scope"] = scope
    async with http_client() as cl:
        try:
            r = await cl.post(TOKEN_URL, data=form)
        except httpx.HTTPError as e:
            raise GoogleError("google.unreachable", f"Google could not be reached ({type(e).__name__})")
    if r.status_code == 200:
        d = r.json()
        tok = str(d.get("access_token") or "")
        if not tok:
            raise GoogleError("google.oauth", "Google sent no access token")
        _ACCESS[key] = (tok, time.time() + int(d.get("expires_in") or 3000))
        return tok
    try:
        err = str(r.json().get("error") or "")
    except ValueError:
        err = ""
    if scope and r.status_code == 400 and err == "invalid_scope":
        if strict:
            raise GoogleError("google.scope_missing", "Google did not honour the requested scope", 403)
        return await access_token(account_id, refresh_token, profile=profile)
    if r.status_code in (400, 401) and err in ("invalid_grant", "invalid_client", "unauthorized_client"):
        forget_access(account_id)
        raise NeedsReauth("invalid_grant" if err == "invalid_grant" else err)
    if r.status_code in (429, 500, 502, 503, 504):
        raise RateLimited(30.0) if r.status_code == 429 else GoogleError("google.unavailable", "Google is unavailable")
    raise GoogleError("google.oauth", "Google refused to renew the connection")


# ── Calendar API ─────────────────────────────────────────────────────────────

_RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "dailyLimitExceeded",
                 "calendarUsageLimitsExceeded"}


def _reason(r: httpx.Response) -> str:
    try:
        errs = (r.json().get("error") or {}).get("errors") or []
        return str(errs[0].get("reason") or "") if errs else ""
    except (ValueError, AttributeError, IndexError):
        return ""


_NOT_EDITABLE = {"forbiddenForNonOrganizer", "requiredAccessLevel", "forbidden", "notACalendarUser",
                 "cannotChangeOrganizer"}


async def api_get(account_id: str, refresh_token: str, path: str, params: Optional[Dict[str, Any]] = None,
                  attempts: int = 4) -> Dict[str, Any]:
    return await api_call(account_id, refresh_token, "GET", path, params, attempts=attempts)


async def api_call(account_id: str, refresh_token: str, method: str, path: str,
                   params: Optional[Dict[str, Any]] = None, body: Optional[Dict[str, Any]] = None,
                   if_match: str = "", attempts: int = 4) -> Dict[str, Any]:
    """GET/POST/PATCH/DELETE with exponential backoff on 429 and on 403 rate-limit reasons. A 403 for any
    other reason is a real access problem (GoogleError 403), not retried. 410 raises
    SyncTokenGone; 401 refreshes once, then NeedsReauth."""
    delay, refreshed = 1.0, False
    for i in range(attempts):
        tok = await access_token(account_id, refresh_token)
        async with http_client() as cl:
            try:
                headers = {"Authorization": f"Bearer {tok}"}
                if if_match:
                    headers["If-Match"] = if_match
                r = await cl.request(method, API_BASE + path, params=params, headers=headers,
                                     **({"json": body} if body is not None else {}))
            except httpx.HTTPError as e:
                if i == attempts - 1:
                    raise GoogleError("google.unreachable", f"Google could not be reached ({type(e).__name__})")
                await asyncio.sleep(delay)
                delay *= 2
                continue
        if r.status_code == 200:
            return r.json()
        if r.status_code == 204:
            return {}
        if method != "GET":
            if r.status_code == 412:
                raise Precondition()
            if r.status_code == 409:
                raise Exists()
            if r.status_code in (404, 410):
                raise Gone()
        if r.status_code == 410:
            raise SyncTokenGone()
        if r.status_code == 401:
            forget_access(account_id)
            if refreshed:
                raise NeedsReauth("unauthorized")
            refreshed = True
            continue
        rate = r.status_code == 429 or (r.status_code == 403 and _reason(r) in _RATE_REASONS)
        if rate or r.status_code in (500, 502, 503, 504):
            if i == attempts - 1:
                raise RateLimited(float(r.headers.get("Retry-After") or 60)) if rate else \
                    GoogleError("google.unavailable", "Google is unavailable")
            try:
                wait = float(r.headers.get("Retry-After") or 0)
            except ValueError:
                wait = 0.0
            await asyncio.sleep(max(wait, delay))
            delay *= 2
            continue
        if r.status_code == 403 and method != "GET":
            reason = _reason(r)
            if reason == "insufficientPermissions":
                raise ScopeMissing()
            raise NotEditable()
        if r.status_code == 403:
            raise GoogleError("google.forbidden", "Google does not allow reading this calendar", 403)
        if r.status_code == 400 and method != "GET":
            raise GoogleError("google.bad_request", "Google refused this change", 400)
        if r.status_code == 404:
            raise GoogleError("google.not_found", "Google calendar not found", 404)
        raise GoogleError("google.http", f"Google answered {r.status_code}")
    raise GoogleError("google.unavailable", "Google is unavailable")


async def calendar_tz(account_id: str, refresh_token: str, gcal_id: str) -> str:
    """The calendar's own time zone (floating Nextcloud times are interpreted in it)."""
    from urllib.parse import quote
    d = await api_get(account_id, refresh_token, f"/calendars/{quote(gcal_id, safe='')}")
    return str(d.get("timeZone") or "")


async def list_calendars(account_id: str, refresh_token: str) -> List[Dict[str, Any]]:
    """The account's calendars: [{id, summary, access_role, primary}]. Holidays and
    Birthdays style calendars come back too: the person chooses."""
    out, token = [], ""
    while True:
        params = {"maxResults": 250, "minAccessRole": "reader", "showHidden": "false"}
        if token:
            params["pageToken"] = token
        d = await api_get(account_id, refresh_token, "/users/me/calendarList", params)
        for it in d.get("items") or []:
            if it.get("id"):
                out.append({"id": str(it["id"]), "summary": str(it.get("summaryOverride") or it.get("summary") or it["id"])[:200],
                            "access_role": str(it.get("accessRole") or ""), "primary": bool(it.get("primary")),
                            "tz": str(it.get("timeZone") or "")})
        token = d.get("nextPageToken") or ""
        if not token:
            return out
