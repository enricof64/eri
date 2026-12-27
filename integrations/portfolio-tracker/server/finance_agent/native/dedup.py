# SPDX-License-Identifier: MPL-2.0
"""ERI Finance raw ledger (SPEC §925, phase R1): the dedup engine, as a pure library.

No database, no network, no clock, no encryption: rows and records in, a plan out. The plan is what the preview
shows («N already present, M new, K doubtful») and what the commit applies, so the two cannot disagree, and
`apply_plan` (pure too) is the reference for what a store must do. Nothing here can delete or replace a record:
the only outcomes are «a sighting is added to a record», «a new record» and «ask the person».

The rules (design 2026-12-finance-raw-ledger.md §6.3, SPEC §925.2):

1. Id tier: the same provider, account and provider id is the same record (a feed never downloads a transaction
   twice). Skipped for a source whose ids are not stable (`id_stability` is `session` or `none`).
2. Fingerprint tier: `fp` is a canonical hash of account, day, signed amount, currency and a normalised description.
   Identical legitimate transactions are COUNTED (`occurrence`), never collapsed: matching is a multiset, `min(k, m)`
   rows match one to one, and the surplus is new, or doubtful when a feed that covered that day should have shown it.
3. Fuzzy tier: same account, identical signed amount and currency (the amount is never fuzzy), a date within a few
   days, a similar description. At least 0.90 against a single candidate is a match, 0.60 to 0.90 or several
   candidates is a question for the person, below 0.60 is new. One to one, best first.
4. Pending to booked: both are sightings of ONE record, joined by the provider's own link field, else by the fuzzy
   tier in the pending window.

Residual risk, on purpose and documented: two real transactions with the same amount, a similar description and
neighbouring days (a coffee on Monday and one on Tuesday) can only be told apart by the other tiers. The fuzzy tier
therefore asks instead of matching when the candidate lies on a day the incoming batch itself spans but does not list.
"""
from __future__ import annotations

import difflib
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

FP_VERSION = 1
NORM_DESC_MAX = 80
FUZZY_DAYS = 3
PENDING_WINDOW_DAYS = 14
AUTO_SCORE = 0.90
ASK_SCORE = 0.60

# outcomes of one incoming row
KNOWN = "known"          # this very sighting is already stored: nothing to write
MATCHED = "matched"      # the transaction is already in the ledger: a sighting is added to its record
NEW = "new"              # a new record (and its first sighting)
DOUBTFUL = "doubtful"    # the person decides: same | different

STABLE, SESSION, NONE = "stable", "session", "none"


# -- amounts and descriptions -------------------------------------------------------------------------------------

def to_cents(amount) -> int:
    """Signed amount in minor units. Goes through `str`, so a float such as 12.5 never carries binary noise."""
    d = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return int((d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) * 100).to_integral_value())


def amount_text(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    n = abs(cents)
    return f"{sign}{n // 100}.{n % 100:02d}"


_DATES = re.compile(
    r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b"                    # 2026-10-12
    r"|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b"                  # 12/10/2026, 12-10-26, 12.10.2026
    r"|\b\d{1,2}/\d{1,2}\b")                                 # 12/10
_CARD_MASK = re.compile(r"(?:(?<![0-9a-z])[x*•]{2,}[\s-]*\d{2,4}\b|\bcard\s*(?:no\.?|number)?\s*[x*•]*\d{4}\b)")
_LONG_DIGITS = re.compile(r"\d{6,}")
_MARKERS = re.compile(r"\b(?:pending|pre[\s-]?auth(?:ori[sz]ation|ori[sz]ed)?|authori[sz]ation\s+hold)\b")
_NON_ALNUM = re.compile(r"[^0-9a-z]+")


def norm_desc(text: str) -> str:
    """Version 1 of the canonical description: NFKD without accents, lower case, volatile tokens dropped (dates, card
    mask fragments, digit runs of six or more, pending / pre-authorisation markers), punctuation removed, spaces
    collapsed, 80 characters. Two descriptions that differ only in a volatile token are the same thing."""
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = _DATES.sub(" ", s)
    s = _CARD_MASK.sub(" ", s)
    s = _LONG_DIGITS.sub(" ", s)
    s = _MARKERS.sub(" ", s)
    s = _NON_ALNUM.sub(" ", s)
    return " ".join(s.split())[:NORM_DESC_MAX].strip()


def fingerprint(account_ref: str, booked_at: date, cents: int, currency: str, description: str,
                version: int = FP_VERSION) -> str:
    """`fp`: independent of the provider, the payload, the id and the occurrence. A new rule set is a new version: old
    records keep their `fp` and gain a row for the new one, so comparisons use every version both sides know."""
    if version not in FP_NORMALISERS:
        raise ValueError(f"unknown fingerprint version {version}")
    desc = FP_NORMALISERS[version](description)
    raw = "|".join((str(version), account_ref, booked_at.isoformat(), amount_text(cents), (currency or "").upper(), desc))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


FP_NORMALISERS: Dict[int, Callable[[str], str]] = {1: norm_desc}


def derived_id(fp: str, rank: int) -> str:
    """Provider id of a row that has none (statement, file): stable across files, because it is the content's own hash
    plus the rank among identical rows of one batch, never a line number or a file name."""
    return "derived:" + hashlib.sha256(f"{fp}|{rank}".encode("utf-8")).hexdigest()


def similarity(a: str, b: str) -> float:
    """0..1 on two normalised descriptions: the better of the character-level ratio and a token F1 where a token counts
    when the other side has one that is almost equal (edit-distance tolerance). Both empty is a weak 0.75 (nothing to compare, ask), one empty is 0.60 (ask)."""
    if not a and not b:
        return 0.75
    if not a or not b:
        return ASK_SCORE
    if a == b:
        return 1.0
    ta, tb = a.split(), b.split()
    free = list(tb)
    hit = 0
    for t in ta:
        best, pick = 0.0, -1
        for i, u in enumerate(free):
            r = 1.0 if t == u else difflib.SequenceMatcher(None, t, u).ratio()
            if r > best:
                best, pick = r, i
        if pick >= 0 and best >= 0.8:
            hit += 1
            free.pop(pick)
    f1 = 0.0
    if hit:
        p, r = hit / len(ta), hit / len(tb)
        f1 = 2 * p * r / (p + r)
    return round(max(f1, difflib.SequenceMatcher(None, a, b).ratio()), 4)


# -- data ---------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Row:
    """One incoming transaction, already neutral (an adapter or a statement parser made it)."""
    account_ref: str
    booked_at: date
    amount: object                   # signed, outflows negative
    currency: str = "EUR"
    description: str = ""
    value_at: Optional[date] = None
    provider: str = ""               # `enable_banking`, `import:csv`, ...
    txn_id: str = ""                 # the provider's id; empty = derive one from the content
    status: str = "booked"           # booked | pending
    id_stability: str = STABLE       # stable | session | none: what the provider promises about `txn_id`
    pending_link: str = ""           # on a booked row: the provider's id of the pending movement it settles
    payload_sha256: str = ""         # hash of the canonical payload, "" when unknown (then it is not compared)


@dataclass(frozen=True)
class Sighting:
    provider: str
    txn_id: str
    status: str = "booked"
    payload_sha256: str = ""
    seen_on: Optional[date] = None


@dataclass(frozen=True)
class Record:
    """A stored transaction: the projection of its first sighting plus every sighting it has had."""
    raw_id: int
    account_ref: str
    booked_at: date
    amount: int                      # cents
    currency: str
    fp: str
    occurrence: int
    description: str = ""
    value_at: Optional[date] = None
    sightings: Tuple[Sighting, ...] = ()
    extra_fps: Mapping[int, str] = field(default_factory=dict)   # fingerprints of other versions

    def fps(self) -> Dict[int, str]:
        out = dict(self.extra_fps)
        out[FP_VERSION] = self.fp
        return out

    def pending_only(self) -> bool:
        return bool(self.sightings) and all(s.status == "pending" for s in self.sightings)

    def has_feed(self) -> bool:
        return any(is_feed(s.provider) for s in self.sightings)


def is_feed(provider: str) -> bool:
    """A feed lists what happened in a window; a file, an import or a migration does not."""
    return not (provider.startswith("import:") or provider.startswith("migration:") or provider == "")


@dataclass(frozen=True)
class Item:
    index: int                       # position of the row in the input
    row: Row
    outcome: str
    tier: str                        # known | id | pending_link | decision | fingerprint | fuzzy | new | surplus
    fp: str
    cents: int
    txn_id: str                      # the provider's id, or the derived one
    id_kind: str                     # provider | derived
    raw_id: Optional[int] = None     # the record it joins (MATCHED, KNOWN)
    occurrence: Optional[int] = None  # NEW only
    score: Optional[float] = None
    candidates: Tuple[int, ...] = ()  # DOUBTFUL: the records it may be
    needs_review: bool = False       # MATCHED by id but amount, currency or day differ from the record: never silent

    @property
    def incoming_key(self) -> str:
        return f"{self.row.provider}|{self.txn_id}"


@dataclass(frozen=True)
class Plan:
    items: Tuple[Item, ...]

    def counts(self) -> Dict[str, int]:
        c = {"present": 0, "new": 0, "doubtful": 0, "sightings_added": 0, "total": len(self.items)}
        for it in self.items:
            if it.outcome in (KNOWN, MATCHED):
                c["present"] += 1
                if it.outcome == MATCHED:
                    c["sightings_added"] += 1
            elif it.outcome == NEW:
                c["new"] += 1
            else:
                c["doubtful"] += 1
        return c

    def doubtful(self) -> List[Item]:
        return [i for i in self.items if i.outcome == DOUBTFUL]


Decisions = Mapping[Tuple[str, int], str]        # (incoming_key, raw_id) -> "same" | "different"
Coverage = Callable[[str, date], bool]           # did a complete feed window cover this account and day?


def _never(_a: str, _d: date) -> bool:
    return False


# -- the engine ---------------------------------------------------------------------------------------------------

class _State:
    def __init__(self, records: Sequence[Record]) -> None:
        self.records = sorted(records, key=lambda r: (r.account_ref, r.occurrence, r.raw_id))
        self.by_id: Dict[Tuple[str, str, str], Record] = {}
        self.by_fp: Dict[Tuple[str, int, str], List[Record]] = {}
        self.by_account: Dict[str, List[Record]] = {}
        self.max_occ: Dict[Tuple[str, str], int] = {}
        for r in self.records:
            self.by_account.setdefault(r.account_ref, []).append(r)
            for s in r.sightings:
                self.by_id.setdefault((r.account_ref, s.provider, s.txn_id), r)
            for v, fp in r.fps().items():
                self.by_fp.setdefault((r.account_ref, v, fp), []).append(r)
            k = (r.account_ref, r.fp)
            self.max_occ[k] = max(self.max_occ.get(k, 0), r.occurrence)
        self.used: set = set()           # raw_ids consumed by this batch (a record matches at most once)


def _prepare(rows: Sequence[Row]) -> Tuple[List[int], Dict[int, dict]]:
    """The processing order and, per row: cents, fingerprint, and the id (the provider's, or a derived one that ranks identical
    rows of the batch). Shared by `plan` and `incoming_keys`, so the key a decision is stored under is the one the plan looks up."""
    order = sorted(range(len(rows)), key=lambda i: (rows[i].account_ref, rows[i].booked_at, to_cents(rows[i].amount), i))
    prep: Dict[int, dict] = {}
    rank: Dict[Tuple[str, str, str], int] = {}
    for i in order:
        r = rows[i]
        cents = to_cents(r.amount)
        fp = fingerprint(r.account_ref, r.booked_at, cents, r.currency, r.description)
        if r.txn_id:
            txn, kind = r.txn_id, "provider"
        else:
            k = (r.account_ref, r.provider, fp)
            txn, kind = derived_id(fp, rank.get(k, 0)), "derived"
            rank[k] = rank.get(k, 0) + 1
        prep[i] = {"cents": cents, "fp": fp, "txn": txn, "kind": kind, "desc": norm_desc(r.description)}
    return order, prep


def incoming_keys(rows: Sequence[Row]) -> List[str]:
    """The `incoming_key` (`provider|id`) of every row, as a decision about it is stored."""
    _order, prep = _prepare(rows)
    return [f"{rows[i].provider}|{prep[i]['txn']}" for i in sorted(prep)]


def plan(rows: Sequence[Row], records: Sequence[Record], *, decisions: Optional[Decisions] = None,
         coverage: Optional[Coverage] = None, fuzzy_days: int = FUZZY_DAYS) -> Plan:
    """Decide, for every incoming row, whether it is known, joins a record, is new or needs a question.

    `records` must hold every stored record of the accounts involved that could match (at least the batch's date range
    widened by `PENDING_WINDOW_DAYS`) and ALL records sharing a fingerprint with a row, otherwise occurrences collide.
    The result does not depend on the order of `rows` except among identical rows, which are interchangeable."""
    decisions = decisions or {}
    covered = coverage or _never
    st = _State(records)
    order, prep = _prepare(rows)

    out: Dict[int, Item] = {}
    free: List[int] = []                     # rows still undecided

    def item(i: int, outcome: str, tier: str, **kw) -> Item:
        p = prep[i]
        return Item(index=i, row=rows[i], outcome=outcome, tier=tier, fp=p["fp"], cents=p["cents"], txn_id=p["txn"],
                    id_kind=p["kind"], **kw)

    def join(i: int, rec: Record, tier: str, score: Optional[float] = None) -> None:
        r, p = rows[i], prep[i]
        st.used.add(rec.raw_id)
        known = any(s.provider == r.provider and s.txn_id == p["txn"] and s.status == r.status and
                    (not r.payload_sha256 or s.payload_sha256 == r.payload_sha256) for s in rec.sightings)
        review = (rec.amount != p["cents"] or rec.currency.upper() != r.currency.upper()
                  or rec.booked_at != r.booked_at) and r.status == "booked" and tier == "id"
        out[i] = item(i, KNOWN if known else MATCHED, tier, raw_id=rec.raw_id, score=score, needs_review=review and not known)

    # 0. a decision of the person that was already made: "same" joins, "different" is remembered for the later tiers
    different: set = set()
    by_key: Dict[str, List[Tuple[int, str]]] = {}
    for (k, raw_id), verdict in decisions.items():
        by_key.setdefault(k, []).append((raw_id, verdict))
    for i in order:
        for raw_id, verdict in sorted(by_key.get(f"{rows[i].provider}|{prep[i]['txn']}", ())):
            if verdict == "different":
                different.add((i, raw_id))
            elif verdict == "same" and raw_id not in st.used and i not in out:
                rec = next((r for r in st.by_account.get(rows[i].account_ref, ()) if r.raw_id == raw_id), None)
                if rec is not None:
                    join(i, rec, "decision")

    # 1. pending link (booked row that names the pending movement it settles) and 2. id
    for i in order:
        if i in out:
            continue
        r = rows[i]
        if r.status == "booked" and r.pending_link:
            rec = st.by_id.get((r.account_ref, r.provider, r.pending_link))
            if rec is not None and rec.raw_id not in st.used and (i, rec.raw_id) not in different:
                join(i, rec, "pending_link")
                continue
        if r.id_stability == STABLE:
            rec = st.by_id.get((r.account_ref, r.provider, prep[i]["txn"]))
            if rec is not None and (rec.raw_id not in st.used or _same_sighting(rec, r, prep[i]["txn"])) \
                    and (i, rec.raw_id) not in different:
                join(i, rec, "id")
                continue
        free.append(i)

    # 3. exact fingerprint, multiset: k rows against m records of one group, min(k, m) one to one
    groups: Dict[Tuple[str, str], List[int]] = {}
    for i in free:
        groups.setdefault((rows[i].account_ref, prep[i]["fp"]), []).append(i)
    surplus: Dict[int, List[Record]] = {}
    for (acc, _fp), idx in groups.items():
        seen_ids: set = set()
        pool: List[Record] = []
        for v in FP_NORMALISERS:
            fp_v = fingerprint(acc, rows[idx[0]].booked_at, prep[idx[0]]["cents"], rows[idx[0]].currency,
                               rows[idx[0]].description, v)
            for rec in st.by_fp.get((acc, v, fp_v), ()):
                if rec.raw_id not in seen_ids:
                    seen_ids.add(rec.raw_id)
                    pool.append(rec)
        pool.sort(key=lambda r: (r.occurrence, r.raw_id))
        # a record that has not been seen by THIS provider yet is the better partner (the second CSV row joins the
        # second record, not the first one again)
        provider = rows[idx[0]].provider
        avail = [r for r in pool if r.raw_id not in st.used and not any(s.provider == provider for s in r.sightings)] + \
                [r for r in pool if r.raw_id not in st.used and any(s.provider == provider for s in r.sightings)]
        for i in idx:
            # a record that already carries THIS sighting (same provider and id) is its own partner first: a provider whose
            # ids are not trusted for the id tier still gets its rows back on the records it already has
            own = next((r for r in pool if r.raw_id not in st.used and (i, r.raw_id) not in different and
                        _same_sighting(r, rows[i], prep[i]["txn"])), None)
            pick = own or next((r for r in avail if r.raw_id not in st.used and (i, r.raw_id) not in different), None)
            if pick is not None:
                join(i, pick, "fingerprint")
            elif pool:
                surplus[i] = pool

    # 4. controlled fuzzy match, one to one, best first
    rest = [i for i in free if i not in out]
    span: Dict[str, Tuple[date, date]] = {}
    for i in order:
        a = rows[i].account_ref
        lo, hi = span.get(a, (rows[i].booked_at, rows[i].booked_at))
        span[a] = (min(lo, rows[i].booked_at), max(hi, rows[i].booked_at))
    cands: Dict[int, List[Tuple[float, int, Record]]] = {}
    for i in rest:
        r, p = rows[i], prep[i]
        days = [d for d in (r.booked_at, r.value_at) if d]
        for rec in st.by_account.get(r.account_ref, ()):
            if rec.raw_id in st.used or rec.amount != p["cents"] or rec.currency.upper() != r.currency.upper():
                continue
            if (i, rec.raw_id) in different:
                continue
            if r.id_stability == STABLE and _booked_under_other_id(rec, r, p):
                continue                  # the provider promises stable ids and already booked that record under another one: a different movement
            window = PENDING_WINDOW_DAYS if (rec.pending_only() and r.status == "booked") else fuzzy_days
            gap = min(abs((d - rd).days) for d in days for rd in (rec.booked_at, rec.value_at) if rd)
            if gap > window:
                continue
            s = similarity(p["desc"], norm_desc(rec.description))
            if s >= ASK_SCORE:
                cands.setdefault(i, []).append((s, gap, rec))
    pairs = sorted(((s, gap, i, rec) for i, lst in cands.items() for (s, gap, rec) in lst),
                   key=lambda t: (-t[0], t[1], t[2], t[3].raw_id))
    ask: Dict[int, List[Tuple[float, Record]]] = {}
    for s, gap, i, rec in pairs:
        if i in out or rec.raw_id in st.used:
            continue
        mine = [(sc, rc) for (sc, _g, rc) in cands[i] if rc.raw_id not in st.used]
        crosswise = _crosswise(rows[i], rec)
        lo, hi = span[rows[i].account_ref]
        unlisted = rec.booked_at != rows[i].booked_at and not crosswise and lo <= rec.booked_at <= hi
        if s >= AUTO_SCORE and len(mine) == 1 and not unlisted and not _booked_under_other_id(rec, rows[i], prep[i]):
            join(i, rec, "fuzzy", s)
        else:
            ask.setdefault(i, mine)
    for i, lst in ask.items():
        if i in out:
            continue
        lst = [(sc, rc) for (sc, rc) in lst if rc.raw_id not in st.used]
        if not lst:
            continue
        top = max(sc for sc, _ in lst)
        out[i] = item(i, DOUBTFUL, "fuzzy", score=top, candidates=tuple(sorted(rc.raw_id for _, rc in lst)))

    # 5. what is left: surplus of an identical group (ask if a feed that covered the day should have shown it), else new
    nxt: Dict[Tuple[str, str], int] = {}
    for i in order:
        if i in out:
            continue
        r, p = rows[i], prep[i]
        pool = surplus.get(i)
        if pool and any(rc.has_feed() for rc in pool) and covered(r.account_ref, r.booked_at):
            ids = tuple(sorted(rc.raw_id for rc in pool))
            if all((i, x) in different for x in ids):
                pass                                  # the person said «different» to each: a real second one
            else:
                out[i] = item(i, DOUBTFUL, "surplus", candidates=ids)
                continue
        k = (r.account_ref, p["fp"])
        n = nxt.get(k, st.max_occ.get(k, 0)) + 1
        nxt[k] = n
        out[i] = item(i, NEW, "surplus" if pool else "new", occurrence=n)

    return Plan(tuple(out[i] for i in sorted(out)))


def _booked_under_other_id(rec: Record, row: Row, p: dict) -> bool:
    """The record already has a BOOKED sighting from the row's provider under a different provider id. With stable ids that is another
    movement; with session ids it may be a re-link, so a fuzzy join is never automatic: a person is asked."""
    return p["kind"] == "provider" and row.status == "booked" and any(
        s.provider == row.provider and s.status == "booked" and s.txn_id != p["txn"] for s in rec.sightings)


def _same_sighting(rec: Record, row: Row, txn: str) -> bool:
    return any(s.provider == row.provider and s.txn_id == txn for s in rec.sightings)


def _crosswise(row: Row, rec: Record) -> bool:
    """Booked and value dates swapped between two sources: the same two days seen the other way round."""
    a = {d for d in (row.booked_at, row.value_at) if d}
    b = {d for d in (rec.booked_at, rec.value_at) if d}
    return bool(a & b)


# -- reference application ----------------------------------------------------------------------------------------

def apply_plan(p: Plan, records: Sequence[Record], *, next_id: Optional[int] = None) -> Tuple[List[Record], Dict[str, int]]:
    """What a commit does, in memory: add the sighting of every MATCHED row, create a record for every NEW row, leave
    KNOWN and DOUBTFUL rows alone. Never removes or edits anything. Returns the new record list and the counts."""
    by_id = {r.raw_id: r for r in records}
    nid = next_id if next_id is not None else (max(by_id, default=0) + 1)
    added = created = 0
    for it in p.items:
        row = it.row
        s = Sighting(row.provider, it.txn_id, row.status, row.payload_sha256)
        if it.outcome == MATCHED:
            rec = by_id[it.raw_id]
            by_id[it.raw_id] = replace(rec, sightings=rec.sightings + (s,))
            added += 1
        elif it.outcome == NEW:
            by_id[nid] = Record(nid, row.account_ref, row.booked_at, it.cents, row.currency.upper(), it.fp, it.occurrence,
                                row.description, row.value_at, (s,))
            nid += 1
            created += 1
    return sorted(by_id.values(), key=lambda r: r.raw_id), {"records_created": created, "sightings_added": added}


def record_state(rec: Record, today: date, *, last_complete_feed_on: Optional[date] = None) -> str:
    """`booked`, `pending` or `vanished`: derived from the sightings, never stored. A pending-only record that its feed
    stopped listing, with no booked match after the pending window, is shown as vanished and kept."""
    if any(s.status == "booked" for s in rec.sightings):
        return "booked"
    seen = [s.seen_on for s in rec.sightings if s.seen_on]
    if seen and last_complete_feed_on and max(seen) < last_complete_feed_on \
            and today - max(seen) > timedelta(days=PENDING_WINDOW_DAYS):
        return "vanished"
    return "pending"

