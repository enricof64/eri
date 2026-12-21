# SPDX-License-Identifier: MPL-2.0
"""Defences of the public surface against bots and floods (SPEC 952.6). No third party: nothing leaves the server.

Layers, cheapest first:

1. **Honeypot** — a form field a person never sees. Filled = a bot: the request answers like a success and stores nothing.
2. **Minimum fill time + proof of work** — one server-issued, HMAC-signed *challenge* (`issue`) that carries its issue time,
   the page it belongs to and the work required. A booking must carry a solution (`counter` such that
   SHA-256(challenge + ":" + counter) starts with `bits` zero bits), arrive at least `MIN_FILL_S` after the challenge was issued
   and before it expires, and uses the challenge ONCE (replay cache in the store). Self-hosted ALTCHA-style: the visitor's
   browser spends a fraction of a second; a bot farm pays per booking. `BOOKING_POW=0` turns the work off, the rest stays.
3. **Rate limits** per client address and per owner (`Limiter`), in memory, bounded. Counted per client address as seen by
   `client_ip`: the socket peer, or the real client behind a trusted proxy; `CF-Connecting-IP` is believed ONLY with
   `BOOKING_TRUST_CF_CONNECTING_IP=1` AND a peer inside `ASSIST_TRUSTED_PROXIES` (otherwise any caller could rotate it and
   escape every limit).
4. **Ceilings that need no address**: pending requests per owner, new bookings per owner per day (service.py), one CalDAV
   read per owner per 20 s (busy.py), mail caps (mailer.py). A spray from a thousand addresses still hits them.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import math
import secrets
import time
from collections import OrderedDict, deque
from typing import Deque, Dict, Optional, Tuple

from .. import clientip
from ..errors import ApiError
from . import settings, store

MIN_FILL_S = 3
CHALLENGE_TTL_S = 20 * 60


# ── client address ──────────────────────────────────────────────────────────

def client_ip(request) -> str:
    """The address a limit counts. See the module doc for what is believed."""
    if settings.trust_cf_connecting_ip():
        peer = request.client.host if getattr(request, "client", None) else ""
        nets = clientip.trusted_proxies()
        if peer and nets and clientip._trusted(clientip._addr(peer), nets):
            cf = clientip._addr(request.headers.get("cf-connecting-ip") or "")
            if cf is not None:
                return str(cf)
    return clientip.client_ip(request)


def ip_hash(ip: str) -> str:
    return store.salted(ip)


# ── rate limits ─────────────────────────────────────────────────────────────

class Limiter:
    """Sliding windows keyed by (name, key); bounded, oldest key evicted first."""

    def __init__(self, max_keys: int = 4096):
        self.max_keys = max_keys
        self._d: "OrderedDict[Tuple[str, str], Deque[float]]" = OrderedDict()

    def hit(self, name: str, key: str, limit: int, window_s: float, now: Optional[float] = None) -> Optional[int]:
        """None = allowed (and counted); else the seconds to wait. A refused call is not counted."""
        if limit <= 0:
            return None
        now = time.time() if now is None else now
        k = (name, key)
        q = self._d.get(k)
        if q is None:
            q = self._d[k] = deque()
        self._d.move_to_end(k)
        while len(self._d) > self.max_keys:
            self._d.popitem(last=False)
        while q and q[0] <= now - window_s:
            q.popleft()
        if len(q) >= limit:
            return max(1, int(math.ceil(q[0] + window_s - now)))
        q.append(now)
        return None

    def clear(self) -> None:
        self._d.clear()


LIMITER = Limiter()


class Throttled(ApiError):
    def __init__(self, wait: int):
        super().__init__(429, "booking.rate_limited", f"too many requests: try again in {wait} s")
        self.retry_after = wait
        self.headers = {"Retry-After": str(wait)}


def reset() -> None:
    LIMITER.clear()


def _per(name: str, default: int) -> int:
    import os
    try:
        return max(0, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def limit_read(ip: str) -> None:
    w = LIMITER.hit("read", ip, _per("BOOKING_RATE_READ_PER_MIN", 60), 60)
    if w:
        raise Throttled(w)


def limit_write(ip: str, owner: str) -> None:
    """Writes (book, cancel, reschedule, forget, challenge): per address, and per owner whatever the address."""
    w = LIMITER.hit("write", ip, _per("BOOKING_RATE_WRITE_PER_10MIN", 5), 600)
    if w:
        raise Throttled(w)
    w = LIMITER.hit("write-owner", owner, _per("BOOKING_RATE_WRITE_OWNER_PER_10MIN", 60), 600)
    if w:
        raise Throttled(w)


def limit_challenge(ip: str) -> None:
    w = LIMITER.hit("challenge", ip, _per("BOOKING_RATE_CHALLENGE_PER_10MIN", 30), 600)
    if w:
        raise Throttled(w)


# ── challenge + proof of work ───────────────────────────────────────────────

def _key() -> bytes:
    """A stored random key (not derived from anything public), so open forms survive a restart."""
    with store.db() as c:
        r = c.execute("SELECT value FROM meta WHERE key='antibot'").fetchone()
        if r:
            return bytes.fromhex(r["value"])
        c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('antibot', ?)", (secrets.token_hex(32),))
        return bytes.fromhex(c.execute("SELECT value FROM meta WHERE key='antibot'").fetchone()["value"])


def _mac(body: str) -> str:
    return hmac.new(_key(), body.encode(), "sha256").hexdigest()[:32]


def issue(scope: str, now: Optional[float] = None) -> Dict[str, object]:
    """A challenge for the page `scope` (`handle/slug`): `{challenge, bits, min_wait_s}`."""
    ts = int(now if now is not None else time.time())
    bits = settings.pow_bits() if settings.pow_enabled() else 0
    nonce = secrets.token_hex(8)
    body = f"c1.{ts}.{nonce}.{bits}.{base64.urlsafe_b64encode(scope.encode()).decode().rstrip('=')}"
    return {"challenge": f"{body}.{_mac(body)}", "bits": bits, "min_wait_s": MIN_FILL_S}


def _leading_zero_bits(digest: bytes) -> int:
    n = 0
    for byte in digest:
        if byte == 0:
            n += 8
            continue
        n += 8 - byte.bit_length()
        break
    return n


def solve(challenge: str, bits: int, limit: int = 5_000_000) -> int:
    """Reference solver (tests, scripts). The browser has its own, in `static/booking.js`."""
    for n in range(limit):
        if _leading_zero_bits(hashlib.sha256(f"{challenge}:{n}".encode()).digest()) >= bits:
            return n
    raise RuntimeError("no solution within the limit")


def verify(challenge: str, counter: object, scope: str, now: Optional[float] = None) -> str:
    """"" when the challenge is genuine, fresh, old enough, solved and not used before; else the reason."""
    now = time.time() if now is None else now
    parts = str(challenge or "").split(".")
    if len(parts) != 6 or parts[0] != "c1":
        return "malformed"
    body, mac = ".".join(parts[:5]), parts[5]
    if not hmac.compare_digest(_mac(body).encode(), mac.encode("utf-8", "replace")):
        return "forged"
    try:
        ts, bits = int(parts[1]), int(parts[3])
        issued_for = base64.urlsafe_b64decode(parts[4] + "=" * (-len(parts[4]) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        return "malformed"
    if issued_for != scope:
        return "wrong_page"
    age = now - ts
    if age < MIN_FILL_S:
        return "too_fast"
    if age > CHALLENGE_TTL_S:
        return "expired"
    if bits:
        try:
            n = int(counter)
        except (TypeError, ValueError):
            return "unsolved"
        if n < 0 or n > 2 ** 48 or _leading_zero_bits(hashlib.sha256(f"{challenge}:{n}".encode()).digest()) < bits:
            return "unsolved"
    cid = hashlib.sha256(challenge.encode()).hexdigest()[:32]
    try:
        with store.db() as c:
            c.execute("INSERT INTO pow_used(id, exp) VALUES(?,?)", (cid, int(ts + CHALLENGE_TTL_S + 60)))
    except Exception:  # noqa: BLE001 - the UNIQUE key: this challenge was already spent
        return "replayed"
    return ""


def purge(now: Optional[int] = None) -> int:
    return store.run("DELETE FROM pow_used WHERE exp < ?", (now or store.now(),))
