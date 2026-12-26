# SPDX-License-Identifier: MPL-2.0
"""The proof that a plan write comes from an APPROVED card (docs/operate/finance-plan.md).

`via: card` in the body of `native/plan/write` is a claim of the caller, and a claim is not evidence: it skips the person's
`require_cards` switch and labels the audit. The proof is an HMAC that only brain-assist can make, after the person approved the card
on their phone, over exactly what the card froze: the person, the operation and the arguments (with their `rev`). The key is
`FINANCE_CARD_SECRET` (or `_FILE`), shared by brain-assist and this service. Without a key on this side no write is a card (fail
closed): the person's own screens keep working through `via: screen`. A proof is good for `MAX_AGE_S` seconds."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any, Mapping, Optional

HEADER = "x-finance-card-proof"
MAX_AGE_S = 600


def secret() -> bytes:
    path = os.environ.get("FINANCE_CARD_SECRET_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip().encode()
        except OSError:
            return b""
    return os.environ.get("FINANCE_CARD_SECRET", "").strip().encode()


def _msg(user: str, operation: str, args: Mapping[str, Any], ts: int) -> bytes:
    body = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return f"v1\n{user}\n{operation}\n{ts}\n{body}".encode()


def sign(key: bytes, user: str, operation: str, args: Mapping[str, Any], now: Optional[float] = None) -> str:
    ts = int(time.time() if now is None else now)
    return f"{ts}.{hmac.new(key, _msg(user, operation, args, ts), hashlib.sha256).hexdigest()}"


def valid(headers: Mapping[str, str], user: str, operation: str, args: Mapping[str, Any], now: Optional[float] = None) -> bool:
    key = secret()
    proof = (headers.get(HEADER) or "").strip()
    if not key or not proof or "." not in proof:
        return False
    ts_s, _, mac = proof.partition(".")
    try:
        ts = int(ts_s)
    except ValueError:
        return False
    if abs((time.time() if now is None else now) - ts) > MAX_AGE_S:
        return False
    want = hmac.new(key, _msg(user, operation, args, ts), hashlib.sha256).hexdigest()
    return hmac.compare_digest(want.encode(), mac.encode())
