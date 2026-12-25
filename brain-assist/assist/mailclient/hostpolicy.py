# SPDX-License-Identifier: MPL-2.0
"""Where a saved mailbox host may lead, checked when the mailbox CONNECTS (not only on the «Test» button).

The same policy as `packages/brain_core/mail_check.default_policy` (the image carries only `netguard` of brain_core,
so it is mirrored here; `tests/test_mail_hostpolicy.py` pins the two together): a host must resolve ONLY to public
addresses, unless the OPERATOR listed the network in `MAIL_ALLOW_PRIVATE_CIDRS`; loopback, link-local, unspecified,
multicast, reserved, site-local and cloud-metadata addresses are refused even then.

Uniform outcome: a refused host and an unresolvable one both end as `mail.unreachable` with the same text, and a
refused host is never contacted, so the codes that come AFTER a TCP connect (`login_failed`, `tls_required`) cannot be
used to tell which internal port answers.

IMAP connects to the address that was checked (`pin`), SNI and the certificate check keep the host name, so a DNS
answer that changes between the check and the connection cannot redirect it. The SMTP sender (an external CLI) and the
JMAP client resolve the name themselves: they get the check right before each connection, which narrows a rebinding
window but does not close it. That residual is stated in docs/operate/mail-client.md.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from brain_core import netguard

from . import backend as B

UNREACHABLE = "the server could not be reached"
_TTL_S = 30.0
_CACHE: Dict[Tuple[str, int], Tuple[float, str]] = {}
_MAX_CACHE = 256

# tests replace these two (nothing in production does)
resolver: Callable[[str, int], List[str]] = lambda host, port: [i[4][0] for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def _operator_nets() -> List[Any]:
    out = []
    for part in (os.getenv("MAIL_ALLOW_PRIVATE_CIDRS") or "").split(","):
        part = part.strip()
        if part:
            try:
                out.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                continue
    return out


def allowed_ip(ip: Any) -> bool:
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if str(ip) in netguard.ALWAYS_BLOCKED:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved or getattr(ip, "is_site_local", False):
        return False
    if ip.is_global:
        return True
    return any(ip in net for net in _operator_nets())


def verdict(host: str, port: int) -> Tuple[str, str]:
    """(`ok`|`blocked`|`unresolved`, the first address to connect to)."""
    host = (host or "").strip().strip("[]")
    if not host:
        return "unresolved", ""
    try:
        raw = resolver(host, int(port))
    except (OSError, UnicodeError, ValueError):
        return "unresolved", ""
    ips = []
    for a in raw:
        try:
            ips.append(ipaddress.ip_address(str(a).split("%")[0]))
        except ValueError:
            continue
    if not ips:
        return "unresolved", ""
    if not all(allowed_ip(i) for i in ips):                 # one bad answer poisons the lot
        return "blocked", ""
    return "ok", str(ips[0])


def pin(host: str, port: int) -> str:
    """The checked address to connect to; any refusal is the same `mail.unreachable`."""
    state, ip = verdict(host, port)
    if state != "ok":
        raise B.MailError("mail.unreachable", UNREACHABLE)
    return ip


def refused(host: str, port: int) -> bool:
    """True when the host resolves to an address the policy forbids (an unresolvable host is not refused here: it fails
    on its own when the connection is made). Cached for a few seconds, the callers run on every account listing."""
    key = (str(host).strip().lower(), int(port))
    now = time.monotonic()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < _TTL_S:
        return hit[1] == "blocked"
    state, _ = verdict(*key)
    if len(_CACHE) >= _MAX_CACHE:
        _CACHE.clear()
    _CACHE[key] = (now, state)
    return state == "blocked"


def forget() -> None:
    _CACHE.clear()
