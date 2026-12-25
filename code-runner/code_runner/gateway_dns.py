# SPDX-License-Identifier: MPL-2.0
"""The gateway's DNS forwarder: it answers ONLY names of the allowlist (design: docs/dev/eri-code-egress-gateway.md).

The sandbox's resolver points here. Everything else gets REFUSED, so a lookup cannot carry data out
(`<data>.attacker.example`), whatever the client or the script does:

- one question, class IN, type A or AAAA; every other type (TXT, ANY, NULL, MX, CNAME...) is REFUSED;
- the name must be in the allowlist (exact or wildcard entry) and well formed: labels 1-63 characters of
  letters, digits and hyphens, no compression pointer in the question, a plain EDNS OPT record is ignored;
- the answer is resolved HERE and an address that is private, loopback, link-local... turns the whole name into
  NXDOMAIN, so the sandbox never learns an internal address either;
- a query rate limit per source address; the packets are logged as counts (the name only when it was allowed).

UDP only: a client that retries over TCP gets nothing, and an answer is never larger than the question plus a
few records, so nothing is truncated. Pure functions first (`handle_query`), a thin asyncio protocol after.
"""
from __future__ import annotations

import asyncio
import struct
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import gateway as gw

RCODE_OK, RCODE_FORMERR, RCODE_NXDOMAIN, RCODE_REFUSED = 0, 1, 3, 5
QTYPE_A, QTYPE_AAAA, QCLASS_IN = 1, 28, 1
MAX_PACKET = 512
ANSWER_TTL = 60


def parse_question(pkt: bytes) -> Tuple[int, str, int, int, bytes]:
    """(id, name, qtype, qclass, raw question bytes) of a plain single-question query. Raises ValueError otherwise (-> FORMERR)."""
    if len(pkt) < 12 or len(pkt) > MAX_PACKET:
        raise ValueError("size")
    tid, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", pkt[:12])
    if flags & 0x8000 or (flags >> 11) & 0xF != 0 or qd != 1 or an or ns or ar > 1:   # a query, opcode QUERY, 1 question
        raise ValueError("shape")
    labels: List[str] = []
    i = 12
    while True:
        if i >= len(pkt):
            raise ValueError("truncated")
        n = pkt[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 or n > 63:                       # compression pointers / extended labels never occur in a question
            raise ValueError("label")
        labels.append(pkt[i + 1:i + 1 + n].decode("ascii"))
        if len(labels[-1]) != n:
            raise ValueError("truncated")
        i += 1 + n
    if i + 4 > len(pkt):
        raise ValueError("truncated")
    qtype, qclass = struct.unpack("!HH", pkt[i:i + 4])
    if ar:                                           # only a plain OPT record (EDNS0) may follow, with a small payload
        j = i + 4
        if len(pkt) < j + 11 or pkt[j] != 0 or struct.unpack("!H", pkt[j + 1:j + 3])[0] != 41:
            raise ValueError("additional")
    return tid, ".".join(labels), qtype, qclass, pkt[12:i + 4]


def build_response(tid: int, question: bytes, qtype: int, rcode: int, addrs: Optional[List[str]] = None) -> bytes:
    import ipaddress
    recs = b""
    n = 0
    for a in addrs or []:
        ip = ipaddress.ip_address(a)
        if (qtype == QTYPE_A) != (ip.version == 4):
            continue
        recs += b"\xc0\x0c" + struct.pack("!HHIH", qtype, QCLASS_IN, ANSWER_TTL, len(ip.packed)) + ip.packed
        n += 1
    flags = 0x8000 | 0x0100 | 0x0080 | rcode        # response, RD echoed, RA
    return struct.pack("!HHHHHH", tid, flags, 1, n, 0, 0) + question + recs


def formerr(pkt: bytes) -> bytes:
    tid = struct.unpack("!H", pkt[:2])[0] if len(pkt) >= 2 else 0
    return struct.pack("!HHHHHH", tid, 0x8000 | RCODE_FORMERR, 0, 0, 0, 0)


async def handle_query(pkt: bytes, allow: gw.Allowlist, resolver: gw.Resolver) -> Tuple[bytes, str, str]:
    """(response packet, verdict, name for the log: '' unless allowed). Verdicts: ok, nxdomain, refused, formerr."""
    try:
        tid, name, qtype, qclass, question = parse_question(pkt)
    except (ValueError, UnicodeDecodeError, struct.error):
        return formerr(pkt), "formerr", ""
    try:
        host = gw.normalize_host(name)
    except gw.Denied:
        return build_response(tid, question, qtype, RCODE_REFUSED), "refused", ""
    if qclass != QCLASS_IN or qtype not in (QTYPE_A, QTYPE_AAAA) or not allow.allows(host):
        return build_response(tid, question, qtype, RCODE_REFUSED), "refused", ""
    try:
        addrs = await asyncio.wait_for(resolver(host), 5.0)
    except (OSError, asyncio.TimeoutError):
        return build_response(tid, question, qtype, RCODE_NXDOMAIN), "nxdomain", host
    if not addrs or any(gw.blocked_reason(a) for a in addrs):
        return build_response(tid, question, qtype, RCODE_NXDOMAIN), "nxdomain", host
    return build_response(tid, question, qtype, RCODE_OK, addrs), "ok", host


class RateLimit:
    """Queries per second per source address (token bucket)."""

    def __init__(self, per_s: float = 20.0, burst: float = 40.0, clock: Callable[[], float] = time.monotonic):
        self.per_s, self.burst, self.clock = per_s, burst, clock
        self.b: Dict[str, Tuple[float, float]] = {}

    def ok(self, src: str) -> bool:
        now = self.clock()
        tokens, last = self.b.get(src, (self.burst, now))
        tokens = min(self.burst, tokens + (now - last) * self.per_s)
        if len(self.b) > 4096:
            self.b.clear()
        if tokens < 1:
            self.b[src] = (tokens, now)
            return False
        self.b[src] = (tokens - 1, now)
        return True


class DnsProtocol(asyncio.DatagramProtocol):
    def __init__(self, allow: gw.Allowlist, resolver: gw.Resolver, ledger: gw.Ledger,
                 limit: Optional[RateLimit] = None):
        self.allow, self.resolver, self.ledger = allow, resolver, ledger
        self.limit = limit or RateLimit()
        self.transport: Optional[asyncio.DatagramTransport] = None
        self.tasks: set = set()

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport                                   # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: Any) -> None:
        src = str(addr[0])
        if not self.limit.ok(src):
            return                                                    # silently dropped: no amplification either
        t = asyncio.ensure_future(self._answer(data, addr))
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def _answer(self, data: bytes, addr: Any) -> None:
        resp, verdict, name = await handle_query(data, self.allow, self.resolver)
        self.ledger.event(event="dns", src=str(addr[0]), verdict=verdict, name=name)
        if self.transport is not None and len(resp) <= MAX_PACKET:
            self.transport.sendto(resp, addr)


async def start(conf: Dict[str, Any], resolver: gw.Resolver, ledger: gw.Ledger) -> Optional[asyncio.BaseTransport]:
    """Listen on UDP CODE_GATEWAY_DNS_PORT (default 53; 0 = no DNS forwarder)."""
    import os
    try:
        port = int(os.environ.get("CODE_GATEWAY_DNS_PORT", "53"))
    except ValueError:
        port = 53
    if port <= 0:
        return None
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: DnsProtocol(conf["allow"], resolver, ledger), local_addr=(conf["bind"], port))
    ledger.event(event="dns_start", port=port)
    return transport
