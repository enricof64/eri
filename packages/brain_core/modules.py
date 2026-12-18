# SPDX-License-Identifier: MPL-2.0
"""Which optional modules this install has: the one table every reader asks (`GET /v1/capabilities`).

A *module* is a feature area a dashboard tab, a settings card, an MCP tool group or a
router belongs to: `finance`, `health`, `crm`, `map`, `news`, `wiki`, `mail`, `crews`,
`work`, `tasks`, `needs_you`, `tarot`, `ops`, plus `assist` (brain-assist itself). Memory,
documents, search, journal and the graph are the core and have no entry: they are always there.

Decision for one module, first rule that applies:

1. an add-on that declares the capability is registered (manifest, `brain_core.addons`) -> on, source `addon`;
2. `ERI_MODULES` is set to a list that names it -> on, source `env`;
3. a signal the caller computed from configuration says so (a URL or flag that is set / unset) -> that, source `config`;
4. `ERI_MODULES` is set (a list, not `all`) and names no such module -> off, source `env`;
5. otherwise -> **on**, source `default`.

A saved toggle (`stored`, the `modules` instance setting) replaces only the signal of rule 3, and only for a module whose own
switch is not pinned (`pinned`): an add-on still wins, `ERI_MODULES` set to a list ignores it, a pinned switch variable keeps
its value. With `stored` empty every answer is the one given before the toggle existed. Source `stored`.

Rule 5 is the compatibility rule: an install that sets nothing is shown everything, exactly as
before this table existed. A signal is `True` (configured), `False` (looked and it is not) or
`None` (no information: never hides anything). `ERI_MODULES=all` is the same as unset. Words in
`ERI_MODULES` that are not module names (`memory`, a future profile name) are kept in `declared`
and otherwise ignored here.

Pure functions: callers pass `env` and the signals; nothing here opens a socket.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set

#: every module name the dashboard, the API and assist agree on (`needs: ['finance']` in the NAV).
KNOWN = ("assist", "finance", "health", "crm", "map", "news", "wiki", "mail", "crews", "work",
         "tasks", "needs_you", "tarot", "ops")

ENV = "ERI_MODULES"
SRC_ADDON, SRC_ENV, SRC_CONFIG, SRC_DEFAULT, SRC_STORED = "addon", "env", "config", "default", "stored"


def declared(env: Optional[Mapping[str, str]] = None) -> Optional[List[str]]:
    """The words of `ERI_MODULES` (lowercase, deduplicated), or None when unset / empty / `all`."""
    e = os.environ if env is None else env
    words: List[str] = []
    for part in (e.get(ENV) or "").replace(";", ",").replace(" ", ",").split(","):
        w = part.strip().lower().replace("-", "_")
        if w and w not in words:
            words.append(w)
    if not words or "all" in words:
        return None
    return words


def resolve(signals: Optional[Mapping[str, Optional[bool]]] = None, *, env: Optional[Mapping[str, str]] = None,
            addon_capabilities: Iterable[str] = (), stored: Optional[Mapping[str, Any]] = None,
            pinned: Iterable[str] = ()) -> Dict[str, Dict[str, Any]]:
    """`{module: {"on": bool, "source": ...}}` for every name in `KNOWN` (and any extra name an add-on declares)."""
    sig = signals or {}
    saved = {k: v for k, v in (stored or {}).items() if isinstance(v, bool)}
    locked = set(pinned)
    words = declared(env)
    listed: Set[str] = set(words or ())
    addon = {str(c).strip().lower().replace("-", "_") for c in addon_capabilities}
    out: Dict[str, Dict[str, Any]] = {}
    for name in list(KNOWN) + sorted(addon - set(KNOWN)):
        if name in addon:
            out[name] = {"on": True, "source": SRC_ADDON}
        elif name in listed:
            out[name] = {"on": True, "source": SRC_ENV}
        elif words is None and name in saved and name not in locked:
            out[name] = {"on": saved[name], "source": SRC_STORED}
        elif sig.get(name) is True:
            out[name] = {"on": True, "source": SRC_CONFIG}
        elif sig.get(name) is False:
            out[name] = {"on": False, "source": SRC_CONFIG}
        elif words is not None:
            out[name] = {"on": False, "source": SRC_ENV}
        else:
            out[name] = {"on": True, "source": SRC_DEFAULT}
    return out


def enabled(name: str, signals: Optional[Mapping[str, Optional[bool]]] = None, *,
            env: Optional[Mapping[str, str]] = None, addon_capabilities: Iterable[str] = (),
            stored: Optional[Mapping[str, Any]] = None, pinned: Iterable[str] = ()) -> bool:
    return bool(resolve(signals, env=env, addon_capabilities=addon_capabilities, stored=stored,
                        pinned=pinned).get(name, {}).get("on", True))


def flag(raw: Optional[str]) -> bool:
    """The truthiness every `*_ENABLED` flag of the stack uses."""
    return (raw or "").strip().lower() in ("1", "true", "yes", "on")
