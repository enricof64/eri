# SPDX-License-Identifier: AGPL-3.0-only
"""Shared HTTP client.

A single AsyncClient per process (connection pool reused: at these
latencies an extra TCP handshake per call shows). Tests replace
`TRANSPORT` with an httpx.MockTransport and call `reset()`.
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
