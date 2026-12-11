# SPDX-License-Identifier: AGPL-3.0-only
"""Securities bought with cash that sits in ANOTHER account (SPEC §877).

The canonical model, verified on a throwaway Wealthfolio 3.13.1 (2026-12-11):

1. the imported bank outflow (a cash WITHDRAWAL) is converted into an INTERNAL CASH TRANSFER to the investment account
   (`POST /activities/convert-to-transfer`: it becomes TRANSFER_OUT, Wealthfolio creates the TRANSFER_IN cash leg in the
   investment account, both share one `sourceGroupId`, the Spending view stops counting it as spending);
2. a BUY in the investment account, paid by that cash: quantity x price + fee = the bank outflow, so the account's cash lands at 0
   and the cost basis is exactly what left the bank (the fee carries the declared fees, the accrued interest and the rounding).

A securities TRANSFER_IN plus an UNLINKED TRANSFER_OUT is NOT equivalent: the Spending view keeps the unlinked row as spending.
Pure helpers + the Wealthfolio calls; no FastAPI, so the migration script can use them too.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from . import fmt
from .wealthfolio import Wealthfolio, WealthfolioError


class PurchaseError(Exception):
    """A refusal with a sentence the user can read; nothing was written."""


def num(x: Any) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def day(a: Dict[str, Any]) -> str:
    return str(a.get("activityDate") or a.get("date") or "")[:10]


def note(a: Dict[str, Any]) -> str:
    return str(a.get("comment") if a.get("comment") is not None else (a.get("notes") or ""))


def is_cash(a: Dict[str, Any]) -> bool:
    return not (a.get("assetId") or a.get("assetSymbol"))


def is_plain_outflow(a: Dict[str, Any]) -> bool:
    """A bank outflow still counted as spending: a cash WITHDRAWAL, not part of any transfer."""
    return a.get("activityType") == "WITHDRAWAL" and is_cash(a) and not a.get("sourceGroupId")


def refs(comment: str) -> List[str]:
    """Id prefixes an old TRANSFER_IN comment points at: «… (id 1a2b3c4d)»."""
    return re.findall(r"\(id ([0-9A-Za-z-]{8,})\)", comment or "")


def funding(outflow: float, base: float, declared_fee: float, tol_pct: float) -> Dict[str, Any]:
    """The BUY fee that makes quantity x price + fee equal the bank outflow (cash lands at 0).
    Raises when the outflow is smaller than the cost (cash would go negative) or too far from it."""
    if outflow <= 0 or base <= 0:
        raise PurchaseError("importi non validi")
    fee = round(outflow - base, 2)
    if fee < -0.01:
        raise PurchaseError(f"l'uscita ({outflow:.2f}) è inferiore al costo dei titoli ({base:.2f}): la liquidità del conto "
                            "titoli resterebbe negativa. Controlla importo e uscita.")
    if abs(fee) / outflow * 100 > tol_pct:
        raise PurchaseError(f"l'uscita ({outflow:.2f}) e il costo dei titoli ({base:.2f}) differiscono di {fee:.2f}, oltre la "
                            f"tolleranza dell'{tol_pct:g}%: non è la stessa operazione, oppure manca il rateo di interessi.")
    fee = max(fee, 0.0)
    return {"fee": fee, "extra": round(fee - declared_fee, 2)}


def fee_note(fee: float, declared: float, extra: float) -> str:
    return (f"commissioni totali {fmt.num(fee, 2)} = dichiarate {fmt.num(declared, 2)} + rateo di interessi e arrotondamenti {fmt.num(extra, 2)}, "
            "così il costo coincide con l'uscita e la liquidità resta 0")


async def convert_outflow(w: Wealthfolio, outflow: Dict[str, Any], account_id: str) -> Dict[str, Any]:
    """Outflow -> linked internal cash transfer towards `account_id`. Refuses what would discard category splits."""
    if not is_plain_outflow(outflow):
        raise PurchaseError("la riga non è più un prelievo semplice non collegato")
    effects = await w.convert_effects(str(outflow["id"]), account_id)
    if any(int(e.get("removedSplits") or 0) > 0 for e in effects):
        raise PurchaseError("la riga ha suddivisioni di categoria che la conversione cancellerebbe: convertila dall'interfaccia "
                            "di Wealthfolio (Transazioni, «Make it a transfer…») e poi registra solo il BUY")
    return await w.convert_to_transfer(str(outflow["id"]), account_id)


async def undo_conversion(w: Wealthfolio, outflow_id: str) -> str:
    """Linked CASH pair -> the outflow is a WITHDRAWAL again and the cash leg is removed. Refuses securities transfers."""
    pair = await w.transfer_pair(outflow_id)
    if not pair or not pair.get("transferOut") or not pair.get("transferIn"):
        raise PurchaseError("la riga non fa parte di un trasferimento collegato")
    out, leg = pair["transferOut"], pair["transferIn"]
    if str(out.get("id")) != outflow_id or out.get("activityType") != "TRANSFER_OUT" or not is_cash(out) or not is_cash(leg) \
            or leg.get("activityType") != "TRANSFER_IN":
        raise PurchaseError("non è un trasferimento di sola liquidità (o l'id non è l'uscita): non lo tocco")
    amt = num(out.get("amount"))
    await w.unlink(outflow_id, str(leg["id"]))
    await w.delete_activity(str(leg["id"]))
    await w.update_activity({"id": outflow_id, "accountId": out["accountId"], "activityType": "WITHDRAWAL", "activityDate": day(out),
                             "quantity": num(out.get("quantity")) or 1.0, "unitPrice": num(out.get("unitPrice")) or amt,
                             "amount": amt, "currency": out.get("currency") or "EUR", "fee": num(out.get("fee")),
                             "comment": note(out), "isDraft": False})
    return str(leg["id"])


def buy_from_transfer_in(ti: Dict[str, Any], fee: float, outflow: Dict[str, Any], asset: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The BUY that replaces a securities TRANSFER_IN: same account, date, symbol, quantity and unit price; the fee closes the gap
    to the bank outflow. quoteMode / instrumentType are carried over from the asset so Wealthfolio keeps the same instrument."""
    qty, unit = num(ti.get("quantity")), num(ti.get("unitPrice"))
    act: Dict[str, Any] = {"accountId": ti["accountId"], "date": day(ti), "activityType": "BUY", "currency": ti.get("currency") or "EUR",
                           "fee": fee, "isDraft": False, "isValid": True, "symbol": str(ti.get("assetSymbol") or ""), "quantity": qty,
                           "unitPrice": unit, "amount": round(qty * unit, 6),
                           "comment": (note(ti) + f" [Acquisto pagato con l'uscita {day(outflow)} {fmt.num(num(outflow.get('amount')), 2)}; "
                                       "sostituisce il trasferimento di titoli]").strip()}
    if asset:
        if (asset.get("quoteMode") or "").upper() == "MANUAL":
            act["quoteMode"] = "MANUAL"
        if asset.get("instrumentType"):
            act["instrumentType"] = asset["instrumentType"]
    return act


async def find_outflow(w: Wealthfolio, ident: str) -> Dict[str, Any]:
    a = await w.find_activity(ident)
    if not a:
        raise PurchaseError("uscita non trovata (o id ambiguo): servono almeno 8 caratteri dell'id")
    return a


def guard(exc: Exception) -> str:
    return exc.message if isinstance(exc, WealthfolioError) else str(exc)
