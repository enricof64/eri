# SPDX-License-Identifier: MPL-2.0
"""Access tokens for one person's Microsoft mailbox, from eri-brain-api (`POST /v1/internal/microsoft/mail/<user>/<account>/token`).

Same shape as `gmail_imap_token`: memory only, never logged, never part of an exception message. The refresh token stays in
eri-brain-api; this process only ever holds an access token of about an hour, narrowed there to ONE permission. The cache is
keyed by (user, account, use) so a token minted for reading is never handed to the send path, and the other way round.
"""
import time
from typing import Dict, Tuple

from .errors import ApiError
from .mailclient import backend as B

USES = ("imap", "send")
_TOK: Dict[Tuple[str, str, str], Tuple[str, float]] = {}


def reset() -> None:
    _TOK.clear()


def forget(user: str, account_id: str, use: str = "") -> None:
    for u in ([use] if use else USES):
        _TOK.pop((user, account_id, u), None)


async def fetch_token(user: str, account_id: str, use: str = "imap", *, fresh: bool = False) -> str:
    """The access token for `use` (`imap` or `send`). MailError codes: `mail.needs_reauth` (Microsoft no longer accepts the
    grant), `mail.not_enabled` (operator, person or Microsoft's grant is missing), `mail.rate_limited`, `mail.provider`."""
    if use not in USES:
        raise B.MailError("mail.provider", "unknown Microsoft token use")
    key = (user, account_id, use)
    hit = _TOK.get(key)
    if hit and not fresh and hit[1] > time.time() + 60:
        return hit[0]
    from . import brain
    try:
        d = await brain._req("POST", brain._m(f"/v1/internal/microsoft/mail/{user}/{account_id}/token"), json={"use": use}, timeout=15)
    except ApiError as e:
        _TOK.pop(key, None)
        up = getattr(e, "upstream_code", "") or ""
        if up == "microsoft.needs_reauth":
            raise B.MailError("mail.needs_reauth", "Microsoft no longer accepts this connection: reconnect the account") from None
        if up in ("microsoft.mail_not_enabled",) or e.status_code == 403:
            raise B.MailError("mail.not_enabled", "this Microsoft mailbox is not enabled for this use") from None
        if e.status_code == 429 or up == "microsoft.rate_limited":
            raise B.MailError("mail.rate_limited", "Microsoft asked to slow down: try again in a minute") from None
        raise B.MailError("mail.provider", "Microsoft could not be reached") from None
    tok = str((d or {}).get("access_token") or "")
    if not tok:
        raise B.MailError("mail.provider", "Microsoft sent no access token")
    try:
        ttl = int((d or {}).get("expires_in") or 600)
    except (TypeError, ValueError):
        ttl = 600
    _TOK[key] = (tok, time.time() + max(60, min(ttl, 3600)))
    return tok
