# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for brain_core.scopes — no network, no database, no containers.

    python3 -m pytest packages/brain_core/scopes/test_scopes.py -q

Registro e grant sono callable iniettate: qui si passano dizionari letterali,
quindi nulla tocca Postgres. Il caso centrale — «Helper è visibile a Alice ma
non a Bob», impossibile con la vecchia visibilità dedotta dal gruppo
`family` — è in test_agent_visible_to_one_person_only().
"""
import os
import sys

import pytest

# Rende importabile brain_core.* senza installare il pacchetto: l'albero non è
# ancora montato in nessun container, quindi non esiste un site-packages dove
# cercarlo.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from brain_core.scopes.resolver import (  # noqa: E402
    MODE_MEMBER,
    MODE_READER,
    REL_ADMIN,
    REL_MEMBER,
    REL_READER,
    REL_SELF,
    Grant,
    ScopeError,
    ScopeResolver,
    grant_sql,
    grants_from_legacy_registry,
    revoke_sql,
)

# ── Dati finti ───────────────────────────────────────────────────────────────
# Stessa forma di mem0-api.registry(). `sara` è disattivata: serve a provare che
# un grant verso di lei non conta.

REGISTRY = {
    "primary": "alice",
    "users": {
        "alice": {"user_id": "alice", "display_name": "Alice", "kind": "human",
                   "active": True, "is_admin": False, "is_primary": True,
                   "emails": ["owner@example.com"]},
        "bob": {"user_id": "bob", "display_name": "Bob", "kind": "human",
                   "active": True, "is_admin": False, "is_primary": False,
                   "emails": ["second@example.com"]},
        "root": {"user_id": "root", "display_name": "Amministratore", "kind": "human",
                 "active": True, "is_admin": True, "is_primary": False,
                 "emails": ["root@example.com"]},
        "family": {"user_id": "family", "display_name": "Famiglia", "kind": "shared",
                   "active": True, "is_admin": False, "is_primary": False,
                   "emails": []},
        "helper": {"user_id": "helper", "display_name": "Helper", "kind": "agent",
                   "active": True, "is_admin": False, "is_primary": False,
                   "emails": []},
        "sara": {"user_id": "sara", "display_name": "Sara", "kind": "human",
                 "active": False, "is_admin": False, "is_primary": False,
                 "emails": ["sara@example.com"]},
    },
    # Le vecchie appartenenze restano nello snapshot: il resolver NON deve
    # leggerle, e questo test lo verifica indirettamente (bob non vede helper
    # pur essendo entrambi in `family` qui dentro).
    "groups": {"alice": ["family"], "bob": ["family"], "helper": ["family"]},
}

GRANTS = [
    # appartenenze al contenitore condiviso
    ("alice", "family", MODE_MEMBER, "root", None),
    ("bob", "family", MODE_MEMBER, "root", None),
    # l'agente è visibile a Alice e a nessun altro: è il caso da dimostrare
    ("alice", "helper", MODE_READER, "root", None),
    # grant verso un utente disattivato: non deve contare
    ("bob", "sara", MODE_READER, "root", None),
]


def make(registry=None, grants=None, **kw):
    reg = REGISTRY if registry is None else registry
    rows = GRANTS if grants is None else grants
    return ScopeResolver(lambda: reg, lambda: list(rows), **kw)


# ── Isolamento di base ───────────────────────────────────────────────────────

def test_isolation_is_the_default():
    """Due persone senza alcun grant reciproco non si vedono."""
    r = make()
    assert r.scopes_of("alice") == {"alice", "family", "helper"}
    assert r.scopes_of("bob") == {"bob", "family"}
    assert not r.can_read("alice", "bob")
    assert not r.can_read("bob", "alice")


def test_no_grants_at_all_means_only_self():
    r = make(grants=[])
    assert r.scopes_of("alice") == {"alice"}
    assert r.visible_users("alice") == [r.visible_users("alice")[0]]


def test_membership_of_a_shared_group():
    r = make()
    assert r.can_read("alice", "family")
    assert r.can_read("bob", "family")
    assert r.relation("alice", "family") == REL_MEMBER


def test_membership_is_not_transitive_between_members():
    """Stare nello stesso gruppo non è un permesso reciproco: `family` non è
    un ponte fra Alice e Bob."""
    r = make()
    assert r.can_read("alice", "family") and r.can_read("bob", "family")
    assert not r.can_read("alice", "bob")
    assert "bob" not in r.scopes_of("alice")


# ── Il caso che oggi non funziona ────────────────────────────────────────────

def test_agent_visible_to_one_person_only():
    """Helper è visibile a Alice e NON a Bob.

    Con la vecchia regola (visibilità dedotta dalla co-appartenenza a `family`)
    era impossibile: alice, bob e helper sono tutti e tre in `family`, quindi
    o lo vedevano entrambi o nessuno. Qui la differenza è un grant `reader`.
    """
    r = make()
    assert r.can_read("alice", "helper")
    assert not r.can_read("bob", "helper")

    # e non trapela nemmeno l'esistenza dell'agente
    assert "helper" in [u["user_id"] for u in r.visible_users("alice")]
    assert "helper" not in [u["user_id"] for u in r.visible_users("bob")]

    # lo snapshot del registro contiene le vecchie appartenenze: se il resolver
    # le leggesse, questo test fallirebbe
    assert "family" in REGISTRY["groups"]["helper"]


def test_agent_visibility_follows_the_grant_not_the_group():
    """Concesso anche a Bob, l'agente diventa visibile a entrambe. La leva è
    il grant, non l'appartenenza."""
    r = make(grants=GRANTS + [("bob", "helper", MODE_READER, "root", None)])
    assert r.can_read("alice", "helper")
    assert r.can_read("bob", "helper")


# ── Amministratore ───────────────────────────────────────────────────────────

def test_admin_sees_everything_active():
    r = make()
    assert r.scopes_of("root") == {"alice", "bob", "root", "family", "helper"}
    assert r.can_read("root", "helper") and r.can_read("root", "bob")
    # ma non un account disattivato: la revoca vale anche per lui
    assert not r.can_read("root", "sara")
    assert r.relation("root", "bob") == REL_ADMIN


def test_admin_is_a_shortcut_not_a_separate_branch():
    """Senza il flag, lo stesso utente ricade nelle regole di tutti."""
    reg = {**REGISTRY, "users": {**REGISTRY["users"],
                                 "root": {**REGISTRY["users"]["root"], "is_admin": False}}}
    assert make(registry=reg).scopes_of("root") == {"root"}


# ── Utenti disattivati ───────────────────────────────────────────────────────

def test_grant_towards_a_deactivated_user_does_not_count():
    r = make()
    assert not r.can_read("bob", "sara")
    assert "sara" not in r.scopes_of("bob")
    assert "sara" not in [u["user_id"] for u in r.visible_users("bob")]


def test_a_deactivated_user_loses_even_their_own_scope():
    r = make(grants=GRANTS + [("sara", "family", MODE_MEMBER, "root", None)])
    assert r.scopes_of("sara") == set()
    assert r.merge_scopes("sara") == []


def test_unknown_user_gets_nothing():
    r = make()
    assert r.scopes_of("nessuno") == set()
    assert r.scopes_of("") == set()
    assert not r.can_read("alice", "")


# ── visible_users ────────────────────────────────────────────────────────────

def test_visible_users_never_leaks_other_peoples_emails():
    r = make()
    for actor in ("alice", "bob", "root"):     # root è amministratore
        rows = r.visible_users(actor)
        for row in rows:
            if row["user_id"] == actor:
                assert row["emails"] == REGISTRY["users"][actor]["emails"]
            else:
                assert "emails" not in row, f"{actor} vede le email di {row['user_id']}"
    # nessun indirizzo altrui compare da nessuna parte nel payload
    blob = repr(r.visible_users("root"))
    assert "second@example.com" not in blob
    assert "owner@example.com" not in blob


def test_visible_users_asymmetric_fields():
    r = make()
    rows = {u["user_id"]: u for u in r.visible_users("alice")}
    me = rows["alice"]
    assert me["is_self"] and me["relation"] == REL_SELF
    assert me["memberships"] == ["family"] and me["is_admin"] is False
    other = rows["helper"]
    assert other["is_self"] is False and other["relation"] == REL_READER
    assert set(other) == {"user_id", "display_name", "kind", "active",
                          "relation", "is_self"}
    assert "memberships" not in other and "is_admin" not in other


def test_visible_users_self_comes_first():
    r = make()
    assert r.visible_users("bob")[0]["user_id"] == "bob"


def test_visible_users_of_an_unknown_actor_is_empty():
    assert make().visible_users("nessuno") == []


# ── Compatibilità con server.py ──────────────────────────────────────────────

def test_merge_scopes_matches_the_legacy_shape():
    """`[user] + gruppi condivisi attivi`, l'utente sempre per primo."""
    r = make()
    assert r.merge_scopes("alice") == ["alice", "family"]
    assert r.merge_scopes("bob") == ["bob", "family"]
    assert isinstance(r.merge_scopes("alice"), list)
    # niente agenti: quelli passano da expand_scopes()
    assert "helper" not in r.merge_scopes("alice")


def test_expand_scopes_orders_self_then_groups_then_the_rest():
    r = make()
    assert r.expand_scopes("alice") == ["alice", "family", "helper"]
    assert r.expand_scopes("bob") == ["bob", "family"]
    assert set(r.expand_scopes("alice")) == r.scopes_of("alice")


def test_legacy_bridge_converts_memberships_only():
    grants = grants_from_legacy_registry(REGISTRY)
    assert all(g.mode == MODE_MEMBER for g in grants)
    assert Grant("alice", "family", MODE_MEMBER, "legacy") in grants
    r = make(grants=grants)
    # il ponte NON reintroduce la regola sugli agenti
    assert not r.can_read("alice", "helper")
    assert not r.can_read("bob", "helper")


# ── Scritture ────────────────────────────────────────────────────────────────

class FakeCursor:
    def __init__(self, log): self.log = log
    def execute(self, sql, params=None): self.log.append((sql, params))
    def __enter__(self): return self
    def __exit__(self, *a): return False


class FakeConn:
    """Connessione finta: registra, non parla con nessun database."""
    def __init__(self): self.log = []
    def cursor(self): return FakeCursor(self.log)


def test_grant_is_pure_without_a_connection():
    r = make()
    stmt = r.grant("bob", "helper", MODE_READER, granted_by="root")
    assert "INSERT INTO brain_scope_grants" in stmt.sql
    assert stmt.params == ("bob", "helper", "reader", "root")
    # nessuna scrittura: il resolver vede ancora il mondo di prima
    assert not r.can_read("bob", "helper")


def test_grant_executes_on_an_injected_connection():
    r, conn = make(), FakeConn()
    r.grant("bob", "helper", MODE_READER, granted_by="root", conn=conn)
    assert len(conn.log) == 1 and conn.log[0][1][0] == "bob"


def test_revoke_sql():
    assert revoke_sql("alice", "helper").params == ("alice", "helper")
    assert revoke_sql("alice", "helper", MODE_READER).params == \
        ("alice", "helper", "reader")


@pytest.mark.parametrize("args", [
    ("alice", "alice", MODE_READER),      # a sé stessi
    ("alice", "", MODE_READER),            # oggetto mancante
    ("alice", "helper", "owner"),          # mode inesistente
])
def test_grant_sql_rejects_nonsense(args):
    with pytest.raises(ScopeError):
        grant_sql(*args)


def test_grant_validates_against_the_registry():
    r = make()
    with pytest.raises(ScopeError):
        r.grant("alice", "sara", MODE_READER)          # oggetto disattivato
    with pytest.raises(ScopeError):
        r.grant("nessuno", "family", MODE_MEMBER)       # soggetto sconosciuto
    with pytest.raises(ScopeError):
        r.grant("alice", "bob", MODE_MEMBER)        # member su una persona
    with pytest.raises(ScopeError):
        r.grant("family", "alice", MODE_READER)        # un gruppo non legge


# ── Grant: lettura, forme delle righe, cache ─────────────────────────────────

def test_grants_of_reports_both_directions():
    r = make()
    rows = r.grants_of("helper")
    assert rows == [{"subject": "alice", "object": "helper", "mode": "reader",
                     "granted_by": "root", "created_at": None,
                     "direction": "incoming"}]
    dirs = {g["direction"] for g in r.grants_of("alice")}
    assert dirs == {"outgoing"}


def test_rows_may_be_tuples_dicts_or_grants():
    rows = [("alice", "family", MODE_MEMBER),
            {"subject": "alice", "object": "helper", "mode": MODE_READER},
            Grant("bob", "family", MODE_MEMBER)]
    r = make(grants=rows)
    assert r.scopes_of("alice") == {"alice", "family", "helper"}
    assert r.scopes_of("bob") == {"bob", "family"}


def test_malformed_rows_are_ignored_never_interpreted():
    r = make(grants=[("alice", "family", "qualcosa"), ("", "family", MODE_MEMBER),
                     ("alice", "", MODE_MEMBER)])
    assert r.scopes_of("alice") == {"alice"}


def test_ids_are_normalized_to_lowercase():
    r = make(grants=[("  ALICE ", "Family", "MEMBER")])
    assert r.can_read("Alice", "FAMILY")


def test_snapshot_is_cached_and_invalidated():
    calls = {"reg": 0, "grants": 0}

    def reg():
        calls["reg"] += 1
        return REGISTRY

    def grants():
        calls["grants"] += 1
        return GRANTS

    now = [1000.0]
    r = ScopeResolver(reg, grants, ttl=60.0, clock=lambda: now[0])
    for _ in range(5):
        r.scopes_of("alice")
    assert calls == {"reg": 1, "grants": 1}

    now[0] += 61            # scaduta
    r.scopes_of("alice")
    assert calls == {"reg": 2, "grants": 2}

    r.invalidate()          # esplicita, dopo una scrittura
    r.scopes_of("alice")
    assert calls == {"reg": 3, "grants": 3}


def test_writing_through_the_resolver_invalidates_the_cache():
    rows = list(GRANTS)
    r = ScopeResolver(lambda: REGISTRY, lambda: list(rows))
    assert not r.can_read("bob", "helper")
    conn = FakeConn()
    r.grant("bob", "helper", MODE_READER, conn=conn)
    rows.append(("bob", "helper", MODE_READER, "root", None))   # il "DB"
    assert r.can_read("bob", "helper")


# ── memberships(): /v1/me and the default scope of app tokens ────────────────

def test_memberships_come_from_the_grants():
    r = make()
    assert r.memberships("alice") == ["family"]
    assert r.memberships("bob") == ["family"]
    assert r.memberships("sara") == [] and r.memberships("nobody") == []


def test_memberships_fall_back_to_the_legacy_groups():
    """Grants not (yet) written for a group the registry lists: still a
    membership, so the dashboard never builds an app token without it."""
    r = make(grants=[])
    assert r.memberships("alice") == ["family"]
    # an agent is never a membership, a deactivated group neither
    reg = dict(REGISTRY, groups={"alice": ["family", "helper", "sara"]})
    assert make(registry=reg, grants=[]).memberships("alice") == ["family"]
