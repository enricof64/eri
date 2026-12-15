# SPDX-License-Identifier: MPL-2.0
"""The access token for one person's Gmail, from eri-brain-api (SPEC §824). Memory only, never logged.

eri-brain-api holds the sealed refresh token and renews it; this process only ever sees an access token of about
an hour. A revoked grant comes back as 409 `google.needs_reauth` and is raised as `NeedsReauth`.
"""
import time
from typing import Dict, Tuple

from . import gmail_errors as E
from .errors import ApiError

_TOK: Dict[Tuple[str, str], Tuple[str, float]] = {}


def reset() -> None:
    _TOK.clear()


async def fetch_token(user: str, account_id: str, *, fresh: bool = False) -> str:
    key = (user, account_id)
    hit = _TOK.get(key)
    if hit and not fresh and hit[1] > time.time() + 60:
        return hit[0]
    from . import brain
    try:
        d = await brain._req("POST", brain._m(f"/v1/internal/google/mail/{user}/{account_id}/token"), timeout=15)
    except ApiError as e:
        up = getattr(e, "upstream_code", "") or ""
        if up == "google.needs_reauth":
            raise E.NeedsReauth("Google no longer accepts this connection: reconnect it in Settings > Connected modules > Google")
        if up == "google.mail_not_enabled" or e.status_code == 403:
            raise E.NotEnabled("mail access is not enabled for this Google account")
        if e.status_code == 429 or up == "google.rate_limited":
            raise E.RateLimited("Google asked to slow down: try again in a minute")
        raise E.GmailError("Google could not be reached")
    tok = str((d or {}).get("access_token") or "")
    if not tok:
        raise E.GmailError("Google sent no access token")
    _TOK[key] = (tok, time.time() + int((d or {}).get("expires_in") or 600))
    return tok


def forget_token(user: str, account_id: str) -> None:
    _TOK.pop((user, account_id), None)
