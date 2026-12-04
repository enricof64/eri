# SPDX-License-Identifier: AGPL-3.0-only
"""Registration hook for add-on packages (an "edition" overlay such as a team edition).

`ERI_EXTENSIONS` is a comma-separated list of importable module names. Each module exposes
`register(app)` and adds its routers (`app.include_router(...)`), middleware or startup hooks there, so an
overlay never has to edit `main.py`. Empty or unset (the default) loads nothing: no behaviour change.

A module that cannot be imported, or has no `register`, is logged and skipped: a broken add-on must not
take the base product down. The names that loaded are returned (and kept in `LOADED`) for diagnostics.
"""
from __future__ import annotations

import importlib
import logging
import os
from typing import Any, List, Mapping, Optional

log = logging.getLogger("brain-assist.extensions")

LOADED: List[str] = []


def load_extensions(app: Any, env: Optional[Mapping[str, str]] = None) -> List[str]:
    names = [n.strip() for n in (env if env is not None else os.environ).get("ERI_EXTENSIONS", "").split(",") if n.strip()]
    done: List[str] = []
    for name in names:
        try:
            mod = importlib.import_module(name)
            register = getattr(mod, "register")
            register(app)
        except Exception as e:  # noqa: BLE001 - an add-on must not stop the base product
            log.warning("extension %s not loaded: %s: %s", name, type(e).__name__, e)
            continue
        done.append(name)
    LOADED[:] = done
    return done
