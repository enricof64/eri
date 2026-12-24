# SPDX-License-Identifier: MPL-2.0
"""Second factor, pure part (docs/dev/auth-second-factor.md): TOTP (RFC 6238), single-use recovery codes, lock-out with
backoff, the IdP-claim check, and sealing of the secret with the connector keyring.

Standard library only. Nothing here touches a database, a clock it was not given, or a log: callers pass `now` and store the
state dict this module returns. No function ever returns or logs a secret except `new_secret` / `otpauth_uri` (the enrolment
response) and `new_recovery_codes` (shown once).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import quote

from .. import connector_crypto as cc

STEP = 30
DIGITS = 6
WINDOW = 1
SECRET_BYTES = 20
ROW_KEY = "second_factor"
FIELD = "totp_secret"

# 32 letters/digits without the look-alikes (0 O 1 I L U ...)
RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"   # 30 characters, no 0 O 1 I L U
RECOVERY_COUNT = 10
RECOVERY_LEN = 10

FAIL_LIMIT = 5
FAIL_WINDOW_S = 600
BACKOFF_BASE_S = 1
BACKOFF_CAP_S = 3600

# `amr` values (RFC 8176) that name a second factor or a phishing-resistant method
DEFAULT_TRUSTED_AMR = frozenset({"mfa", "otp", "hwk", "fido", "pop", "sc"})


# ── TOTP ─────────────────────────────────────────────────────────────────────

def new_secret() -> bytes:
    return secrets.token_bytes(SECRET_BYTES)


def b32(secret: bytes) -> str:
    return base64.b32encode(secret).decode().rstrip("=")


def otpauth_uri(secret: bytes, account: str, issuer: str = "ERI") -> str:
    label = quote(f"{issuer}:{account}", safe="")
    return (f"otpauth://totp/{label}?secret={b32(secret)}&issuer={quote(issuer, safe='')}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP}")


def hotp(secret: bytes, counter: int, digits: int = DIGITS, algo=hashlib.sha1) -> str:
    mac = hmac.new(secret, struct.pack(">Q", counter), algo).digest()
    off = mac[-1] & 0x0F
    n = struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF
    return str(n % (10 ** digits)).zfill(digits)


def counter_at(now: float) -> int:
    return int(now) // STEP


def totp(secret: bytes, now: float, digits: int = DIGITS, algo=hashlib.sha1) -> str:
    return hotp(secret, counter_at(now), digits, algo)


def check_totp(secret: bytes, code: str, now: float, last_counter: int = -1) -> Optional[int]:
    """The counter the code matches (inside +-WINDOW steps), or None. A counter at or below `last_counter` is a replay and
    never matches: the caller stores the returned counter as the new `last_counter` in the same transaction."""
    code = (code or "").strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    c0 = counter_at(now)
    hit = None
    for c in range(max(0, c0 - WINDOW), c0 + WINDOW + 1):   # no early exit: same work for every code
        if hmac.compare_digest(hotp(secret, c).encode(), code.encode()) and hit is None:
            hit = c
    if hit is None or hit <= last_counter:
        return None
    return hit


# ── recovery codes ───────────────────────────────────────────────────────────

def _norm(code: str) -> str:
    return (code or "").strip().upper().replace("-", "").replace(" ", "")


def _hash_code(code: str, salt: bytes) -> str:
    d = hashlib.scrypt(_norm(code).encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return salt.hex() + "$" + d.hex()


def new_recovery_codes(n: int = RECOVERY_COUNT) -> Tuple[List[str], List[str]]:
    """(codes to show once, hashes to store). Displayed as XXXXX-XXXXX."""
    codes, hashes = [], []
    for _ in range(n):
        raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_LEN))
        codes.append(raw[:5] + "-" + raw[5:])
        hashes.append(_hash_code(raw, secrets.token_bytes(16)))
    return codes, hashes


def use_recovery_code(code: str, hashes: Iterable[str]) -> Optional[List[str]]:
    """The remaining hashes when `code` matched one (that one is gone: single use), else None."""
    hashes = list(hashes)
    if len(_norm(code)) != RECOVERY_LEN:
        return None
    found = -1
    for i, h in enumerate(hashes):
        salt_hex, _, _d = h.partition("$")
        if hmac.compare_digest(_hash_code(code, bytes.fromhex(salt_hex)).encode(), h.encode()) and found < 0:
            found = i
    if found < 0:
        return None
    return hashes[:found] + hashes[found + 1:]


# ── lock-out with backoff ────────────────────────────────────────────────────

def lock_state(failures: List[float], now: float, locked_until: float = 0.0) -> Tuple[bool, float]:
    """(locked?, retry_after_s) from the failure timestamps. Failures older than FAIL_WINDOW_S are forgotten."""
    if now < locked_until:
        return True, locked_until - now
    return False, 0.0


def register_failure(failures: List[float], now: float) -> Tuple[List[float], float]:
    """(new failure list, locked_until). From the FAIL_LIMIT-th failure inside the window the lock is 1, 2, 4, ... s (cap 1 h)."""
    recent = [t for t in failures if now - t < FAIL_WINDOW_S] + [now]
    over = len(recent) - FAIL_LIMIT
    if over < 0:
        return recent, 0.0
    return recent, now + min(BACKOFF_CAP_S, BACKOFF_BASE_S * (2 ** over))


# ── verifying a login-time code against stored state ─────────────────────────

def verify(state: Mapping[str, Any], code: str, now: float, ring: Optional[cc.Keyring], user_id: str) -> Tuple[bool, Dict[str, Any], str]:
    """Check a TOTP or recovery code. Returns (ok, new_state, reason). `state` keys: totp_secret_sealed, last_counter,
    recovery_hashes, failures, locked_until, confirmed. The caller persists new_state atomically with the decision.
    reason is one of ok, locked, not_enrolled, bad_code (never says which factor was close)."""
    st = dict(state)
    if not st.get("confirmed") or not st.get("totp_secret_sealed"):
        return False, st, "not_enrolled"
    locked, _ = lock_state(st.get("failures") or [], now, float(st.get("locked_until") or 0))
    if locked:
        return False, st, "locked"
    secret = unseal_secret(st["totp_secret_sealed"], user_id, ring)
    c = check_totp(secret, code, now, int(st.get("last_counter", -1)))
    if c is not None:
        st.update(last_counter=c, failures=[], locked_until=0.0)
        return True, st, "ok"
    rest = use_recovery_code(code, st.get("recovery_hashes") or [])
    if rest is not None:
        st.update(recovery_hashes=rest, failures=[], locked_until=0.0)
        return True, st, "ok"
    fails, until = register_failure(st.get("failures") or [], now)
    st.update(failures=fails, locked_until=until)
    return False, st, "bad_code"


# ── sealing ──────────────────────────────────────────────────────────────────

def seal_secret(secret: bytes, user_id: str, ring: Optional[cc.Keyring]) -> str:
    """Fails closed: with no keyring the secret is never stored in the clear (enrolment refuses)."""
    if ring is None:
        raise cc.ConnectorCryptoError("no connector key configured: second-factor enrolment needs one")
    return cc.seal(b32(secret), owner=user_id, row_key=ROW_KEY, field_name=FIELD, ring=ring)


def unseal_secret(token: str, user_id: str, ring: Optional[cc.Keyring]) -> bytes:
    text = cc.open_(token, owner=user_id, row_key=ROW_KEY, field_name=FIELD, ring=ring)
    return base64.b32decode(text + "=" * (-len(text) % 8))


# ── the IdP's own factor ─────────────────────────────────────────────────────

def idp_factor(claims: Mapping[str, Any], now: float, trusted_amr: Iterable[str] = DEFAULT_TRUSTED_AMR,
               trusted_acr: Iterable[str] = (), max_age_s: Optional[float] = None) -> str:
    """`strong` when the verified claims prove a second factor, else `unknown` (a missing claim is never a pass).
    With `max_age_s` an `auth_time` older than that (or absent, or in the future) is `unknown` too."""
    amr = claims.get("amr")
    amr = [amr] if isinstance(amr, str) else (amr if isinstance(amr, list) else [])
    acr = str(claims.get("acr") or "")
    ok = bool(set(map(str, amr)) & set(trusted_amr)) or (acr != "" and acr in set(trusted_acr))
    if not ok:
        return "unknown"
    if max_age_s is not None:
        try:
            at = float(claims.get("auth_time"))
        except (TypeError, ValueError):
            return "unknown"
        if at > now + 60 or now - at > max_age_s:
            return "unknown"
    return "strong"


def policy_requires(mode: str, is_admin: bool) -> bool:
    return mode == "all" or (mode == "admins" and bool(is_admin))
