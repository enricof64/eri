# SPDX-License-Identifier: MPL-2.0
"""A late-bound handle on a facade module, to break an import cycle without changing behaviour.

Some packages were split out of one big module (`approvals` -> `approvals_pkg/*`, `orchestrator` ->
`orchestration/*`) and the facade kept every public and private name, because tests (and a few callers) patch seams
such as `approvals._rows` or `orchestrator.llm` ON THE FACADE, and the moved code must see the patch. So the moved code
reads those names through the facade at call time. A plain `from .. import orchestrator as _orch` at module level makes
that a cycle (the facade imports the pieces, the pieces import the facade).

`lazy_module("assist.orchestrator")` returns an object that behaves like the module for attribute reads, but imports it
on first use (inside a call, when everything is loaded) instead of at import time. Every access still goes to the
module's CURRENT attribute, so `monkeypatch.setattr(orchestrator, "x", ...)` keeps working.

It is a deliberate, declared seam: `tests/test_import_cycles.py` lists every use, and a new one needs a reason.
Do not use it to hide a cycle that a leaf module (types, constants, a Protocol) would remove properly.
"""
from __future__ import annotations

import importlib
from typing import Any


class _LazyModule:
    __slots__ = ("_name", "_mod")

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_mod", None)

    def _load(self):
        mod = object.__getattribute__(self, "_mod")
        if mod is None:
            mod = importlib.import_module(object.__getattribute__(self, "_name"))
            object.__setattr__(self, "_mod", mod)
        return mod

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._load(), attr)

    def __setattr__(self, attr: str, value: Any) -> None:
        setattr(self._load(), attr, value)

    def __delattr__(self, attr: str) -> None:
        delattr(self._load(), attr)

    def __dir__(self):
        return dir(self._load())

    def __repr__(self) -> str:
        return f"<lazy {object.__getattribute__(self, '_name')}>"


def lazy_module(name: str) -> Any:
    """A handle that imports `name` on first attribute access (see the module docstring)."""
    return _LazyModule(name)
