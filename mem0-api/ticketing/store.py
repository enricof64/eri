# SPDX-License-Identifier: AGPL-3.0-only
"""The Postgres ticket store: `PgTicketStore`, composed from the responsibility mixins."""
from __future__ import annotations


from .store_core import _StoreCore
from .store_tickets import _TicketRows
from .store_comments import _TicketThread
from .store_assignments import _Assignments
from .store_board import _Board


class PgTicketStore(_StoreCore, _TicketRows, _TicketThread, _Assignments, _Board):
    """Postgres store: one connection per call, one transaction per change
    (the change, its label catalogue entries and its event together)."""
