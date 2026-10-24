"""Client HTTP condiviso.

Un solo AsyncClient per processo (pool di connessioni riusato: a queste
latenze un handshake TCP in piu' per chiamata si vede). I test sostituiscono
`TRANSPORT` con un httpx.MockTransport e chiamano `reset()`.
"""
from __future__ import annotations

from typing import Optional

import httpx

TRANSPORT: Optional[httpx.AsyncBaseTransport] = None
_client: Optional[httpx.AsyncClient] = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            transport=TRANSPORT,
            timeout=httpx.Timeout(30.0, connect=5.0),
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
            follow_redirects=False,
        )
    return _client


def reset(transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
    global TRANSPORT, _client
    TRANSPORT = transport
    _client = None


async def aclose() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
