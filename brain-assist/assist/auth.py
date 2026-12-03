# SPDX-License-Identifier: AGPL-3.0-only
"""App authentication: Second Brain `sbmcp_*` token (SPEC 1.1).

The token is verified by sending mem0-api only its SHA-256
(`POST /v1/mcp-tokens/verify`, public route): the plaintext never leaves
this process. The verdict is cached for 60 s, as rest_auth.py does:
a revoked token stops working within a minute.

The scope that matters is the verify's `allowed_scopes`, already expanded by mem0-api
with the shared groups (alice+family -> alice, family, assistant). The first
user of the declared scope is the profile's "principal".
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from dataclasses import dataclass, replace
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote, urlsplit

import httpx
from fastapi import Request

from . import brain, http
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.auth")

TOKEN_PREFIX = "sbmcp_"
CACHE_TTL = 60.0
NEG_TTL = 10.0
_cache: Dict[str, Tuple[float, Optional["Principal"]]] = {}


@dataclass(frozen=True)
class Principal:
    user_id: str                 # profile's primary user
    scopes: Tuple[str, ...]      # utenti/gruppi leggibili (gia' espansi)
    token_name: str
    declared_scope: str          # the token's user_scope, as is
    unrestricted: bool = False   # token with scope 'all'
    display_name: str = ""
    # Scopes this profile may WRITE (multi-user audit 2026-10-11, finding 11):
    # itself + the shared groups it is a MEMBER of. A `reader` grant (e.g.
    # bob -> assistant) widens `scopes` (what it may read) but never what it
    # may write or delete. None = derive it from the cached registry.
    writable: Optional[Tuple[str, ...]] = None
    # Set only on the principal a SHARED conversation runs with (shared scope
    # only): the person actually writing, for the prompt and the location
    # tool. Never widens anything.
    speaker: str = ""
    # SPEC §53: set only on the principal of a WORK-space request
    # (spaces.space_principal): user_id/scopes are then the space's, `speaker`
    # the person. None = the personal space, i.e. everything as before.
    space: Optional[Any] = None
    # SPEC §805: set only on the principal of a turn in a SHARED chat folder
    # (the folder id): shared scope only, a closed tool list.
    shared_folder: Optional[str] = None
    # Trusted-proxy identity source (SPEC §39.6, §26.3): `oidc` = a real login
    # on the dashboard's OIDC port (e-mail verified by oauth2-proxy), `lan` =
    # the break-glass identity of the LAN port (no login at all), "" = a
    # bearer token or an unverifiable source. Only `oidc` may carry the
    # owner's approval rights (approvals.web_approver).
    identity_source: str = ""

    def allows(self, user_id: str) -> bool:
        u = (user_id or "").strip().lower()
        return bool(u) and (self.unrestricted or u in self.scopes)

    def ensure(self, user_id: Optional[str]) -> str:
        """Returns the user_id to use towards mem0-api, or 403.

        Empty = the profile's primary user. Never a silent fallback to
        another user: out of scope is an error, not an 'almost'."""
        u = (user_id or "").strip().lower() or self.user_id
        if not self.allows(u):
            raise ApiError(403, "scope.denied", f"user '{u}' is outside this profile's scope")
        return u

    def ensure_own(self, user_id: Optional[str], shared: bool = False) -> str:
        """Like `ensure`, for LIVE reads of a person's OWN external services
        (Wealthfolio, Open-Wearables, Immich, Monica, CalDAV...). A `reader`
        grant gives the grantor's memories and documents, never their
        personal connectors: only the profile's own user (or empty = self)
        passes, whatever the token's scope. 403 `scope.own_service` else.
        Same rule as `app_weather` and `location.guard_app_lookup`.
        `shared=True` (calendar, contacts, caller id) also admits the shared
        groups/agents the profile may WRITE (member / owner): a family
        calendar is a shared resource, a person's is not."""
        u = self.ensure(user_id)
        if u != self.user_id and not (shared and u in self.writable_scopes()):
            raise ApiError(403, "scope.own_service",
                           f"live data of '{u}' (personal services) is not shared by a read grant")
        return u

    def writable_scopes(self) -> Tuple[str, ...]:
        if self.writable is not None:
            return self.writable
        return writable_scopes(self.user_id, self.scopes, brain._REG)

    def can_write(self, user_id: str) -> bool:
        u = (user_id or "").strip().lower()
        if not u or not self.allows(u):
            return False
        return self.unrestricted or u in self.writable_scopes()

    def ensure_write(self, user_id: Optional[str]) -> str:
        """Like `ensure`, for writes (add/update/delete): only the profile's
        own user and the shared groups it is a member of. 403 otherwise."""
        u = self.ensure(user_id)
        if not self.can_write(u):
            raise ApiError(403, "scope.read_only",
                           f"user '{u}' is readable but not writable for this profile")
        return u

    @property
    def include_shared(self) -> bool:
        return self.unrestricted or len(self.scopes) > 1

    def personal_users(self, kinds: Dict[str, str]) -> list:
        """'Human' users and groups of the scope, without the agents (assistant):
        infrastructure memories are not needed to answer about life."""
        base = [self.user_id] + [s for s in self.scopes if s != self.user_id]
        return [u for u in base if kinds.get(u, "human") != "agent"]


def writable_scopes(user_id: str, scopes, reg: Dict) -> Tuple[str, ...]:
    """Self + the scopes that are SHARED groups the user is a member of
    (registry `memberships`) + the agent scopes the user OWNS (`owner_id`),
    intersected with what the token can read. Other people and other people's
    agents never: a reader grant is read-only. Without the registry (cold
    cache, mem0-api down) only self: fail-closed."""
    users = (reg or {}).get("users") or {}
    me = users.get(user_id) or {}
    members = {str(g or "").strip().lower() for g in me.get("memberships") or []}
    out = [user_id]
    for s in scopes or ():
        d = users.get(s) or {}
        shared = s in members and d.get("kind") == "shared"
        owned = (d.get("kind") == "agent" and d.get("active", True) is not False
                 and str(d.get("owner_id") or "").strip().lower() == user_id)
        if s and s != user_id and s not in out and (shared or owned):
            out.append(s)
    return tuple(out)


def shared_principal(p: Principal, owner: str, reg: Dict) -> Principal:
    """The principal a turn runs with inside a SHARED account's conversation
    (finding 14): the shared scope only, so nothing personal of the speaker
    (memories, persona, mail, MCP servers, location history) can be pulled
    into a transcript the other members read. The speaker's name stays for
    the prompt."""
    users = (reg or {}).get("users") or {}
    disp = (users.get(owner) or {}).get("display_name") or owner.capitalize()
    return Principal(user_id=owner, scopes=(owner,), token_name=p.token_name,
                     declared_scope=owner, unrestricted=False, display_name=disp,
                     writable=(owner,), speaker=p.user_id)


def is_shared_account(uid: str, reg: Dict) -> bool:
    return ((((reg or {}).get("users") or {}).get(uid) or {}).get("kind")) == "shared"


async def current_scope(p: Principal) -> Principal:
    """Re-check a STORED principal (background task, schedule) against the
    registry as it is NOW (finding 26: their scope was frozen at creation, so
    a membership or grant revoked later kept working for them). The scopes
    become the stored ones that are still the user itself or a shared group it
    is still a member of; a removed or deactivated user is refused. An
    unrestricted (`all`) principal is a service, not a person: unchanged.
    A WORK-space principal (SPEC §54) is rebuilt from the person's membership
    as it is now (`spaces.recheck`: `space.member_gone` once they left)."""
    if getattr(p, "space", None) is not None:
        from . import spaces
        return await spaces.recheck(p)
    if p.unrestricted:
        return p
    reg = await brain.registry()
    users = reg.get("users") or {}
    me = users.get(p.user_id)
    if users and (me is None or me.get("active") is False):
        raise ApiError(403, "scope.user_gone", f"user '{p.user_id}' is no longer active")
    keep = writable_scopes(p.user_id, p.scopes, reg)
    return replace(p, scopes=keep, writable=keep)


def _bearer(request_headers) -> str:
    raw = request_headers.get("authorization", "") or ""
    return raw[7:].strip() if raw[:7].lower() == "bearer " else ""


async def verify_token(token: str) -> Principal:
    if not token or not token.startswith(TOKEN_PREFIX):
        raise ApiError(401, "auth.missing", "missing or malformed bearer token (sbmcp_*)")
    h = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    hit = _cache.get(h)
    if hit and hit[0] > now:
        if hit[1] is None:
            raise ApiError(401, "auth.invalid", "token invalid, expired or revoked")
        return hit[1]
    try:
        r = await http.client().post(f"{settings().mem0_api}/v1/mcp-tokens/verify",
                                     json={"token_hash": h}, timeout=5)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError):
        # Fail-closed: a mem0-api failure must not let a revoked token
        # through. It is not cached: the next attempt retries.
        raise ApiError(503, "auth.unavailable", "token verification unavailable")
    if not data.get("valid"):
        _store(h, None, now + NEG_TTL)
        raise ApiError(401, "auth.invalid", "token invalid, expired or revoked")
    if data.get("project_id") or data.get("capabilities") is not None:
        # SPEC §65: a token narrowed to one project / some capabilities is for
        # an agent's MCP client; brain-assist's routes would not honour the
        # narrowing (its own agent gateway does, Phase 2 PR 7), so: refused.
        _store(h, None, now + NEG_TTL)
        raise ApiError(403, "auth.narrowed_token", "this token is restricted to an agent's MCP tools")
    declared = (data.get("user_scope") or "").strip().lower()
    allowed = [s.strip().lower() for s in (data.get("allowed_scopes") or []) if s and s.strip()]
    if not allowed and declared == "all":
        allowed = ["all"]
    if not allowed:      # never the declared scope: a deactivated person's verdict has none (audit 2026-12, H1)
        _store(h, None, now + NEG_TTL)
        raise ApiError(403, "auth.no_scope", "token carries no scope")
    reg = await brain.registry()
    unrestricted = "all" in allowed
    if unrestricted:
        primary = (data.get("primary") or reg.get("primary") or "").strip().lower()
        scopes = tuple(reg.get("users", {}).keys()) or (primary,)
    else:
        first = next((p for p in declared.split("+") if p), "") if declared else ""
        primary = first or allowed[0]
        scopes = tuple(allowed)
    if not primary:
        raise ApiError(403, "auth.no_scope", "cannot determine the profile user")
    disp = (reg.get("users", {}).get(primary) or {}).get("display_name") or primary.capitalize()
    p = Principal(user_id=primary, scopes=scopes, token_name=data.get("name") or "",
                  declared_scope=declared, unrestricted=unrestricted, display_name=disp,
                  writable=scopes if unrestricted else writable_scopes(primary, scopes, reg))
    _store(h, p, now + CACHE_TTL)
    return p


def _store(h: str, p: Optional[Principal], exp: float) -> None:
    if len(_cache) > 1000:
        _cache.clear()
    _cache[h] = (exp, p)


def reset_cache() -> None:
    _cache.clear()
    _email_cache.clear()


# ── Trusted-proxy identity (web chat inside the dashboard) ─────────────────
#
# The web dashboard is a browser app behind an OIDC proxy (oauth2-proxy): the
# browser has a session cookie, not an `sbmcp_` token, and minting one per
# browser would mean a long-lived bearer in localStorage. Instead the
# dashboard's nginx forwards `/assist/*` here and injects two headers:
#
#   X-Brain-Proxy-Secret  a shared secret (ASSIST_PROXY_SECRET), never seen by
#                         the browser — it proves the request came THROUGH
#                         that nginx, which strips every client-sent identity
#                         header;
#   X-Forwarded-Email     the identity the OIDC proxy verified.
#
# Without a matching secret the e-mail header is ignored entirely: the same
# header from anywhere else is just a header. The feature is OFF unless the
# secret is configured (and at least 32 characters long). The e-mail resolves
# to a user through mem0-api's registry (`/v1/users/by-email`, service token),
# with the same scope a QR token of that user would carry (self + shared
# groups), cached like a token verdict. Where the registry refuses that lookup
# (a BRAIN_REST_TOKEN that is not a service token), ASSIST_PROXY_IDENTITIES
# maps e-mails to scopes explicitly.
PROXY_SECRET_HEADER = "x-brain-proxy-secret"
PROXY_EMAIL_HEADER = "x-forwarded-email"
# Harness review #5 (SPEC §39.6): which port of the dashboard's nginx the
# identity comes from. `oidc` = 8770, the e-mail oauth2-proxy verified; `lan`
# = 8769, the FIXED e-mail of ASSIST_LAN_EMAIL (no login at all). nginx always
# sets it (a client cannot), and it is believed only with the proxy secret.
PROXY_SOURCE_HEADER = "x-brain-identity-source"
PROXY_SECRET_MIN = 32
_email_cache: Dict[str, Tuple[float, Optional["Principal"]]] = {}


def proxy_secret() -> str:
    s = (os.environ.get("ASSIST_PROXY_SECRET") or "").strip()
    if s and len(s) < PROXY_SECRET_MIN:
        log.warning("ASSIST_PROXY_SECRET shorter than %d characters: proxy identity disabled",
                    PROXY_SECRET_MIN)
        return ""
    return s


def _proxied_email(headers) -> str:
    """The forwarded e-mail, only if the request carries the proxy secret."""
    secret = proxy_secret()
    got = (headers.get(PROXY_SECRET_HEADER) or "").strip()
    if not secret or not got or not hmac.compare_digest(got.encode(), secret.encode()):
        return ""
    return (headers.get(PROXY_EMAIL_HEADER) or "").strip().lower()


def _mapped_identity(email: str) -> Tuple[str, Tuple[str, ...]]:
    """ASSIST_PROXY_IDENTITIES: `mail@example.org=alice+home, …` — the scope
    of each e-mail, written like a token's `user_scope` (first = the person).
    Used only when the registry cannot answer the e-mail lookup."""
    raw = os.environ.get("ASSIST_PROXY_IDENTITIES") or ""
    for item in raw.replace(";", ",").replace("\n", ",").split(","):
        mail, _, scope = item.partition("=")
        if mail.strip().lower() == email:
            parts = tuple(p.strip().lower() for p in scope.split("+") if p.strip())
            if parts:
                return parts[0], parts
    return "", ()


async def verify_email(email: str) -> Principal:
    """Principal of the registry user owning `email` (trusted-proxy path)."""
    if not email or "@" not in email or len(email) > 254:
        raise ApiError(401, "auth.identity_missing", "no verified identity from the proxy")
    key = hashlib.sha256(email.encode()).hexdigest()
    now = time.time()
    hit = _email_cache.get(key)
    if hit and hit[0] > now:
        if hit[1] is None:
            raise ApiError(401, "auth.identity_unknown", "this identity is not a registered user")
        return hit[1]
    data: Dict = {}
    try:
        r = await http.client().get(f"{settings().mem0_api}/v1/users/by-email/{quote(email, safe='')}",
                                    headers={"Authorization": f"Bearer {settings().brain_rest_token}"},
                                    timeout=5)
        if r.status_code not in (401, 403):
            r.raise_for_status()
            data = r.json()
        # 401/403: this deployment's BRAIN_REST_TOKEN may not be a real service
        # token (the registry then refuses the lookup) -> the explicit map below.
    except (httpx.HTTPError, ValueError):
        raise ApiError(503, "auth.unavailable", "identity lookup unavailable")
    uid = (data.get("user_id") or "").strip().lower()
    scopes = tuple(s.strip().lower() for s in (data.get("scopes") or []) if s and s.strip())
    if not uid:
        uid, scopes = _mapped_identity(email)
    if not uid:
        _email_cache[key] = (now + NEG_TTL, None)
        raise ApiError(401, "auth.identity_unknown", "this identity is not a registered user")
    if uid not in scopes:
        scopes = (uid,) + scopes
    reg = await brain.registry()
    users = reg.get("users", {})
    kinds = {u: (d or {}).get("kind", "human") for u, d in users.items()}
    declared = "+".join(s for s in scopes if kinds.get(s, "human") != "agent")
    disp = (users.get(uid) or {}).get("display_name") or uid.capitalize()
    # `web:` keeps sessions, drafts and end-of-conversation memory of the web
    # chat apart from the user's phone tokens (they compare `token_name`).
    p = Principal(user_id=uid, scopes=scopes, token_name=f"web:{uid}", declared_scope=declared,
                  unrestricted=False, display_name=disp, writable=writable_scopes(uid, scopes, reg))
    if len(_email_cache) > 1000:
        _email_cache.clear()
    _email_cache[key] = (now + CACHE_TTL, p)
    return p


def lan_identity_enabled() -> bool:
    """`ASSIST_LAN_IDENTITY=1`: brain-assist accepts the fixed identity nginx
    injects on the unauthenticated LAN port (`ASSIST_LAN_EMAIL`). Off by
    default: setting the e-mail on the dashboard alone is not enough, the
    operator opts in on both sides (SPEC §39.6)."""
    return (os.environ.get("ASSIST_LAN_IDENTITY") or "").strip().lower() in ("1", "true", "yes", "on")


def allowed_origins() -> Tuple[str, ...]:
    """Extra browser origins allowed for the proxied (cookie) identity, as
    `scheme://host[:port]` (`ASSIST_ALLOWED_ORIGINS`). The dashboard's own
    origin (same host as the request) never needs to be listed."""
    raw = os.environ.get("ASSIST_ALLOWED_ORIGINS") or ""
    return tuple(o.strip().lower().rstrip("/") for o in raw.split(",") if o.strip())


_DEFAULT_PORT = {"http": 80, "https": 443, "ws": 80, "wss": 443}


def _authority(value: str):
    """(scheme, hostname, port) of an Origin or a Host value; port None when absent/invalid."""
    scheme = value.split("://", 1)[0].lower() if "://" in value else ""
    try:
        u = urlsplit(value if "//" in value else "//" + value)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        return scheme, "", None
    return scheme, host, port


def cross_site(headers) -> bool:
    """A browser request carrying the proxied (cookie) identity from ANOTHER
    site. Browsers always send `Origin` on WebSockets and on cross-site
    writes; native apps send none (and authenticate with a bearer token, which
    no other site can attach). nginx refuses these already; this is the same
    check inside brain-assist (SPEC §39.6), for the WebSocket in particular.

    The host AND the port must match (cookies are shared across the ports of a
    host, so another web app on the same name must not pass for the dashboard).
    nginx forwards `Host` without the port, so it also sends the browser's own
    `Host` as `X-Eri-Host` and, when the TLS terminator in front told it, the
    scheme as `X-Eri-Proto`; when those are present the port and the scheme are
    compared too. Without them (a deployment that never sets them) only the
    host name is compared, as before."""
    origin = (headers.get("origin") or "").strip().lower().rstrip("/")
    if not origin:
        return False
    if origin in allowed_origins():
        return False
    o_scheme, o_host, o_port = _authority(origin)
    orig_host = (headers.get("x-eri-host") or "").strip()
    h_scheme, h_host, h_port = _authority(orig_host or headers.get("host") or "")
    if not (o_host and h_host and o_host == h_host):
        return True
    if orig_host:
        o_eff = o_port if o_port is not None else _DEFAULT_PORT.get(o_scheme)
        if h_port is None:                       # Host without a port = the scheme's default
            h_eff = _DEFAULT_PORT.get((headers.get("x-eri-proto") or "").strip().lower() or o_scheme)
        else:
            h_eff = h_port
        if o_eff != h_eff:
            return True
    proto = (headers.get("x-eri-proto") or "").strip().lower()
    if proto in ("http", "https") and o_scheme in ("http", "https") and o_scheme != proto:
        return True
    return False


async def principal_from_headers(headers) -> Optional[Principal]:
    """Bearer token first; else a trusted-proxy identity; else None. Then the
    active space (`X-Brain-Space`, SPEC §53): a work space narrows the
    principal to the space; absent, personal or with the flag off, unchanged."""
    p = await _person_from_headers(headers)
    if p is None:
        return None
    from . import spaces
    return await spaces.apply(p, headers.get(spaces.HEADER) or "")


async def _person_from_headers(headers) -> Optional[Principal]:
    tok = _bearer(headers)
    if tok:
        return await verify_token(tok)
    email = _proxied_email(headers)
    if email or (proxy_secret() and headers.get(PROXY_SECRET_HEADER)):
        # the proxy vouched for the request: a missing/unknown identity is an
        # answer (401 auth.identity_*), not a reason to ask for a token
        if cross_site(headers):
            raise ApiError(403, "auth.cross_origin", "cross-site request refused")
        lan = email and (headers.get(PROXY_SOURCE_HEADER) or "").strip().lower() == "lan"
        if lan and not lan_identity_enabled():
            raise ApiError(401, "auth.lan_identity_off",
                           "sign-in required: the LAN identity is not enabled on this server")
        p = await verify_email(email)
        src = (headers.get(PROXY_SOURCE_HEADER) or "").strip().lower()
        if lan:
            # Nobody logged in: a person for the chat, but not for the
            # dashboard-only management (phone roles, forge tokens, paid
            # models, ERI Code), which require `web:<user>`.
            p = replace(p, token_name=f"lan:{p.user_id}", identity_source="lan")
        elif src == "oidc":
            # A real login: the `web:<user>` identity may carry the owner's
            # approval rights (approvals.web_approver, SPEC §26.3).
            p = replace(p, identity_source="oidc")
        # Any other or missing source: a chat identity WITHOUT approval
        # rights (fail-closed: the header is only believed with the proxy
        # secret, and anything that is not exactly `oidc` must not look
        # like a login).
        return p
    return None


async def require_principal(request: Request) -> Principal:
    p = await principal_from_headers(request.headers)
    if p is None:
        raise ApiError(401, "auth.missing", "missing or malformed bearer token (sbmcp_*)")
    return p


def tasks_allowed(p: Principal, primary_of_install: str) -> bool:
    """The profile IS the install's primary user (or unrestricted). Used for
    the install-wide services that have one account, the owner's (the SiYuan
    wiki, `app_routes_services._wiki_scope`). Having the primary user among
    the readable scopes (a `reader` grant) is not enough: a read grant is not
    somebody else's account (audit 2026-10-11, finding 11). The name is
    historical: it guarded the single Vikunja account until 2026-10-13."""
    return bool(p.unrestricted or (primary_of_install and p.user_id == primary_of_install))
