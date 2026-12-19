# SPDX-License-Identifier: MPL-2.0
"""Environment knobs of ERI Booking. Everything is read at call time (tests and a restart-free operator rely on it)."""
from __future__ import annotations

import os
from typing import Optional
from urllib.parse import urlsplit


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _flag(name: str, default: bool = False) -> bool:
    v = _env(name).lower()
    if not v:
        return default
    return v in ("1", "true", "yes", "on")


def _int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(_env(name) or default)))
    except ValueError:
        return default


def store_path() -> str:
    return _env("BOOKING_STORE", "/data/booking.sqlite")


def public_base_url() -> str:
    """`https://book.example.org` (no trailing slash): the origin links in mails and the owner's UI are built from.
    NEVER derived from a request's Host header. Empty = links are not built (the booking itself still works)."""
    u = _env("BOOKING_PUBLIC_BASE_URL").rstrip("/")
    p = urlsplit(u)
    return u if p.scheme in ("http", "https") and p.netloc and not p.path.strip("/") else ""


def public_host() -> str:
    """The host the public surface answers on: `BOOKING_PUBLIC_HOST`, else the host of the base URL. Lower case, no port."""
    h = _env("BOOKING_PUBLIC_HOST") or (urlsplit(public_base_url()).hostname or "")
    return h.lower().split(":", 1)[0]


def allow_any_host() -> bool:
    """Development: serve `/b/*` on any Host. Production sets a public host and leaves this off."""
    return _flag("BOOKING_ALLOW_ANY_HOST")


def trust_cf_connecting_ip() -> bool:
    """Believe `CF-Connecting-IP` for the per-address limits. Only when the operator says so AND the socket peer is in
    `ASSIST_TRUSTED_PROXIES` (the tunnel / the proxy in front): otherwise the header is attacker-controlled."""
    return _flag("BOOKING_TRUST_CF_CONNECTING_IP")


def pow_enabled() -> bool:
    return _flag("BOOKING_POW", True)


def pow_bits() -> int:
    return _int("BOOKING_POW_BITS", 18, 8, 26)


def pii_days() -> int:
    """Days after a booking ends before the visitor's name, email, note and answers are erased (0 = at the end)."""
    return _int("BOOKING_PII_DAYS", 90, 0, 3650)


def max_pending_default() -> int:
    return _int("BOOKING_MAX_PENDING", 10, 1, 200)


def max_new_per_day() -> int:
    """New bookings an owner receives per day, across every type: a flood ceiling that needs no client address."""
    return _int("BOOKING_MAX_NEW_PER_DAY", 30, 1, 1000)


def pending_ttl_days() -> int:
    """A request the owner never answers expires after this many days."""
    return _int("BOOKING_PENDING_TTL_DAYS", 7, 1, 60)


# visitor mail caps (SPEC 952.8). Mail is OFF for a type until its owner picks a sender mailbox.
def mail_per_recipient_day() -> int:
    return _int("BOOKING_MAIL_PER_RECIPIENT_DAY", 3, 1, 20)


def mail_per_owner_day() -> int:
    return _int("BOOKING_MAIL_PER_OWNER_DAY", 30, 1, 500)


def mail_global_day() -> int:
    return _int("BOOKING_MAIL_GLOBAL_DAY", 100, 1, 5000)


def mail_enabled() -> bool:
    """Instance kill switch for visitor mail (default on: a type still needs its own sender)."""
    return _flag("BOOKING_MAIL", True)


def default_lang() -> str:
    from .. import lang
    return lang.default_lang()


def mount_enabled() -> bool:
    """The public routes exist only when an operator has said where they live (a public host, or the dev switch)."""
    return bool(public_host()) or allow_any_host()
