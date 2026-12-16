# SPDX-License-Identifier: MPL-2.0
"""One place for «new env name first, old names still accepted» (SPEC 947.2.1).

    from brain_core import compat_env
    API = compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://eri-brain-api:8050")  # compat:old-name

Read order: `new`, then each name in `old` (in the order given), then `default`.
A name counts as set when it is present and not empty (an empty `X=` in a .env must fall
back, not resolve to the empty string).

* Only an old name is set: its value is used and ONE deprecation line goes to stderr
  (once per process per old name).
* Two names set to different values: `ValueError` naming both. The one that wins silently
  is how an install ends up talking to the wrong host.
* Standard library only: this file is also copied, byte for byte, to `shared/compat_env.py`
  for the images that do not carry `brain_core` (a test keeps the two equal).

Removed together with the old names (SPEC 947.6 S6).
"""
from __future__ import annotations

import os
import sys
from typing import Mapping, Optional

_WARNED: set[str] = set()


def get(new: str, *old: str, default: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    env = os.environ if environ is None else environ
    found = [(n, env[n]) for n in (new, *old) if env.get(n)]
    if not found:
        return default
    values = {v for _, v in found}
    if len(values) > 1:
        raise ValueError("conflicting values for the same setting: "
                         + ", ".join(f"{n}={v!r}" for n, v in found)
                         + f" (set only {new})")
    name, value = found[0]
    if name != new and name not in _WARNED:
        _WARNED.add(name)
        print(f"DEPRECATED: {name} is the old name of {new}; set {new} instead "
              f"(the old name stops working in a later release)", file=sys.stderr)
    return value
