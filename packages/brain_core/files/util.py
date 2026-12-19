# SPDX-License-Identifier: MPL-2.0
"""Small helpers shared by the adapters (stdlib only)."""
from __future__ import annotations

import re
import unicodedata


def fold(s: str) -> str:
    """Name comparison: case- and accent-insensitive, spaces collapsed."""
    s = unicodedata.normalize("NFKD", (s or "").replace("’", "'").replace("‘", "'").replace("ʼ", "'"))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s).strip().casefold()
