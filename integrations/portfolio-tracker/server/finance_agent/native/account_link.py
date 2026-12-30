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
institution, currency, kind and a meaningful last four (at least 4 letters or digits, not a repeated or sequential placeholder) PLUS at least 6 identical
movements (same day, signed amount AND same description) on at least 2 distinct days, making up a minimum share of the smaller side. `possible`: the same
institution, currency and kind and either the same meaningful last four with too little to compare, or no last four on one side and many identical movements.
Two different last fours, another currency, kind or institution, or two accounts of the same person is never a candidate. A `possible` pair is linked only
with `--accept-possible`. Every refusal says why. Pure functions here, the I/O in `detect` and `link`."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import StoredAccount

MIN_SHARED = 6                 # identical movements (day, amount AND description) needed next to a matching last four
MIN_SHARED_NO_MASK = 8         # ... when one side has no last four
MIN_DISTINCT_DAYS = 2          # the identical movements must span at least this many days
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


def _skey(r: Dict[str, Any]) -> Optional[Tuple[date, int, str]]:
    """The movement's fingerprint including its description; None without one (it cannot prove anything)."""
    d = _norm(str(r.get("description") or ""))
    return (*_key(r), d) if d else None


def meaningful_mask(m: str) -> str:
    """The last four normalised, or '' when it cannot identify an account (too short, one repeated unit such as 0000 or abab, an ascending or descending run)."""
    s = "".join(ch for ch in (m or "").lower() if ch.isalnum())
    if len(s) < 4 or s in (s + s)[1:-1]:
        return ""
    steps = {ord(b) - ord(a) for a, b in zip(s, s[1:])}
    return "" if steps <= {1} or steps <= {-1} else s


def strict_overlap(a: Sequence[Dict[str, Any]], b: Sequence[Dict[str, Any]]) -> Tuple[int, float, int]:
    """(identical movements INCLUDING the description, their share of the smaller side inside the common window, distinct days they fall on)."""
    if not a or not b:
        return 0, 0.0, 0
    ka, kb = Counter(_key(r) for r in a), Counter(_key(r) for r in b)
    lo, hi = max(min(d for d, _ in ka), min(d for d, _ in kb)), min(max(d for d, _ in ka), max(d for d, _ in kb))
    wa, wb = sum(n for (d, _), n in ka.items() if lo <= d <= hi), sum(n for (d, _), n in kb.items() if lo <= d <= hi)
    sa, sb = Counter(k for k in map(_skey, a) if k), Counter(k for k in map(_skey, b) if k)
    common = {k: min(n, sb.get(k, 0)) for k, n in sa.items() if lo <= k[0] <= hi and sb.get(k, 0)}
    shared = sum(common.values())
    return shared, (shared / min(wa, wb)) if min(wa, wb) else 0.0, len({k[0] for k in common})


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


def assess(a: StoredAccount, b: StoredAccount, rows: Dict[str, Sequence[Dict[str, Any]]], idents: Dict[str, str]) -> Tuple[Optional[Candidate], str]:
    """(candidate, "") for two accounts of two different people, or (None, the reason in words)."""
    if a.person.strip().lower() == b.person.strip().lower():
        return None, "both accounts belong to the same person"
    if not (a.active and b.active):
        return None, "an archived account cannot be linked"
    if a.kind not in KINDS or b.kind not in KINDS or a.kind != b.kind:
        return None, "the two accounts are not of the same kind (bank or savings)"
    if a.currency.upper() != b.currency.upper():
        return None, "the two accounts have different currencies"
    if not _norm(a.institution) or _norm(a.institution) != _norm(b.institution):
        return None, "the two accounts are not at the same institution"
    if is_linked(a, b):
        return None, "already linked"
    # the one with the longer history is the primary: nothing the other holds is lost to the link
    first, second = sorted((a, b), key=lambda x: (_history(rows.get(x.id, ())), x.id))
    ev: List[str] = []
    ia, ib = idents.get(a.id, ""), idents.get(b.id, "")
    if ia and ib and ia != ib:
        return None, "the bank identification differs"
    if ia and ia == ib:
        ev.append("ident")
    ma, mb = meaningful_mask(a.mask), meaningful_mask(b.mask)
    if (a.mask or "").strip() and (b.mask or "").strip() and "".join(c for c in a.mask.lower() if c.isalnum()) != "".join(c for c in b.mask.lower() if c.isalnum()):
        return None, "the last four characters differ"
    mask = bool(ma and ma == mb)
    shared, ratio, days = strict_overlap(rows.get(first.id, ()), rows.get(second.id, ()))
    older = overlap(rows.get(first.id, ()), rows.get(second.id, ()))[2]
    if mask:
        ev.append("mask")
    if shared >= (MIN_SHARED if mask else MIN_SHARED_NO_MASK) and days >= MIN_DISTINCT_DAYS and ratio >= (MIN_RATIO if mask else MIN_RATIO_NO_MASK):
        ev.append("overlap")
    elif mask:
        ev.append("no_overlap")
    if "ident" in ev or ("mask" in ev and "overlap" in ev):
        tier = "strong"
    elif "mask" in ev or "overlap" in ev:
        tier = "possible"
    else:
        return None, ("nothing identifies these as one account: no bank identification, no meaningful matching last four, "
                      f"and fewer than {MIN_SHARED_NO_MASK} identical movements with the same description")
    return Candidate(first.id, second.id, tier, tuple(ev), shared, older), ""


def pair(a: StoredAccount, b: StoredAccount, rows: Dict[str, Sequence[Dict[str, Any]]], idents: Dict[str, str]) -> Optional[Candidate]:
    """The candidate for two accounts of two different people, or None."""
    return assess(a, b, rows, idents)[0]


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
    return {"tipo": a.tipo, "titolari": list(a.titolari), "active": a.active, "owner": a.person.lower()}


def _same(x: Any, y: Any) -> bool:
    return sorted(t.lower() for t in x) == sorted(t.lower() for t in y) if isinstance(x, list) and isinstance(y, list) else x == y


def restored(a: StoredAccount, before: Dict[str, Any]) -> StoredAccount:
    return replace(a, tipo=before["tipo"], titolari=tuple(before["titolari"]), active=bool(before["active"]))


def write_new_private_file(path: str, data: str) -> None:
    """Create `path` for the first time: O_EXCL (never overwrites), O_NOFOLLOW (never through a symlink), mode 0600, in a directory only its owner can change."""
    import os
    import stat
    d = os.path.dirname(os.path.abspath(path))
    st = os.stat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o022:
        raise PermissionError("the revert file's folder must be yours and not writable by others")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    dfd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def read_private_file(path: str) -> str:
    """Read a revert file: a regular file of yours, not readable by others, never through a symlink, bounded."""
    import os
    import stat
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077 or st.st_size > 65536:
            raise PermissionError("the revert file must be a small regular file of yours with mode 0600")
        return fh.read().decode("utf-8")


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
               allow_history_loss: bool = False, confirm_primary: str = "", confirm_alias: str = "", ledger: Any = None, today: Optional[date] = None,
               out=print) -> int:
    """Link two accounts of two holders into one. A dry run unless `apply`; `apply` also needs both account ids typed back. The revert file (mode 0600, created
    new, never over an existing file or a symlink) holds both accounts' fields before AND after and is on disk BEFORE the first write. Idempotent."""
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
    rows, idents = await _evidence(store, [a, b], ledger, today)
    cand, why = assess(a, b, rows, idents)
    if cand is None:
        out(f"refused: {why}")
        return 2
    if cand.tier != "strong" and not accept_possible:
        out(f"refused: only a possible match ({','.join(cand.evidence)}): too little proof that these are one account; check it and add --accept-possible")
        return 2
    _s, _r, older = overlap(rows.get(primary, ()), rows.get(alias, ()))
    if older and not allow_history_loss:
        out(f"refused: {older} movement(s) of the alias are older than the primary's first one and would be hidden; swap them or add --allow-history-loss")
        return 2
    new_a, new_b = linked_pair(a, b)
    out(f"1 link planned ({cand.tier}); holders: {a.person.lower()} + {b.person.lower()}; holders after: {len(new_a.titolari)}; "
        f"each will read the other's whole account" + ("" if apply else " (dry run: add --apply with --confirm-primary and --confirm-alias)"))
    try:  # the folder and the name are checked in a dry run too
        d = os.path.dirname(os.path.abspath(revert_file))
        if os.path.lexists(revert_file):
            raise FileExistsError
        import stat
        st = os.stat(d)
        if st.st_uid != os.geteuid() or st.st_mode & 0o022 or not stat.S_ISDIR(st.st_mode):
            raise PermissionError
    except FileExistsError:
        out("refused: the revert file already exists (it is never overwritten)")
        return 2
    except OSError:
        out("refused: the revert file's folder must exist, be yours and not be writable by others")
        return 2
    if not apply:
        return 0
    if (confirm_primary, confirm_alias) != (primary, alias):
        out("refused: type both account ids back with --confirm-primary and --confirm-alias to apply")
        return 2
    payload = {"kind": "account_link", "person": p, "primary": primary, "alias": alias,
               "before": {primary: snapshot(a), alias: snapshot(b)}, "after": {primary: snapshot(new_a), alias: snapshot(new_b)}}
    try:
        write_new_private_file(revert_file, json.dumps(payload))
    except OSError:
        out("refused: the revert file could not be created safely (it exists, is a link, or its folder is not private)")
        return 2
    await store.save_account(new_a)
    await store.save_account(new_b)
    out("applied")
    return 0


async def revert(store, person: str, revert_file: str, *, apply: bool, force: bool = False, out=print) -> int:
    import json
    try:
        d = json.loads(read_private_file(revert_file))
        ids = (d["primary"], d["alias"])
        before, after = d["before"], d["after"]
        ok = d.get("kind") == "account_link" and d.get("person") == person.lower() and all(i in before and i in after for i in ids)
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        out("refused: that is not your account-link revert file (or it is not a private regular file)")
        return 2
    accounts = {a.id: a for a in await store.accounts()}
    if any(i not in accounts for i in ids):
        out("refused: an account of the revert file no longer exists")
        return 2
    diff = [f"{i}:{k}" for i in ids for k, v in after[i].items() if not _same(snapshot(accounts[i]).get(k), v)]
    if diff:
        out(f"changed since the link: {len(diff)} field(s) ({', '.join(diff)})" + ("" if force else "; refused (add --force to restore anyway)"))
        if not force:
            return 2
    out(f"{len(ids)} account(s) to restore" + ("" if apply else " (dry run: add --apply)"))
    if not apply:
        return 0
    for i in ids:
        await store.save_account(restored(accounts[i], before[i]))
    out("restored")
    return 0
