# SPDX-License-Identifier: MPL-2.0
"""ERI Finance raw ledger: which ledger account a provider's account is (SPEC §925.2 rule 6, phase P1).

A ledger account is an `account_ref`. Several provider accounts, of the same provider (a re-link issues new ids) or of
different ones, can be ONE ledger account: `account_ref_map` holds those many-to-one confirmations. The order is fixed:

1. a confirmed mapping (the person said so; it always wins and is never re-pointed),
2. the salted hash of the account's FULL number, when the provider exposes it (the same number gives the same ref with any provider),
3. a ref derived from ERI's own account id (stable for that one account, it does not bridge anything).

`suggest` proposes a mapping by content: how much of what a new provider account lists is already in an existing ledger
account (same day, same signed amount, same currency, as a multiset). It never applies anything: a suggestion is a number the
person confirms with `RawSink.map_account`. Nothing here carries a description, an amount or an account number out.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from typing import Dict, List, Optional, Sequence

from . import dedup
from .rawledger import RawInput, RawSink

SUGGEST_MIN_ROWS = 5            # fewer rows than this prove nothing
SUGGEST_MIN_SHARE = 0.60        # share of the incoming rows already seen in the candidate account


async def resolve_ref(sink: RawSink, person: str, provider: str, provider_account_uid: str, full_number: str,
                      fallback_key: str) -> str:
    """The ledger account of one provider account (order above). A ref found by number or fallback is recorded in the map, so
    the answer stays the same if the provider later stops exposing the number; a map that disagrees with the number wins."""
    mapped = await sink.mapped_ref(person, provider, provider_account_uid)
    if mapped:
        return mapped
    ref = await sink.account_ref(person, full_number if full_number else fallback_key)
    if provider_account_uid:
        await sink.map_account(person, provider, provider_account_uid, ref, "auto")
    return ref


@dataclass(frozen=True)
class Suggestion:
    account_ref: str
    shared: int                  # incoming rows found in that account
    of: int                      # incoming rows
    share: float

    @property
    def confident(self) -> bool:
        return self.of >= SUGGEST_MIN_ROWS and self.share >= SUGGEST_MIN_SHARE


async def suggest(sink: RawSink, person: str, inputs: Sequence[RawInput], *, candidates: Optional[Sequence[str]] = None) -> List[Suggestion]:
    """Existing ledger accounts ranked by how much of `inputs` (one provider account's rows) they already hold. Read-only."""
    if not inputs:
        return []
    refs = list(candidates) if candidates is not None else await sink.account_refs(person)
    if not refs:
        return []
    lo = min(i.row.booked_at for i in inputs)
    hi = max(i.row.booked_at for i in inputs)
    want = Counter((i.row.booked_at, dedup.to_cents(i.row.amount), i.row.currency.upper()) for i in inputs)
    out: List[Suggestion] = []
    async with sink.store.session(person) as s:
        recs = await s.records(refs, lo - timedelta(days=dedup.PENDING_WINDOW_DAYS + 1), hi)
    by_ref: Dict[str, Counter] = {}
    for r in recs:
        by_ref.setdefault(r.account_ref, Counter())[(r.booked_at, r.amount, r.currency.upper())] += 1
    for ref, have in by_ref.items():
        shared = sum(min(n, have.get(k, 0)) for k, n in want.items())
        out.append(Suggestion(ref, shared, len(inputs), round(shared / len(inputs), 4)))
    return sorted(out, key=lambda x: (-x.share, x.account_ref))
