# SPDX-License-Identifier: AGPL-3.0-only
"""Authentication strategies for a connected mailbox.

Callers (the mail tools, the test button, a broker consumer) never look at
`password` directly: they call `resolve_credentials(cfg)` and get a
`Credential`. `app_password`/`password` are implemented; `oauth2` is declared
and refuses with `AuthUnavailable` until it is built (see the operator guide:
it reuses the Google-connect OAuth model and needs `refresh()` to mint a
short-lived access token for XOAUTH2).

A Credential never prints its secret (`repr` hides it) and is never serialised:
it is handed to the child process / protocol client and dropped.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

DEFAULT_METHOD = "app_password"
IMPLEMENTED = ("app_password", "password")


class AuthUnavailable(Exception):
    """The configured auth method cannot be used (not built, or no secret)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code            # `oauth2_unavailable` | `incomplete` | `unknown_method`


@dataclass
class Credential:
    kind: str                       # `password` | `xoauth2`
    login: str
    secret: str = field(repr=False)
    # Hook for token-based kinds: returns a fresh Credential. Password kinds
    # have nothing to refresh and return themselves.
    refresh: Optional[Callable[[], "Credential"]] = field(default=None, repr=False)

    def fresh(self) -> "Credential":
        return self.refresh() if self.refresh else self


def method_of(cfg: Dict[str, Any]) -> str:
    return str(cfg.get("auth") or DEFAULT_METHOD).strip().lower()


def resolve_credentials(cfg: Dict[str, Any]) -> Credential:
    """Credential for a RESOLVED mailbox config (login, address, password, auth)."""
    method = method_of(cfg)
    login = str(cfg.get("login") or cfg.get("address") or "").strip()
    if method in IMPLEMENTED:
        secret = str(cfg.get("password") or "")
        if not login or not secret:
            raise AuthUnavailable("incomplete")
        return Credential("password", login, secret)
    if method == "oauth2":
        raise AuthUnavailable("oauth2_unavailable")
    raise AuthUnavailable("unknown_method")
