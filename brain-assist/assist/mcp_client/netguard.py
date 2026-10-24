"""SSRF guard for outgoing MCP connections.

An MCP server URL is typed in by a person and then fetched by this server,
from inside the Docker network: without a guard it is a way to reach every
internal service (databases' HTTP admin, cloud metadata, the router...).

Rules:
- only `http` / `https`, no user-info in the URL, explicit host;
- the host is resolved ONCE and every resolved address must be public
  (`ipaddress.is_global`), unless it falls inside `MCP_ALLOWED_NETWORKS`
  (CIDR list) or the host name is listed in `MCP_ALLOWED_HOSTS`. A home server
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
import socket
from dataclasses import dataclass
from typing import Callable, Dict, List, Tuple
from urllib.parse import urlsplit, urlunsplit

MAX_URL_CHARS = 2048
# Instance metadata endpoints (AWS/GCP/Azure, AWS IPv6, Alibaba): never.
ALWAYS_BLOCKED = frozenset({"169.254.169.254", "fd00:ec2::254", "100.100.100.200"})
# NAT64 prefixes: `is_global` is True for the well-known one, but the address
# carries an IPv4 one (64:ff9b::7f00:1 = 127.0.0.1) that is what gets reached.
NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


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


def allowed_networks() -> List[ipaddress._BaseNetwork]:
    out = []
    for raw in _csv("MCP_ALLOWED_NETWORKS"):
        try:
            out.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            continue
    return out


def allowed_hosts() -> List[str]:
    return [h.lower() for h in _csv("MCP_ALLOWED_HOSTS")]


def _default_resolver(host: str, port: int) -> List[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(i[4][0] for i in infos))


# Tests replace this (host, port) -> [ip, ...]
RESOLVER: Callable[[str, int], List[str]] = _default_resolver


def check_ip(ip: str, host: str, allowlist: bool = True) -> None:
    """Raise BlockedURL unless `ip` may be contacted for `host`.
    `allowlist=False` ignores MCP_ALLOWED_NETWORKS / MCP_ALLOWED_HOSTS."""
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        raise BlockedURL(f"unparseable address {ip!r}")
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if isinstance(addr, ipaddress.IPv6Address) and any(addr in n for n in NAT64):
        addr = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    if str(addr) in ALWAYS_BLOCKED:
        raise BlockedURL("cloud metadata address")
    if addr.is_unspecified or addr.is_multicast:
        raise BlockedURL(f"address {addr} is not a unicast host")
    if addr.is_global:
        return
    if not allowlist:
        raise BlockedURL(f"address {addr} is not public")
    if host.lower() in allowed_hosts():
        return
    if any(addr in net for net in allowed_networks()):
        return
    raise BlockedURL(f"address {addr} is private; allow it with MCP_ALLOWED_NETWORKS or MCP_ALLOWED_HOSTS")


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
