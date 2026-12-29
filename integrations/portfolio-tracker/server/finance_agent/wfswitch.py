# SPDX-License-Identifier: MPL-2.0
"""The one switch for the wrapper source: `FINANCE_WEALTHFOLIO_ENABLED`.

On by default (unset or any value that is not an "off" word). Set to `0`/`false`/`no`/`off` and NO code path of this server
opens a connection to the wrapper: not the request routes (`Caller.wealthfolio()` answers None, the legacy tool operations answer
a plain "source off" 410), not the host CLIs and jobs (`legacy_feed.wf_from_env` refuses before any network), not the native
MCP writes (`wfmcp.native_url` answers ""). Nothing waits for a timeout and nothing logs an error: a switched-off source is a
state, not a failure, and every answer that used to come from it says so.

This module imports nothing from the package so that identity, wfmcp, the native adapter and the CLIs can all use it.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

_OFF = ("0", "false", "no", "off")

SOURCE_OFF = ("Wealthfolio source is off (FINANCE_WEALTHFOLIO_ENABLED=0): ERI Finance reads its own ledger and makes no call "
              "to the wrapper")


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get("FINANCE_WEALTHFOLIO_ENABLED") or "").strip().lower() not in _OFF


class SourceOff(Exception):
    """The wrapper source is switched off: raised by code that was asked to reach it anyway (CLIs, jobs)."""

    def __init__(self, what: str = ""):
        super().__init__((what + ": " if what else "") + SOURCE_OFF)
