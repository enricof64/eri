# SPDX-License-Identifier: MPL-2.0
"""The read-only service token as the REAL actor resolver sees it (stage 1 of docs/dev/service-token-narrowing.md):
an `sbmcp_` row named `internal-services-ro`, scope all. It must resolve to an unrestricted, non-service, non-admin
actor, so that `/v1/internal/*` (require_service, by name) stays closed to it."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "packages"))

from brain_core.auth.actor import (SCOPE_ALL, VIA_MCP_TOKEN, ActorResolver,  # noqa: E402
                                   AuthConfig)

REG = {"primary": "alice", "users": {"alice": {"user_id": "alice", "kind": "human", "active": True,
                                               "is_admin": True, "emails": []}}, "groups": {}}


def _resolver():
    def verify(token):
        return {"valid": True, "name": "internal-services-ro", "user_scope": "all",
                "allowed_scopes": ["all"], "primary": "alice"}
    return ActorResolver(lambda: REG, config=AuthConfig(), mcp_verifier=verify)


def test_ro_row_resolves_to_a_non_service_unrestricted_actor():
    act = _resolver().resolve_headers({"Authorization": "Bearer sbmcp_ro"})
    assert act.via == VIA_MCP_TOKEN and act.scopes == [SCOPE_ALL]
    assert act.unrestricted and not act.is_admin
    assert act.service is False          # not in BRAIN_SERVICE_TOKEN_NAMES: no /v1/internal/*, no space narrowing
