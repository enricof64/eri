# SPDX-License-Identifier: MPL-2.0
"""Who may call the ERI Finance routes: a person's own token, never an unrestricted (`all`) one.

An `all`-scope token speaks for every person on the server and, in the principal the routes receive, carries no owner. The
finance screens, writes and source switches are one person's money, so they refuse it with 403 `finance.token_unrestricted`
(a token scoped to the person, the phone app's token and the web login are unaffected). Approving what these routes ask for is a
separate, stricter rule: see `approvals.PHONE_ONLY_PREFIX`.
"""
from __future__ import annotations

from fastapi import Depends

from ..auth import Principal, require_principal
from ..errors import ApiError


async def require_finance_principal(p: Principal = Depends(require_principal)) -> Principal:
    if p.unrestricted:
        raise ApiError(403, "finance.token_unrestricted",
                       "this token is not tied to one person (scope `all`): use a token issued for the person, or the app")
    return p
