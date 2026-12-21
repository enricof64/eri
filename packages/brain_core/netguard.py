# SPDX-License-Identifier: MPL-2.0
"""SSRF guard for outgoing MCP connections.

An MCP server URL is typed in by a person and then fetched by this server,
from inside the Docker network: without a guard it is a way to reach every
internal service (databases' HTTP admin, cloud metadata, the router...).

Rules:
- only `http` / `https`, no user-info in the URL, explicit host;
- the host is resolved ONCE and every resolved address must be public
  (`ipaddress.is_global`), unless it falls inside `MCP_ALLOWED_NETWORKS`
  (CIDR list) or the host name is listed in `MCP_ALLOWED_HOSTS` (both also read
  as `OUTBOUND_ALLOWED_NETWORKS` / `OUTBOUND_ALLOWED_HOSTS`, which win). A home server
  lives on the LAN, so the allowlist is configuration, not code;
- the connection then goes to the VETTED address (the URL is rewritten to the
  IP, `Host` and TLS SNI keep the name), so a DNS answer that changes between
  the check and the connection (DNS rebinding) cannot redirect it;
- cloud-metadata addresses are refused even when an allowlisted network
  contains them;
- redirects are never followed (the client is built with
  `follow_redirects=False`).

`read_url` (tools/web.py) uses the same guard with `allowlist=False`: the
MCP allowlist is for servers a person configured, never for a URL the model
picked from a web page or a mail. Without the allowlist every non-global
address is refused: RFC 1918, loopback, link-local, CGNAT 100.64.0.0/10
(Tailscale), IPv6 ULA fc00::/7 and link-local fe80::/10, plus IPv4 embedded
in NAT64 (64:ff9b::/96) or IPv4-mapped addresses.
"""
from __future__ import annotations

import asyncio
import ipaddress
import os
import logging
import socket
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

MAX_URL_CHARS = 2048
# Instance metadata endpoints (AWS/GCP/Azure, AWS IPv6, Alibaba): never.
ALWAYS_BLOCKED = frozenset({"169.254.169.254", "fd00:ec2::254", "100.100.100.200"})
# NAT64 prefixes: `is_global` is True for the well-known one, but the address
# carries an IPv4 one (64:ff9b::7f00:1 = 127.0.0.1) that is what gets reached.
NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
# IPv4-compatible (::a.b.c.d, deprecated) and IPv4-translated (::ffff:0:a.b.c.d, SIIT): `is_global` is True for
# them, but they carry an IPv4 address and no normal host routes them. Never reachable, allowlist or not
# Same for fec0::/10, deprecated site-local (`is_global` is True for it, it is private by intent).
# (`::1` stays a plain loopback address, `::` is refused as unspecified).
V4_IN_V6 = (ipaddress.ip_network("::/96"), ipaddress.ip_network("::ffff:0:0:0/96"))


class BlockedURL(ValueError):
    """The URL is malformed or points somewhere it must not."""


@dataclass(frozen=True)
class Target:
    url: str            # original URL
    scheme: str
    host: str           # host name as written (lowercase, no brackets)
    port: int
    ip: str             # the vetted address the connection goes to

    @property
    def origin(self) -> Tuple[str, str, int]:
        return self.scheme, self.host, self.port

    def pinned(self) -> Tuple[str, Dict[str, str], Dict[str, str]]:
        """(url to request, extra headers, httpx extensions) for a connection
        to the vetted IP that still presents the original host name."""
        parts = urlsplit(self.url)
        ip_host = f"[{self.ip}]" if ":" in self.ip else self.ip
        default = 443 if self.scheme == "https" else 80
        netloc = ip_host if self.port == default else f"{ip_host}:{self.port}"
        url = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
        host_hdr = self.host if self.port == default else f"{self.host}:{self.port}"
        if ":" in self.host and not self.host.startswith("["):
            host_hdr = f"[{self.host}]" if self.port == default else f"[{self.host}]:{self.port}"
        ext: Dict[str, str] = {}
        if self.scheme == "https" and not _is_ip(self.host):
            ext["sni_hostname"] = self.host
        return url, {"Host": host_hdr}, ext


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _csv(name: str) -> List[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


def _csv_pair(new: str, old: str) -> List[str]:
    """`OUTBOUND_ALLOWED_*` first, the older `MCP_ALLOWED_*` as the fallback, so an
    install that already configured the MCP allowlist is covered without a change."""
    return _csv(new) or _csv(old)


def allowed_networks() -> List[ipaddress._BaseNetwork]:
    out = []
    for raw in _csv_pair("OUTBOUND_ALLOWED_NETWORKS", "MCP_ALLOWED_NETWORKS"):
        try:
            out.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            continue
    return out


def allowed_hosts() -> List[str]:
    return [h.lower() for h in _csv_pair("OUTBOUND_ALLOWED_HOSTS", "MCP_ALLOWED_HOSTS")]


def _default_resolver(host: str, port: int) -> List[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(i[4][0] for i in infos))


# Tests replace this (host, port) -> [ip, ...]
RESOLVER: Callable[[str, int], List[str]] = _default_resolver


def check_ip(ip: str, host: str, allowlist: bool = True) -> None:
    """Raise BlockedURL unless `ip` may be contacted for `host`.
    `allowlist=False` ignores the allowlists."""
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        raise BlockedURL(f"unparseable address {ip!r}")
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv6Address) and addr in NAT64[1]:     # 64:ff9b:1::/48, local-use (RFC 8215): never
        raise BlockedURL(f"address {addr} is local-use NAT64 (RFC 8215)")
    if isinstance(addr, ipaddress.IPv6Address) and any(addr in n for n in NAT64):
        addr = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    if str(addr) in ALWAYS_BLOCKED:
        raise BlockedURL("cloud metadata address")
    if addr.is_unspecified or addr.is_multicast:
        raise BlockedURL(f"address {addr} is not a unicast host")
    if isinstance(addr, ipaddress.IPv6Address) and (
            (addr != ipaddress.IPv6Address("::1") and any(addr in n for n in V4_IN_V6)) or addr.is_site_local):
        raise BlockedURL(f"address {addr} is a deprecated or transitional IPv6 form")
    if addr.is_global:
        return
    if not allowlist:
        raise BlockedURL(f"address {addr} is not public")
    if host.lower() in allowed_hosts():
        return
    if any(addr in net for net in allowed_networks()):
        return
    raise BlockedURL(f"address {addr} is private; allow it with OUTBOUND_ALLOWED_NETWORKS or OUTBOUND_ALLOWED_HOSTS")


def parse(url: str) -> Tuple[str, str, int]:
    """Syntactic checks only: (scheme, host, port)."""
    url = (url or "").strip()
    if not url or len(url) > MAX_URL_CHARS:
        raise BlockedURL("empty or too long URL")
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise BlockedURL("only http and https URLs are allowed")
    if parts.username or parts.password or "@" in (parts.netloc or ""):
        raise BlockedURL("credentials in the URL are not allowed (use the auth header)")
    host = (parts.hostname or "").strip().lower()
    if not host:
        raise BlockedURL("missing host")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        raise BlockedURL("invalid port")
    if parts.fragment:
        raise BlockedURL("fragments are not allowed")
    return scheme, host, port


async def vet(url: str, allowlist: bool = True) -> Target:
    """Resolve and check `url`; the returned Target pins the address.
    `allowlist=False`: public addresses only (see `check_ip`)."""
    scheme, host, port = parse(url)
    if _is_ip(host):
        ips = [host]
    else:
        try:
            ips = await asyncio.to_thread(RESOLVER, host, port)
        except OSError as e:
            raise BlockedURL(f"cannot resolve {host} ({type(e).__name__})")
    if not ips:
        raise BlockedURL(f"cannot resolve {host}")
    # EVERY address must pass: a name that resolves to one public and one
    # private address is refused (the client could pick either).
    for ip in ips:
        check_ip(ip, host, allowlist)
    return Target(url=url.strip(), scheme=scheme, host=host, port=port, ip=ips[0])


def same_origin(base: Target, url: str) -> bool:
    try:
        scheme, host, port = parse(url)
    except BlockedURL:
        return False
    return (scheme, host, port) == base.origin


# ── guard modes for the URLs people type (SPEC §784.2e) ────────────────────────────────
#
# CalDAV, CardDAV and WebDAV URLs are typed by a person and fetched from inside the
# Docker network. They are usually on the LAN, so the guard cannot simply refuse private
# addresses for a connection that already works. Two modes:
#   warn     log the refusal (host only), connect anyway: connections that existed before
#            the guard (Nextcloud, CalDAV), so an upgrade breaks nothing;
#   enforce  refuse, exactly as for MCP servers: every NEW kind of connection.
# OUTBOUND_GUARD_MODE = warn | enforce | auto (default) | off (tests, never a deployment).
# `auto` = enforce for EVERY kind. The pre-guard connections (caldav, nextcloud) used to be warn-only under `auto`,
# which for a public release meant any user-typed URL still reached the Docker network and the LAN. Keeping the
# old behaviour is an explicit legacy opt-in: OUTBOUND_GUARD_LEGACY_WARN=1 (or OUTBOUND_GUARD_MODE=warn). The LAN
# and the Docker network are then allowed by OUTBOUND_ALLOWED_NETWORKS / OUTBOUND_ALLOWED_HOSTS, not by silence.

log = logging.getLogger("brain_core.netguard")

LEGACY_KINDS = frozenset({"caldav", "nextcloud"})


def mode_for(kind: str) -> str:
    m = os.getenv("OUTBOUND_GUARD_MODE", "auto").strip().lower()
    if m in ("warn", "enforce", "off"):
        return m
    if kind in LEGACY_KINDS and os.getenv("OUTBOUND_GUARD_LEGACY_WARN", "").strip().lower() in ("1", "true", "yes", "on"):
        return "warn"
    return "enforce"


def _vet_ips(url: str, ips_for) -> Target:
    scheme, host, port = parse(url)
    ips = [host] if _is_ip(host) else ips_for(host, port)
    if not ips:
        raise BlockedURL(f"cannot resolve {host}")
    for ip in ips:
        check_ip(ip, host, True)
    return Target(url=url.strip(), scheme=scheme, host=host, port=port, ip=ips[0])


def vet_sync(url: str) -> Target:
    """Blocking twin of `vet` (allowlist honoured), for code that is not async."""
    def ips_for(host: str, port: int) -> List[str]:
        try:
            return list(RESOLVER(host, port))
        except OSError as e:
            raise BlockedURL(f"cannot resolve {host} ({type(e).__name__})")
    return _vet_ips(url, ips_for)


# Verdicts for typed URLs. The VETTED Target (the resolved addresses) is what is remembered, so a cache hit
# returns the same pinnable Target as a miss (it used to return None: a caller that wanted to connect to the
# vetted IP had a 60 s window in which it could only re-resolve the name, i.e. DNS rebinding). Both tables are
# bounded: an expired or least-recently-used entry goes first, the table never grows past its cap.
_OK: "OrderedDict[tuple, Tuple[float, Target]]" = OrderedDict()
_WARNED: "OrderedDict[tuple, float]" = OrderedDict()
OK_TTL_S = 60.0
OK_MAX = 1024
_lock = threading.Lock()


def _put(table: "OrderedDict", key, value, limit: int) -> None:
    table[key] = value
    table.move_to_end(key)
    while len(table) > limit:
        table.popitem(last=False)


def _host_of(url: str) -> str:
    try:
        return urlsplit((url or "").strip()).hostname or "?"
    except ValueError:
        return "?"


def guard_sync(url: str, kind: str) -> Optional[Target]:
    """Check a typed URL for `kind` and return the vetted, pinnable Target (`Target.pinned()`), also on a cache
    hit. `enforce` raises BlockedURL; `warn` logs the host and the reason (never the URL, which may carry a
    path or token) and returns None; `off` returns None."""
    if mode_for(kind) == "off":
        return None
    key = (kind, (url or "").strip())
    now = time.monotonic()
    with _lock:
        hit = _OK.get(key)
        if hit and hit[0] > now:
            _OK.move_to_end(key)
            return hit[1]
        if hit:
            _OK.pop(key, None)
    try:
        t = vet_sync(url)
    except BlockedURL as e:
        if mode_for(kind) == "enforce":
            raise
        with _lock:
            due = _WARNED.get(key, 0.0) <= now
            if due:                                           # once an hour per URL
                _put(_WARNED, key, now + 3600, OK_MAX)
        if due:
            log.warning("outbound guard (warn, %s): host %s would be refused: %s", kind, _host_of(url), e)
        return None
    with _lock:
        _put(_OK, key, (now + OK_TTL_S, t), OK_MAX)
    return t


async def guard(url: str, kind: str) -> Optional[Target]:
    return await asyncio.to_thread(guard_sync, url, kind)
