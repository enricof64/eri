# SPDX-License-Identifier: MPL-2.0
"""Small validators and money helpers shared by the books ops. Money is integer cents; a float never decides a cent."""
from __future__ import annotations

import hashlib
import json
import re
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Dict, Iterable

from ..plan.opsbase import OpError, StaleRequest

ID12 = re.compile(r"^[A-Fa-f0-9]{12}$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


class Unavailable(StaleRequest):
    """The feature is not available for this person here (for instance the native portfolio is off): answered 409 with a safe sentence."""


def only(a: Dict[str, Any], allowed: Iterable[str], what: str) -> None:
    extra = set(a) - set(allowed) - {"rev"}
    if extra:
        raise OpError(f"{what}: unknown field(s) {', '.join(sorted(extra))[:60]}")


def text(v: Any, n: int, what: str, *, empty: bool = False) -> str:
    s = str(v if v is not None else "").strip()
    if (not s and not empty) or len(s) > n or _CTRL.search(s):
        raise OpError(f"{what} is a short text (up to {n} characters)")
    return s


def tx_id(v: Any, what: str = "out_tx") -> str:
    s = str(v or "").strip()
    if not ID12.match(s):
        raise OpError(f"{what} is a movement id from the list")
    return s


def cents_of(d: Decimal) -> int:
    return int((d * 100).to_integral_value(rounding=ROUND_HALF_EVEN))


def money(c: int) -> str:
    return f"{abs(c) / 100:.2f}"


def digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, default=str, sort_keys=True).encode()).hexdigest()[:16]


def need_rev(a: Dict[str, Any], current: str) -> None:
    """A frozen `rev` that no longer matches means the data moved since the request: refused, nothing written."""
    if a.get("rev") and a["rev"] != current:
        raise StaleRequest("the data changed since the request")
