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
