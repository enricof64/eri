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
            # Backfill una tantum: su un'installazione preesistente l'utente
            # primario è chi ha sempre amministrato, quindi diventa admin. Senza
            # questo nessuno lo sarebbe e la dashboard resterebbe inutilizzabile
            # dietro autenticazione.
            cur.execute("UPDATE brain_users SET is_admin=true "
                        "WHERE is_primary AND NOT is_admin "
                        "AND NOT EXISTS (SELECT 1 FROM brain_users WHERE is_admin)")
            cur.execute("SELECT count(*) FROM brain_users")
            if cur.fetchone()[0] == 0:
                # Il seed di un'installazione nuova: un amministratore, uno
                # scope condiviso, un agente. Chi sono lo dice l'ambiente, non
                # il sorgente — qui c'erano due persone reali con le loro email,
                # il che rendeva il progetto inservibile a chiunque altro.
                # Gli altri utenti si creano dalla dashboard.
                owner = _lc(os.getenv("BRAIN_PRIMARY_USER", "owner"))
                owner_name = os.getenv("BRAIN_PRIMARY_NAME", "") or owner.title()
                owner_mail = [e.strip() for e in
                              os.getenv("BRAIN_PRIMARY_EMAIL", "").split(",") if e.strip()]
                shared = _lc(SHARED_SCOPE)
                agent = _lc(os.getenv("BRAIN_AGENT_USER", "assistant"))
                agent_name = os.getenv("BRAIN_AGENT_NAME", "") or agent.title()
                seed_users = [
                    (owner, owner_name, "human", owner_mail, True, None),
                    (shared, "Shared household scope", "shared", [], False, None),
                    (agent, agent_name, "agent", [], False, _AGENT_PERSONA),
                ]
                for u in seed_users:
                    # Il primario nasce amministratore: su un'installazione nuova
                    # dev'esserci qualcuno che può creare gli altri.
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
                if _wf:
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

# ── Segreti dei connettori a riposo ─────────────────────────────────────────
# Nel database i campi segreti (token, password, chiavi API) sono cifrati,
# legati a (utente, riga, campo): vedi brain_core/connector_crypto.py. In
# memoria, dentro registry(), sono in chiaro: tutto il resto del server li
# legge come prima. Un valore che non si decifra (chiave sbagliata o assente)
# viene TOLTO dalla vista — mai passato a un consumatore come password — e la
# riga finisce in `locked`, così una scrittura non lo cancella senza volerlo.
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
                conn.rollback()      # colonna owner_id non ancora creata
                cur.execute("SELECT user_id, display_name, kind, emails, is_primary, persona_prompt, "
                            "active, is_admin, NULL FROM brain_users")
                rows = cur.fetchall()
            users = {r[0]: {"user_id": r[0], "display_name": r[1], "kind": r[2],
                            "emails": r[3] or [], "is_primary": r[4],
                            "persona_prompt": r[5], "active": r[6],
                            "is_admin": r[7],
                            # 8 colonne = lettore che non conosce owner_id
                            # (doppi di test, driver vecchi): nessun proprietario.
                            "owner_id": r[8] if len(r) > 8 else None} for r in rows}
            cur.execute("SELECT user_id, shared_id FROM brain_user_groups")
            groups: Dict[str, list] = {}
            for uid, sid in cur.fetchall():
                groups.setdefault(uid, []).append(sid)
            # I grant sostituiscono brain_user_groups come fonte di verità sulla
            # visibilità. La vecchia tabella resta letta per i "gruppi" mostrati
            # nella UI e come rete di rollback finché non si toglie di mezzo.
            try:
                cur.execute("SELECT subject, object, mode, granted_by "
                            "FROM brain_scope_grants ORDER BY subject, mode, object")
                grants = [tuple(r) for r in cur.fetchall()]
            except Exception:
                conn.rollback()      # tabella non ancora migrata: si ripiega sui gruppi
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
            # account_type (0006): letta a parte, così un database senza la
            # colonna (rollback dello schema) dà 'member' a tutti come prima.
            try:
                cur.execute("SELECT user_id, account_type FROM brain_users")
                for uid, atype in cur.fetchall():
                    if uid in users:
                        users[uid]["account_type"] = atype or "member"
            except Exception:
                conn.rollback()
        conn.close()
        # Spazi e appartenenze (SPEC §49): fotografia per chi risolve lo
        # spazio attivo. Tabelle assenti = nessuno spazio, nient'altro cambia.
        try:
            _REG_CACHE.update(_space_store.snapshot())
        except Exception:
            _REG_CACHE.update(_spaces_api.sp.EMPTY_SNAPSHOT)
        primary = next((u for u, d in users.items() if d["is_primary"] and d["active"]), None) \
            or next((u for u, d in users.items() if d["kind"] == "human" and d["active"]), DEFAULT_USER)
        _REG_CACHE.update({"exp": time.time() + 60, "users": users, "groups": groups,
                           "services": services, "shared": shared, "primary": primary})
    except Exception:
        print(traceback.format_exc())  # keep stale cache on DB hiccup
    return _REG_CACHE

# ── Autorizzazione unificata ────────────────────────────────────────────────
# Un solo risolutore per i quattro modi di autenticarsi (identità OIDC, token di
# amministrazione, token MCP, token di servizio). Prima ogni endpoint rifaceva
# il ragionamento per conto proprio: 19 punti, ed è così che nasce un endpoint
# silenziosamente permissivo. Ora dichiarano cosa serve e basta.
from brain_core.auth import deps as auth_deps
from brain_core.auth.actor import AuthConfig
from brain_core.auth.deps import require_actor as any_actor

_MCP_VERDICTS: Dict[str, tuple] = {}

def _verify_mcp_local(token: str):
    """Verifica di un token MCP senza uscire dal processo: mem0-api è già il
    servizio che possiede la tabella, chiamare via HTTP se stesso sarebbe solo
    un giro in più. I nomi risolvono a runtime, quando sono definiti.

    Verdetto in cache 60 s per hash, come rest_auth: ora ogni rotta con
    `user_id` risolve l'attore (norm_user), e il token di servizio è un token
    MCP — senza cache sarebbe una UPDATE su mcp_tokens per ogni richiesta.
    Un token revocato smette di funzionare entro un minuto, come già prima."""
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
    # `deny` vince anche sull'amministratore: le scope degli spazi di lavoro
    # non attivi non entrano in nessun fan-out (SPEC §50).
    return [u for u in users if (act.is_admin and u not in act.deny) or act.allows(u)]

def require_owner():
    """Gate for the single-account integrations of the deployment owner
    (SiYuan knowledge, projects, transformations, ingest overview).

    They run on ONE set of credentials — the primary user's — so there is no
    per-user filter to apply: a caller either acts for the owner or gets 403.
    Passes: administrators, unrestricted service credentials (scope 'all'),
    and any credential whose scope contains the owner."""
    act = _actor()
    if act.space is not None:
        # Integrazioni personali del proprietario: mai dentro uno spazio di
        # lavoro, nemmeno per il proprietario stesso (SPEC §50).
        raise HTTPException(403, "personal integrations are not available in a work space",
                            headers={"X-Error-Code": "space.personal_only"})
    owner = default_user()
    if act.is_admin or act.unrestricted or act.is_self(owner) or owner in act.scopes:
        return act
    raise HTTPException(403, "this integration belongs to the deployment owner",
                        headers={"X-Error-Code": "auth.owner_only"})

def _owns_integrations(user: str) -> bool:
    """Is `user` the owner of the single-account integrations?"""
    return _lc(user) == default_user()

# I token di servizio ammessi su /v1/internal/*: per nome (mcp_tokens.name),
# oltre al valore di BRAIN_REST_TOKEN di questo processo. Un qualunque token
# con scope 'all' NON basta: quelle rotte restituiscono credenziali in chiaro.
_SERVICE_TOKEN_NAMES = {n.strip().lower() for n in
                        (os.getenv("BRAIN_SERVICE_TOKEN_NAMES") or "internal-services").split(",")
                        if n.strip()}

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
        if rest and tok and secrets.compare_digest(tok, rest):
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
    """Una memoria si tocca solo se il suo proprietario è nello scope di chi
    chiama. Questi endpoint operano per UUID puro: senza questo controllo
    chiunque possieda un token valido, qualunque ne sia lo scope, potrebbe
    leggere o cancellare la memoria di un altro conoscendone l'id."""
    owner = (mem or {}).get("user_id") or ((mem or {}).get("metadata") or {}).get("user_id")
    from . import agent_notes as _agent_notes
    if _agent_notes.memory_is_note(mem):
        # SPEC §422: an agent's scratchpad row is not reachable by id from a general route (get, patch,
        # delete, history, review): the notes service is its only door
        raise HTTPException(404, "memory not found")
    if owner:
        o = str(owner).strip().lower()
        act.ensure_scope(o)
        if act.space is not None and not _spaces_api.sp.project_visible(mem, act.space):
            # Membro a progetti selezionati: una memoria fuori dai suoi
            # progetti non esiste, per lui (SPEC §51).
            raise HTTPException(404, "memory not found")
        if write:       # modificare/cancellare: serve la scrittura, non la lettura
            act.ensure_write(o)

def _guard_scope(act, user_id: str) -> str:
    """Il chiamante può toccare i dati di `user_id`?

    Per i *dati* (memorie, contatti, posizione, grafo) la regola non è
    self-or-admin ma lo scope: uno scope condiviso come 'family' è legittimo,
    perché quei dati appartengono davvero a più persone. Serve per gli endpoint
    che ricevono l'utente nel corpo della richiesta, dove una dipendenza non
    può leggerlo."""
    uid = norm_user(user_id)
    act.ensure_scope(uid)
    return uid

def _actor_dict(act) -> Dict[str, Any]:
    """Forma dell'attore sul filo, identica a quella che la UI leggeva prima
    che l'autorizzazione passasse alle dipendenze."""
    d = {"user_id": act.user_id, "is_admin": act.is_admin,
         "via": act.via, "email": act.email}
    if act.space is not None:       # additive: personal requests unchanged
        d["space"] = act.space.as_dict()
    if getattr(act, "impersonator", ""):    # additive: only inside a «configura come» session
        d["impersonator"] = act.impersonator
    return d

def _token_scopes(part: str) -> List[str]:
    """Espansione degli scope per un token MCP: **solo i grant, mai la
    scorciatoia dell'amministratore**.

    `ScopeResolver.scopes_of()` concede all'amministratore l'unione di tutti gli
    scope attivi, ed è giusto per una sessione umana: chi può riscrivere il
    registro potrebbe comunque concedersi ogni grant. Ma un token scopato su
    una persona rappresenta i *dati* di quella persona, non i suoi *poteri*:
    applicare lì la scorciatoia darebbe a ogni client MCP di un amministratore i dati
    di tutti gli altri utenti, cioè il contrario dello scoping.

    Gli agenti AI arrivano dai grant 'reader', uno per persona — non più dalla
    co-appartenenza a un gruppo, che li rendeva visibili a tutti i membri o a
    nessuno.
    """
    # brain_core.scopes.ownership: sé, gruppi di cui è membro, scope agente
    # di cui è proprietario, grant 'reader'. Una scope agente vede solo sé.
    return _scope_resolver.readable_of(part)

def _token_writable(part: str) -> List[str]:
    """Dove un token scopato su `part` può SCRIVERE: sé, i gruppi di cui è
    membro, le scope agente di cui è proprietario — mai un grant 'reader'."""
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

# Il risolutore della visibilità vive in brain_core: una sola implementazione
# per tutti i servizi, con i suoi test. Legge brain_scope_grants, dove
# 'member' è l'appartenenza a un gruppo condiviso e 'reader' è la concessione
# esplicita — è quest'ultima che permette di rendere un agente AI visibile a
# una persona e non a un'altra, cosa che con i soli gruppi era impossibile.
from brain_core.scopes.resolver import ScopeResolver

_scope_resolver = ScopeResolver(registry, lambda: registry().get("grants") or [])

def merge_scopes(user: str) -> List[str]:
    """[user] + gli scope che quell'utente può leggere (fan-out delle query)."""
    return _scope_resolver.merge_scopes(user)

from brain_core.scopes import ownership as _own  # noqa: E402

def _refresh_registry() -> None:
    """Ricarica registro e risolutore dopo una scrittura sul registro."""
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
    # Senza user_id: la persona, o — in uno spazio di lavoro — la scope dello
    # spazio (Actor.data_user, SPEC §50).
    u = _lc(user_id) or act.data_user
    if act.space is not None and act.space.project_filter is not None and not project_filtered:
        # Membri a progetti selezionati (SPEC §51): solo le rotte che filtrano
        # per progetto (`project_filtered=True` + _project_visible) li servono;
        # tutte le altre restano chiuse (fail-closed).
        raise HTTPException(403, "project-scoped members cannot use this route",
                            headers={"X-Error-Code": "space.project_scoped"})
    act.ensure_scope(u)
    # Con un token MCP l'attore È il bearer, già espanso qui dentro da
    # verify_mcp_token (gruppi, scope agente possedute, grant 'reader'): il
    # controllo grezzo di rest_auth sulle sole parti di user_scope negherebbe
    # proprio quell'espansione. Resta per tutti gli altri casi, dove il bearer
    # (token di servizio della dashboard) e l'identità sono due cose diverse.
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

    Leggere e scrivere non sono la stessa concessione: un grant 'reader' (per
    esempio sulle memorie degli agenti di un'altra persona) fa leggere e basta.
    Scrive chi è il proprietario dei dati — sé stessi, i gruppi di cui si è
    membri, le scope agente che si possiedono — oltre ad amministratori e
    servizi (Actor.can_write)."""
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
