# SPDX-License-Identifier: MPL-2.0
"""App authentication: Second Brain `sbmcp_*` token (SPEC 1.1).

The token is verified by sending eri-brain-api only its SHA-256
(`POST /v1/mcp-tokens/verify`, public route): the plaintext never leaves
this process. The verdict is cached for 60 s, as rest_auth.py does:
a revoked token stops working within a minute.

The scope that matters is the verify's `allowed_scopes`, already expanded by eri-brain-api
with the shared groups (alice+family -> alice, family, assistant). The first
user of the declared scope is the profile's "principal".
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from collections import OrderedDict
from contextvars import ContextVar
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
# Verdicts per token hash. Grants and denials live in separate bounded LRU tables: a flood of random tokens
# (each one a unique hash) must neither grow memory nor push the valid entries out (audit 2026-12-04, N5;
# same pattern as shared/rest_auth.py).
_cache: "OrderedDict[str, Tuple[float, Optional[Principal]]]" = OrderedDict()   # grants
_neg_cache: "OrderedDict[str, float]" = OrderedDict()                            # denials: hash -> expiry
CACHE_MAX = 1000
NEG_CACHE_MAX = 4096
MAX_TOKEN_LEN = 512          # a real token is ~54 chars; longer is refused before hashing or any lookup
FAIL_LIMIT = int(os.environ.get("ASSIST_AUTH_FAIL_LIMIT", "60") or 60)           # unknown tokens per minute per peer
#: Who is asking: the real client address (clientip.client_ip: honours ASSIST_TRUSTED_PROXIES, never a spoofable
#: header), set by the entry points; "?" when unknown. NOT one global bucket: an attacker's spray must never be able
#: to lock the legitimate users out.
_peer_var: ContextVar[str] = ContextVar("assist_auth_peer", default="")


class FailureWindow:
    """Failures per key over a fixed window, bounded in size. `tripped(key)` once `limit` were recorded."""

    def __init__(self, limit: int, window: float = 60.0, max_keys: int = 4096):
        self.limit, self.window, self.max_keys = limit, window, max_keys
        self._d: "OrderedDict[str, list]" = OrderedDict()

    def tripped(self, key: str, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        e = self._d.get(key)
        return bool(e and e[0] > now and e[1] >= self.limit)

    def note(self, key: str, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        e = self._d.get(key)
        if e is None or e[0] <= now:
            e = [now + self.window, 0]
            self._d[key] = e
        e[1] += 1
        self._d.move_to_end(key)
        while len(self._d) > self.max_keys:
            self._d.popitem(last=False)

    def clear(self) -> None:
        self._d.clear()


_fail_window = FailureWindow(FAIL_LIMIT)
#: Hashes that were granted once. A token that is known good may re-verify (its 60 s grant expired) even while its peer
#: is throttled: the throttle is for UNKNOWN tokens, and a shared bucket (everybody behind one proxy) must not let an
#: attacker's spray lock the legitimate users out.
_good_seen: "OrderedDict[str, float]" = OrderedDict()
GOOD_SEEN_MAX = 4096


def set_peer(host) -> None:
    """Record who is asking: a request / websocket (resolved through clientip) or an address string."""
    if not isinstance(host, str):
        from .clientip import client_ip
        host = client_ip(host)
    _peer_var.set((host or "").strip() or "?")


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
    # Design 2026-12-05-business-projects §11: set only on the principal of a PROJECT AGENT
    # turn (project_agents.policy.TurnPolicy): memory scopes already narrowed, a closed tool list.
    project_agent: Optional[Any] = None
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
        """Returns the user_id to use towards eri-brain-api, or 403.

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
    cache, eri-brain-api down) only self: fail-closed."""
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


async def verify_token(token: str, throttle: bool = True) -> Principal:
    if not token or not token.startswith(TOKEN_PREFIX):
        raise ApiError(401, "auth.missing", "missing or malformed bearer token (sbmcp_*)")
    if len(token) > MAX_TOKEN_LEN:
        raise ApiError(401, "auth.invalid", "token invalid, expired or revoked")
    h = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    hit = _cache.get(h)
    if hit and hit[0] > now:
        _cache.move_to_end(h)
        return hit[1]
    neg = _neg_cache.get(h)
    if neg and neg > now:
        raise ApiError(401, "auth.invalid", "token invalid, expired or revoked")
    peer = _peer_var.get() or "?"
    if throttle and h not in _good_seen and _fail_window.tripped(peer, now):
        # unknown tokens from this peer are answered WITHOUT a eri-brain-api call; cached grants keep working
        log.warning("auth: too many invalid tokens from %s, refused without verification", peer)
        raise ApiError(429, "auth.throttled", "too many invalid tokens, try again in a minute")
    try:
        r = await http.client().post(f"{settings().mem0_api}/v1/mcp-tokens/verify",
                                     json={"token_hash": h}, timeout=5)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError):
        # Fail-closed: a eri-brain-api failure must not let a revoked token
        # through. It is not cached: the next attempt retries.
        raise ApiError(503, "auth.unavailable", "token verification unavailable")
    if not data.get("valid"):
        _deny(h, now, peer)
        raise ApiError(401, "auth.invalid", "token invalid, expired or revoked")
    if data.get("project_id") or data.get("capabilities") is not None:
        # SPEC §65: a token narrowed to one project / some capabilities is for
        # an agent's MCP client; brain-assist's routes would not honour the
        # narrowing (its own agent gateway does, Phase 2 PR 7), so: refused.
        _deny(h, now)
        raise ApiError(403, "auth.narrowed_token", "this token is restricted to an agent's MCP tools")
    declared = (data.get("user_scope") or "").strip().lower()
    allowed = [s.strip().lower() for s in (data.get("allowed_scopes") or []) if s and s.strip()]
    if not allowed and declared == "all":
        allowed = ["all"]
    if not allowed:      # never the declared scope: a deactivated person's verdict has none (audit 2026-12, H1)
        _deny(h, now)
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


def _store(h: str, p: Principal, exp: float) -> None:
    """A grant: bounded LRU, never wiped wholesale (the oldest entry goes, the rest stay valid)."""
    _cache[h] = (exp, p)
    _cache.move_to_end(h)
    while len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)
    _good_seen[h] = exp
    _good_seen.move_to_end(h)
    while len(_good_seen) > GOOD_SEEN_MAX:
        _good_seen.popitem(last=False)


def _deny(h: str, now: float, peer: str = "") -> None:
    """A denial: own small table (a flood evicts only other denials), counted per peer when `peer` is given."""
    _cache.pop(h, None)
    _neg_cache[h] = now + NEG_TTL
    _neg_cache.move_to_end(h)
    while len(_neg_cache) > NEG_CACHE_MAX:
        _neg_cache.popitem(last=False)
    if peer:
        _fail_window.note(peer, now)


def reset_cache() -> None:
    _cache.clear()
    _neg_cache.clear()
    _good_seen.clear()
    _fail_window.clear()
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
# to a user through eri-brain-api's registry (`/v1/users/by-email`, service token),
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
    set_peer(request)
    p = await principal_from_headers(request.headers)
    if p is None:
        raise ApiError(401, "auth.missing", "missing or malformed bearer token (sbmcp_*)")
    from . import ratelimit
    ratelimit.check_user(p)      # SPEC §909: inside the guard, keyed on the verified person
    # Whoever words something in the assistant's voice during this request reads the person's own name for it
    # (config.assistant_name); a work-space turn speaks for the PERSON behind it.
    from . import config, spaces
    config.use_person(spaces.person(p))
    return p


def tasks_allowed(p: Principal, primary_of_install: str) -> bool:
    """The profile IS the install's primary user (or unrestricted). Used for
    the install-wide services that have one account, the owner's (the SiYuan
    wiki, `app_routes_services._wiki_scope`). Having the primary user among
    the readable scopes (a `reader` grant) is not enough: a read grant is not
    somebody else's account (audit 2026-10-11, finding 11). The name is
    historical: it guarded the single Vikunja account until 2026-10-13."""
    return bool(p.unrestricted or (primary_of_install and p.user_id == primary_of_install))
