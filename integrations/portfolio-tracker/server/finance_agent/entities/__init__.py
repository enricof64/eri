# SPDX-License-Identifier: MPL-2.0
"""ERI Finance participations and companies (SPEC 926): entities, registers, equity stakes, shareholder loans. Off unless FINANCE_ENTITIES_ENABLED."""
import os

_ON = ("1", "true", "yes", "on")


def enabled() -> bool:
    """`FINANCE_ENTITIES_ENABLED`, which also needs `FINANCE_ASSETS_ENABLED`: a stake is an asset of the assets layer."""
    return ((os.environ.get("FINANCE_ENTITIES_ENABLED") or "").strip().lower() in _ON
            and (os.environ.get("FINANCE_ASSETS_ENABLED") or "").strip().lower() in _ON)
