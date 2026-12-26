# SPDX-License-Identifier: MPL-2.0
"""ERI Finance shared ownership (docs/dev/eri-finance-shared-ownership.md): one item held by several holders with dated shares,
consent for an ERI counterpart, an owner-asserted label for an external one. Off unless FINANCE_SHARES_ENABLED (and a native database)."""
import os

_ON = ("1", "true", "yes", "on")


def enabled() -> bool:
    return (os.environ.get("FINANCE_SHARES_ENABLED") or "").strip().lower() in _ON
