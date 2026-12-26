# SPDX-License-Identifier: MPL-2.0
"""Secrets handling of ERI Code as EDITABLE DATA: what the agent sees of a secret, per person.

One level per person, `redact | ask | read`:

- `redact` (the DEFAULT, "segreti oscura"): the content is shown and logged with every secret replaced by a marker; the
  file or output is readable, the value is not. Nothing asks.
- `ask`: reading a secrets file asks the person first (today's behaviour).
- `read`: the person has chosen to see them. Allowed only for an administrator; a member's `read` is clamped to `ask`.

The level is DATA (a small JSON document, `{"version": 1, "secrets": "redact"}`), validated here and stored by the caller;
this module holds no state and does no I/O. Whatever the level, `redact_for_log` is applied to what goes to a log, an
audit record or an approval card: a log never carries a secret, even for `read`.

An unreadable or invalid document is never "no restrictions": `resolve` falls back to the default (`redact`).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional

VERSION = 1
LEVELS = ("redact", "ask", "read")
DEFAULT_LEVEL = "redact"
ADMIN_ONLY_LEVELS = frozenset({"read"})
MARKER = "[redacted]"
_RANK = {"redact": 0, "ask": 1, "read": 2}      # how much of the secret the person gets to see

# values that look like secrets, wherever they appear
_PATTERNS: List["re.Pattern[str]"] = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),   # a JWT
]
# NAME=value / "name": "value" where the name says it is a secret
_NAMED = re.compile(
    r"""(?ix)
    (?P<k>["']?[\w.\-]*(?:pass(?:word|wd)?|secret|token|api[_\-]?key|private[_\-]?key|credential|auth)[\w.\-]*["']?
         \s*[:=]\s*)
    (?P<v>"[^"\n]*"|'[^'\n]*'|[^\s"',;]+)""")
_URL_CRED = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^/\s:@]+:)[^@\s/]+@")
_AUTH_HDR = re.compile(r"(?i)(authorization:\s*(?:basic|bearer|token)\s+)\S+")


def redact(text: Any, *known: str) -> str:
    """`text` with every secret replaced by `[redacted]`: the `known` values verbatim, then the shapes above."""
    out = "" if text is None else str(text)
    for s in sorted({k for k in known if k and len(k) >= 4}, key=len, reverse=True):
        out = out.replace(s, MARKER)
    for rx in _PATTERNS:
        out = rx.sub(MARKER, out)
    out = _URL_CRED.sub(lambda m: m.group(1) + MARKER + "@", out)
    out = _AUTH_HDR.sub(lambda m: m.group(1) + MARKER, out)
    return _NAMED.sub(lambda m: m.group("k") + MARKER, out)


def redact_for_log(text: Any, limit: int = 2000, *known: str) -> str:
    """For logs, audit records and approval cards: always redacted (whatever the level), and cut."""
    return redact(text, *known)[:limit]


def validate(raw: Any) -> Dict[str, Any]:
    """The document as stored. Raises ValueError on anything unknown, so a typo is never silently "no restriction"."""
    if raw is None:
        return {"version": VERSION, "secrets": DEFAULT_LEVEL}
    if not isinstance(raw, Mapping):
        raise ValueError("secrets policy: an object {version, secrets}")
    extra = set(raw) - {"version", "secrets"}
    if extra:
        raise ValueError(f"secrets policy: unknown key {sorted(map(str, extra))[0][:30]!r}")
    ver = raw.get("version", VERSION)
    if isinstance(ver, bool) or ver != VERSION:
        raise ValueError(f"secrets policy: version must be {VERSION}")
    lvl = raw.get("secrets", DEFAULT_LEVEL)
    if lvl not in LEVELS:
        raise ValueError("secrets policy: the level is redact, ask or read")
    return {"version": VERSION, "secrets": lvl}


def clamp(level: str, admin: bool = False) -> str:
    """What applies: `read` is for an administrator only (a member's is lowered to `ask`); an unknown level is the default."""
    if level not in LEVELS:
        return DEFAULT_LEVEL
    if level in ADMIN_ONLY_LEVELS and not admin:
        return "ask"
    return level


def resolve(raw: Any, admin: bool = False) -> str:
    """The level to enforce for a person. Invalid or unreadable data resolves to the default, never to `read`."""
    try:
        return clamp(validate(raw)["secrets"], admin)
    except ValueError:
        return DEFAULT_LEVEL


def reading_asks(level: str) -> bool:
    """Whether reading a secrets file needs a tap at this level."""
    return level == "ask"


def shows_values(level: str) -> bool:
    """Whether the agent may see the real value of a secret."""
    return level == "read"


def shipped() -> Dict[str, Any]:
    """What a client shows: the levels, the default and which one is administrator-only."""
    return {"version": VERSION, "levels": list(LEVELS), "default": DEFAULT_LEVEL,
            "admin_only": sorted(ADMIN_ONLY_LEVELS), "marker": MARKER}
