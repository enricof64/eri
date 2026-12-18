# SPDX-License-Identifier: MPL-2.0
"""`GET /v1/internal/capabilities`: what this process can say about the optional modules, for eri-brain-api.

eri-brain-api owns the public `GET /v1/capabilities` (SPEC «Modular core»); the part only brain-assist knows —
which of its switches are on (finance screens, ERI Mail, Crews, «Serve a te»), whether a health or finance tool
server is registered, and what the add-ons it can reach declare — comes from here, with the same internal service
token as `/v1/internal/tasks`. Container to container only: the dashboard's `/assist/` allowlist does not list it.
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends

from . import modules
from .internal import require_internal

router = APIRouter(prefix="/v1/internal", dependencies=[Depends(require_internal)])


@router.get("/capabilities")
async def capabilities() -> Dict[str, Any]:
    import asyncio
    # manifest fetches are blocking urllib calls (cached for a minute, 3 s timeout): keep them off the event loop
    return await asyncio.to_thread(modules.report)


@router.get("/mail/host-accounts")
async def mail_host_accounts() -> Dict[str, Any]:
    """The mailbox names of the host's own mail config: what eri-brain-api checks the assistant-mailbox setting against
    (SPEC 0841). Names only, read-only, internal token."""
    import asyncio
    from . import himalaya
    return {"accounts": await asyncio.to_thread(himalaya.host_account_names)}
