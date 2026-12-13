# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Finance, native mode (SPEC §904): ERI's own store and bank feeds.

The wrapper mode reads a portfolio provider (Wealthfolio). The native mode keeps
the accounts and transactions in ERI's `finance` schema, fed by the operator's
OWN open-banking provider (a `BankFeedProvider`) or by statement files, and
answers the same read contract (§900). Everything here is OFF unless
`FINANCE_NATIVE_ENABLED` is truthy.
"""
import os


def enabled() -> bool:
    return (os.environ.get("FINANCE_NATIVE_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")
