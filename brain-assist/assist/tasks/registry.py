# SPDX-License-Identifier: MPL-2.0
"""The task-store registry: adapters declare themselves, nothing names them.

An adapter module in this package ends with a module-level marker::

    STORE = StoreSpec("vikunja", "Vikunja", _build)

`_build(ctx)` makes the adapter from the person's connectors (`ctx.cfg` is
their `tasks` connector, `await ctx.conf("<service>")` any other one) or
returns None when they have not linked it (-> `reason: not_linked`).
`resolve.py`, `features.py`, `routes.py` and `shared.py` never name a
provider: they ask the registry, or read `Capabilities`.

Rules (SPEC §36.12):

- `slug` is public API: it is stored in `tasks.backend` and returned as
  `backend` to the apps. Never rename a shipped one.
- exactly one spec is `default=True` (caldav): it serves an empty or unknown
  `tasks.backend`. A known slug whose builder returns None is NOT a fallback to
  the default (vikunja without a token stays `not_linked`).
- discovery is lazy (first call), so importing this module never imports the
  adapters (no cycle with service/resolve/routes).
- this package also holds modules that are not adapters; they are listed in
  `_SKIP`, and `tests/test_tasks_registry.py` fails when a module is neither
  listed nor declares a `STORE`.
"""
from __future__ import annotations

import importlib
import importlib.util
import pkgutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from .backend import TaskBackend

# modules of this package that are not adapters (the guard test keeps it honest)
_SKIP: FrozenSet[str] = frozenset({
    "backend", "external", "ical", "internal_api", "migrate", "migrate_caldav", "model", "nlparse",
    "pimstore", "planner", "recur", "registry", "resolve", "routes", "service", "shared",
    "shopping", "tools", "vtodo",
})


@dataclass
class BuildCtx:
    user_id: str
    tz: ZoneInfo
    cfg: Dict[str, Any]                                   # the person's `tasks` connector
    conf: Callable[[str], Awaitable[Dict[str, Any]]]      # any other connector of the person


@dataclass(frozen=True)
class StoreSpec:
    slug: str                     # public API, immutable once shipped
    label: str                    # human name
    build: Callable[[BuildCtx], Awaitable[Optional[TaskBackend]]]
    default: bool = False
    order: int = 100


_STORES: Optional[Dict[str, StoreSpec]] = None
_EXTRA: Tuple[Path, ...] = ()


def _check(mod_name: str, spec: Any, seen: Dict[str, StoreSpec]) -> StoreSpec:
    if not isinstance(spec, StoreSpec):
        raise ImportError(f"{mod_name}: STORE must be a StoreSpec")
    if not spec.slug or spec.slug != spec.slug.strip().lower():
        raise ImportError(f"{mod_name}: slug {spec.slug!r} must be non-empty lowercase")
    if spec.slug in seen:
        raise ImportError(f"{mod_name}: duplicate task store slug {spec.slug!r}")
    return spec


def _load() -> Dict[str, StoreSpec]:
    seen: Dict[str, StoreSpec] = {}
    pkg = importlib.import_module(__package__)
    for m in pkgutil.iter_modules(pkg.__path__):
        if m.name in _SKIP:
            continue
        try:
            mod = importlib.import_module(f"{__package__}.{m.name}")
        except Exception as e:  # noqa: BLE001
            raise ImportError(f"task store module {m.name}: {e}") from e
        spec = getattr(mod, "STORE", None)
        if spec is not None:
            seen[_check(m.name, spec, seen).slug] = spec
    for d in _EXTRA:
        for f in sorted(d.glob("*.py")):
            name = f"_eri_task_store_{f.stem}"
            s = importlib.util.spec_from_file_location(name, f)
            mod = importlib.util.module_from_spec(s)          # type: ignore[arg-type]
            sys.modules[name] = mod
            try:
                s.loader.exec_module(mod)                     # type: ignore[union-attr]
            except Exception as e:  # noqa: BLE001
                raise ImportError(f"task store module {f.name}: {e}") from e
            spec = getattr(mod, "STORE", None)
            if spec is not None:
                seen[_check(f.name, spec, seen).slug] = spec
    defaults = [s.slug for s in seen.values() if s.default]
    if len(defaults) != 1:
        raise ImportError(f"exactly one task store must be default, found {defaults}")
    return seen


def stores() -> Dict[str, StoreSpec]:
    global _STORES
    if _STORES is None:
        _STORES = _load()
    return _STORES


def reload(extra_dirs: Sequence[Path] = ()) -> Dict[str, StoreSpec]:
    """Forget the discovery (tests; `extra_dirs` = more folders of adapter files)."""
    global _STORES, _EXTRA
    _EXTRA = tuple(Path(d) for d in extra_dirs)
    _STORES = None
    return stores()


def get(slug: str) -> Optional[StoreSpec]:
    return stores().get((slug or "").strip().lower())


def default() -> StoreSpec:
    return next(s for s in stores().values() if s.default)


def slugs() -> List[str]:
    return [s.slug for s in sorted(stores().values(), key=lambda s: (s.order, s.slug))]
