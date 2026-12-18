# SPDX-License-Identifier: MPL-2.0
"""ERI Mail: the native web mail client (SPEC §941), slice 1: READ ONLY.

Everything here is OFF unless `MAIL_CLIENT_ENABLED` is on. The package never writes to a mailbox: no flag,
move, label, draft or send verb exists in it (a test scans the sources). Replies, flags and rules are later slices.

Layout: `backend` (the contract and its dataclasses), `query` (the neutral search AST), `crypto` + `store` (the
per-mailbox encrypted SQLite store), `adapters/` (Gmail API, generic IMAP), `sanitize` (HTML for the sandboxed
frame), `audience` (who may use a mailbox besides the person), `discovery` (provider suggestions),
`service` (glue) and `routes` (the person-only HTTP surface).
"""
from __future__ import annotations

import os
from .. import instance as _inst

_TRUE = ("1", "true", "yes", "on")


def enabled() -> bool:
    """The master switch. Default off: no route answers, no store is opened, no provider is called."""
    return (_inst.getenv("MAIL_CLIENT_ENABLED") or "").strip().lower() in _TRUE
