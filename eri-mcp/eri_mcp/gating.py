# SPDX-License-Identifier: MPL-2.0
"""Which optional modules the install has, for the tool lists: the same table as `GET /v1/capabilities`.

`brain_core.modules` decides (ERI_MODULES, from the same compose variable the dashboard and the API read).
This process has no brain-assist and no connector config to look at, so it passes no signals: with
`ERI_MODULES` unset or `all` every tool is advertised exactly as before; with a list (`memory`, or
`assist,tasks`) the tools of the optional modules the list does not name are left out.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from typing import Callable, Mapping, Optional


def _load_modules():
    try:
        return importlib.import_module("brain_modules")          # the image: packages/brain_core/modules.py
    except ImportError:
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(os.path.dirname(os.path.dirname(here)), "packages", "brain_core", "modules.py")
        spec = importlib.util.spec_from_file_location("brain_modules", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["brain_modules"] = mod
        spec.loader.exec_module(mod)
        return mod


def enabled_fn(env: Optional[Mapping[str, str]] = None) -> Callable[[str], bool]:
    mods = _load_modules()
    e = dict(os.environ if env is None else env)
    resolved = mods.resolve(env=e)
    return lambda group: bool(resolved.get(group, {}).get("on", True))
