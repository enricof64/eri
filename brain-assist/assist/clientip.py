# SPDX-License-Identifier: AGPL-3.0-only
"""The address a rate limit should count: the real client, never a spoofable header.

Behind Caddy / Traefik / nginx every request reaches brain-assist from the proxy's own address, so a per-address
limit becomes one global bucket (ten login attempts a minute from ANYONE lock everyone out). The proxy says who
the client was in `X-Forwarded-For` / `X-Real-IP`, but those headers are only believable when the socket peer
IS that proxy.

`ASSIST_TRUSTED_PROXIES` (comma-separated IPs / CIDRs, default EMPTY = trust nothing, the previous behaviour):
when the peer is inside it, the client is the right-most `X-Forwarded-For` entry that is NOT itself a trusted
proxy (what a client can append to the left of that is ignored); `X-Real-IP` is the fallback when there is no
usable `X-Forwarded-For`. From any other peer the headers are ignored entirely.

If uvicorn's own `FORWARDED_ALLOW_IPS` already rewrote `request.client` to the real client, the peer is no longer
a trusted proxy and nothing is done twice.
"""
from __future__ import annotations

import ipaddress
import os
from collections import deque
from typing import Dict, List

_cache: dict = {"raw": None, "nets": []}


def trusted_proxies() -> List:
    raw = os.environ.get("ASSIST_TRUSTED_PROXIES") or ""
    if _cache["raw"] != raw:
        nets = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                continue
        _cache["raw"], _cache["nets"] = raw, nets
    return _cache["nets"]


def _addr(text: str):
    try:
        return ipaddress.ip_address((text or "").strip().strip("[]").split("%", 1)[0])
    except ValueError:
        return None


def _trusted(addr, nets) -> bool:
    return addr is not None and any(addr in n for n in nets)


def client_ip(request) -> str:
    peer = request.client.host if getattr(request, "client", None) else ""
    nets = trusted_proxies()
    if not peer or not nets or not _trusted(_addr(peer), nets):
        return peer or "?"
    chain = [p for p in (request.headers.get("x-forwarded-for") or "").split(",") if p.strip()]
    for hop in reversed(chain[-32:]):                 # from the proxy side inwards
        a = _addr(hop)
        if a is None:
            return peer                               # a garbled hop: do not guess, count the proxy
        if not _trusted(a, nets):
            return str(a)
    real = _addr(request.headers.get("x-real-ip") or "")
    return str(real) if real is not None else peer


def prune(by_ip: Dict[str, deque], now: float, window: float, cap: int = 1000) -> None:
    """Forget addresses with nothing inside the window; if still over `cap`, the oldest go (bounded memory)."""
    if len(by_ip) <= cap:
        return
    for k in [k for k, q in by_ip.items() if not q or now - q[-1] > window]:
        by_ip.pop(k, None)
    while len(by_ip) > cap:
        by_ip.pop(next(iter(by_ip)), None)
