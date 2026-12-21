# SPDX-License-Identifier: MPL-2.0
"""Which addresses ERI's browser may reach (SPEC §157.5).

Every request of the browser goes through the egress proxy (`proxy.py`), and
the proxy connects only to an address that passes `check_ip`:

- public unicast addresses (`ipaddress.is_global`), on the allowed ports
  (`BROWSER_ALLOWED_PORTS`, default 80,443);
- never cloud metadata, multicast, unspecified; IPv4-mapped and NAT64
  addresses are judged by the IPv4 address they carry;
- a private address (LAN, loopback, Docker networks, CGNAT/Tailscale, ULA)
  only when the owner allowed it explicitly: `BROWSER_ALLOWED_NETWORKS`
  (CIDR list) or `BROWSER_ALLOWED_HOSTS` (host names), and only on a port of
  `BROWSER_ALLOWED_PRIVATE_PORTS` (default 80,443; V4-H2): allowing a subnet
  does not open its SSH, database or Redis. A host entry may carry its own
  port (`nas.home:5000`), which then replaces that default for that host.

The name is resolved ONCE and the connection goes to the vetted address
(DNS rebinding cannot redirect it), and every resolved address must pass (a
name with one public and one private address is refused).
"""
from __future__ import annotations

import ipaddress
import os
import socket
from typing import Callable, List, Optional, Tuple

ALWAYS_BLOCKED = frozenset({"169.254.169.254", "fd00:ec2::254", "100.100.100.200"})  # privacy-guard: allow (cloud metadata endpoints, refused)
NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
# IPv4-compatible (::a.b.c.d), IPv4-translated (::ffff:0:a.b.c.d, SIIT):
# `is_global` is True for both, no normal host routes them, never reachable (allowlist or not).
# fec0::/10 (deprecated site-local) is refused the same way: `is_global` is True for it, it is private by intent.
# `::1` stays a plain loopback address, `::` is refused as unspecified.
V4_IN_V6 = (ipaddress.ip_network("::/96"), ipaddress.ip_network("::ffff:0:0:0/96"))
MAX_HOST = 253

# Chromium flags that keep EVERY byte on the egress proxy, shared by the agent's browser
# (`sessions.Manager`) and the crawler's (`crawler_cdp`) so the two cannot drift: QUIC and
# WebRTC UDP would otherwise leave outside the HTTP proxy, DNS over HTTPS would resolve
# outside it, and background services would open connections nobody asked for.
CHROMIUM_EGRESS_ARGS = (
    "--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-background-networking",
    "--no-pings", "--disable-breakpad", "--disable-crash-reporter", "--password-store=basic",
    "--disable-save-password-bubble",
    "--disable-features=DnsOverHttps,AutofillServerCommunication,PasswordLeakDetection")


class Blocked(ValueError):
    """The destination is not allowed (the message says why, no secrets)."""


def _csv(name: str) -> List[str]:
    return [x.strip() for x in os.getenv(name, "").split(",") if x.strip()]


def allowed_networks() -> List[ipaddress._BaseNetwork]:
    out = []
    for raw in _csv("BROWSER_ALLOWED_NETWORKS"):
        try:
            out.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            continue
    return out


def allowed_host_entries() -> List[Tuple[str, Optional[int]]]:
    """(name, port or None) of BROWSER_ALLOWED_HOSTS; `name:port` pins that one port."""
    out: List[Tuple[str, Optional[int]]] = []
    for raw in _csv("BROWSER_ALLOWED_HOSTS"):
        h, sep, p = raw.lower().rpartition(":")
        if sep and p.isdigit() and h and ":" not in h:
            out.append((h, int(p)))
        else:
            out.append((raw.lower(), None))
    return out


def allowed_hosts() -> List[str]:
    return [h for h, _ in allowed_host_entries()]


def _ports(name: str, default: Tuple[int, ...]) -> Tuple[int, ...]:
    out = []
    for raw in _csv(name) or [str(x) for x in default]:
        try:
            out.append(int(raw))
        except ValueError:
            continue
    return tuple(out) or default


def allowed_private_ports() -> Tuple[int, ...]:
    return _ports("BROWSER_ALLOWED_PRIVATE_PORTS", (80, 443))


def allowed_ports() -> Tuple[int, ...]:
    return _ports("BROWSER_ALLOWED_PORTS", (80, 443))


def _default_resolver(host: str, port: int) -> List[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(i[4][0] for i in infos))


# Tests replace this: (host, port) -> [ip, ...]
RESOLVER: Callable[[str, int], List[str]] = _default_resolver


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def clean_host(host: str) -> str:
    h = (host or "").strip().lower().rstrip(".")
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if not h or len(h) > MAX_HOST or any(c in h for c in "/\\@ \t\r\n"):
        raise Blocked("invalid host")
    return h


def check_ip(ip: str, host: str, port: int) -> None:
    """Raise Blocked unless the browser may connect to `ip`:`port` for `host`."""
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        raise Blocked(f"unparseable address for {host}")
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv6Address) and addr in NAT64[1]:     # 64:ff9b:1::/48, local-use (RFC 8215): never
        raise Blocked(f"{host} is a local-use NAT64 address (RFC 8215)")
    if isinstance(addr, ipaddress.IPv6Address) and any(addr in n for n in NAT64):
        addr = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    if str(addr) in ALWAYS_BLOCKED:
        raise Blocked("cloud metadata address")
    if addr.is_unspecified or addr.is_multicast:
        raise Blocked(f"{host} is not a unicast host")
    if isinstance(addr, ipaddress.IPv6Address) and (
            (addr != ipaddress.IPv6Address("::1") and any(addr in n for n in V4_IN_V6)) or addr.is_site_local):
        raise Blocked(f"{host} is a deprecated or transitional IPv6 address")
    if addr.is_global:
        if port not in allowed_ports():
            raise Blocked(f"port {port} is not allowed (BROWSER_ALLOWED_PORTS)")
        return
    named = [pt for h, pt in allowed_host_entries() if h == host]
    in_net = any(addr in net for net in allowed_networks())
    if named or in_net:
        # V4-H2: the allowance names a destination, not every service on it
        if (named and any(pt == port for pt in named if pt is not None)) or (
                (in_net or any(pt is None for pt in named)) and port in allowed_private_ports()):
            return
        raise Blocked(f"port {port} is not allowed on a private address (BROWSER_ALLOWED_PRIVATE_PORTS)")
    raise Blocked(f"{host} is a private/LAN address: not allowed for the browser "
                  "(BROWSER_ALLOWED_NETWORKS / BROWSER_ALLOWED_HOSTS)")


def resolve(host: str, port: int) -> str:
    """The vetted address to connect to for `host`:`port` (blocking)."""
    host = clean_host(host)
    if not 0 < port < 65536:
        raise Blocked("invalid port")
    if is_ip(host):
        ips = [host]
    else:
        try:
            ips = RESOLVER(host, port)
        except OSError:
            raise Blocked(f"cannot resolve {host}")
    if not ips:
        raise Blocked(f"cannot resolve {host}")
    for ip in ips:
        check_ip(ip, host, port)
    return ips[0]
