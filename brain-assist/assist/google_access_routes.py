# SPDX-License-Identifier: AGPL-3.0-only
"""`GET /v1/google/access`: how ERI reaches Google Workspace, and whether the MCP road works (SPEC §866).

Administrators only (an install-wide diagnostic, like the other source diagnostics). It shows the access mode
(`GOOGLE_ACCESS`), whether Google's `tools/list` answers (no token needed: only proves the endpoint is up), and, with
`probe` (default), ONE authenticated read-only call per product on the caller's own connected account: that is what
shows that the MCP service is enabled in the Cloud project and the OAuth client is marked «AI-powered agent». The first
error is in `first_error`. Nothing here writes, and no token or Google body is returned.
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends

from . import authz, google_mcp
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter()


@router.get("/v1/google/access")
async def google_access(probe: bool = True, p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    if not await authz.can_administer(p):
        raise ApiError(403, "google.forbidden", "only an administrator can see how Google is reached")
    return await google_mcp.diagnose(p.user_id, probe=probe)
