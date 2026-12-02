# SPDX-License-Identifier: AGPL-3.0-only
"""Licence normalisation and the `copy:` flag (SPEC 781.7). Mechanical, conservative."""
from __future__ import annotations

import re
from datetime import date

# Posts from this date on are CC BY-SA 4.0, before it CC BY-SA 3.0 (Stack Exchange rule).
SE_V4_FROM = date(2018, 5, 2)

_OK = ("apache", "mit", "bsd", "isc", "cc0", "public domain", "psf", "python software foundation", "mpl-2", "0bsd",
       "unlicense", "postgresql licence", "postgresql license", "cc by 4.0 + apache", "ofl")
_ASK = ("cc by-sa 4.0", "cc by 4.0", "cc by 3.0", "ietf trust")


def so_licence(posted: date | None) -> str:
    if posted is None:
        return "CC BY-SA 3.0"          # unknown date: the stricter licence
    return "CC BY-SA 4.0" if posted >= SE_V4_FROM else "CC BY-SA 3.0"


def copy_flag(licence: str | None) -> str:
    """ok = permissive/PD; ask = CC BY-SA 4.0 and CC BY; no = CC BY-SA 3.0/2.5, proprietary, unknown."""
    lic = (licence or "").strip().lower()
    if not lic or "proprietary" in lic or "unknown" in lic or "local_only" in lic:
        return "no"
    if re.search(r"cc[ -]by-sa (2\.\d|3\.0|1\.0)", lic):
        return "no"
    if any(k in lic for k in _ASK):
        return "ask"
    if "cc by-sa" in lic or "gpl" in lic or "gfdl" in lic or "cc-by-sa" in lic:
        return "no"
    if any(k in lic for k in _OK):
        return "ok"
    return "no"
