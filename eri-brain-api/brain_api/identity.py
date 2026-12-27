# SPDX-License-Identifier: MPL-2.0
"""People and identity: user registry, connector secrets at rest, actor resolution and the access guards every route uses."""

import hashlib
import json
import os
import rest_auth
import secrets
import spaces as _spaces_api
import time
import traceback
from brain_core import connector_crypto as _cc
from fastapi import Depends, HTTPException, Request
from typing import Any, Dict, List, Optional, Tuple
from .safelog import safe_trace
from .config import DAWARICH_TOKEN, DEFAULT_USER, MONICA_TOKEN, SHARED_SCOPE, WEALTHFOLIO_URL
from .store import get_pg_conn

# ── User registry ────────────────────────────────────────────────────────────
# Identity lives in the DB, not in code: users (kind human|agent|shared),
# group membership (a "group" IS a shared user with members) and per-user
# service credentials. Seeded once from the historical hardcoded values;
# managed from the dashboard Sistema tab afterwards.

_AGENT_PERSONA = ("the home server and its AI agent — a system persona, not a person. "
                   "Its 'life' is hardware, running services, config changes, incidents "
                   "and their resolution, architectural decisions.")

def _ensure_users_tables():
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS brain_users (
                    user_id      TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    kind         TEXT NOT NULL DEFAULT 'human',
                    emails       TEXT[] NOT NULL DEFAULT '{}',
                    is_primary   BOOLEAN NOT NULL DEFAULT false,
                    persona_prompt TEXT,
                    active       BOOLEAN NOT NULL DEFAULT true,
                    created_at   TIMESTAMPTZ DEFAULT now());
                CREATE TABLE IF NOT EXISTS brain_user_groups (
                    user_id   TEXT REFERENCES brain_users(user_id) ON DELETE CASCADE,
                    shared_id TEXT REFERENCES brain_users(user_id) ON DELETE CASCADE,
                    PRIMARY KEY (user_id, shared_id));
                CREATE TABLE IF NOT EXISTS brain_user_services (
                    user_id TEXT REFERENCES brain_users(user_id) ON DELETE CASCADE,
                    service TEXT,
                    config  JSONB NOT NULL DEFAULT '{}',
                    PRIMARY KEY (user_id, service));
                -- Connettori "shared": una sola istanza per tutto il deployment
                -- (Nextcloud, Paperless…), quindi la configurazione non appartiene
                -- a nessun utente e non può stare in brain_user_services.
                CREATE TABLE IF NOT EXISTS brain_service_config (
                    service TEXT PRIMARY KEY,
                    config  JSONB NOT NULL DEFAULT '{}',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
                ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT false;
                -- Proprietario di una scope agente (kind='agent'): la persona
                -- che fa girare quegli agenti. Lo legge brain_core.scopes.
                -- ownership; stessa colonna di migrations/0005_agent_owner.sql.
                ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS owner_id TEXT
                    REFERENCES brain_users(user_id) ON DELETE SET NULL;
                -- Nome che la persona da' al proprio assistente (NULL = quello
                -- dell'istanza); stessa colonna di migrations/0042_user_assistant_name.sql.
                ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS assistant_name TEXT;
                -- Impostazioni di impianto che non appartengono a un
                -- connettore ne' a un utente: l'orario dell'ingest e' la prima.
                -- Tabella separata da brain_service_config di proposito: quella
                -- e' indicizzata per `service` e i suoi endpoint validano contro
                -- il catalogo dei connettori, quindi una chiave che non e' un
                -- connettore darebbe 404. Sono due cose diverse, e mescolarle
                -- avrebbe fatto passare l'orario per un servizio esterno.
                CREATE TABLE IF NOT EXISTS brain_settings (
                    key        TEXT PRIMARY KEY,
                    value      JSONB NOT NULL DEFAULT '{}',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
                CREATE TABLE IF NOT EXISTS siyuan_notebook_owners (
                    notebook_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL REFERENCES brain_users(user_id),
                    distill_to_memory BOOLEAN NOT NULL DEFAULT false,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
            """)
            # One-time backfill: on a pre-existing installation the primary user
            # is the one who has always administered, so they become admin. Without
            # this nobody would be, and the dashboard would be unusable
            # behind authentication.
            cur.execute("UPDATE brain_users SET is_admin=true "
                        "WHERE is_primary AND NOT is_admin "
                        "AND NOT EXISTS (SELECT 1 FROM brain_users WHERE is_admin)")
            cur.execute("SELECT count(*) FROM brain_users")
            if cur.fetchone()[0] == 0:
                # The seed of a new installation: one administrator, one shared
                # scope, one agent. Who they are is set by the environment, not
                # the source — two real people with their emails used to be here,
                # which made the project unusable for anyone else.
                # Other users are created from the dashboard.
                owner = _lc(os.getenv("BRAIN_PRIMARY_USER", "owner"))
                owner_name = os.getenv("BRAIN_PRIMARY_NAME", "") or owner.title()
                owner_mail = [e.strip() for e in
                              os.getenv("BRAIN_PRIMARY_EMAIL", "").split(",") if e.strip()]
                shared = _lc(SHARED_SCOPE)
                agent = _lc(os.getenv("BRAIN_AGENT_USER", "assistant"))
                agent_name = os.getenv("BRAIN_AGENT_NAME", "") or agent.title()
                seed_users = [
                    (owner, owner_name, "human", owner_mail, True, None),
                    (shared, "Shared scope", "shared", [], False, None),
                    (agent, agent_name, "agent", [], False, _AGENT_PERSONA),
                ]
                for u in seed_users:
                    # The primary user is born an administrator: on a new installation
                    # someone must be able to create the others.
                    cur.execute("INSERT INTO brain_users(user_id,display_name,kind,emails,is_primary,persona_prompt,is_admin) "
                                "VALUES(%s,%s,%s,%s,%s,%s,%s)", (*u, u[4]))
                for uid in (owner, agent):
                    cur.execute("INSERT INTO brain_user_groups VALUES(%s,%s)", (uid, shared))
                seed_services = []
                if MONICA_TOKEN:
                    seed_services.append((owner, "monica", {"token": MONICA_TOKEN}))
                if DAWARICH_TOKEN:
                    seed_services.append((owner, "dawarich", {"token": DAWARICH_TOKEN}))
                _wf = _wealthfolio_password_seed()
                if _wf and WEALTHFOLIO_URL:
                    seed_services.append((owner, "wealthfolio", {"password": _wf, "url": WEALTHFOLIO_URL}))
                _push_url = os.getenv("ERI_PUSH_URL", "") or os.getenv("HERMES_PUSH_URL", "")
                if _push_url:
                    seed_services.append((owner, "hermes-push", {"url": _push_url}))
                for uid, svc, cfg in seed_services:
                    cur.execute("INSERT INTO brain_user_services VALUES(%s,%s,%s)",
                                (uid, svc, json.dumps(_seal_row(uid, svc, cfg, strict=False))))
                print(f"user registry seeded: {len(seed_users)} users, {len(seed_services)} service creds")
    finally:
        conn.close()

def _wealthfolio_password_seed() -> str:
    pw = os.getenv("WEALTHFOLIO_PASSWORD", "")
    if not pw:
        try:
            with open(os.getenv("WEALTHFOLIO_PASSWORD_FILE", "/data/kuzu/.wealthfolio-password")) as f:
                pw = f.read().strip()
        except OSError:
            pw = ""
    return pw

_REG_CACHE: Dict[str, Any] = {"exp": 0.0, "users": {}, "groups": {}, "services": {},
                              "shared": {}, "grants": [], "primary": DEFAULT_USER,
                              "locked": {}, "shared_locked": {}}

# ── Connector secrets at rest ────────────────────────────────────────────────
# In the database the secret fields (tokens, passwords, API keys) are encrypted,
# bound to (user, row, field): see brain_core/connector_crypto.py. In
# memory, inside registry(), they are in clear: everything else in the server
# reads them as before. A value that cannot be decrypted (wrong or missing key)
# is REMOVED from the view — never passed to a consumer as a password — and the
# row ends up in `locked`, so a write does not wipe it by accident.
_CC_WARNED = {"plain": False}

def _keyring():
    """Keyring configured, None if none; raises on a broken configuration."""
    return _cc.load_keyring()

def _seal_row(owner: str, row_key: str, cfg: Dict[str, Any], strict: bool = True) -> Dict[str, Any]:
    """The config to WRITE: secret fields encrypted. Without any key configured
    (and not in `required` mode) it stays in clear, as before the feature; with
    a key configured but unusable the write is refused (503), never silently
    downgraded to plaintext. `strict=False` (startup seed) logs instead."""
    if not cfg:
        return cfg
    try:
        ring = _keyring()
    except _cc.ConnectorCryptoError as e:
        if not strict:
            print(f"connector-crypto: seed stored without encryption: {e}")
            return cfg
        raise HTTPException(503, "connector encryption key unavailable",
                            headers={"X-Error-Code": "connector.key_unavailable"})
    if ring is None:
        if _cc.mode() == "required" and _cc.plaintext_secret_fields(row_key, cfg):
            if not strict:
                return cfg
            raise HTTPException(503, "connector encryption required but no key configured",
                                headers={"X-Error-Code": "connector.key_unavailable"})
        if not _CC_WARNED["plain"] and _cc.plaintext_secret_fields(row_key, cfg):
            _CC_WARNED["plain"] = True
            print("connector-crypto: WARNING no CONNECTOR_KEY_FILE, connector secrets stored in clear")
        return cfg
    return _cc.seal_config(owner, row_key, cfg, ring)

def _open_rows(rows, owner_of) -> Tuple[Dict[Any, Dict[str, Any]], Dict[Any, List[str]]]:
    try:
        ring = _keyring()
    except _cc.ConnectorCryptoError:
        ring = None                  # every sealed value ends up in `locked`
    plain, locked = {}, {}
    for idx, key, cfg in rows:
        cfg, bad = _cc.open_config(owner_of(idx), key, cfg or {}, ring)
        plain[idx] = cfg
        if bad:
            locked[idx] = bad
    return plain, locked

def _refuse_if_locked(idxs, shared: bool = False) -> None:
    """409 when a merge-write would rewrite a row whose secrets cannot be
    decrypted now: the dropped fields would be lost for good. Fix the key, or
    unlink the connector and configure it again."""
    reg = _REG_CACHE.get("shared_locked" if shared else "locked") or {}
    hit = [i for i in idxs if i in reg]
    if hit:
        raise HTTPException(409, "stored connector secrets cannot be decrypted with the current key",
                            headers={"X-Error-Code": "connector.secret_locked"})

import spaces as _spaces_store_mod  # noqa: E402
_space_store = _spaces_store_mod.PgSpaceStore(get_pg_conn)

from brain_core.assistant_name import clean_assistant_name as _clean_aname  # noqa: E402

def registry(force: bool = False) -> Dict[str, Any]:
    """Cached (60s) view of the user registry."""
    if not force and time.time() < _REG_CACHE["exp"]:
        return _REG_CACHE
    try:
        conn = get_pg_conn()
        with conn.cursor() as cur:
            try:
                cur.execute("SELECT user_id, display_name, kind, emails, is_primary, persona_prompt, "
                            "active, is_admin, owner_id FROM brain_users")
                rows = cur.fetchall()
            except Exception:
                conn.rollback()      # owner_id column not created yet
                cur.execute("SELECT user_id, display_name, kind, emails, is_primary, persona_prompt, "
                            "active, is_admin, NULL FROM brain_users")
                rows = cur.fetchall()
            users = {r[0]: {"user_id": r[0], "display_name": r[1], "kind": r[2],
                            "emails": r[3] or [], "is_primary": r[4],
                            "persona_prompt": r[5], "active": r[6],
                            "is_admin": r[7],
                            # 8 columns = a reader that does not know owner_id
                            # (test doubles, old drivers): no owner.
                            "owner_id": r[8] if len(r) > 8 else None} for r in rows}
            cur.execute("SELECT user_id, shared_id FROM brain_user_groups")
            groups: Dict[str, list] = {}
            for uid, sid in cur.fetchall():
                groups.setdefault(uid, []).append(sid)
            # Grants replace brain_user_groups as the source of truth for
            # visibility. The old table is still read for the "groups" shown in the
            # UI and as a rollback safety net until it is removed.
            try:
                cur.execute("SELECT subject, object, mode, granted_by "
                            "FROM brain_scope_grants ORDER BY subject, mode, object")
                grants = [tuple(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()      # table not migrated yet: fall back to groups
                grants = [(u, g, "member", "legacy") for u, gs in groups.items() for g in gs]
            cur.execute("SELECT user_id, service, config FROM brain_user_services")
            services, locked = _open_rows((((r[0], r[1]), r[1], r[2]) for r in cur.fetchall()),
                                          lambda idx: idx[0])
            cur.execute("SELECT service, config FROM brain_service_config")
            shared, shared_locked = _open_rows(((r[0], r[0], r[1]) for r in cur.fetchall()),
                                               lambda idx: _cc.SHARED_OWNER)
            _REG_CACHE["grants"] = grants
            _REG_CACHE["locked"] = locked
            _REG_CACHE["shared_locked"] = shared_locked
            # account_type (0006): read separately, so a database without the
            # column (schema rollback) gives 'member' to everyone as before.
            try:
                cur.execute("SELECT user_id, account_type FROM brain_users")
                for uid, atype in cur.fetchall():
                    if uid in users:
                        users[uid]["account_type"] = atype or "member"
            except Exception:
                conn.rollback()
            # assistant_name (0042): same, a database without the column gives nobody a name of their own. Read through
            # the validator, so a value written by hand never reaches a prompt or a screen unchecked.
            try:
                cur.execute("SELECT user_id, assistant_name FROM brain_users")
                for uid, aname in cur.fetchall():
                    if uid in users:
                        users[uid]["assistant_name"] = _clean_aname(aname) if aname else None
            except Exception:
                conn.rollback()
        conn.close()
        # Spaces and memberships (SPEC §49): snapshot for whoever resolves the
        # active space. Missing tables = no spaces, nothing else changes.
        try:
            _REG_CACHE.update(_space_store.snapshot())
        except Exception:
            _REG_CACHE.update(_spaces_api.sp.EMPTY_SNAPSHOT)
        primary = next((u for u, d in users.items() if d["is_primary"] and d["active"]), None) \
            or next((u for u, d in users.items() if d["kind"] == "human" and d["active"]), DEFAULT_USER)
        _REG_CACHE.update({"exp": time.time() + 60, "users": users, "groups": groups,
                           "services": services, "shared": shared, "primary": primary})
    except Exception:
        print(safe_trace())  # keep stale cache on DB hiccup
    return _REG_CACHE

# ── Unified authorization ────────────────────────────────────────────────────
# A single resolver for the four ways of authenticating (OIDC identity, admin
# token, MCP token, service token). Before, every endpoint redid the reasoning
# on its own: 19 places, which is how a silently permissive endpoint is born.
# Now they just declare what they need.
from brain_core.auth import deps as auth_deps
from brain_core.auth.actor import AuthConfig
from brain_core.auth.deps import require_actor as any_actor

_MCP_VERDICTS: Dict[str, tuple] = {}

def _verify_mcp_local(token: str):
    """Verify an MCP token without leaving the process: eri-brain-api is already the
    service that owns the table, calling itself over HTTP would just be an
    extra hop. Names resolve at runtime, when they are defined.

    Verdict cached 60 s per hash, like rest_auth: now every route with
    `user_id` resolves the actor (norm_user), and the service token is an MCP
    token — without a cache it would be an UPDATE on mcp_tokens for every request.
    A revoked token stops working within a minute, as before."""
    from .tokens import TokenVerifyRequest, verify_mcp_token  # lazy: tokens is loaded after this module
    h = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    hit = _MCP_VERDICTS.get(h)
    if hit and hit[0] > now:
        return hit[1]
    verdict = verify_mcp_token(TokenVerifyRequest(token_hash=h))
    if len(_MCP_VERDICTS) > 1000:
        _MCP_VERDICTS.clear()
    _MCP_VERDICTS[h] = (now + 60, verdict)
    return verdict

def _verify_imp(token: str, admin: str):
    from .impersonation import verify   # lazy: loaded after this module
    return verify(token, admin)

auth_deps.configure(registry, AuthConfig.from_env(), _verify_mcp_local, _verify_imp)

def _actor():
    """The authenticated Actor of the current request (403 outside one)."""
    return auth_deps.current_actor()

def _lc(user_id: str) -> str:
    """Pure normalisation, NO authorisation: only for internal helpers whose
    argument was already authorised by the route (or for startup code)."""
    return (user_id or "").strip().lower()

def _clamp_users(users: List[str]) -> List[str]:
    """Drop the scopes the caller may not read (fan-out lists such as
    merge_scopes(): a token scoped to one person must not reach 'family'
    just because that person belongs to it)."""
    act = _actor()
    # `deny` wins even over the administrator: the scopes of inactive work
    # spaces do not enter any fan-out (SPEC §50).
    return [u for u in users if (act.is_admin and u not in act.deny) or act.allows(u)]

def clamp_in_request(users: List[str]) -> List[str]:
    """`_clamp_users` for code that runs both inside a request and from an internal job (the nightly graph refresh, the
    overview warm-up). A request is narrowed to what its caller may read; with no request (the job was started by this
    service, for a user it already authorised) the list is returned as it was. Never use it where the caller is a person."""
    try:
        _actor()
    except HTTPException:
        return users
    return _clamp_users(users)

def require_owner():
    """Gate for the single-account integrations of the deployment owner
    (SiYuan knowledge, projects, transformations, ingest overview).

    They run on ONE set of credentials — the primary user's — so there is no
    per-user filter to apply: a caller either acts for the owner or gets 403.
    Passes: administrators, unrestricted service credentials (scope 'all'),
    and any credential that may WRITE the owner's scope. A `reader` grant on
    the owner reads memories and documents (the RAG), not the owner's live
    integrations (SiYuan, projects, transformations): README «Access to a
    person's services is not a grant at all»."""
    act = _actor()
    if act.space is not None:
        # The owner's personal integrations: never inside a work space,
        # not even for the owner themself (SPEC §50).
        raise HTTPException(403, "personal integrations are not available in a work space",
                            headers={"X-Error-Code": "space.personal_only"})
    owner = default_user()
    if act.is_admin or act.unrestricted or act.is_self(owner) or act.can_write(owner):
        return act
    raise HTTPException(403, "this integration belongs to the deployment owner",
                        headers={"X-Error-Code": "auth.owner_only"})

# The service tokens allowed on /v1/internal/*: by name (mcp_tokens.name),
# plus the value of this process's BRAIN_REST_TOKEN. Any token with
# scope 'all' is NOT enough: those routes return credentials in clear.
_SERVICE_TOKEN_NAMES = {n.strip().lower() for n in
                        (os.getenv("BRAIN_SERVICE_TOKEN_NAMES") or "internal-services").split(",")
                        if n.strip()}

ASSIST_TOKEN_NAME = "internal-assist"


def is_assist_credential(request, act) -> bool:
    """Is this request made with the assistant's own credential (the token row named `internal-assist`, unbound, scope `all`,
    registered from BRAIN_REST_TOKEN_ASSIST)? The one non-person caller that may read or edit sensitive CRM notes. Resolved by
    the name of the verified row, like the service tokens above; any doubt is False."""
    from brain_core.auth.actor import VIA_MCP_TOKEN
    from brain_core.auth.headers import bearer as _bearer
    if request is None or getattr(act, "via", "") != VIA_MCP_TOKEN or not getattr(act, "unrestricted", False) \
            or getattr(act, "bound_space", ""):
        return False
    try:
        name = (_verify_mcp_local(_bearer(request.headers)) or {}).get("name") or ""
    except Exception:  # noqa: BLE001 - a verification failure is not a grant
        return False
    return name.strip().lower() == ASSIST_TOKEN_NAME


def require_service(request: Request, act = Depends(any_actor)):
    """Dependency: only a service credential (container to container).

    Never an identity (OIDC), never the admin token (a person at a browser),
    never a personal MCP token even when its scope is 'all'."""
    from brain_core.auth.actor import VIA_MCP_TOKEN, VIA_SERVICE_TOKEN
    from brain_core.auth.headers import bearer as _bearer
    if act.via == VIA_SERVICE_TOKEN:
        return act
    if act.via == VIA_MCP_TOKEN and act.unrestricted:
        tok = _bearer(request.headers)
        rest = os.getenv("BRAIN_REST_TOKEN", "")
        if rest and tok and secrets.compare_digest(tok.encode(), rest.encode()):
            return act
        try:
            name = (_verify_mcp_local(tok) or {}).get("name") or ""
        except Exception:
            name = ""
        if name.strip().lower() in _SERVICE_TOKEN_NAMES:
            return act
    raise HTTPException(403, "service credential required",
                        headers={"X-Error-Code": "auth.service_only"})



def _guard_memory(act, mem: Dict[str, Any], write: bool = False):
    """A memory can be touched only if its owner is within the caller's scope.
    These endpoints operate on bare UUIDs: without this check anyone holding
    a valid token, whatever its scope, could read or delete someone
    else's memory by knowing its id."""
    owner = (mem or {}).get("user_id") or ((mem or {}).get("metadata") or {}).get("user_id")
    from . import agent_notes as _agent_notes
    if _agent_notes.memory_is_note(mem):
        # SPEC §422: an agent's scratchpad row is not reachable by id from a general route (get, patch,
        # delete, history, review): the notes service is its only door
        raise HTTPException(404, "memory not found")
    if not owner:
        # Fail closed: a row without an owner cannot be checked against the
        # caller's scope, so only an administrator or an unrestricted service
        # credential (who could read every owner anyway) may touch it.
        if not (act.is_admin or act.unrestricted):
            raise HTTPException(403, "memory has no owner")
    else:
        o = str(owner).strip().lower()
        act.ensure_scope(o)
        if act.space is not None and not _spaces_api.sp.project_visible(mem, act.space):
            # Member limited to selected projects: a memory outside their
            # projects does not exist, for them (SPEC §51).
            raise HTTPException(404, "memory not found")
        if write:       # modify/delete: requires write access, not read
            act.ensure_write(o)

def _guard_scope(act, user_id: str) -> str:
    """Can the caller touch the data of `user_id`?

    For *data* (memories, contacts, location, graph) the rule is not
    self-or-admin but scope: a shared scope like 'family' is legitimate,
    because that data really belongs to several people. It is for endpoints
    that receive the user in the request body, where a dependency cannot
    read it."""
    uid = norm_user(user_id)
    act.ensure_scope(uid)
    return uid

def _guard_service(act, user_id: str) -> str:
    """Can the caller use `user_id`'s PERSONAL external services (CRM, calendar,
    finance, health, GPS location, live wiki)?

    The rule is the one the task store already follows (`_may_see_tasks`): the
    person, a shared group they belong to, the agents they own, administrators and
    service credentials, i.e. `Actor.can_write`. A `reader` grant opens
    memories and documents (the indexed copy); it never opens the live service
    behind them, because those credentials are the grantor's own and the
    services keep their own access control (README, «Isolation is the default»)."""
    uid = norm_user(user_id)
    if act.can_write(uid):
        return uid
    if act.allows(uid):
        raise HTTPException(403, f"a reader grant on '{uid}' does not include their personal services",
                            headers={"X-Error-Code": "scope.services_not_shared"})
    raise HTTPException(403, f"not authorised for user '{uid}'")

def require_service_user(user_id: str = "") -> str:
    """`_guard_service` for the current request's actor (empty user_id = the caller)."""
    return _guard_service(_actor(), user_id)

def _actor_dict(act) -> Dict[str, Any]:
    """Shape of the actor on the wire, identical to what the UI read before
    authorization moved to dependencies."""
    d = {"user_id": act.user_id, "is_admin": act.is_admin,
         "via": act.via, "email": act.email}
    if act.space is not None:       # additive: personal requests unchanged
        d["space"] = act.space.as_dict()
    if getattr(act, "impersonator", ""):    # additive: only inside a «configura come» session
        d["impersonator"] = act.impersonator
    return d

def _token_scopes(part: str) -> List[str]:
    """Scope expansion for an MCP token: **grants only, never the
    administrator shortcut**.

    `ScopeResolver.scopes_of()` gives the administrator the union of all
    active scopes, which is right for a human session: whoever can rewrite the
    registry could grant themselves every grant anyway. But a token scoped to
    a person represents that person's *data*, not their *powers*:
    applying the shortcut there would give every MCP client of an administrator the data
    of all other users, i.e. the opposite of scoping.

    AI agents come from the 'reader' grants, one per person — no longer from
    group co-membership, which made them visible to all members or to
    none.
    """
    # brain_core.scopes.ownership: self, groups they are a member of, agent scopes
    # they own, 'reader' grants. An agent scope sees only itself.
    return _scope_resolver.readable_of(part)

def _token_writable(part: str) -> List[str]:
    """Where a token scoped to `part` can WRITE: self, the groups they are a
    member of, the agent scopes they own — never a 'reader' grant."""
    return _scope_resolver.writable_of(part)

def default_user() -> str:
    return registry()["primary"]

def _memberships(uid: str) -> List[str]:
    """Shared groups of `uid`: the `member` grants first, then the legacy
    brain_user_groups. /v1/me used to read only the latter while issuing a
    token checked only the former: the dashboard then built app tokens
    without the family group (2026-10-08)."""
    return _scope_resolver.memberships(uid)

def known_users() -> set:
    """Active registry rows a request may name as `user_id` or token scope.

    Work scopes and their agent scopes stay out (SPEC §49): they are reached
    only through space membership, never by naming them."""
    reg = registry()
    return {u for u, d in reg["users"].items()
            if d["active"] and not _own.is_space_scope(reg, u)}

# The visibility resolver lives in brain_core: a single implementation
# for all services, with its own tests. It reads brain_scope_grants, where
# 'member' is membership in a shared group and 'reader' is the explicit
# grant — the latter is what makes it possible to make an AI agent visible to
# one person and not to another, which was impossible with groups alone.
from brain_core.scopes.resolver import ScopeResolver

_scope_resolver = ScopeResolver(registry, lambda: registry().get("grants") or [])

def merge_scopes(user: str) -> List[str]:
    """[user] + the scopes that user can read (query fan-out)."""
    return _scope_resolver.merge_scopes(user)

from brain_core.scopes import ownership as _own  # noqa: E402

def _refresh_registry() -> None:
    """Reload registry and resolver after a write to the registry."""
    registry(force=True)
    _scope_resolver.invalidate()

def service_config(user: str, service: str) -> Dict[str, Any]:
    return registry()["services"].get(((user or "").strip().lower(), service), {})

def norm_user(user_id: str, *, project_filtered: bool = False) -> str:
    """Authorise and normalise a user_id coming from a request.

    Lowercase; empty resolves to the CALLER (the authenticated actor), never
    to a hard-coded person. The result must be inside the actor's data scope
    (administrators pass, see Actor.ensure_scope) AND inside the bearer's
    scope (rest_auth): the dashboard sends the service token ('all') for every
    signed-in person, so the token alone proves nothing about who is asking.
    Fail-closed outside of a request."""
    act = _actor()
    # Without user_id: the person, or — in a work space — the space's
    # scope (Actor.data_user, SPEC §50).
    u = _lc(user_id) or act.data_user
    if act.space is not None and act.space.project_filter is not None and not project_filtered:
        # Members limited to selected projects (SPEC §51): only routes that filter
        # by project (`project_filtered=True` + _project_visible) serve them;
        # all the others stay closed (fail-closed).
        raise HTTPException(403, "project-scoped members cannot use this route",
                            headers={"X-Error-Code": "space.project_scoped"})
    act.ensure_scope(u)
    # With an MCP token the actor IS the bearer, already expanded here inside
    # verify_mcp_token (groups, owned agent scopes, 'reader' grants): the raw
    # rest_auth check on the user_scope parts alone would deny precisely that
    # expansion. It remains for all other cases, where the bearer
    # (the dashboard's service token) and the identity are two different things.
    if act.via != "mcp-token" and not rest_auth.allowed_user(u):
        raise HTTPException(403, "token is not authorized for this user")
    return u

def _project_visible(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows a project-scoped member may see: tagged with an invited project
    (spaces.project_visible). Everyone else: unchanged."""
    act = _actor()
    if act.space is None or act.space.project_filter is None:
        return rows
    return [r for r in rows if _spaces_api.sp.project_visible(r, act.space)]

def _require_project_tag(project: Optional[str]) -> None:
    """A project-scoped member writes only into one of their projects."""
    act = _actor()
    if act.space is None or act.space.project_filter is None:
        return
    if not project or project.strip().lower() not in (act.space.project_slugs or ()):
        raise HTTPException(403, "tag the memory with one of your projects",
                            headers={"X-Error-Code": "space.project_required"})

def require_known_user(user_id: str, *, project_filtered: bool = False) -> str:
    """Write paths only accept registered users (no more typo-scopes)."""
    u = norm_user(user_id, project_filtered=project_filtered)
    act = _actor()
    in_space = act.space is not None and u in (act.write_scopes or [])
    if u not in known_users() and not in_space:
        raise HTTPException(422, f"unknown user_id '{u}' — create it in the registry first (/v1/users/)")
    return u

def require_writable_user(user_id: str, *, project_filtered: bool = False) -> str:
    """Like require_known_user, and the caller must be allowed to WRITE there.

    Reading and writing are not the same grant: a 'reader' grant (for
    example on another person's agent memories) allows reading only.
    Writing belongs to whoever owns the data — oneself, the groups one is a
    member of, the agent scopes one owns — plus administrators and
    services (Actor.can_write)."""
    u = require_known_user(user_id, project_filtered=project_filtered)
    _actor().ensure_write(u)
    return u

try:
    _ensure_users_tables()
except Exception as _e:
    print(f"user registry init failed (will retry on first request): {_e}")

def _connector_crypto_startup():
    """CONNECTOR_ENCRYPTION=required: refuse to start with secrets in clear,
    without a usable key, or with ciphertexts the key cannot open. `warn`
    (default) only logs. A database hiccup is never fatal here."""
    try:
        conn = get_pg_conn()
    except Exception as e:
        print(f"connector-crypto: startup check skipped (database: {type(e).__name__})")
        return
    try:
        _cc.startup_check(conn)
    except _cc.ConnectorCryptoError:
        raise
    except Exception as e:
        print(f"connector-crypto: startup check failed ({type(e).__name__}), continuing")
    finally:
        try: conn.close()
        except Exception: pass

_connector_crypto_startup()
