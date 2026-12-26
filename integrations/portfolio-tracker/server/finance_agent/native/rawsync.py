# SPDX-License-Identifier: MPL-2.0
"""ERI Finance raw ledger (SPEC §925, phase R3): the bridge between a bank-feed adapter and `RawSink`.

Used by the sync job only when `FINANCE_RAW_ENABLED` is on (with the native mode). The adapter is downloaded ONCE per account
and pass: its booked rows still feed `finance.transaction` exactly as before (that path is unchanged), and the same rows plus
the pending ones and the bank's original objects feed the ledger. A failure of the ledger never stops the legacy path (the
caller records it and goes on); an adapter that does not return the original object is not written to the ledger.
"""
from __future__ import annotations

from datetime import date
from typing import Dict, List, Optional, Tuple

from . import dedup, rawmap
from .model import Connection, StoredAccount
from .providers import BankFeedProvider, RawFeedRow
from .rawledger import AppendResult, BatchSpec, RawInput, RawSink


class RawFeed:
    def __init__(self, sink: RawSink):
        self.sink = sink
        self._refs: Dict[Tuple[str, str], Tuple[str, str]] = {}

    def capable(self, provider: BankFeedProvider) -> bool:
        return bool(getattr(provider, "raw_version", ""))

    async def account(self, person: str, acct: StoredAccount, provider: BankFeedProvider, conn: Connection) -> Tuple[str, str]:
        """(`account_ref`, the full number or '') of the account. The ref is a salted hash of the FULL number when the bank
        exposes it, so a re-link or another provider on the same account lands on the same ref; otherwise it is derived from
        ERI's own account id (stable for this account, but it does not bridge providers: that needs the person's confirmation,
        phase P1)."""
        key = (conn.id, acct.source_uid)
        if key not in self._refs:
            number = await provider.account_number(conn, acct.source_uid)
            # a confirmed mapping first (a re-link, another provider, a migrated account), then the number, then ERI's own id
            ref = await rawmap.resolve_ref(self.sink, person, provider.id, acct.source_uid, number, f"eri-account:{acct.id}")
            self._refs[key] = (ref, number)
        return self._refs[key]

    async def since(self, person: str, ref: str, provider: BankFeedProvider, today: date) -> date:
        return await self.sink.feed_window(person, ref, provider.id, today)

    async def append(self, person: str, acct: StoredAccount, provider: BankFeedProvider, conn: Connection, ref: str,
                     number: str, items: List[RawFeedRow], since: date, today: date) -> AppendResult:
        inputs: List[RawInput] = []
        for it in items:
            t = it.tx
            row = dedup.Row(account_ref=ref, booked_at=t.booked_at, amount=t.amount, currency=t.currency,
                            description=t.description or t.counterparty, provider=provider.id, txn_id=t.uid or "",
                            status=it.status, id_stability=provider.id_stability if t.uid else dedup.NONE,
                            pending_link=it.pending_link)
            inputs.append(RawInput(row=row, payload=it.payload, counterparty=t.counterparty, provider_account_uid=acct.source_uid,
                                   institution=conn.institution_name, connection_id=conn.id,
                                   own_numbers=(number,) if number else (), adapter_version=provider.raw_version))
        spec = BatchSpec(provider.id, "sync", conn.id, since, today)
        # no `coverage` here: a feed's own surplus is a late booking, new; the coverage question is for a FILE against a feed (R4)
        return await self.sink.append(person, spec, inputs)

