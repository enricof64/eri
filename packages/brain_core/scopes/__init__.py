# SPDX-License-Identifier: AGPL-3.0-only
"""Visibility resolution for the Second Brain.

    from brain_core.scopes import ScopeResolver, SELECT_GRANTS_SQL

    scopes = ScopeResolver(registry_reader=registry, grants_reader=read_grants)
    scopes.can_read("alice", "assistant")     # → True per grant esplicito
    scopes.merge_scopes("alice")           # → ["alice", "family"]

Il pacchetto non importa FastAPI né `server.py`: registro e grant arrivano come
callable iniettate, quindi lo stesso codice gira in mem0-api, in eri-rag-api,
nei server MCP e nei test senza database.
"""
from .resolver import (
    GRANTS_TABLE,
    MODE_MEMBER,
    MODE_READER,
    MODES,
    REL_ADMIN,
    REL_MEMBER,
    REL_READER,
    REL_OWNER,
    REL_SELF,
    SELECT_GRANTS_SQL,
    Grant,
    GrantsReader,
    RegistryReader,
    ScopeError,
    ScopeResolver,
    Statement,
    grant_sql,
    grants_from_legacy_registry,
    norm_id,
    revoke_sql,
)
from . import ownership  # noqa: E402,F401
from . import spaces  # noqa: E402,F401

__all__ = [
    "ScopeResolver", "Grant", "Statement", "ScopeError",
    "RegistryReader", "GrantsReader",
    "grant_sql", "revoke_sql", "grants_from_legacy_registry", "norm_id",
    "MODE_MEMBER", "MODE_READER", "MODES",
    "REL_SELF", "REL_OWNER", "REL_MEMBER", "REL_READER", "REL_ADMIN",
    "GRANTS_TABLE", "SELECT_GRANTS_SQL",
]
