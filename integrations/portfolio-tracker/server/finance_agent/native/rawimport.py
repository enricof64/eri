# SPDX-License-Identifier: MPL-2.0
"""ERI Finance raw ledger (SPEC §925, phase R4): a statement file as input of `RawSink`.

`statement_inputs` turns the rows `importer.parse` read (CSV, OFX, QIF: §916) into `RawInput`s of provider `import:<format>`,
the same shape every other source uses, so the dedup of `dedup.py` treats a file and a bank feed alike. Nothing here reads or
writes a store: the preview and the commit are `RawSink.preview` / `RawSink.commit`, and the routes are `view/raw_import_routes.py`.

The payload kept for a row is its parsed cells (never the line number or the position in the file): the same statement imported
twice, or two statements that overlap, produce the same sighting and so change nothing.
"""
from __future__ import annotations

import hashlib
from typing import List

from . import dedup
from .importer import ImportResult
from .model import StoredAccount
from .rawledger import RawInput

ADAPTER = "statement-v1"
# Only an OFX FITID is an id the bank assigned: QIF's `N` is a cheque number and a CSV has none, so those rows are told apart by
# content (the fingerprint tiers) and never by an id.
STABLE_ID_FORMATS = ("ofx",)


def bind(file_sha256: str, account_id: str, fmt: str) -> str:
    """What a preview and its commit must agree on besides the ledger: the file, the account and the format read."""
    return hashlib.sha256(f"{file_sha256}|{account_id}|{fmt}".encode()).hexdigest()


def statement_inputs(acct: StoredAccount, account_ref: str, res: ImportResult) -> List[RawInput]:
    provider = "import:" + res.format
    keyed = res.format in STABLE_ID_FORMATS
    out: List[RawInput] = []
    for t in res.rows:
        uid = t.uid if keyed else ""
        row = dedup.Row(account_ref=account_ref, booked_at=t.booked_at, amount=t.amount, currency=t.currency,
                        description=t.description or t.counterparty, provider=provider, txn_id=uid, status="booked",
                        id_stability=dedup.STABLE if uid else dedup.NONE)
        payload = {"format": res.format, "booked_at": t.booked_at.isoformat(), "amount": dedup.amount_text(dedup.to_cents(t.amount)),
                   "currency": t.currency, "counterparty": t.counterparty, "description": t.description, "uid": t.uid}
        out.append(RawInput(row=row, payload=payload, counterparty=t.counterparty, provider_account_uid=acct.source_uid,
                            institution=acct.institution, connection_id=acct.connection_id or None,
                            source_meta={"format": res.format}, adapter_version=ADAPTER))
    return out


