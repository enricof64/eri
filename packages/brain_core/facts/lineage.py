# SPDX-License-Identifier: AGPL-3.0-only
"""Supersession mode and small helpers shared by the write path, the sweep and the restore (SPEC §280, §287).

`FACT_KEY_SUPERSEDE_MODE`:
  legacy   (default) the historic rule: the same `fact_key` of the same person retires the older value, whatever the
           document, period or entity. Untouched.
  policy   the registry rule (`classes.py` / `policy.py`): a value retires another only inside the same BUCKET of a
           competing policy. `lineage` is accepted as an alias (it was the name of the flatter rule of §280).

Pure: no I/O.
"""
import os
import re
from typing import Optional, Tuple

MODE_LEGACY, MODE_POLICY = "legacy", "policy"
MODE_LINEAGE = MODE_POLICY          # alias kept for §280 callers
RELATED_CAP = 10


def mode() -> str:
    v = os.getenv("FACT_KEY_SUPERSEDE_MODE", "").strip().lower()
    return MODE_POLICY if v in ("policy", "lineage") else MODE_LEGACY


Lineage = Tuple[Optional[str], Optional[str]]


def lineage_of(source: Optional[str], doc: Optional[str]) -> Optional[Lineage]:
    """None when the document is not known: a value without a document is never «the same document» as anything."""
    s, d = (source or "").strip(), (doc or "").strip()
    return (s, d) if s and d else None


def same_lineage(a: Optional[Lineage], b: Optional[Lineage]) -> bool:
    return a is not None and b is not None and a == b


_DATES = re.compile(r"\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b|\b(?:19|20)\d{2}\b")


def digit_signature(text: str) -> str:
    """Hash of the digits of the text ('' if none): «same numbers?» without showing the text.
    Dates and years are removed first: a reworded date of birth or a «since 2024» is not a different value."""
    import hashlib
    d = re.sub(r"\D", "", _DATES.sub(" ", text or ""))
    return hashlib.sha256(d.encode()).hexdigest()[:12] if d else ""
