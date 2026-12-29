# SPDX-License-Identifier: MPL-2.0
"""One shared account, counted once (SPEC 1010.2): when both holders connect their bank, the same account arrives twice (one account row per person).

This module finds those pairs and links them in the NATIVE layer only. The raw ledger and its tables are never written, and no schema is added: the link
is expressed with the fields every reader already honours,

* the **primary** account becomes a joint account (`tipo = cointestato`) whose holders (`titolari`) are the union of both;
* the **alias** (the other person's copy) is archived (`active = False`) and marked joint with the same holders, so the app cannot "restore" it by
  mistake (`books.accounts`: a joint account is changed by the operator, not from the app).

An archived account is already left out of the net worth, the lists, the budget, the cash flow, the recurring detection, the derive layer and the next sync
(`native.sync` only syncs active accounts), so nothing is counted twice, and each holder reads the primary through the holders list. The alias keeps its
rows and its bank connection: unlinking puts the three fields back from the revert file.

Evidence, in order. `strong`: the bank's identification hash of both accounts is the same (kept at adoption, when the bank sent one), or the same
institution, currency and last four characters PLUS enough identical movements (same day and signed amount). `possible`: the same institution and
currency and either the same last four with too few movements to compare, or no last four on one side and many identical movements. Two different last
four characters is never a candidate. A `possible` pair is linked only with `--accept-possible`. Pure functions here, the I/O in `detect` and `link`."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import StoredAccount

MIN_SHARED = 3                 # identical movements needed next to a matching last four
MIN_SHARED_NO_MASK = 5         # ... when one side has no last four
MIN_RATIO = 0.6                # of the smaller side's movements inside the common window (0.8 without a last four)
MIN_RATIO_NO_MASK = 0.8
KINDS = ("bank", "savings")


@dataclass(frozen=True)
class Candidate:
    primary: str
    alias: str
    tier: str                  # strong | possible
    evidence: Tuple[str, ...]  # words only: ident, mask, overlap, no_overlap
    shared: int = 0            # identical movements
    alias_older: int = 0       # alias movements before the primary's first one (hidden after the link)


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def _key(r: Dict[str, Any]) -> Tuple[date, int]:
    return r["date"], int(round(float(r["amount"]) * 100))


def overlap(a: Sequence[Dict[str, Any]], b: Sequence[Dict[str, Any]]) -> Tuple[int, float, int]:
    """(identical movements, their share of the smaller side inside the common window, rows of `b` before `a`'s first day)."""
    if not a or not b:
        return 0, 0.0, 0
    ka, kb = Counter(_key(r) for r in a), Counter(_key(r) for r in b)
    lo, hi = max(min(d for d, _ in ka), min(d for d, _ in kb)), min(max(d for d, _ in ka), max(d for d, _ in kb))
    wa, wb = sum(n for (d, _), n in ka.items() if lo <= d <= hi), sum(n for (d, _), n in kb.items() if lo <= d <= hi)
    shared = sum(min(n, kb.get(k, 0)) for k, n in ka.items() if lo <= k[0] <= hi)
    first_a = min(d for d, _ in ka)
    return shared, (shared / min(wa, wb)) if min(wa, wb) else 0.0, sum(n for (d, _), n in kb.items() if d < first_a)


def _history(rows: Sequence[Dict[str, Any]]) -> Tuple[date, int]:
    return (min(r["date"] for r in rows) if rows else date.max), -len(rows)


def is_linked(a: StoredAccount, b: StoredAccount) -> bool:
    """Already one account: one is archived, both are joint and the holders of the archived one are holders of the other."""
    for x, y in ((a, b), (b, a)):
        if not x.active and y.active and x.tipo == "cointestato" == y.tipo and {t.lower() for t in x.titolari} <= {t.lower() for t in y.titolari}:
            return True
    return False


def pair(a: StoredAccount, b: StoredAccount, rows: Dict[str, Sequence[Dict[str, Any]]], idents: Dict[str, str]) -> Optional[Candidate]:
    """The candidate for two accounts of two different people, or None."""
    if a.person.lower() == b.person.lower() or not (a.active and b.active) or a.kind not in KINDS or b.kind not in KINDS:
        return None
    if a.currency.upper() != b.currency.upper() or not _norm(a.institution) or _norm(a.institution) != _norm(b.institution):
        return None
    if is_linked(a, b):
        return None
    # the one with the longer history is the primary: nothing the other holds is lost to the link
    first, second = sorted((a, b), key=lambda x: (_history(rows.get(x.id, ())), x.id))
    ev: List[str] = []
    ia, ib = idents.get(a.id, ""), idents.get(b.id, "")
    if ia and ia == ib:
        ev.append("ident")
    if ia and ib and ia != ib:
        return None
    ma, mb = (a.mask or "").strip(), (b.mask or "").strip()
    if ma and mb and ma != mb:
        return None
    mask = bool(ma and mb)
    shared, ratio, older = overlap(rows.get(first.id, ()), rows.get(second.id, ()))
    if mask:
        ev.append("mask")
    if shared >= (MIN_SHARED if mask else MIN_SHARED_NO_MASK) and ratio >= (MIN_RATIO if mask else MIN_RATIO_NO_MASK):
        ev.append("overlap")
    elif mask:
        ev.append("no_overlap")
    if "ident" in ev or ("mask" in ev and "overlap" in ev):
        tier = "strong"
    elif "mask" in ev or "overlap" in ev:
        tier = "possible"
    else:
        return None
    return Candidate(first.id, second.id, tier, tuple(ev), shared, older)


def find(accounts: Sequence[StoredAccount], rows: Dict[str, Sequence[Dict[str, Any]]], idents: Dict[str, str], person: Optional[str] = None) -> List[Candidate]:
    """Every candidate pair among the active bank and savings accounts (those of `person` only when given). An account is offered in at most one pair: the
    strongest first, so a doubtful second match never competes with a sure one."""
    live = [x for x in accounts if x.active and x.kind in KINDS]
    cands = [c for i, a in enumerate(live) for b in live[i + 1:] if (c := pair(a, b, rows, idents)) is not None]
    by_id = {x.id: x for x in accounts}
    if person:
        p = person.lower()
        cands = [c for c in cands if any(by_id[i].person.lower() == p or p in {t.lower() for t in by_id[i].titolari} for i in (c.primary, c.alias))]
    cands.sort(key=lambda c: (c.tier != "strong", -c.shared, c.primary, c.alias))
    used: set = set()
    out = []
    for c in cands:
        if c.primary in used or c.alias in used:
            continue
        used.update((c.primary, c.alias))
        out.append(c)
    return out


def linked_pair(primary: StoredAccount, alias: StoredAccount) -> Tuple[StoredAccount, StoredAccount]:
    """The two accounts as they are stored after the link (pure)."""
    holders = tuple(sorted({t.lower() for t in (*primary.titolari, *alias.titolari, primary.person, alias.person)}))
    return (replace(primary, tipo="cointestato", titolari=holders), replace(alias, tipo="cointestato", titolari=holders, active=False))


_KEYS = ("tipo", "titolari", "active")


def snapshot(a: StoredAccount) -> Dict[str, Any]:
    return {"tipo": a.tipo, "titolari": list(a.titolari), "active": a.active}


def restored(a: StoredAccount, before: Dict[str, Any]) -> StoredAccount:
    return replace(a, tipo=before["tipo"], titolari=tuple(before["titolari"]), active=bool(before["active"]))


# ── the operator commands (`accounts_cli link-detect | link | link-revert`) ─────────────────────────────────────────────

HISTORY_FROM = date(2000, 1, 1)


async def _evidence(store, accounts: Sequence[StoredAccount], ledger: Any, today: date) -> Tuple[Dict[str, list], Dict[str, str]]:
    rows: Dict[str, list] = {}
    for a in accounts:
        rows[a.id] = await store.transactions([a.id], HISTORY_FROM, today)
    idents: Dict[str, str] = {}
    if ledger is not None:
        from .budget import KIND_IDENT
        for a in accounts:
            if a.connection_id and a.source_uid:
                try:
                    h = await ledger.account_ref(a.connection_id, a.source_uid, KIND_IDENT)
                except Exception:  # noqa: BLE001 - the hash is only one kind of evidence
                    h = ""
                if h:
                    idents[a.id] = h
    return rows, idents


async def detect(store, person: str, *, ledger: Any = None, today: Optional[date] = None, out=print) -> int:
    """Read only: counts and opaque account ids, never a name, a number or an amount."""
    today = today or date.today()
    accounts = [a for a in await store.accounts() if a.kind in KINDS]
    rows, idents = await _evidence(store, [a for a in accounts if a.active], ledger, today)
    found = find(accounts, rows, idents, person)
    for c in found:
        out(f"{c.primary} <- {c.alias} tier={c.tier} evidence={','.join(c.evidence)} shared_movements={c.shared} hidden_after_link={c.alias_older}")
    n_s = sum(1 for c in found if c.tier == "strong")
    out(f"{len(found)} candidate(s): strong={n_s} possible={len(found) - n_s} ({sum(1 for a in accounts if a.active)} active bank/savings account(s) read)")
    return 0


async def link(store, person: str, primary: str, alias: str, *, apply: bool, revert_file: str, accept_possible: bool = False,
               allow_history_loss: bool = False, ledger: Any = None, today: Optional[date] = None, out=print) -> int:
    """Link two accounts of two holders into one. A dry run unless `apply`; the revert file (mode 0600) holds both accounts' previous fields and is on disk
    BEFORE the first write. Idempotent: an already linked pair changes nothing."""
    import json
    import os
    today = today or date.today()
    accounts = {a.id: a for a in await store.accounts()}
    a, b = accounts.get(primary), accounts.get(alias)
    if a is None or b is None or primary == alias:
        out("refused: both accounts must exist and be two different accounts")
        return 2
    p = person.lower()
    if not any(x.person.lower() == p or p in {t.lower() for t in x.titolari} for x in (a, b)):
        out("refused: neither account is yours")
        return 2
    if is_linked(a, b):
        out("nothing to change: these two accounts are already one")
        return 0
    if a.person.lower() == b.person.lower():
        out("refused: both accounts belong to the same person")
        return 2
    if not (a.active and b.active):
        out("refused: an archived account cannot be linked")
        return 2
    rows, idents = await _evidence(store, [a, b], ledger, today)
    cand = pair(a, b, rows, idents) or pair(b, a, rows, idents)
    if cand is None:
        out("refused: nothing in the data says these two accounts are the same account (institution, currency, last four, movements)")
        return 2
    if cand.tier != "strong" and not accept_possible:
        out(f"refused: only a possible match ({','.join(cand.evidence)}); check it and add --accept-possible")
        return 2
    _s, _r, older = overlap(rows.get(primary, ()), rows.get(alias, ()))
    if older and not allow_history_loss:
        out(f"refused: {older} movement(s) of the alias are older than the primary's first one and would be hidden; swap them or add --allow-history-loss")
        return 2
    new_a, new_b = linked_pair(a, b)
    out(f"1 link planned ({cand.tier}); holders after: {len(new_a.titolari)}" + ("" if apply else " (dry run: add --apply)"))
    if not apply:
        return 0
    fd = os.open(revert_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"kind": "account_link", "person": p, "primary": primary, "alias": alias, "before": {primary: snapshot(a), alias: snapshot(b)}}, fh)
    await store.save_account(new_a)
    await store.save_account(new_b)
    out("applied")
    return 0


async def revert(store, person: str, revert_file: str, *, apply: bool, out=print) -> int:
    import json
    d = json.load(open(revert_file, encoding="utf-8"))
    if d.get("kind") != "account_link" or d.get("person") != person.lower():
        out("refused: that is not your account-link revert file")
        return 2
    accounts = {a.id: a for a in await store.accounts()}
    ids = [i for i in (d["primary"], d["alias"]) if i in accounts]
    out(f"{len(ids)} account(s) to restore" + ("" if apply else " (dry run: add --apply)"))
    if not apply:
        return 0
    for i in ids:
        await store.save_account(restored(accounts[i], d["before"][i]))
    out("restored")
    return 0
