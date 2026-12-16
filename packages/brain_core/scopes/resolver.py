# SPDX-License-Identifier: MPL-2.0
"""Visibility resolution for the Second Brain — multi-tenant, isolated by default.

Two questions are answered here, and they are not the same question:

  * **whose data may I read?**      → `scopes_of()` / `can_read()`
  * **whose existence may I know?** → `visible_users()`

Both are answered from one source of truth, the `brain_scope_grants` table:

    brain_scope_grants(subject, object, mode, granted_by, created_at)
        mode='member'  subject belongs to the shared container `object`
        mode='reader'  subject may read the data of `object`

There is no implicit traversal. Two people in the same shared group do **not**
see each other, and an agent is visible to exactly the people who were granted
`reader` on it — which is the case the old group-derived model could not
express (`family` made an agent visible to every member or to none).

Il modulo è una libreria: non importa nulla da `server.py`, non apre
connessioni, non importa FastAPI. Il registro e i grant arrivano come callable
iniettate — la stessa forma già usata da `brain_core.auth.actor.Registry` —
così i test girano senza database e lo stesso codice serve eri-brain-api,
eri-rag-api e i server MCP.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import (Any, Callable, Dict, Iterable, List, Mapping, Optional,
                    Sequence, Set, Tuple)

from . import ownership as _own

# ── Vocabolario ──────────────────────────────────────────────────────────────

MODE_MEMBER = "member"
MODE_READER = "reader"
MODES: Tuple[str, ...] = (MODE_MEMBER, MODE_READER)

#: Relazione riportata da visible_users(); precedenza in quest'ordine.
REL_SELF = "self"
REL_MEMBER = MODE_MEMBER
REL_READER = MODE_READER
REL_ADMIN = "admin"
#: `object` is an agent scope owned by `subject` (ownership.py).
REL_OWNER = "owner"

GRANTS_TABLE = "brain_scope_grants"

#: Query che il chiamante passa al proprio driver per alimentare `grants_reader`.
#: L'ORDER BY non è decorativo: `merge_scopes()` conserva l'ordine di lettura,
#: quindi senza di esso l'elenco degli scope cambierebbe fra due chiamate.
SELECT_GRANTS_SQL = (
    f"SELECT subject, object, mode, granted_by, created_at FROM {GRANTS_TABLE} "
    "ORDER BY created_at, subject, object"
)


class ScopeError(ValueError):
    """Invalid grant request — raised before any SQL is produced.

    ValueError e non HTTPException: questo modulo non conosce il web. Chi lo usa
    dentro FastAPI traduce in 422 al bordo.
    """


def norm_id(value: Any) -> str:
    """Normalize a user_id the way the whole registry stores them: lowercase."""
    return str(value or "").strip().lower()


# ── Grant ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Grant:
    """One row of `brain_scope_grants`."""

    subject: str
    object: str
    mode: str
    granted_by: str = ""
    created_at: Any = None

    @staticmethod
    def parse(row: Any) -> "Grant":
        """Build a Grant from a dict-like row *or* a positional DB tuple.

        psycopg restituisce tuple, psycopg.rows.dict_row dei dizionari, e i test
        passano letterali: accettarli tutti evita di imporre un driver a chi
        inietta il reader.
        """
        if isinstance(row, Grant):
            return row
        if isinstance(row, Mapping):
            subject, object_, mode = row.get("subject"), row.get("object"), row.get("mode")
            granted_by, created_at = row.get("granted_by"), row.get("created_at")
        elif isinstance(row, Sequence) and not isinstance(row, (str, bytes)):
            padded = list(row) + [None] * (5 - len(row))
            subject, object_, mode, granted_by, created_at = padded[:5]
        else:
            raise ScopeError(f"riga di grant non riconosciuta: {row!r}")
        return Grant(subject=norm_id(subject), object=norm_id(object_),
                     mode=norm_id(mode), granted_by=norm_id(granted_by),
                     created_at=created_at)

    def as_dict(self, direction: str = "") -> Dict[str, Any]:
        d = {"subject": self.subject, "object": self.object, "mode": self.mode,
             "granted_by": self.granted_by, "created_at": self.created_at}
        if direction:
            d["direction"] = direction
        return d


# ── Scritture: SQL puro, nessuna connessione aperta dal modulo ───────────────

@dataclass(frozen=True)
class Statement:
    """A parameterized statement the caller executes on its own connection."""

    sql: str
    params: Tuple[Any, ...]

    def execute(self, conn_or_cursor) -> "Statement":
        """Run on an injected connection or cursor. Non fa commit di proposito:
        la transazione appartiene a chi possiede la connessione, e un grant va
        spesso scritto insieme ad altro (audit, notifiche)."""
        cur = getattr(conn_or_cursor, "execute", None)
        if cur is not None and not hasattr(conn_or_cursor, "cursor"):
            conn_or_cursor.execute(self.sql, self.params)   # è già un cursore
        else:
            with conn_or_cursor.cursor() as c:
                c.execute(self.sql, self.params)
        return self


def grant_sql(subject: str, object: str, mode: str = MODE_READER,
              granted_by: str = "") -> Statement:
    """Pure INSERT builder for one grant (idempotent on the primary key).

    Solo validazione sintattica: l'esistenza degli utenti e il tipo del target
    richiedono il registro e vivono in `ScopeResolver.grant()`.
    """
    s, o, m = norm_id(subject), norm_id(object), norm_id(mode)
    if not s or not o:
        raise ScopeError("subject e object sono obbligatori")
    if s == o:
        # Un grant su sé stessi non è sbagliato, è privo di senso: `scopes_of()`
        # include sempre il soggetto. Accettarlo creerebbe righe che nessuno
        # potrebbe revocare senza sorprese ("ho revocato e vedo ancora").
        raise ScopeError("un utente non concede nulla a sé stesso")
    if m not in MODES:
        raise ScopeError(f"mode dev'essere uno di {MODES}, non '{m}'")
    return Statement(
        f"INSERT INTO {GRANTS_TABLE}(subject, object, mode, granted_by) "
        "VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (subject, object, mode) DO UPDATE SET granted_by = EXCLUDED.granted_by",
        (s, o, m, norm_id(granted_by) or None))


def revoke_sql(subject: str, object: str, mode: Optional[str] = None) -> Statement:
    """Pure DELETE builder. `mode=None` revokes every mode between the two."""
    s, o = norm_id(subject), norm_id(object)
    if not s or not o:
        raise ScopeError("subject e object sono obbligatori")
    if mode is None:
        return Statement(
            f"DELETE FROM {GRANTS_TABLE} WHERE subject=%s AND object=%s", (s, o))
    m = norm_id(mode)
    if m not in MODES:
        raise ScopeError(f"mode dev'essere uno di {MODES}, non '{m}'")
    return Statement(
        f"DELETE FROM {GRANTS_TABLE} WHERE subject=%s AND object=%s AND mode=%s",
        (s, o, m))


# ── Il resolver ──────────────────────────────────────────────────────────────

RegistryReader = Callable[[], Mapping[str, Any]]
GrantsReader = Callable[[], Iterable[Any]]


class ScopeResolver:
    """Answers visibility questions from a registry snapshot plus the grants.

    `registry_reader` restituisce la stessa fotografia di `eri-brain-api.registry()`
    (chiavi `users`, `groups`, `primary`); `grants_reader` restituisce le righe
    di `brain_scope_grants`. Entrambi vengono richiamati al più una volta per
    `ttl` secondi, come fa `registry()` con i suoi 60 s: senza cache ogni
    richiesta pagherebbe due query solo per decidere chi può leggere cosa.
    """

    def __init__(self, registry_reader: RegistryReader,
                 grants_reader: GrantsReader,
                 ttl: float = 60.0,
                 clock: Callable[[], float] = time.time):
        self._registry_reader = registry_reader
        self._grants_reader = grants_reader
        self._ttl = float(ttl)
        self._clock = clock
        self._exp = 0.0
        self._reg: Mapping[str, Any] = {}
        self._by_subject: Dict[str, List[Grant]] = {}
        self._by_object: Dict[str, List[Grant]] = {}

    # -- cache ---------------------------------------------------------------
    def invalidate(self) -> None:
        """Drop the cached snapshot (call after writing a grant)."""
        self._exp = 0.0

    def _load(self, force: bool = False) -> None:
        if not force and self._clock() < self._exp and self._reg:
            return
        reg = self._registry_reader() or {}
        by_subject: Dict[str, List[Grant]] = {}
        by_object: Dict[str, List[Grant]] = {}
        for row in (self._grants_reader() or []):
            g = Grant.parse(row)
            if not g.subject or not g.object or g.mode not in MODES:
                continue    # riga malformata: ignorata, mai interpretata
            by_subject.setdefault(g.subject, []).append(g)
            by_object.setdefault(g.object, []).append(g)
        self._reg, self._by_subject, self._by_object = reg, by_subject, by_object
        self._exp = self._clock() + self._ttl

    # -- registro ------------------------------------------------------------
    @property
    def users(self) -> Mapping[str, Any]:
        self._load()
        return self._reg.get("users") or {}

    @property
    def primary(self) -> str:
        self._load()
        return norm_id(self._reg.get("primary"))

    def user(self, uid: str) -> Dict[str, Any]:
        """Registry record of `uid`, empty dict if unknown."""
        return dict(self.users.get(norm_id(uid)) or {})

    def is_active(self, uid: str) -> bool:
        return bool(self.user(uid).get("active"))

    def is_admin(self, uid: str) -> bool:
        d = self.user(uid)
        return bool(d.get("active") and d.get("is_admin"))

    def _all_active(self) -> List[str]:
        return [u for u, d in self.users.items() if d.get("active")]

    def _is_space_scope(self, uid: str) -> bool:
        """Work scope or its agent scope (spaces design §2.1 rule 3)."""
        self._load()
        return _own.is_space_scope(self._reg, uid)

    # -- grant ---------------------------------------------------------------
    def outgoing(self, uid: str, mode: Optional[str] = None) -> List[Grant]:
        """Grants where `uid` is the subject (what uid was given)."""
        self._load()
        m = norm_id(mode) if mode else ""
        return [g for g in self._by_subject.get(norm_id(uid), [])
                if not m or g.mode == m]

    def incoming(self, uid: str, mode: Optional[str] = None) -> List[Grant]:
        """Grants where `uid` is the object (who was given access to uid)."""
        self._load()
        m = norm_id(mode) if mode else ""
        return [g for g in self._by_object.get(norm_id(uid), [])
                if not m or g.mode == m]

    def grants_of(self, user_id: str) -> List[Dict[str, Any]]:
        """Every grant touching `user_id`, both directions, for the UI.

        `direction='outgoing'` = ciò che l'utente può raggiungere;
        `direction='incoming'` = chi può raggiungere lui. Le due liste vanno
        mostrate separate: sono la differenza fra "cosa vedo" e "chi mi vede",
        ed è la seconda quella che la gente vuole controllare.
        """
        uid = norm_id(user_id)
        out = [g.as_dict("outgoing") for g in self.outgoing(uid)]
        out += [g.as_dict("incoming") for g in self.incoming(uid)]
        return out

    # -- la domanda principale ----------------------------------------------
    def scopes_of(self, user_id: str) -> Set[str]:
        """The set of user_ids whose data `user_id` may read (self included).

        Un utente sconosciuto o disattivato ottiene l'insieme vuoto, non il
        proprio id: la disattivazione è l'unica leva di revoca immediata
        dell'amministratore, e deve valere anche per i propri dati.
        """
        uid = norm_id(user_id)
        if not uid or not self.is_active(uid):
            return set()
        if self.is_admin(uid):
            # Scorciatoia, non un ramo logico separato: l'amministratore
            # ottiene l'unione di tutti gli scope attivi, calcolata dagli stessi
            # dati. Chi può riscrivere il registro può comunque concedersi ogni
            # grant, quindi nasconderglielo darebbe solo un falso isolamento.
            # Gli scope degli spazi di lavoro restano fuori: l'accesso
            # dell'amministratore a uno spazio lo decide `spaces.admin_read_all`
            # (spaces.admin_access), mai la sua sessione né i suoi turni ERI.
            return {u for u in self._all_active() if not self._is_space_scope(u)}
        scopes = {uid}
        # Le scope agente di cui uid è proprietario: lette (e scritte) sempre,
        # senza grant — gli agenti di una persona sono suoi (ownership.py).
        scopes.update(_own.owned_agents(self._reg, uid))
        for g in self.outgoing(uid):
            # Un grant verso un utente disattivato non conta: revocare un
            # account non deve richiedere di ripulire a mano le sue righe.
            # Un grant verso uno scope di lavoro non conta mai: ci si entra
            # solo da membri dello spazio (brain_space_members).
            if self.is_active(g.object) and not self._is_space_scope(g.object):
                scopes.add(g.object)
        # Nessuna transitività, per costruzione: non si espande ricorsivamente
        # sui grant di g.object. Essere membro di `family` dà `family`, non
        # tutto ciò che gli altri membri hanno concesso a `family`.
        return scopes

    def writable_of(self, user_id: str) -> List[str]:
        """Where `user_id` may WRITE: self, shared groups, owned agents.

        Mai attraverso un grant `reader` (audit 2026-10-11 #11): leggere i dati
        di qualcuno non è poterli modificare. Nessuna scorciatoia admin qui."""
        self._load()
        return _own.writable_scopes(self._snapshot(), user_id)

    def readable_of(self, user_id: str) -> List[str]:
        """Where `user_id` may READ, without the administrator shortcut
        (the expansion used for tokens)."""
        self._load()
        return _own.readable_scopes(self._snapshot(), user_id)

    def owner_of(self, agent_id: str) -> str:
        self._load()
        return _own.owner_of(self._reg, agent_id)

    def _snapshot(self) -> Dict[str, Any]:
        """Registry + the grants this resolver actually reads, in one dict."""
        rows = [(g.subject, g.object, g.mode) for gs in self._by_subject.values() for g in gs]
        return {"users": self._reg.get("users") or {}, "grants": rows}

    def can_read(self, subject: str, object: str) -> bool:
        """True if `subject` may read the data owned by `object`."""
        o = norm_id(object)
        return bool(o) and o in self.scopes_of(subject)

    def relation(self, subject: str, object: str) -> str:
        """Why `object` is visible to `subject`: self|owner|member|reader|admin|''."""
        s, o = norm_id(subject), norm_id(object)
        if not s or not o:
            return ""
        if s == o:
            return REL_SELF
        self._load()
        if self._is_space_scope(o):
            return ""       # solo l'appartenenza allo spazio, mai una relazione qui
        if _own.owner_of(self._reg, o) == s:
            return REL_OWNER
        modes = {g.mode for g in self.outgoing(s) if g.object == o}
        if MODE_MEMBER in modes:
            return REL_MEMBER
        if MODE_READER in modes:
            return REL_READER
        if self.is_admin(s) and self.is_active(o):
            return REL_ADMIN
        return ""

    # -- chi esiste, per l'elenco utenti e il selettore della dashboard -------
    def visible_users(self, user_id: str) -> List[Dict[str, Any]]:
        """What `user_id` may know about the existence of other accounts.

        Deliberately asymmetric: the caller's own record carries the full
        registry fields, every other record carries only what a selector needs
        — and **never another account's email addresses**, under any privilege,
        administrator included. L'elenco amministrativo completo resta
        `GET /v1/users/`, che è un endpoint di configurazione: qui si risponde
        a "cosa metto nel menù a tendina", e un menù a tendina non ha alcun
        bisogno degli indirizzi altrui.
        """
        uid = norm_id(user_id)
        me = self.user(uid)
        out: List[Dict[str, Any]] = []
        if me:
            out.append({
                "user_id": uid,
                "display_name": me.get("display_name") or uid,
                "kind": me.get("kind") or "human",
                "active": bool(me.get("active")),
                "is_admin": bool(me.get("is_admin")),
                "is_primary": bool(me.get("is_primary")),
                "emails": list(me.get("emails") or []),   # solo le proprie
                "memberships": sorted(g.object for g in self.outgoing(uid, MODE_MEMBER)),
                "relation": REL_SELF,
                "is_self": True,
            })
        others = self.scopes_of(uid) - {uid}
        for oid in sorted(others, key=lambda u: (
                {"human": 0, "shared": 1, "agent": 2}.get(
                    (self.user(u).get("kind") or "human"), 3), u)):
            d = self.user(oid)
            out.append({
                "user_id": oid,
                "display_name": d.get("display_name") or oid,
                "kind": d.get("kind") or "human",
                "active": bool(d.get("active")),
                "relation": self.relation(uid, oid),
                "is_self": False,
            })
        return out

    # -- compatibilità con server.py -----------------------------------------
    def merge_scopes(self, user: str) -> List[str]:
        """Drop-in replacement for `eri-brain-api.server.merge_scopes()`.

        Stessa firma e stesso tipo di ritorno: `[user] + i contenitori condivisi
        attivi a cui appartiene`, l'utente sempre in prima posizione.

        Differenze, volute:
          * la fonte è `brain_scope_grants` con `mode='member'`, non
            `brain_user_groups`;
          * l'utente sconosciuto o disattivato ottiene `[]` invece di `[user]`
            — la versione attuale restituisce lo scope di un account revocato;
          * l'ordine dei gruppi è quello di lettura dei grant (da qui
            l'ORDER BY in SELECT_GRANTS_SQL), non quello del JOIN.
        Non include gli agenti: quelli passano da `expand_scopes()`, e non più
        per co-appartenenza ma per grant `reader` esplicito.
        """
        uid = norm_id(user)
        if not uid or not self.is_active(uid):
            return []
        out = [uid]
        for g in self.outgoing(uid, MODE_MEMBER):
            # Mai uno scope di lavoro, nemmeno con una riga `member` scritta a
            # mano: gli spazi di lavoro non si fondono nel token come `family`.
            if g.object not in out and self.is_active(g.object) \
                    and not self._is_space_scope(g.object):
                out.append(g.object)
        return out

    def memberships(self, user: str) -> List[str]:
        """Shared containers `user` belongs to, for display and for the
        default scope of the user's own app tokens (self + groups).

        Source of truth: the `member` grants (what `merge_scopes` and the
        token check use). The legacy `groups` of the registry snapshot are
        added after them, active ones only: `GET /v1/me` used to read ONLY
        those, while issuing a token checked ONLY the grants, so the two could
        disagree and the dashboard built an app token without the family
        group. Agents are never memberships."""
        uid = norm_id(user)
        if not uid or not self.is_active(uid):
            return []
        out = [g for g in self.merge_scopes(uid) if g != uid]
        for sid in (self._reg.get("groups") or {}).get(uid, []) or []:
            s = norm_id(sid)
            d = self.user(s)
            if s and s != uid and s not in out and d.get("active") \
                    and d.get("kind") not in ("agent", _own.KIND_WORK):
                out.append(s)
        return out

    def expand_scopes(self, user: str) -> List[str]:
        """Replacement for `Registry.expand_scopes()` / the block inside
        `verify_mcp_token()`: the full readable set as an ordered list.

        Stesso ruolo, regola diversa: gli agenti non arrivano più dalla
        co-appartenenza a un gruppo (che li rendeva visibili a *tutti* i membri
        o a nessuno) ma dai grant `reader`, uno per persona.
        """
        uid = norm_id(user)
        scopes = self.scopes_of(uid)
        ordered = [s for s in self.merge_scopes(uid) if s in scopes]
        ordered += sorted(scopes - set(ordered))
        return ordered

    # -- scritture (validate, poi delegano alle funzioni pure) ---------------
    def grant(self, subject: str, object: str, mode: str = MODE_READER,
              granted_by: str = "", conn: Any = None) -> Statement:
        """Validate against the registry and return the INSERT `Statement`.

        Con `conn` la esegue sulla connessione iniettata (senza commit) e
        invalida la cache; senza `conn` non tocca nulla e il chiamante decide.
        """
        stmt = grant_sql(subject, object, mode, granted_by)
        s, o, m = norm_id(subject), norm_id(object), norm_id(mode)
        if not self.is_active(s):
            raise ScopeError(f"soggetto '{s}' sconosciuto o disattivato")
        if not self.is_active(o):
            raise ScopeError(f"oggetto '{o}' sconosciuto o disattivato")
        if self._is_space_scope(s) or self._is_space_scope(o):
            # Uno spazio di lavoro si raggiunge solo da membri
            # (brain_space_members): un grant lo fonderebbe in merge_scopes.
            raise ScopeError("gli scope degli spazi di lavoro non ricevono né "
                             "concedono grant: si usa l'appartenenza allo spazio")
        if m == MODE_MEMBER and (self.user(o).get("kind") != "shared"):
            # Stessa regola di _set_memberships() in server.py: si appartiene a
            # un contenitore condiviso, non a una persona. Senza il vincolo
            # `member` diventerebbe un secondo `reader` con un nome diverso.
            raise ScopeError(f"'{o}' non è un utente condiviso: usa mode='{MODE_READER}'")
        if m == MODE_READER and self.user(s).get("kind") == "shared":
            # Un contenitore condiviso non "legge": non c'è nessuno dietro di
            # esso che possa esercitare il permesso.
            raise ScopeError(f"'{s}' è un contenitore condiviso, non può essere soggetto")
        if conn is not None:
            stmt.execute(conn)
            self.invalidate()
        return stmt

    def revoke(self, subject: str, object: str, mode: Optional[str] = None,
               conn: Any = None) -> Statement:
        """Return the DELETE `Statement`; execute it if a connection is given.

        Nessun controllo sul registro: revocare dev'essere sempre possibile,
        anche verso un utente nel frattempo disattivato o cancellato.
        """
        stmt = revoke_sql(subject, object, mode)
        if conn is not None:
            stmt.execute(conn)
            self.invalidate()
        return stmt


# ── Ponte di transizione ─────────────────────────────────────────────────────

def grants_from_legacy_registry(reg: Mapping[str, Any]) -> List[Grant]:
    """Derive `member` grants from the old `brain_user_groups` snapshot.

    Serve finché `brain_scope_grants` non è popolata: permette di montare il
    resolver senza cambiare comportamento (le appartenenze restano quelle) e di
    aggiungere i `reader` uno alla volta. **Non** converte la vecchia regola
    sugli agenti: è esattamente quella che si vuole smettere di applicare, e
    generarla qui reintrodurrebbe di nascosto il caso «o tutti o nessuno».
    """
    out: List[Grant] = []
    for uid, groups in (reg.get("groups") or {}).items():
        for sid in groups or []:
            out.append(Grant(subject=norm_id(uid), object=norm_id(sid),
                             mode=MODE_MEMBER, granted_by="legacy"))
    return out
