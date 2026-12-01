# SPDX-License-Identifier: AGPL-3.0-only
"""Unified authorization for the Second Brain services.

    from brain_core.auth import Actor, deps

    deps.configure(registry_reader=registry, mcp_verifier=verify_mcp_token)

    @app.get("/v1/users/{user_id}/services")
    def list_services(user_id: str, act: Actor = Depends(deps.self_or_admin())):
        ...

`deps` importa FastAPI; `actor` e `headers` no, così restano usabili (e
testabili) anche fuori da un servizio web — è il motivo per cui `deps` NON
viene importato qui: `from brain_core.auth import Actor` non deve fallire in
un processo senza FastAPI.
"""
from .actor import (
    SCOPE_ALL,
    VIA_ADMIN_TOKEN,
    VIA_IMPERSONATION,
    VIA_LAN,
    VIA_MCP_TOKEN,
    VIA_OIDC,
    VIA_SERVICE_TOKEN,
    Actor,
    ActorResolver,
    AuthConfig,
    McpTokenVerifier,
    Registry,
    RegistryReader,
    with_scopes,
)
from .headers import (
    H_ADMIN_TOKEN,
    H_AUTHORIZATION,
    H_FORWARDED_EMAIL,
    MCP_TOKEN_PREFIX,
    bearer,
    is_forwarded,
    lower_headers,
    strip_forwarded,
)

__all__ = [
    "Actor", "ActorResolver", "AuthConfig", "Registry",
    "RegistryReader", "McpTokenVerifier", "with_scopes",
    "SCOPE_ALL", "VIA_OIDC", "VIA_ADMIN_TOKEN", "VIA_MCP_TOKEN",
    "VIA_SERVICE_TOKEN",
    "H_ADMIN_TOKEN", "H_AUTHORIZATION", "H_FORWARDED_EMAIL",
    "MCP_TOKEN_PREFIX", "bearer", "is_forwarded", "lower_headers",
    "strip_forwarded",
]
