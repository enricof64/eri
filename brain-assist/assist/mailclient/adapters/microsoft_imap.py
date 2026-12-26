# SPDX-License-Identifier: MPL-2.0
"""Outlook.com and Microsoft 365 over IMAP + OAuth (XOAUTH2), READ ONLY here (roadmap M7).

The generic `ImapAdapter` does the reading (normal folders, IDLE-less polling, CONDSTORE when announced); this subclass only
changes how the connection signs in:

* **XOAUTH2 with a short access token** from eri-brain-api (`microsoft_mail_token`), fetched asynchronously BEFORE the blocking
  work and read by the connect closure; the refresh token never reaches this process.
* **The host is pinned** to `outlook.office365.com:993` with verified TLS. It is never read from a row or a setting: a bearer
  token must not be sendable to a configurable host.
* **A refused sign-in** gets one retry with a fresh token; a second refusal is `mail.needs_reauth` for the person, not the
  generic 30-minute password pause (a refused OAuth token is not a wrong password).
* **No IDLE** in this slice: the sync polls, so there is no second long-lived connection holding an expiring token.
"""
from __future__ import annotations

import imaplib
import ssl
from typing import Any, Awaitable, Callable, Optional

from .. import backend as B
from . import imap as I
from .gmail_imap import authenticate

HOST, PORT = "outlook.office365.com", 993


def _default_client() -> Any:
    return imaplib.IMAP4_SSL(HOST, PORT, ssl_context=ssl.create_default_context(), timeout=60)


class MicrosoftImapAdapter(I.ImapAdapter):
    kind = "microsoft_imap"
    _idle_ok = False

    def __init__(self, user: str, account_id: str, *, email: str = "",
                 token_provider: Optional[Callable[[bool], Awaitable[str]]] = None,
                 client_factory: Optional[Callable[[], Any]] = None):
        self.user, self.account_id, self.email = user, account_id, (email or "").strip()
        self._factory = client_factory or _default_client
        self._pending = ""
        if token_provider is None:
            from ... import microsoft_mail_token as T
            token_provider = lambda fresh: T.fetch_token(user, account_id, "imap", fresh=fresh)  # noqa: E731
        self._token_provider = token_provider
        super().__init__(I.ImapConfig(host=HOST, port=PORT, login=self.email, own=self.email), connect=self._signed_in)

    def _signed_in(self, _cfg: Any) -> Any:
        """Blocking, called in the worker thread: a verified-TLS client signed in with the token fetched just before."""
        c = self._factory()
        try:
            authenticate(c, self.email, self._pending, "XOAUTH2")
        except BaseException:
            try:
                c.shutdown()
            except Exception:  # noqa: BLE001
                pass
            raise
        return c

    async def _run(self, fn: Callable[[I.ReadGuard], Any]) -> Any:
        fresh = False
        while True:
            if self._g is None:
                self._pending = await self._token_provider(fresh)
                self._login_until = 0.0
            try:
                return await super()._run(fn)
            except B.MailError as e:
                if e.code != "mail.login_failed":
                    raise
                self._pending = ""
                from ... import microsoft_mail_token as T
                T.forget(self.user, self.account_id, "imap")
                if fresh:
                    raise B.MailError("mail.needs_reauth", "Microsoft refused the sign-in: reconnect the account") from None
                fresh = True
