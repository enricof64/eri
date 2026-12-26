# SPDX-License-Identifier: MPL-2.0
"""Native movement -> Wealthfolio cash activity, and the export in the operator's table shape (SPEC §935).

The idempotency key travels INSIDE the activity: its `comment` ends with `[eri-feed:<first 24 chars of the ledger
fingerprint>]`. The tag is deliberately NOT `[ERI Finance]` (`app.py` OWN_TAG): rows of the feed stand in for bank-imported
rows, so the agent's edit/delete guard must keep treating them as someone else's.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date
from typing import Any, Dict, Iterable, List, Optional

TAG_LEN = 24
TAG_RE = re.compile(r"\[eri-feed:([0-9a-f]{%d})\]" % TAG_LEN)
EXPORT_COLUMNS = ("provider", "enable_banking_acct_id", "wealthfolio_account_id", "transaction_id", "date", "amount",
                  "currency", "description", "imported_at")          # imported_at left empty: the "imported" flag is cleared


def tag_for(fingerprint: str) -> str:
    return "[eri-feed:%s]" % (fingerprint or "")[:TAG_LEN].ljust(TAG_LEN, "0").lower()


def tag_of(comment: Any) -> Optional[str]:
    """The 24-character key a comment carries, or None."""
    m = TAG_RE.search(str(comment or ""))
    return m.group(1) if m else None


def key_of(fingerprint: str) -> str:
    return tag_for(fingerprint)[len("[eri-feed:"):-1]


def activity_type(row: Dict[str, Any]) -> str:
    """Cash activity type of a native row. The sign decides; FEE and TAX only when the source said so and money left.
    A TRANSFER_OUT becomes a plain WITHDRAWAL: pairing transfers is not reproduced (the old workflow's rules are unknown)."""
    amount = float(row["amount"])
    kind = str(row.get("kind") or "").upper()
    if amount < 0 and kind in ("FEE", "TAX"):
        return kind
    return "DEPOSIT" if amount > 0 else "WITHDRAWAL"


def activity_for(row: Dict[str, Any], wrapper_account_id: str) -> Dict[str, Any]:
    amount = round(abs(float(row["amount"])), 2)
    # a payer-controlled text must not carry the agent's ownership tag (it would unlock the "own row" edit path)
    note = " ".join(TAG_RE.sub("", str(row.get("description") or "")).replace("[ERI Finance]", "").split())[:60]
    day = row["date"]
    return {"accountId": wrapper_account_id, "date": day.isoformat() if isinstance(day, date) else str(day)[:10],
            "activityType": activity_type(row), "currency": row.get("currency") or "EUR", "fee": 0,
            "comment": f"{note} {tag_for(row['transaction_id'])}".strip(), "isDraft": False, "isValid": True,
            "symbol": "", "quantity": 1, "unitPrice": amount, "amount": amount}


def operator_rows(rows: Iterable[Dict[str, Any]], wrapper_account_id: str) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        out.append({"provider": r.get("provider", ""), "enable_banking_acct_id": r.get("src_uid", ""),
                    "wealthfolio_account_id": wrapper_account_id, "transaction_id": r["transaction_id"],
                    "date": r["date"].isoformat() if isinstance(r["date"], date) else str(r["date"]),
                    "amount": f"{float(r['amount']):.2f}", "currency": r.get("currency", "EUR"),
                    "description": r.get("description", ""), "imported_at": ""})
    return out


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_NUMBER = re.compile(r"^[+-]?\d+(?:[.,]\d+)?$")
_TEXT_COLUMNS = ("provider", "enable_banking_acct_id", "wealthfolio_account_id", "transaction_id", "description")


def neutralise_cell(v: Any) -> Any:
    """A text cell a spreadsheet would read as a formula (it starts with `=`, `+`, `-`, `@`, a tab or a return) gets a leading apostrophe, so it is shown
    as text. A plain number (`-12.50`) is left alone: the amount columns stay machine-readable. Payer-controlled text (the description) is the case that matters."""
    if isinstance(v, str) and v.startswith(_FORMULA_START) and not _NUMBER.match(v):
        return "'" + v
    return v


def to_csv(rows: List[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows({**r, **{c: neutralise_cell(r.get(c)) for c in _TEXT_COLUMNS if c in r}} for r in rows)
    return buf.getvalue()
