# SPDX-License-Identifier: MPL-2.0
"""Unified actor resolution for every Second Brain service.

One resolver replaces the four authentication paths that grew separately:

  1. OIDC identity   — `X-Forwarded-Email` set by oauth2-proxy
  2. admin token     — `X-Admin-Token` == BRAIN_ADMIN_TOKEN
  3. MCP token       — `Authorization: Bearer sbmcp_…`, carries a scope set
  4. service token   — `Authorization: Bearer <BRAIN_REST_TOKEN>`, container-to-container

The module deliberately knows nothing about eri-brain-api: the user registry and the
MCP token lookup arrive as injected callables, so the same code runs in
eri-brain-api, eri-rag-api and the MCP servers, and the tests need neither a
database nor a container.
"""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Mapping, Optional

try:  # brain_core.scopes è puro (nessuna dipendenza): presente ovunque c'è auth
    from ..scopes import ownership as _own
    from ..scopes import spaces as _spaces
except ImportError:  # pragma: no cover - copia isolata di brain_core/auth
    _own = None
    _spaces = None

from . import admin_gate
from .headers import (
    H_ADMIN_TOKEN,
    H_BRAIN_SPACE,
    H_IMPERSONATION,
    H_ORIGIN,
    H_FORWARDED_EMAIL,
    H_PROXY_SECRET,
    MCP_TOKEN_PREFIX,
    bearer,
    lower_headers,
    well_formed,
)

# FastAPI's HTTPException è una sottoclasse di quella di Starlette e FastAPI
# gestisce entrambe con lo stesso handler. Si importa quella di FastAPI se
# c'è, altrimenti quella di Starlette: così il modulo resta importabile (e
# testabile) anche dove FastAPI non è installato, senza cambiare il
# comportamento in produzione.
try:  # pragma: no cover - dipende solo da cosa è installato
    from fastapi import HTTPException
except ImportError:  # pragma: no cover
    from starlette.exceptions import HTTPException  # type: ignore

#: Name of the read-only service token (eri-brain-api registers it from BRAIN_REST_TOKEN_RO: tokens.py).
READ_ONLY_TOKEN_NAME = "internal-services-ro"
#: docs/dev/mcp-token-scoping.md: the reserved names of the dedicated credentials of the two exposed MCP servers (two slots
#: each, for rotation). Such a token, unbound and of scope `all`, resolves to the SAME Actor as the bare service token
#: (so no MCP tool changes behaviour) and is narrowed to its routes at the REST front door, shared/rest_auth.py, which
#: owns the allowlists; a test keeps the two lists equal. Only the host CLI (`eri-admin mint-token`) creates them.
MCP_PRESET_NAMES = ("mcp-brain-a", "mcp-brain-b", "mcp-coding-a", "mcp-coding-b", "mcp-combined-a", "mcp-combined-b")

VIA_OIDC = "oidc"
VIA_ADMIN_TOKEN = "admin-token"
VIA_MCP_TOKEN = "mcp-token"
VIA_SERVICE_TOKEN = "service-token"
VIA_LAN = "lan"
VIA_IMPERSONATION = "impersonation"

#: token, amministratore -> (persona, id sessione) | None
ImpersonationVerifier = Callable[[str, str], Optional[Mapping[str, Any]]]

SCOPE_ALL = "all"

# Ripiego dell'identità quando il registro non ne dichiara una primaria. Cablare
# qui il nome dell'autore rendeva il modulo inservibile a chiunque altro; il
# ripiego è neutro ("owner", come il seed del registro) e un deployment
# esistente imposta BRAIN_DEFAULT_USER. Stessa variabile che eri-brain-api e
# eri-brain-mcp leggono per i loro default.
_DEFAULT_USER = (os.getenv("BRAIN_DEFAULT_USER") or "owner").strip().lower()


# ── L'attore ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Actor:
    """Who is calling, how they proved it, and what they may touch.

    user_id  — identità principale (sempre minuscola, come in brain_users)
    is_admin — privilegio pieno sul registro e sulla configurazione
    via      — quale dei quattro meccanismi ha autenticato la richiesta
    email    — indirizzo OIDC verificato, vuoto negli altri casi
    scopes   — user_id che l'attore può LEGGERE; ["all"] = nessun limite.
               Contiene già i gruppi condivisi (family…) espansi.
    write_scopes — user_id su cui l'attore può SCRIVERE. None = gli stessi di
               `scopes` (servizi che non conoscono la distinzione). Un grant
               `reader` compare in `scopes` e mai qui (audit 2026-10-11 #11).
    """

    user_id: str
    is_admin: bool = False
    via: str = ""
    email: str = ""
    scopes: List[str] = field(default_factory=list)
    write_scopes: Optional[List[str]] = None
    #: Spazio di lavoro attivo (brain_core.scopes.spaces.SpaceContext), None =
    #: lo spazio personale, cioè il comportamento di sempre (SPEC §50).
    space: Any = None
    #: Scope che questa richiesta non tocca MAI, qualunque sia lo scope o il
    #: privilegio: le scope degli spazi di lavoro diversi da quello attivo.
    #: Vale anche per 'all' e per l'amministratore — un token 'all' o una
    #: sessione admin non entrano in uno spazio di lavoro nominandone lo scope.
    deny: frozenset = frozenset()
    #: Spazio a cui è legato il token MCP che ha autenticato ('' = nessuno).
    bound_space: str = ""
    #: SPEC §65: il progetto (di quello spazio) a cui è legato il token ('' =
    #: nessuno) e le capacità a cui è ristretto (None = nessuna restrizione).
    bound_project: str = ""
    capabilities: Optional[frozenset] = None
    #: Credenziale fra container (token di servizio o token MCP di servizio).
    service: bool = False
    #: The read-only service credential (token named READ_ONLY_TOKEN_NAME, scope 'all'). Not `service`: it never
    #: selects a space. Only read by apply_origin, which narrows it on the LAN port like the full one.
    read_only: bool = False
    #: «Configura come»: l'amministratore che agisce al posto di `user_id` e la
    #: sessione server che lo autorizza ('' = nessuna). Mai amministratore.
    impersonator: str = ""
    imp_session: str = ""

    # ── interrogazioni ───────────────────────────────────────────────────────
    @property
    def unrestricted(self) -> bool:
        """True se lo scope non pone limiti (token di servizio, admin, 'all')."""
        return SCOPE_ALL in self.scopes

    def allows(self, user_id: str) -> bool:
        """Può l'attore agire sui dati di `user_id`?

        L'amministratore no per definizione: `is_admin` riguarda il registro e
        la configurazione, lo scope riguarda i dati. Restano però separati solo
        finché non si combinano esplicitamente — vedi ensure_scope(), dove
        l'admin passa. Qui si risponde alla sola domanda sullo scope.
        """
        u = (user_id or "").strip().lower()
        return bool(u) and u not in self.deny and (self.unrestricted or u in self.scopes)

    @property
    def data_user(self) -> str:
        """Whose data a request without `user_id` acts on: the person, or —
        in a work space — the space's scope (SPEC §50)."""
        return self.space.scope_id if self.space is not None else self.user_id

    def can_write(self, user_id: str) -> bool:
        """Può l'attore SCRIVERE i dati di `user_id`?

        Amministratore e credenziali senza limiti passano, come in
        ensure_scope(). Altrimenti decide `write_scopes`: la differenza con
        allows() è esattamente il grant `reader`, che fa leggere e basta."""
        u = (user_id or "").strip().lower()
        if not u or u in self.deny:
            return False
        if self.is_admin or self.unrestricted:
            return True
        ws = self.scopes if self.write_scopes is None else self.write_scopes
        return u in ws

    def ensure_write(self, user_id: str) -> str:
        """Raise 403 unless the actor may WRITE `user_id`'s data."""
        uid = (user_id or "").strip().lower()
        if not uid:
            raise HTTPException(422, "missing user_id")
        if self.can_write(uid):
            return uid
        if self.allows(uid):
            raise HTTPException(403, f"user '{uid}' is readable but not writable for you",
                                headers={"X-Error-Code": "scope.read_only"})
        raise HTTPException(403, f"not authorised for user '{uid}'")

    def is_self(self, user_id: str) -> bool:
        return (user_id or "").strip().lower() == self.user_id

    # ── verifiche che sollevano ─────────────────────────────────────────────
    def ensure_admin(self) -> "Actor":
        """Raise 403 unless the actor has administrator privileges."""
        if not self.is_admin:
            raise HTTPException(403, "administrator privileges required")
        return self

    def ensure_self_or_admin(self, user_id: str) -> str:
        """Raise 403 unless the actor is `user_id` itself, or an administrator.

        Regola per la configurazione personale (collegamenti, servizi, token):
        ognuno gestisce i propri, l'amministratore quelli di chiunque.
        """
        uid = (user_id or "").strip().lower()
        if not self.is_admin and not self.is_self(uid):
            raise HTTPException(403, "you can only manage your own connections")
        return uid

    def ensure_scope(self, user_id: str) -> str:
        """Raise 403 unless `user_id` is inside the actor's data scope.

        Regola per i *dati* (memorie, documenti, journal). L'amministratore
        passa: chi può riscrivere il registro potrebbe comunque concedersi ogni
        scope in un colpo solo, negarglielo qui darebbe solo una falsa
        sensazione di isolamento — meglio che sia visibile nel codice.
        """
        uid = (user_id or "").strip().lower()
        if not uid:
            raise HTTPException(422, "missing user_id")
        if (self.is_admin and uid not in self.deny) or self.allows(uid):
            return uid
        raise HTTPException(403, f"not authorised for user '{uid}'")

    def as_dict(self) -> Dict[str, Any]:
        """Legacy shape returned by eri-brain-api's actor() — eases the migration."""
        d = {"user_id": self.user_id, "is_admin": self.is_admin,
             "via": self.via, "email": self.email, "scopes": list(self.scopes)}
        if self.space is not None:      # additive: personal requests unchanged
            d["space"] = self.space.as_dict()
        return d


# ── Registro utenti (iniettato) ──────────────────────────────────────────────
# Il resolver non parla con Postgres: riceve una callable che restituisce una
# fotografia del registro nella stessa forma già usata da eri-brain-api.registry():
#   {"users": {uid: {"emails": [...], "active": bool, "is_admin": bool,
#                    "kind": "human|shared|agent"}},
#    "groups": {uid: [shared_id, ...]},
#    "primary": "alice"}
# Così il modulo è riusabile da servizi che il registro lo leggono via HTTP, e
# i test lo sostituiscono con un dizionario letterale.

RegistryReader = Callable[[], Mapping[str, Any]]

#: Verifica di un token MCP: token in chiaro → None se non valido, altrimenti
#: {"name", "user_scope", "allowed_scopes", "primary"}. È la stessa risposta di
#: POST /v1/mcp-tokens/verify, così un servizio può passare direttamente un
#: client HTTP e eri-brain-api la propria funzione locale.
McpTokenVerifier = Callable[[str], Optional[Mapping[str, Any]]]


class Registry:
    """Read-only helper over a registry snapshot (never touches the DB)."""

    def __init__(self, reader: RegistryReader):
        self._reader = reader

    @property
    def snapshot(self) -> Mapping[str, Any]:
        return self._reader() or {}

    @property
    def users(self) -> Mapping[str, Any]:
        return self.snapshot.get("users") or {}

    @property
    def groups(self) -> Mapping[str, Any]:
        return self.snapshot.get("groups") or {}

    @property
    def primary(self) -> str:
        return (self.snapshot.get("primary") or "").strip().lower()

    def active(self, uid: str) -> Dict[str, Any]:
        d = self.users.get((uid or "").strip().lower()) or {}
        return dict(d) if d.get("active") else {}

    def by_email(self, email: str) -> str:
        """Email → user_id. Solo utenti attivi, confronto case-insensitive.

        Un account disattivato non deve poter rientrare: la disattivazione è
        l'unica leva di revoca che l'amministratore ha sull'identità OIDC,
        perché la sessione la emette il proxy, non noi.
        """
        e = (email or "").strip().lower()
        if not e:
            return ""
        for uid, d in self.users.items():
            if d.get("active") and any((x or "").strip().lower() == e
                                       for x in (d.get("emails") or [])):
                return uid
        return ""

    def merge_scopes(self, uid: str) -> List[str]:
        """[uid] + i gruppi condivisi attivi a cui appartiene (family…)."""
        u = (uid or "").strip().lower()
        out = [u] if u else []
        for sid in self.groups.get(u, []) or []:
            # Uno scope di lavoro non è mai un gruppo (spazi, §2.1 regola 3).
            if self.active(sid) and sid not in out \
                    and (self.users.get(sid) or {}).get("kind") != "work":
                out.append(sid)
        return out

    def _has_grants(self) -> bool:
        return _own is not None and "grants" in self.snapshot

    def writable_scopes(self, uid: str) -> Optional[List[str]]:
        """Where `uid` may write; None when the snapshot carries no grants
        (legacy registry: no read/write distinction is known)."""
        if not self._has_grants():
            return None
        return _own.writable_scopes(self.snapshot, uid)

    def expand_scopes(self, uid: str) -> List[str]:
        """merge_scopes + gli agenti che condividono un gruppo con l'utente.

        Con un registro che porta i grant (eri-brain-api registry(), che ha la
        chiave `grants`) la regola è quella di brain_core.scopes.ownership:
        sé, gruppi di cui è membro, agenti di cui è proprietario, grant
        `reader`. La regola di co-appartenenza qui sotto resta solo per i
        registri che i grant non li hanno.

        L'appartenenza di un agente a un gruppo È la concessione fatta
        dall'amministratore ai membri di quel gruppo: senza questa espansione
        una persona non vedrebbe le memorie dell'assistente di famiglia pur
        essendone membro. Stessa regola di /v1/users/by-email, tenuta qui in un
        posto solo.
        """
        if self._has_grants():
            return _own.readable_scopes(self.snapshot, uid)
        scopes = self.merge_scopes(uid)
        my_groups = set(self.groups.get((uid or "").strip().lower(), []) or [])
        for aid, d in self.users.items():
            if (d.get("kind") == "agent" and d.get("active") and aid not in scopes
                    and set(self.groups.get(aid, []) or []) & my_groups):
                scopes.append(aid)
        return scopes


PROXY_SECRET_MIN = 32
log = logging.getLogger(__name__)


# ── Configurazione ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AuthConfig:
    """Environment-derived knobs, injectable so tests never touch os.environ."""

    admin_token: str = ""
    rest_token: str = ""
    #: X-Forwarded-Email è credibile solo se *nessuno* può inviarlo
    #: direttamente, cioè se il servizio è raggiungibile unicamente attraverso
    #: il proxy che autentica. Su LAN aperta chiunque se lo scriverebbe e
    #: impersonerebbe un altro utente: il default è quindi ignorarlo, e chi
    #: attiva il flag si assume l'onere di non esporre la porta altrove.
    trust_identity_header: bool = False
    #: BRAIN_PROXY_SECRET (>= PROXY_SECRET_MIN chars): the proxy adds it as
    #: X-Brain-Proxy-Secret next to X-Forwarded-Email. When set, the email is
    #: believed only if the secret matches (constant time); otherwise the
    #: request is refused (403), so a token holder cannot forge an administrator's address.
    #: Without a secret an unsigned identity is accepted only when this is True
    #: (the dataclass default keeps direct construction, i.e. tests, as before).
    #: from_env() sets it from BRAIN_ALLOW_UNSIGNED_IDENTITY (closed-network
    #: break-glass), default OFF: trust requested + no secret + an e-mail header
    #: is a 403, never a silent fall-through to the token (on the dashboard's
    #: authenticated port that token is the injected service credential).
    proxy_secret: str = ""
    allow_unsigned_identity: bool = True
    #: Con anonymous_actor=True una richiesta senza credenziali diventa
    #: l'utente primario senza privilegi, invece di un 403. Serve solo al
    #: deployment mono-utente su LAN chiusa (il comportamento storico di molti
    #: endpoint); resta spento di default perché fail-closed.
    allow_anonymous: bool = False
    #: SPACES_ENABLED: spento = X-Brain-Space ignorato, nessuno spazio di
    #: lavoro raggiungibile (SPEC §50).
    spaces_enabled: bool = False
    #: Nomi dei token MCP che sono credenziali di servizio (come in eri-brain-api
    #: BRAIN_SERVICE_TOKEN_NAMES): solo loro scelgono uno spazio senza esserne
    #: membri, e solo per restringersi.
    service_token_names: tuple = ("internal-services",)
    #: BRAIN_LAN_NARROW (default on): the LAN port's injected admin/service
    #: credential is narrowed to the primary person (see apply_origin). Set 0 to
    #: get the old break-glass behaviour back (LAN port = administrator).
    lan_narrow: bool = True

    @staticmethod
    def from_env(env: Mapping[str, str] = None) -> "AuthConfig":
        e = os.environ if env is None else env
        truthy = ("1", "true", "yes", "si", "sì", "on")
        trust = (e.get("BRAIN_TRUST_IDENTITY_HEADER") or "0").strip().lower() in truthy
        secret = (e.get("BRAIN_PROXY_SECRET") or e.get("ASSIST_PROXY_SECRET") or "").strip()
        if secret and len(secret) < PROXY_SECRET_MIN:
            log.warning("BRAIN_PROXY_SECRET shorter than %d characters: ignored", PROXY_SECRET_MIN)
            secret = ""
        unsigned_ok = (e.get("BRAIN_ALLOW_UNSIGNED_IDENTITY") or "0").strip().lower() in truthy
        if trust and not secret and not unsigned_ok:
            log.error("BRAIN_TRUST_IDENTITY_HEADER=1 without BRAIN_PROXY_SECRET (or ASSIST_PROXY_SECRET): "
                      "requests carrying X-Forwarded-Email are REFUSED (403). Set the secret "
                      "(docs/deploy/oidc.md) or BRAIN_ALLOW_UNSIGNED_IDENTITY=1 on a closed network.")
        return AuthConfig(
            admin_token=(e.get("BRAIN_ADMIN_TOKEN") or "").strip(),
            rest_token=(e.get("BRAIN_REST_TOKEN") or "").strip(),
            trust_identity_header=trust,
            proxy_secret=secret,
            allow_unsigned_identity=unsigned_ok,
            allow_anonymous=(e.get("BRAIN_ALLOW_ANONYMOUS") or "0")
                .strip().lower() in truthy,
            spaces_enabled=(e.get("SPACES_ENABLED") or "0").strip().lower() in truthy,
            lan_narrow=(e.get("BRAIN_LAN_NARROW") or "1").strip().lower() in truthy,
            service_token_names=tuple(
                n.strip().lower() for n in
                (e.get("BRAIN_SERVICE_TOKEN_NAMES") or "internal-services").split(",")
                if n.strip()),
        )


# ── Il resolver ──────────────────────────────────────────────────────────────

class ActorResolver:
    """Turns request headers into an Actor, or raises 403.

    Precedenza: identità OIDC > token admin > token MCP > token di servizio.

    L'identità vince sul token di amministrazione, e questo è il punto centrale
    del modulo: dietro un proxy autenticante il token di servizio/admin viene
    iniettato su OGNI richiesta, uguale per tutti. Se vincesse il token,
    qualunque utente connesso risulterebbe amministratore — cioè l'esatto
    contrario di ciò che il login OIDC serve a stabilire. L'identità è
    l'informazione più specifica e quindi decide.

    Il token MCP viene prima di quello di servizio solo perché è più
    restrittivo (porta uno scope), quindi sceglierlo non può ampliare
    i privilegi; i due prefissi sono comunque distinti (`sbmcp_` contro il
    valore di BRAIN_REST_TOKEN) e non si sovrappongono.
    """

    def __init__(self, registry_reader: RegistryReader,
                 config: AuthConfig = None,
                 mcp_verifier: McpTokenVerifier = None,
                 imp_verifier: "ImpersonationVerifier" = None):
        self.registry = Registry(registry_reader)
        self.config = config or AuthConfig.from_env()
        self.mcp_verifier = mcp_verifier
        self.imp_verifier = imp_verifier

    # -- API pubblica ---------------------------------------------------------
    def resolve(self, request) -> Actor:
        """Resolve the Actor of a Starlette/FastAPI Request."""
        client = getattr(request, "client", None)
        return self.resolve_headers(request.headers, request.url.path, peer=getattr(client, "host", "") or "")

    def resolve_headers(self, headers, path: str = "", peer: str = "") -> Actor:
        """Resolve from any headers mapping — the whole logic lives here so the
        tests can call it with a plain dict, no ASGI scope involved."""
        h = lower_headers(headers)

        act = self._from_identity(h)
        if act is None:
            act = self._from_admin_token(h, path, peer)
        if act is None:
            act = self._from_mcp_token(h)
        if act is None:
            act = self._from_service_token(h)

        if act is None and self.config.allow_anonymous:
            primary = self.registry.primary or _DEFAULT_USER
            act = Actor(user_id=primary, is_admin=False, via="anonymous",
                        email="", scopes=self.registry.expand_scopes(primary),
                        write_scopes=self.registry.writable_scopes(primary))
        if act is None:
            raise HTTPException(403, "not authenticated")
        act = self.apply_origin(act, h.get(H_ORIGIN) or "")
        act = self.apply_impersonation(act, h.get(H_IMPERSONATION) or "", path)
        # A session sees her personal space: the administrator's own work-space selector is ignored.
        requested = "" if act.impersonator else (h.get(H_BRAIN_SPACE) or "")
        return self.apply_space(act, requested)

    # -- porta LAN non autenticata ---------------------------------------------
    def apply_origin(self, act: Actor, origin: str) -> Actor:
        """The unauthenticated LAN port (nginx :8769) injects the admin and the
        service token for everybody. Nobody is behind it, so it must not be a
        way to read another person's data: on that port the actor is the
        primary person, not an administrator, with that person's scopes only
        (self + shared + what is granted to her). Narrowing only: a client that
        spoofs the marker elsewhere merely loses privileges."""
        if not self.config.lan_narrow or (origin or "").strip().lower() != "lan":
            return act
        # the injected credentials: admin token, service token (which is also an MCP
        # token named like a service, or the read-only service token) and the anonymous fallback; never a
        # person's own token
        if not (act.via in (VIA_ADMIN_TOKEN, VIA_SERVICE_TOKEN, "anonymous")
                or (act.via == VIA_MCP_TOKEN and (act.service or act.read_only))):
            return act
        primary = self.registry.primary or _DEFAULT_USER
        return Actor(user_id=primary, is_admin=False, via=VIA_LAN, email="",
                     scopes=self.registry.expand_scopes(primary),
                     write_scopes=self.registry.writable_scopes(primary),
                     service=False)

    # -- «configura come» -----------------------------------------------------
    def apply_impersonation(self, act: Actor, token: str, path: str = "") -> Actor:
        """A valid session turns the administrator's OIDC actor into the
        person's own (non-admin) actor. The session is only honoured together
        with the administrator's verified identity: a stolen token alone does
        nothing. Invalid/expired/forged: 403, except on the session's own
        status/end routes, where the administrator's real actor is kept so the
        UI can tell her and clear the cookie."""
        token = (token or "").strip()
        if not token:
            return act
        own = (path or "").split("?")[0].rstrip("/").endswith(
            ("/v1/impersonation/status", "/v1/impersonation/end", "/v1/impersonation/start"))
        # The two routes that only look at, or end, a session: they must stay reachable when the session store
        # is down, or the administrator cannot even clear her cookie. `start` is NOT one of them: with the
        # administrator's own actor it would skip the nested-session rule.
        exit_route = (path or "").split("?")[0].rstrip("/").endswith(
            ("/v1/impersonation/status", "/v1/impersonation/end"))
        verdict = None
        if act.via == VIA_OIDC and act.is_admin and self.imp_verifier is not None:
            try:
                verdict = self.imp_verifier(token, act.user_id)
            except HTTPException:
                raise
            except Exception:
                if exit_route:
                    return act          # store down: the real administrator can still look at / end the session
                raise HTTPException(503, "impersonation verification failed")
        if not verdict:
            if own:
                return act
            raise HTTPException(403, "impersonation session invalid or expired",
                                headers={"X-Error-Code": "impersonation.expired"})
        target = str(verdict.get("target") or "").strip().lower()
        d = self.registry.active(target)
        if not target or not d or d.get("kind") != "human" or target == act.user_id:
            if own:
                return act
            raise HTTPException(403, "impersonation session invalid or expired",
                                headers={"X-Error-Code": "impersonation.expired"})
        return Actor(user_id=target, is_admin=False, via=VIA_IMPERSONATION, email="",
                     scopes=self.registry.expand_scopes(target),
                     write_scopes=self.registry.writable_scopes(target),
                     impersonator=act.user_id, imp_session=str(verdict.get("session_id") or ""))

    # -- spazio attivo (SPEC §50) ----------------------------------------------
    def apply_space(self, act: Actor, requested: str = "") -> Actor:
        """Narrow `act` to its active space.

        Personal space (no header, or `personal:<self>`): the same actor as
        before, plus `deny` = every work-space scope. Work space: the person
        stays `user_id` (who acts), the data become the space's readable /
        writable scopes only, and no administrator shortcut applies there
        (an admin's access to a space they are not a member of is the
        audited admin view of eri-brain-api, never a data path)."""
        if _spaces is None:     # pragma: no cover - copia isolata di auth
            return act
        snap = self.registry.snapshot
        deny = _spaces.space_scope_ids(snap)
        try:
            active = _spaces.resolve_active_space(
                snap, person=act.user_id, requested=requested, bound=act.bound_space,
                service=act.service, enabled=self.config.spaces_enabled,
                bound_project=act.bound_project if act.bound_space else "")
        except _spaces.SpaceError as e:
            raise HTTPException(e.status, str(e), headers={"X-Error-Code": e.code})
        if active is None:
            return replace(act, deny=deny) if deny else act
        readable = list(active.readable)
        return replace(act, is_admin=False, scopes=readable,
                       write_scopes=[w for w in active.writable if w in readable],
                       space=active.context, deny=deny - set(readable))

    # -- 1. identità OIDC -----------------------------------------------------
    def _from_identity(self, h: Mapping[str, str]) -> Optional[Actor]:
        if not self.config.trust_identity_header:
            # Not trusted is not the same as absent. The header only ever arrives through the dashboard's
            # authenticated port, which injects the service token next to it: ignoring the header would
            # fall through to that token, i.e. 'all' for whoever signed in. A configuration error is refused
            # (every service, not only eri-rag-api: one rule, one vector for the port).
            if (h.get(H_FORWARDED_EMAIL) or "").strip():
                raise HTTPException(403, "identity header present but not trusted "
                                         "(set BRAIN_TRUST_IDENTITY_HEADER=1)")
            return None
        email = (h.get(H_FORWARDED_EMAIL) or "").strip().lower()
        if not email:
            return None
        if self.config.proxy_secret:
            got = (h.get(H_PROXY_SECRET) or "").strip()
            if not got or not secrets.compare_digest(
                    got.encode(), self.config.proxy_secret.encode()):
                # Not from the authenticating proxy: the address is just text, and whoever wrote it may hold a
                # token. Refuse: ignoring it would fall through to whatever credential came with it (on the
                # dashboard port, the service token nginx injects).
                raise HTTPException(403, "identity header not vouched for by the proxy")
        elif not self.config.allow_unsigned_identity:
            raise HTTPException(403, "identity header present but BRAIN_PROXY_SECRET is not configured")
        uid = self.registry.by_email(email)
        if not uid:
            # Autenticato dal proxy ma sconosciuto al registro: 403 esplicito,
            # non un fallback silenzioso sul token admin — altrimenti un
            # utente non censito otterrebbe più privilegi di uno censito.
            raise HTTPException(403, f"no user matches {email}")
        d = self.registry.active(uid)
        return Actor(user_id=uid, is_admin=bool(d.get("is_admin")), via=VIA_OIDC,
                     email=email, scopes=self.registry.expand_scopes(uid),
                     write_scopes=self.registry.writable_scopes(uid))

    # -- 2. token di amministrazione -----------------------------------------
    def _from_admin_token(self, h: Mapping[str, str], path: str = "", peer: str = "") -> Optional[Actor]:
        supplied = (h.get(H_ADMIN_TOKEN) or "").strip()
        if not supplied or not self.config.admin_token:
            # Token non configurato = meccanismo spento. Non si solleva 503:
            # gli altri tre meccanismi devono poter funzionare da soli.
            return None
        # compare_digest: confronto a tempo costante, un `==` su una stringa
        # segreta perde byte per byte attraverso il tempo di risposta.
        if not secrets.compare_digest(supplied.encode(), self.config.admin_token.encode()):
            raise HTTPException(403, "invalid administration token")
        # Hardening (docs/dev/auth-surfaces.md): a correct secret is still refused from a public source.
        if admin_gate.refuse_source(h, peer):
            log.warning("admin-token refused path=%s source=public", (path or "")[:80])
            raise HTTPException(403, "administration token not accepted from this network")
        admin_gate.log_use(path, admin_gate.source_class(h, peer))
        primary = self.registry.primary or _DEFAULT_USER
        return Actor(user_id=primary, is_admin=True, via=VIA_ADMIN_TOKEN,
                     email="", scopes=[SCOPE_ALL])

    # -- 3. token MCP ---------------------------------------------------------
    def _from_mcp_token(self, h: Mapping[str, str]) -> Optional[Actor]:
        token = bearer(h)
        if token and not well_formed(token):
            # Not "no credential": with allow_anonymous that would fall through to the primary person.
            raise HTTPException(403, "malformed bearer token (too long or not ASCII)")
        if not token or not token.startswith(MCP_TOKEN_PREFIX):
            return None
        if self.mcp_verifier is None:
            # Il servizio non sa verificare i token MCP: negare, non ignorare.
            # Ignorare qui significherebbe cadere sul ramo successivo e
            # trattare un token sconosciuto come assenza di credenziali.
            raise HTTPException(403, "MCP token cannot be verified by this service")
        try:
            data = self.mcp_verifier(token)
        except HTTPException:
            raise
        except Exception:
            # Errore di rete/DB nella verifica: fail-closed. Un token revocato
            # non deve poter passare approfittando di un guasto.
            raise HTTPException(503, "MCP token verification failed")
        if not data or not data.get("valid", True):
            raise HTTPException(403, "MCP token invalid or expired")

        # Distinzione voluta fra assente e vuoto. `user_scope` NULL in
        # mcp_tokens significa storicamente "all" (token emessi prima che gli
        # scope esistessero), e la verify lo restituisce già normalizzato. Una
        # stringa vuota invece non è una concessione: è un dato malformato, e
        # trasformarla in "all" — come faceva il vecchio `scope or "all"` —
        # significa aprire tutto proprio quando qualcosa è andato storto.
        raw = data.get("user_scope", SCOPE_ALL)
        scope = SCOPE_ALL if raw is None else str(raw).strip().lower()
        allowed = [s.strip().lower()
                   for s in (data.get("allowed_scopes") or []) if s and s.strip()]
        if not allowed and scope == SCOPE_ALL:
            allowed = [SCOPE_ALL]
        if not allowed:
            # Scope vuoto = nessun dato accessibile: fail-closed, mai "all". Nemmeno rileggendo `user_scope`:
            # la persona disattivata dopo l'emissione ha `allowed_scopes` vuoto, e il suo scope dichiarato
            # ("bob+family") non e' piu' un permesso (audit 2026-12, H1).
            raise HTTPException(403, "MCP token carries no scope — request denied")
        primary = (data.get("primary") or "").strip().lower()
        user_id = (primary if SCOPE_ALL in allowed
                   else allowed[0]) or self.registry.primary or _DEFAULT_USER
        # Token legato a uno spazio (mcp_tokens.space_id): chi agisce è la
        # persona che l'ha emesso, i dati li decide apply_space().
        bound = str(data.get("space_id") or "").strip()
        if bound:
            user_id = str(data.get("created_by") or "").strip().lower()
            if not user_id:
                raise HTTPException(403, "space token without an owner — request denied")
        service = (SCOPE_ALL in allowed and not bound and
                   str(data.get("name") or "").strip().lower() in self.config.service_token_names)
        # Dove il token può SCRIVERE, se la verifica lo dice (eri-brain-api lo
        # calcola: i grant `reader` ne restano fuori). Assente = come prima,
        # uguale allo scope — un verificatore vecchio non cambia comportamento.
        raw_w = data.get("writable_scopes")
        write = None
        if raw_w is not None and SCOPE_ALL not in allowed:
            write = [w.strip().lower() for w in raw_w if w and str(w).strip()]
            write = [w for w in write if w in allowed]
        # is_admin resta False: un token MCP è una credenziale consegnata a un
        # client esterno (Claude, un telefono). Anche con scope 'all' vede i
        # dati, non riconfigura il registro.
        # SPEC §65: a space token may be narrowed to one project and to some
        # capabilities (absent = as before)
        project = str(data.get("project_id") or "").strip() if bound else ""
        if (SCOPE_ALL in allowed and not bound and data.get("capabilities") is None
                and str(data.get("name") or "").strip().lower() in MCP_PRESET_NAMES):
            # a preset token (see MCP_PRESET_NAMES): the service token's identity, fewer routes
            return Actor(user_id=primary or self.registry.primary or _DEFAULT_USER, is_admin=False,
                         via=VIA_SERVICE_TOKEN, email="", scopes=[SCOPE_ALL], service=True)
        # (SPEC §810: an unbound token may carry `code.capture` only; the
        # minting route refuses anything else, and capabilities only narrow)
        caps = data.get("capabilities")
        caps = frozenset(str(c).strip().lower() for c in caps if str(c).strip()) \
            if isinstance(caps, (list, tuple)) else None
        read_only = (SCOPE_ALL in allowed and not bound
                     and str(data.get("name") or "").strip().lower() == READ_ONLY_TOKEN_NAME)
        return Actor(user_id=user_id, is_admin=False, via=VIA_MCP_TOKEN,
                     email="", scopes=allowed, write_scopes=write,
                     bound_space=bound, service=service, bound_project=project,
                     capabilities=caps, read_only=read_only)

    # -- 4. token di servizio -------------------------------------------------
    def _from_service_token(self, h: Mapping[str, str]) -> Optional[Actor]:
        token = bearer(h)
        if not token or not self.config.rest_token:
            return None
        if not secrets.compare_digest(token.encode(), self.config.rest_token.encode()):
            return None
        # Scope 'all' ma is_admin False: il token di servizio ce l'hanno tutti
        # i container (ingest, mcp, dashboard). Se desse privilegi
        # amministrativi, l'unico segreto condiviso dell'intero stack sarebbe
        # anche la chiave del registro, e comprometterne uno qualsiasi
        # basterebbe a riscrivere gli utenti.
        return Actor(user_id=self.registry.primary or _DEFAULT_USER, is_admin=False,
                     via=VIA_SERVICE_TOKEN, email="", scopes=[SCOPE_ALL], service=True)


def with_scopes(actor: Actor, scopes: List[str]) -> Actor:
    """Copy of `actor` with a different scope set (Actor is frozen).

    The write set is narrowed with it: writing never reaches past reading."""
    new = list(scopes)
    w = actor.write_scopes
    return replace(actor, scopes=new,
                   write_scopes=None if w is None else [x for x in w if x in new])
