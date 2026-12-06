# SPDX-License-Identifier: AGPL-3.0-only
"""Conformance suite every connector plugin must pass (design section 10.4).

``check(plugin)`` returns a list of problems (empty = conforms). It runs at registration and
in each plugin's own test, so a community plugin cannot reach the catalogue with a missing
method, an undeclared level, a write level it must not have, an OAuth client baked in, or an
open network allow-list.
"""
from __future__ import annotations

import re
from typing import Any, List

from . import plugin as pl

_KEY = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
#: attribute names that would mean a credential is shipped in the code
_SECRETISH = re.compile(r"(client_?secret|client_?id|api_?key|token|password)", re.I)
_HOST = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$")


def check(plugin: Any) -> List[str]:
    out: List[str] = []
    info = getattr(plugin, "info", None)
    if not isinstance(info, pl.Info):
        return ["plugin has no `info: Info`"]
    if not _KEY.match(info.key or ""):
        out.append("key: lowercase letters, digits, - and _ (2-32)")
    if not info.label:
        out.append("label is empty")
    if not info.capabilities:
        out.append("declares no capability")
    for c in info.capabilities:
        if c not in pl.CAPABILITIES:
            out.append(f"unknown capability {c}")
            continue
        lv = info.levels.get(c)
        if lv not in pl.LEVELS:
            out.append(f"capability {c}: permission level not declared")
            continue
        if lv == "write_auto":
            out.append(f"capability {c}: write_auto is not implemented and must not be declared")
        if pl.rank(lv) < pl.rank(pl.MIN_LEVEL[c]):
            out.append(f"capability {c}: needs at least {pl.MIN_LEVEL[c]}")
        for m in pl.REQUIRED_METHODS[c]:
            if not callable(getattr(plugin, m, None)):
                out.append(f"capability {c}: missing method {m}")
    for c in info.levels:
        if c not in info.capabilities:
            out.append(f"level declared for {c}, which is not a capability of this plugin")
    # a method of a capability that was not declared would be a hidden entry point
    for c, methods in pl.REQUIRED_METHODS.items():
        if c not in info.capabilities and c != "auth":
            for m in methods:
                if callable(getattr(plugin, m, None)):
                    out.append(f"method {m} exists but capability {c} is not declared")
    if info.cost not in pl.COST_MODELS:
        out.append("cost must be free, metered or paid_plan")
    if not info.hosts:
        out.append("hosts: the allow-list of provider hosts is empty")
    for h in info.hosts:
        if not _HOST.match(h):
            out.append(f"hosts: {h!r} is not a plain host name")
    if not info.docs.startswith("docs/connectors/"):
        out.append("docs: point to docs/connectors/<provider>.md")
    if not info.manual_fallback:
        out.append("manual_fallback: say what works without the provider")
    for name in dir(plugin):
        if name.startswith("__") or not _SECRETISH.search(name):
            continue
        v = getattr(plugin, name, None)
        if isinstance(v, str) and v:
            out.append(f"attribute {name} carries a credential-like value: no OAuth client or token is shipped")
    return out
