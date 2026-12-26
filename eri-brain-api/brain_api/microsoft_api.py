# SPDX-License-Identifier: MPL-2.0
"""Talking to the Microsoft identity platform for ERI Mail (roadmap slice M7): OAuth (authorization code + PKCE, or the device
code flow), token refresh, and the plain-words messages for what a work tenant can answer.

Same rules as `google_api.py`:

* The client id/secret/tenant come from the install's environment, never from the repo or the database:
  `MICROSOFT_MAIL_OAUTH_CLIENT_ID`, `MICROSOFT_MAIL_OAUTH_CLIENT_SECRET` or `..._SECRET_FILE`, `MICROSOFT_MAIL_OAUTH_TENANT`
  (default `common`). The whole thing is OFF unless `MICROSOFT_MAIL_ENABLED=1`. The redirect URI is `WEB_PUBLIC_URL` + "/".
* A token, a code, a device code or a verifier is never logged, never put in an exception message and never sent in a URL.
* Access tokens live in process memory only, for their short lifetime.

What is different from Google, on purpose:

* **Scopes.** IMAP and SMTP both live on the Outlook resource (`https://outlook.office.com`): `IMAP.AccessAsUser.All` to read and
  `SMTP.Send` to send, plus `offline_access` (a refresh token). `User.Read` is NOT asked: it belongs to a second resource (Graph),
  one access token holds one resource, and the person's identity comes from the ID token (`openid email profile`). Less to consent to.
* **No revocation endpoint.** Microsoft has no RFC 7009 revoke for a user's refresh token (only an administrator's «Revoke
  sessions», which signs the person out of everything: never used here). Disconnect deletes our copy of the token and tells the
  person where to remove ERI's access in their own Microsoft account.
* **Rotation.** A refresh may hand back a NEW refresh token; the caller persists it (it slides the 90 days of inactivity).
"""
import base64
import hashlib
import json
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode, urlsplit

import httpx

LOGIN = "https://login.microsoftonline.com"
RESOURCE = "https://outlook.office.com"
IMAP_SCOPE = RESOURCE + "/IMAP.AccessAsUser.All"
SMTP_SCOPE = RESOURCE + "/SMTP.Send"
BASE_SCOPES = ("openid", "email", "profile", "offline_access")
# feature -> the scopes it needs (per-feature, incremental consent like Google's). `mail_imap` reads (and is what the person
# asked for at the start); `mail_send` is its own, optional, consent: an account that never asked keeps working read-only.
FEATURES: Dict[str, Tuple[str, ...]] = {"mail_imap": (IMAP_SCOPE,), "mail_send": (SMTP_SCOPE,)}
OPTIONAL_FEATURES = frozenset({"mail_send"})
DEFAULT_FEATURES = ("mail_imap",)
STATE_PREFIX = "ms1."
CONSUMERS_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"      # the tenant id Microsoft gives every personal (Outlook.com) account
MANAGE_PERSONAL = "https://account.live.com/consent/Manage"
MANAGE_WORK = "https://myapps.microsoft.com"
MAX_ACCOUNTS_PER_PERSON = 10
_TENANT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,127}$")
_ISS = re.compile(r"^https://login\.microsoftonline\.com/([0-9a-fA-F-]{36})/v2\.0$")


class MicrosoftError(Exception):
    """A stable `code` and a plain message; never a token or Microsoft's raw body."""

    def __init__(self, code: str, message: str, status: int = 502):
        super().__init__(message)
        self.code, self.status = code, status


class NeedsReauth(MicrosoftError):
    def __init__(self, reason: str = "invalid_grant"):
        super().__init__("microsoft.needs_reauth", "Microsoft no longer accepts this connection", 409)
        self.reason = reason


class RateLimited(MicrosoftError):
    def __init__(self, retry_after: float = 60.0):
        super().__init__("microsoft.rate_limited", "Microsoft asked to slow down", 429)
        self.retry_after = retry_after


class Pending(Exception):
    """Device flow: the person has not finished yet. `slow` = Microsoft asked to poll less often."""

    def __init__(self, slow: bool = False):
        super().__init__("pending")
        self.slow = slow


# overridable in tests: a factory returning an httpx.AsyncClient (e.g. with MockTransport)
def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20, follow_redirects=False)


# ── install configuration ────────────────────────────────────────────────────

def enabled() -> bool:
    return os.getenv("MICROSOFT_MAIL_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def client_id() -> str:
    return os.getenv("MICROSOFT_MAIL_OAUTH_CLIENT_ID", "").strip()


def client_secret() -> str:
    path = os.getenv("MICROSOFT_MAIL_OAUTH_CLIENT_SECRET_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return os.getenv("MICROSOFT_MAIL_OAUTH_CLIENT_SECRET", "").strip()


def tenant() -> str:
    t = os.getenv("MICROSOFT_MAIL_OAUTH_TENANT", "").strip() or "common"
    return t if _TENANT.match(t) else "common"


def _url(path: str) -> str:
    return f"{LOGIN}/{tenant()}/oauth2/v2.0/{path}"


def redirect_uri() -> str:
    """`WEB_PUBLIC_URL` + "/" (the dashboard's fixed return page). https only; http only for a loopback development address."""
    w = os.getenv("WEB_PUBLIC_URL", "").strip().rstrip("/")
    if not w:
        raise MicrosoftError("microsoft.no_public_url", "WEB_PUBLIC_URL is not configured", 409)
    sp = urlsplit(w)
    loop = sp.hostname in ("localhost", "127.0.0.1", "::1")
    if sp.scheme != "https" and not (sp.scheme == "http" and loop):
        raise MicrosoftError("microsoft.no_public_url", "WEB_PUBLIC_URL must be an https address", 409)
    if sp.path not in ("", "/") or sp.query or sp.fragment or sp.username:
        raise MicrosoftError("microsoft.no_public_url", "WEB_PUBLIC_URL must be the bare address of the dashboard", 409)
    return w + "/"


def setup_state() -> Dict[str, Any]:
    """What an administrator needs to see (no secret): is it configured, and the exact redirect URI to register in Azure."""
    try:
        ru, problem = redirect_uri(), ""
    except MicrosoftError as e:
        ru, problem = "", e.code
    on, cid, sec = enabled(), bool(client_id()), bool(client_secret())
    return {"enabled": on, "client_id_set": cid, "client_secret_set": sec, "tenant": tenant(), "redirect_uri": ru, "problem": problem,
            # the device code flow needs only a client id (a public client); the browser flow also needs the secret and the redirect
            "device_available": on and cid, "code_available": on and cid and sec and bool(ru),
            "available": on and cid, "scopes": sorted({s for v in FEATURES.values() for s in v} | set(BASE_SCOPES))}


def available() -> bool:
    return bool(setup_state()["available"])


def scopes_for(features: List[str]) -> List[str]:
    out = list(BASE_SCOPES)
    for f in features:
        for s in FEATURES[f]:
            if s not in out:
                out.append(s)
    return out


def _short(scope: str) -> str:
    """`https://outlook.office.com/IMAP.AccessAsUser.All` and `IMAP.AccessAsUser.All` are the same permission: Microsoft answers either."""
    return scope.rsplit("/", 1)[-1].strip().lower()


def granted_set(granted: str) -> set:
    return {_short(s) for s in (granted or "").split() if s}


def missing_scopes(granted: str, features: List[str]) -> List[str]:
    have = granted_set(granted)
    return [s for f in features for s in FEATURES[f] if _short(s) not in have]


def features_in(granted: str) -> List[str]:
    """The features whose scopes Microsoft has granted so far."""
    have = granted_set(granted)
    return [f for f, sc in FEATURES.items() if all(_short(s) in have for s in sc)]


def manage_url(sub: str) -> str:
    """Where the person removes ERI's access (Microsoft has no revoke call: see the module docstring)."""
    return MANAGE_PERSONAL if (sub or "").split(":", 1)[0].lower() == CONSUMERS_TENANT else MANAGE_WORK


# ── what Microsoft says when something is not allowed, in words ──────────────

# AADSTS number -> (stable code, plain message, HTTP status). The message is what the person reads when no translation is used.
_ADMIN = ("microsoft.admin_consent_required",
          "Your organisation has not allowed ERI to read mail yet. Ask your Microsoft 365 administrator to approve this app "
          "(admin consent for the mail permissions) and try again; nothing was connected.", 409)
_BY_AADSTS: Dict[int, Tuple[str, str, int]] = {
    **{n: _ADMIN for n in (65001, 90094, 90095, 65005, 650056, 650057, 500011)},
    700016: ("microsoft.app_not_in_tenant", "This ERI installation's Microsoft app is not available in your organisation's directory. "
             "The operator must register it as multi-tenant, or your administrator must add it.", 409),
    700025: ("microsoft.app_not_in_tenant", "This ERI installation's Microsoft app is not available in your organisation's directory.", 409),
    90133: ("microsoft.tenant_needed", "Device sign-in needs a specific directory: the operator must set the Microsoft tenant "
            "(for personal accounts use «consumers», for a work account its tenant id).", 409),
    50059: ("microsoft.tenant_needed", "Microsoft needs to know which directory to sign in to: the operator must set the Microsoft tenant.", 409),
    7000218: ("microsoft.public_client_off", "The Microsoft app is not set up for this kind of sign-in: the operator must switch on "
              "«Allow public client flows» in the app registration.", 409),
    7000215: ("microsoft.client_secret_invalid", "The Microsoft app's secret was refused: the operator must renew it.", 409),
    7000222: ("microsoft.client_secret_invalid", "The Microsoft app's secret has expired: the operator must renew it.", 409),
    70011: ("microsoft.scope_invalid", "Microsoft does not recognise one of the mail permissions the app asks for.", 409),
    65004: ("microsoft.denied", "You did not allow access in Microsoft.", 409),
    50020: ("microsoft.account_type_not_allowed", "This kind of Microsoft account is not allowed by this installation.", 409),
    53003: ("microsoft.blocked_by_policy", "Your organisation's sign-in policy blocks this connection (conditional access). "
            "Ask your administrator to allow ERI, or use a device your organisation trusts.", 409),
    53000: ("microsoft.blocked_by_policy", "Your organisation's sign-in policy blocks this connection (conditional access).", 409),
    530003: ("microsoft.blocked_by_policy", "Your organisation's sign-in policy requires a managed device for this connection.", 409),
    50076: ("microsoft.mfa_required", "Microsoft needs you to confirm your identity again (multi-factor): connect again and complete it.", 409),
    50079: ("microsoft.mfa_required", "Microsoft needs you to set up multi-factor verification: do it, then connect again.", 409),
    50158: ("microsoft.mfa_required", "Microsoft needs an extra verification step: connect again and complete it.", 409),
}
_REAUTH = {700082, 50173, 70008, 70043, 700084, 50132, 50133, 50173, 54005, 70000}      # the grant is no longer good: sign in again
_RATE = {50196, 90019}
_ERR_CODES = re.compile(r"AADSTS(\d{4,7})")


def aadsts(body: Dict[str, Any]) -> int:
    """The AADSTS number of a token-endpoint error (`error_codes` first, then the description), 0 when absent."""
    for c in body.get("error_codes") or []:
        if isinstance(c, int):
            return c
    m = _ERR_CODES.search(str(body.get("error_description") or ""))
    return int(m.group(1)) if m else 0


def explain(body: Dict[str, Any], status: int = 400) -> MicrosoftError:
    """A token endpoint's error body -> a MicrosoftError with a stable code and a sentence in words. Never carries the raw body."""
    n, err = aadsts(body), str(body.get("error") or "")
    if n in _BY_AADSTS:
        code, msg, st = _BY_AADSTS[n]
        return MicrosoftError(code, msg, st)
    if err in ("access_denied", "authorization_declined"):
        return MicrosoftError("microsoft.denied", "You did not allow access in Microsoft.", 409)
    if err == "consent_required" or err == "interaction_required" and n in (65001, 65004):
        return MicrosoftError(*_ADMIN)
    if n in _REAUTH or err in ("invalid_grant", "interaction_required", "invalid_client", "unauthorized_client"):
        return NeedsReauth(err or "invalid_grant")
    if n in _RATE or status == 429:
        return RateLimited(30.0)
    if status >= 500:
        return MicrosoftError("microsoft.unavailable", "Microsoft is unavailable right now", 502)
    return MicrosoftError("microsoft.oauth", "Microsoft refused the sign-in", 409)


async def _post(path: str, data: Dict[str, str]) -> httpx.Response:
    async with http_client() as cl:
        try:
            return await cl.post(_url(path), data=data)
        except httpx.HTTPError as e:
            raise MicrosoftError("microsoft.unreachable", f"Microsoft could not be reached ({type(e).__name__})")


def _json(r: httpx.Response) -> Dict[str, Any]:
    try:
        d = r.json()
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


# ── authorization code + PKCE ────────────────────────────────────────────────

def new_flow() -> Tuple[str, str, str]:
    """(state, verifier, challenge)."""
    state = STATE_PREFIX + secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return state, verifier, challenge


def authorize_url(state: str, challenge: str, features: List[str], login_hint: str = "") -> str:
    q = {"client_id": client_id(), "redirect_uri": redirect_uri(), "response_type": "code", "response_mode": "query",
         "scope": " ".join(scopes_for(features)), "state": state, "code_challenge": challenge,
         "code_challenge_method": "S256", "prompt": "select_account"}
    if login_hint:
        q["login_hint"] = login_hint
    return _url("authorize") + "?" + urlencode(q)


def _id_claims(id_token: str) -> Dict[str, Any]:
    """Claims of an ID token received directly from Microsoft's token endpoint over TLS (no signature check is needed then)."""
    try:
        body = id_token.split(".")[1]
        body += "=" * (-len(body) % 4)
        d = json.loads(base64.urlsafe_b64decode(body))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def identity(d: Dict[str, Any]) -> Dict[str, str]:
    """{sub, email} from the ID token of a token response, or MicrosoftError. `sub` = '<tenant>:<object id>'."""
    c = _id_claims(str(d.get("id_token") or ""))
    m = _ISS.match(str(c.get("iss") or ""))
    tid = str(c.get("tid") or "")
    oid = str(c.get("oid") or c.get("sub") or "")
    if (not m or c.get("aud") != client_id() or not oid or not tid or m.group(1).lower() != tid.lower()
            or not re.fullmatch(r"[0-9A-Za-z._\-]{1,128}", oid)):
        raise MicrosoftError("microsoft.bad_identity", "Microsoft did not identify the account", 502)
    return {"sub": f"{tid.lower()}:{oid}", "email": str(c.get("email") or c.get("preferred_username") or "")}


def _tokens(d: Dict[str, Any]) -> Dict[str, Any]:
    out = identity(d)
    out.update(refresh_token=str(d.get("refresh_token") or ""), access_token=str(d.get("access_token") or ""),
               scope=str(d.get("scope") or ""), expires_in=int(d.get("expires_in") or 3000))
    return out


async def exchange_code(code: str, verifier: str) -> Dict[str, Any]:
    """{refresh_token?, access_token, scope, sub, email, expires_in} or MicrosoftError."""
    form = {"grant_type": "authorization_code", "code": code, "code_verifier": verifier, "client_id": client_id(),
            "redirect_uri": redirect_uri(), "scope": " ".join(scopes_for(list(DEFAULT_FEATURES)))}
    if client_secret():
        form["client_secret"] = client_secret()
    r = await _post("token", form)
    if r.status_code != 200:
        raise explain(_json(r), r.status_code)
    return _tokens(r.json())


# ── device code flow ─────────────────────────────────────────────────────────

async def device_start(features: List[str]) -> Dict[str, Any]:
    """{device_code, user_code, verification_uri, expires_in, interval}. The device code is kept on the server: the browser
    only ever sees the user code and the link."""
    r = await _post("devicecode", {"client_id": client_id(), "scope": " ".join(scopes_for(features))})
    d = _json(r)
    if r.status_code != 200 or not d.get("device_code") or not d.get("user_code"):
        raise explain(d, r.status_code)
    uri = str(d.get("verification_uri") or d.get("verification_url") or "")
    if not uri.startswith("https://"):
        raise MicrosoftError("microsoft.oauth", "Microsoft sent an unexpected answer", 502)
    return {"device_code": str(d["device_code"]), "user_code": str(d["user_code"]), "verification_uri": uri,
            "expires_in": max(60, min(int(d.get("expires_in") or 900), 1800)), "interval": max(1, min(int(d.get("interval") or 5), 60))}


async def device_poll(device_code: str) -> Dict[str, Any]:
    """Tokens once the person finished; `Pending` while they have not; MicrosoftError when it ended (declined, expired, blocked)."""
    r = await _post("token", {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": client_id(),
                              "device_code": device_code})
    if r.status_code == 200:
        return _tokens(r.json())
    d = _json(r)
    err = str(d.get("error") or "")
    if err == "authorization_pending":
        raise Pending()
    if err == "slow_down":
        raise Pending(slow=True)
    if err in ("expired_token", "bad_verification_code"):
        raise MicrosoftError("microsoft.flow_expired", "The sign-in code expired: start again.", 410)
    raise explain(d, r.status_code)


# ── access tokens (memory only) ──────────────────────────────────────────────

_ACCESS: Dict[str, Tuple[str, float]] = {}


def forget_access(account_id: str) -> None:
    for k in [k for k in _ACCESS if k == account_id or k.startswith(account_id + "|")]:
        _ACCESS.pop(k, None)


def _akey(account_id: str, scope: str) -> str:
    return account_id + ("|" + scope if scope else "")


def access_expiry(account_id: str, scope: str = "") -> float:
    return _ACCESS.get(_akey(account_id, scope), ("", time.time() + 600))[1]


async def access_token(account_id: str, refresh_token: str, scope: str = "") -> Tuple[str, str]:
    """(access token, rotated refresh token or ""). With `scope` the refresh asks for that permission only, cached under its own
    key: the reader never holds a token that can send. Microsoft refuses a scope the grant does not hold: `scope_missing`."""
    key = _akey(account_id, scope)
    cached = _ACCESS.get(key)
    if cached and cached[1] > time.time() + 60:
        return cached[0], ""
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id()}
    if client_secret():
        form["client_secret"] = client_secret()
    if scope:
        form["scope"] = scope
    r = await _post("token", form)
    if r.status_code == 200:
        d = r.json()
        tok = str(d.get("access_token") or "")
        if not tok:
            raise MicrosoftError("microsoft.oauth", "Microsoft sent no access token")
        _ACCESS[key] = (tok, time.time() + int(d.get("expires_in") or 3000))
        return tok, str(d.get("refresh_token") or "")
    e = explain(_json(r), r.status_code)
    if isinstance(e, NeedsReauth):
        forget_access(account_id)
    elif e.code == "microsoft.scope_invalid" or e.code == "microsoft.admin_consent_required":
        raise MicrosoftError("microsoft.scope_missing", "Microsoft did not allow this permission for the account", 403)
    raise e
