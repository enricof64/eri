# SPDX-License-Identifier: MPL-2.0
"""SSRF guard for the URLs a person typed into a connector (Wealthfolio, Open-Wearables,
Immich, Mealie, ...) and that eri-brain-api then calls from inside the Docker network.

A member can save any URL in their own profile. Without a guard the "Prova" button and the
live feeds are a way to reach 169.254.169.254, brain-assist, a database's HTTP admin or any
LAN host, and to read the answer back. The rules are `brain_core.netguard`'s:

  * http/https only, no credentials in the URL;
  * the host is resolved ONCE and every address must be public, unless it is inside
    OUTBOUND_ALLOWED_NETWORKS / OUTBOUND_ALLOWED_HOSTS (the allowlist the other connectors
    already use); cloud metadata is refused even then;
  * the connection goes to the vetted address (`Target.pinned`): DNS rebinding between the
    check and the connection cannot redirect it;
  * redirects are never followed.

Whose URL is it? The administrator (the operator of the server) configures the instance's
own services on the LAN, so their URLs are trusted and need no allowlist: nothing changes for
the owner's Wealthfolio, Monica or Open-Wearables. Every other person's URL is vetted. A URL
that comes from the server's environment (not from a person) is passed with `trusted=True`.

The refusal never says WHY (an address, a resolver error): that text would turn the button
into a port and name scanner.
"""
from __future__ import annotations

import logging
from typing import Optional

import httpx
from brain_core import netguard
from fastapi import HTTPException

from .identity import registry

log = logging.getLogger("brain_api.connector_guard")

KIND = "connector"


class ConnectorURLBlocked(HTTPException):
    def __init__(self):
        super().__init__(403, "this connector's address is not allowed",
                         headers={"X-Error-Code": "connector.url_blocked"})


def is_trusted(user: str) -> bool:
    """URLs saved by an administrator (the server's operator) are not vetted."""
    try:
        return bool(registry()["users"].get((user or "").strip().lower(), {}).get("is_admin"))
    except Exception:  # noqa: BLE001 - an unreadable registry never relaxes the guard
        return False


async def vet(url: str, user: str, *, trusted: Optional[bool] = None) -> Optional[netguard.Target]:
    """The pinned target of `url`, or None when the guard does not apply (trusted, mode off or
    `warn`). Raises ConnectorURLBlocked when it must not be contacted."""
    mode = netguard.mode_for(KIND)
    if mode == "off":
        return None
    if trusted is None:
        trusted = is_trusted(user)
    try:
        if trusted:
            netguard.parse(url)          # syntax only: scheme, host, no credentials
            return None
        return await netguard.vet(url)
    except netguard.BlockedURL as e:
        if mode == "warn" and not trusted:
            log.warning("connector guard (warn): host %s would be refused: %s",
                        netguard._host_of(url), e)
            return None
        raise ConnectorURLBlocked() from None


class _GuardTransport(httpx.AsyncBaseTransport):
    def __init__(self, user: str, trusted: Optional[bool]):
        self._inner = httpx.AsyncHTTPTransport()
        self._user, self._trusted = user, trusted

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        t = await vet(str(request.url), self._user, trusted=self._trusted)
        if t is not None:
            url, headers, ext = t.pinned()
            request.url = httpx.URL(url)
            request.headers["Host"] = headers["Host"]
            request.extensions.update(ext)
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def client(user: str, *, trusted: Optional[bool] = None, **kw) -> httpx.AsyncClient:
    """An AsyncClient whose every request is vetted and pinned (no redirects followed)."""
    kw.setdefault("follow_redirects", False)
    if netguard.mode_for(KIND) == "off":
        return httpx.AsyncClient(**kw)
    return httpx.AsyncClient(transport=_GuardTransport(user, trusted), **kw)
