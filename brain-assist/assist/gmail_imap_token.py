# SPDX-License-Identifier: MPL-2.0
"""The FULL-mailbox access token for one person's Gmail IMAP, from eri-brain-api (`POST .../imap-token`).

Kept apart from `gmail_token` (the REST read/write tokens) on purpose: a different route, a different cache, and a
different failure mapping, so a REST code path can never be handed this token by mistake. Memory only, never logged,
never part of an exception message. eri-brain-api mints it only when the operator released `gmail_imap`, the person
enabled it for this account and Google granted the scope (403 `google.imap_not_enabled` otherwise); this process never
sees a refresh token and never names the scope.
"""
import time
from typing import Dict, Tuple

from . import gmail_errors as E
from .errors import ApiError

_TOK: Dict[Tuple[str, str], Tuple[str, float]] = {}


def reset() -> None:
    _TOK.clear()


def forget_imap_token(user: str, account_id: str) -> None:
    _TOK.pop((user, account_id), None)


async def fetch_imap_token(user: str, account_id: str, *, fresh: bool = False) -> str:
    key = (user, account_id)
    hit = _TOK.get(key)
    if hit and not fresh and hit[1] > time.time() + 60:
        return hit[0]
    from . import brain
    try:
        d = await brain._req("POST", brain._m(f"/v1/internal/google/mail/{user}/{account_id}/imap-token"), timeout=15)
    except ApiError as e:
        _TOK.pop(key, None)
        up = getattr(e, "upstream_code", "") or ""
        if up == "google.needs_reauth":
            raise E.NeedsReauth("Google no longer accepts this connection: reconnect it in Settings > Connected modules > Google")
        if up in ("google.imap_not_enabled", "google.scope_missing") or e.status_code == 403:
            raise E.NotEnabled("reading this Gmail over IMAP is not enabled (operator release, your opt-in and Google's grant are all needed)")
        if e.status_code == 429 or up == "google.rate_limited":
            raise E.RateLimited("Google asked to slow down: try again in a minute")
        raise E.GmailError("Google could not be reached")
    tok = str((d or {}).get("access_token") or "")
    if not tok:
        raise E.GmailError("Google sent no access token")
    try:
        ttl = int((d or {}).get("expires_in") or 600)
    except (TypeError, ValueError):
        ttl = 600
    _TOK[key] = (tok, time.time() + max(60, min(ttl, 3600)))
    return tok
