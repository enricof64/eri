# SPDX-License-Identifier: MPL-2.0
"""Hardening of the static admin secret (`X-Admin-Token`, docs/dev/auth-surfaces.md row 7).

Three rules, all decided here so they have one place and one test file:

1. **Not from the public internet.** A request whose source is not a private address is refused (403) unless
   `BRAIN_ADMIN_TOKEN_ALLOW_PUBLIC=1`. The source is the TCP peer AND every hop a proxy reported
   (`X-Forwarded-For`, `X-Real-IP`, `CF-Connecting-IP`, `True-Client-IP`): ONE public address anywhere in that chain is
   enough to refuse, so a forged private first hop cannot hide the real client the proxy appended. Private means loopback,
   RFC 1918, link-local, unique-local IPv6 and the 100.64.0.0/10 range (overlay VPNs). When no address is known at all
   (a caller that passes headers only) the rule cannot judge and lets the request through: it never invents a refusal.
2. **Never "fresh".** When the second-factor policy is on, holding the secret no longer counts as a recent strong
   authentication for step-up (`counts_as_fresh`).
3. **Every use leaves one line**, ids only (the request path and the source class, never the secret).
"""
from __future__ import annotations

import ipaddress
import logging
import os
import time
from typing import Mapping, Optional

log = logging.getLogger(__name__)

_TRUTHY = ("1", "true", "yes", "on")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_HOP_HEADERS = ("x-forwarded-for", "x-real-ip", "cf-connecting-ip", "true-client-ip")


def allow_public(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get("BRAIN_ADMIN_TOKEN_ALLOW_PUBLIC") or "0").strip().lower() in _TRUTHY


def _private(text: str) -> Optional[bool]:
    """True private, False public, None not an address."""
    t = (text or "").strip().strip("[]").split("%")[0]
    if t.count(":") == 1 and "." in t:  # ip:port
        t = t.split(":")[0]
    try:
        ip = ipaddress.ip_address(t)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global or ip in _CGNAT


def source_class(headers: Mapping[str, str], peer: str = "") -> str:
    """`private`, `public` or `unknown` for the chain peer + reported hops."""
    seen = []
    if peer:
        seen.append(peer)
    for name in _HOP_HEADERS:
        for part in str(headers.get(name) or "").split(","):
            if part.strip():
                seen.append(part)
    verdicts = [v for v in (_private(s) for s in seen) if v is not None]
    if not verdicts:
        return "unknown"
    return "private" if all(verdicts) else "public"


def refuse_source(headers: Mapping[str, str], peer: str = "", env: Optional[Mapping[str, str]] = None) -> bool:
    """True when the admin secret must not be accepted from this request."""
    if allow_public(env):
        return False
    return source_class(headers, peer) == "public"


_policy_provider = None


def set_policy_provider(fn) -> None:
    """The service that stores the policy (eri-brain-api) registers a callable returning off|admins|all."""
    global _policy_provider
    _policy_provider = fn


def require_2fa_mode(env: Optional[Mapping[str, str]] = None) -> str:
    """`off` | `admins` | `all`: the second-factor policy as far as this module needs to know. An explicit `env` mapping
    is read as is (tests); with the process environment, `ERI_2FA_ENFORCE=0` is off, `ERI_REQUIRE_2FA` wins over the stored
    setting that the owning service registers with `set_policy_provider`."""
    if env is None:
        e = os.environ
        if (e.get("ERI_2FA_ENFORCE") or "").strip() == "0":
            return "off"
        if not (e.get("ERI_REQUIRE_2FA") or "").strip() and _policy_provider is not None:
            try:
                v = str(_policy_provider() or "off").strip().lower()
                return v if v in ("off", "admins", "all") else "off"
            except Exception:
                return "off"
    else:
        e = env
    v = (e.get("ERI_REQUIRE_2FA") or "off").strip().lower()
    return v if v in ("off", "admins", "all") else "off"


def counts_as_fresh(env: Optional[Mapping[str, str]] = None) -> bool:
    """May the admin secret stand for a recent strong authentication? Only while no second-factor policy is on."""
    return require_2fa_mode(env) == "off"


_last_log = 0.0
_count = 0


def log_use(path: str, klass: str, now: Optional[float] = None) -> None:
    """One INFO line per minute at most (with the count), so service-to-service use does not flood the log."""
    global _last_log, _count
    _count += 1
    t = time.time() if now is None else now
    if t - _last_log >= 60:
        log.info("admin-token used path=%s source=%s uses=%d", (path or "")[:80], klass, _count)
        _last_log, _count = t, 0
