# SPDX-License-Identifier: MPL-2.0
"""Flags of the books. Off by default: with `FINANCE_BOOKS_ENABLED` unset every route answers 404 and nothing differs from today."""
from __future__ import annotations

import os
from typing import Mapping, Optional

_ON = ("1", "true", "yes", "on")


def _on(env: Mapping[str, str], key: str) -> bool:
    return (env.get(key) or "").strip().lower() in _ON


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """The books need the native store and the view, like the plan."""
    e = os.environ if env is None else env
    return _on(e, "FINANCE_BOOKS_ENABLED") and _on(e, "FINANCE_NATIVE_ENABLED") and _on(e, "FINANCE_VIEW_ENABLED")


def attribution(env: Optional[Mapping[str, str]] = None) -> bool:
    """`FINANCE_BOOKS_ATTRIBUTION`: the person's own budget reads count THEIR part of the joint accounts they hold (the default is an equal share).
    Off, every figure is exactly what it is today."""
    e = os.environ if env is None else env
    return enabled(e) and _on(e, "FINANCE_BOOKS_ATTRIBUTION")


def learn(env: Optional[Mapping[str, str]] = None) -> bool:
    """`FINANCE_BOOKS_LEARN`: a classification run also suggests a category from what the person categorised by hand (no model). Suggest only."""
    e = os.environ if env is None else env
    return enabled(e) and _on(e, "FINANCE_BOOKS_LEARN")


def learn_auto(env: Optional[Mapping[str, str]] = None) -> bool:
    """`FINANCE_BOOKS_LEARN_AUTO`: on top of `learn`, a very confident proposal is applied without asking (reviewable and undoable)."""
    e = os.environ if env is None else env
    return learn(e) and _on(e, "FINANCE_BOOKS_LEARN_AUTO")


def _num(e: Mapping[str, str], key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float((e.get(key) or "").strip())
    except ValueError:
        return default
    return v if lo <= v <= hi else default


def learn_min(env: Optional[Mapping[str, str]] = None) -> float:
    """`FINANCE_BOOKS_LEARN_MIN` (default 0.5): the lowest confidence that is shown as a suggestion."""
    return _num(os.environ if env is None else env, "FINANCE_BOOKS_LEARN_MIN", 0.5, 0.3, 0.99)


def learn_auto_min(env: Optional[Mapping[str, str]] = None) -> float:
    """`FINANCE_BOOKS_LEARN_AUTO_MIN` (default 0.95): the confidence from which a proposal is applied by itself."""
    return _num(os.environ if env is None else env, "FINANCE_BOOKS_LEARN_AUTO_MIN", 0.95, 0.8, 0.999)
