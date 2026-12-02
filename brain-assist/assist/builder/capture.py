# SPDX-License-Identifier: AGPL-3.0-only
"""Secrets in a user message become vault references before anything else sees the message (SPEC §814.3).

`intercept(owner, text)` runs at the top of a builder turn, BEFORE the conversation is bound, the history written,
the title derived or the model called. A credential-looking string (the same patterns as the agent notes' redaction:
provider keys, bearer tokens, JWTs, private keys, long hex or base64 runs, `api_key=…` pairs) is stored in the vault
and replaced by `{{secret:captured-N}}`. Without a vault key, or past the hourly cap, the string is dropped instead
(`«secret removed»`): it is never kept in the text. The Architect's instructions say what a reference is.

This is the safety net. The normal path is the Studio's «Secret» button, which posts straight to
`/v1/builder/secrets` and puts only the reference in the message.
"""
from __future__ import annotations

import re
import time
from typing import Dict, List, Tuple

from . import vault

MAX_PER_HOUR = 30
_HITS: Dict[str, List[float]] = {}
DROPPED = "«secret removed»"
URL_TOKEN = re.compile(r"https?://\S+", re.I)


def _patterns():
    from ..agents import notes
    return notes._SECRET_PATTERNS, notes._KV


def spans(text: str) -> List[Tuple[int, int]]:
    """Character ranges of credential-looking strings, merged, never inside an existing `{{secret:…}}` reference."""
    from ..approvals import is_secret_key
    pats, kv = _patterns()
    keep = [m.span() for m in vault.REF_RX.finditer(text)]
    urls = [m.span() for m in URL_TOKEN.finditer(text)]
    found: List[Tuple[int, int]] = []
    for i, rx in enumerate(pats):
        generic = i >= len(pats) - 2          # long hex / long base64-ish: a URL path is not a secret
        for m in rx.finditer(text):
            a, b = m.span()
            if generic and any(u0 <= a and b <= u1 for u0, u1 in urls):
                continue
            found.append((a, b))
    for m in kv.finditer(text):
        v = m.group(2)
        if v.startswith("«") or v.startswith("{{") or not is_secret_key(m.group(1)):
            continue
        found.append(m.span(2))
    found = [s for s in found if not any(k0 <= s[0] < k1 or s[0] <= k0 < s[1] for k0, k1 in keep)]
    found.sort()
    out: List[Tuple[int, int]] = []
    for a, b in found:
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def has_secret(text: str) -> bool:
    return bool(spans(str(text or "")))


def _room(owner: str) -> bool:
    now = time.time()
    rows = [t for t in _HITS.get(owner, []) if now - t < 3600]
    ok = len(rows) < MAX_PER_HOUR
    if ok:
        rows.append(now)
    _HITS[owner] = rows
    return ok


def _free_name(owner: str) -> str:
    taken = {s["name"] for s in vault.listing(owner)}
    n = 1
    while f"captured-{n}" in taken:
        n += 1
    return f"captured-{n}"


def intercept(owner: str, text: str) -> Tuple[str, List[str]]:
    """`(clean text, names stored)`. The clean text carries references (or the «secret removed» mark) only."""
    text = str(text or "")
    found = spans(text)
    if not found:
        return text, []
    names: List[str] = []
    out = text
    for a, b in reversed(found):
        value = out[a:b]
        name = ""
        if _room(owner):
            try:
                name = _free_name(owner)
                vault.put(owner, name, value, label="captured from a message", source="chat")
            except Exception:  # noqa: BLE001 - no key, store failure: the value is dropped, never kept
                name = ""
        out = out[:a] + (vault.ref(name) if name else DROPPED) + out[b:]
        if name:
            names.insert(0, name)
    kept = list(names)
    vault.audit.info("CAPTURE owner=%s stored=%d dropped=%d", owner, len(kept), len(found) - len(kept))
    return out, kept
