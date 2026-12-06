# SPDX-License-Identifier: AGPL-3.0-only
"""Before/after hooks of the tool dispatcher (`_exec_tool`).

An extension point for the recorder, the tracer and any future observer, so they do not
have to touch the dispatcher. Empty by default: with no hook registered the dispatcher
pays one list check. A hook can only OBSERVE: it cannot change the call or its result, and
an exception inside a hook is logged and swallowed (a broken observer never fails a turn).

    before(ctx, name, args)            -> None
    after(ctx, name, args, result)     -> None   # result = (call_id, name, out, ok, ms, entry)

Hooks may be plain functions or coroutine functions.
"""
from __future__ import annotations

import inspect
import logging
from typing import Any, Callable, List

log = logging.getLogger("brain_assist.hooks")

_BEFORE: List[Callable[..., Any]] = []
_AFTER: List[Callable[..., Any]] = []


def add_before(fn: Callable[..., Any]) -> Callable[..., Any]:
    if fn not in _BEFORE:
        _BEFORE.append(fn)
    return fn


def add_after(fn: Callable[..., Any]) -> Callable[..., Any]:
    if fn not in _AFTER:
        _AFTER.append(fn)
    return fn


def remove(fn: Callable[..., Any]) -> None:
    for lst in (_BEFORE, _AFTER):
        if fn in lst:
            lst.remove(fn)


def clear() -> None:
    _BEFORE.clear()
    _AFTER.clear()


def active() -> bool:
    return bool(_BEFORE or _AFTER)


async def _run(fns: List[Callable[..., Any]], *a: Any) -> None:
    for fn in list(fns):
        try:
            r = fn(*a)
            if inspect.isawaitable(r):
                await r
        except Exception:  # noqa: BLE001 - an observer must never fail the call
            log.exception("hook %s failed", getattr(fn, "__name__", fn))


async def run_before(ctx: Any, name: str, args: Any) -> None:
    if _BEFORE:
        await _run(_BEFORE, ctx, name, args)


async def run_after(ctx: Any, name: str, args: Any, result: Any) -> None:
    if _AFTER:
        await _run(_AFTER, ctx, name, args, result)
