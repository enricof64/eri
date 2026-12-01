# SPDX-License-Identifier: AGPL-3.0-only
"""Resolve a stored `fact_key` to a class, a policy and a BUCKET, and decide who retires whom (pure, no I/O).

A bucket is the unit inside which values compete: `(class,)` for single, `(class, period)` for per_period,
`(class, entity)` for per_entity. Two rows retire each other only when they are in the SAME bucket of a competing
policy. A row whose bucket cannot be established (unknown key, entity not identifiable, period missing) has no bucket
and never retires or is retired: the safe default. Absence is never a reason to retire (rows are only compared with
other rows that exist).

Legacy keys are resolved at READ time, no re-key needed: `bank_iban` is `bank_account` with the entity read from the
IBAN in the row text; `salary_net_monthly` is `single` without a document and `per_period` (the month of `valid_from`)
with one. Class names appear in reports; discriminators never do.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import classes as C
from .supersede import vincitore

KEY_MAX = 64
_KEY_OK = re.compile(r"[^a-z0-9_:.\-]+")
_HASHED = re.compile(r"^h[0-9a-f]{10}$")
_PERIOD = re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-\d{2})?$")
_START = re.compile(r"\b[A-Z]{2}\d{2}")
MIN_ID_LEN = 6      # an identifier shorter than this (a "last 4") is never an identity: two accounts could share it

Bucket = Tuple[str, ...]


def normalize_key(raw: str) -> str:
    """Lowercase, spaces to `_`, only `[a-z0-9_:.-]`, a single `:` (the discriminator separator)."""
    k = _KEY_OK.sub("", (raw or "").strip().lower().replace(" ", "_"))
    if ":" in k:
        a, _, b = k.partition(":")
        k = a + ":" + b.replace(":", "")
    return k[:KEY_MAX]


def _salt() -> str:
    return os.getenv("FACT_KEY_SALT", "eri-fact-key")


def entity_hash(cls: str, ident: str) -> str:
    return "h" + hashlib.sha256(f"{_salt()}|{cls}|{ident}".encode()).hexdigest()[:10]


def _alnum(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _iban_ok(s: str) -> bool:
    s = _alnum(s)
    if not (15 <= len(s) <= 34):
        return False
    n = "".join(str(int(ch, 36)) for ch in s[4:] + s[:4])
    return int(n) % 97 == 1


def _valid_prefix(raw: str) -> Optional[str]:
    """The longest valid IBAN at the start of a candidate run (the regex may swallow the words that follow it)."""
    s = _alnum(raw)
    for n in range(min(34, len(s)), 14, -1):
        if _iban_ok(s[:n]):
            return s[:n]
    return None


def extract_iban(text: str) -> Optional[str]:
    """The ONE valid IBAN in the text, normalised; None if there is none or more than one."""
    up = (text or "").upper()
    found = {v for v in (_valid_prefix(up[m.start():m.start() + 48]) for m in _START.finditer(up)) if v}
    return next(iter(found)) if len(found) == 1 else None


def _period(disc: str) -> Optional[str]:
    m = _PERIOD.match((disc or "").strip())
    if not m:
        return None
    y, mo = m.group(1), m.group(2)
    if mo is not None and not 1 <= int(mo) <= 12:
        return None
    return f"{y}-{mo}" if mo else y


@dataclass(frozen=True)
class Resolved:
    cls: Optional[str]          # registry class name; None = unknown
    policy: str                 # single | per_period | per_entity | explicit_only | unknown
    bucket: Optional[Bucket]    # None = takes no part in supersession
    reason: str = ""            # why no bucket (reports only, never a discriminator)

    @property
    def competes(self) -> bool:
        return self.policy in C.COMPETING and self.bucket is not None


def _extra_single() -> Set[str]:
    """`FACT_KEY_GLOBAL_CLASSES` (§280): extra bare names treated as `single`. Kept as an escape hatch."""
    return {C.lookup(x).name if C.lookup(x) else x for x in
            (c.strip().lower() for c in os.getenv("FACT_KEY_GLOBAL_CLASSES", "").split(",")) if x}


def plain_entity(c: C.FactClass, disc: str) -> Optional[str]:
    """The entity of a class named by a plain label (a pet, a degree, a loan). A label that has a digit or is long enough
    to be a number or a long name is hashed: a card or dossier number must not live in a key."""
    if _HASHED.match(disc or ""):
        return disc
    s = re.sub(r"[^a-z0-9_.\-]", "", (disc or "").lower())[:32]
    if not s:
        return None
    if any(ch.isdigit() for ch in s) or len(_alnum(s)) >= MIN_ID_LEN:
        return entity_hash(c.name, s)
    return s


def _identity_disc(c: C.FactClass, disc: str, text: str) -> Optional[str]:
    """The entity of a secret-identifier class, verified against the text. None = not identifiable."""
    if c.disc == "iban":
        iban = extract_iban(text)
        if iban is None:
            return None
        h = entity_hash(c.name, iban)
        if not disc:
            return h
        if _HASHED.match(disc):
            return h if disc == h else None          # a hash that disagrees with the text
        return h if _alnum(disc) == iban else None   # the model's identifier must be the one in the text
    # "id": the identifier must be IN the text (and long enough), or already be a hash made by canonicalize()
    if _HASHED.match(disc or ""):
        return disc
    ident = _alnum(disc)
    if len(ident) < MIN_ID_LEN or ident not in _alnum(text):
        return None
    return entity_hash(c.name, ident)


def resolve(fact_key: str, text: str = "", valid_from: str = "", has_doc: bool = False) -> Resolved:
    k = normalize_key(fact_key)
    if not k:
        return Resolved(None, C.UNKNOWN, None, "no key")
    base, _, disc = k.partition(":")
    c = C.lookup(base)
    if c is None:
        if base in _extra_single():
            return Resolved(base, C.SINGLE, (base,))
        if C.is_preference(base):
            return Resolved("preference", C.SINGLE, (base,))
        return Resolved(None, C.UNKNOWN, None, "not in the registry")
    policy = C.SINGLE if c.name in _extra_single() else c.policy
    if c.split_by_document and policy == C.SINGLE and has_doc:
        # legacy salary key with a document: a payslip or a contract, the month it covers is the period
        p = _period(disc) or _period((valid_from or "")[:7])
        return Resolved(c.name, C.PER_PERIOD, (c.name, "doc", p) if p else None, "" if p else "no period")
    if policy == C.SINGLE:
        return Resolved(c.name, C.SINGLE, (c.name,) if not c.split_by_document else (c.name, "stated"))
    if policy == C.PER_PERIOD:
        p = _period(disc) or (_period((valid_from or "")[:7]) if has_doc else None)
        return Resolved(c.name, C.PER_PERIOD, (c.name, p) if p else None, "" if p else "no period")
    # per_entity / explicit_only
    e = _identity_disc(c, disc, text) if c.disc in ("iban", "id") else plain_entity(c, disc)
    return Resolved(c.name, policy, (c.name, e) if e else None, "" if e else "entity not identifiable")


def canonicalize(fact_key: str, text: str = "", valid_from: str = "", has_doc: bool = False,
                 rewrite_aliases: bool = True) -> str:
    """The key to STORE and to log: identifiers replaced by their hash, never the raw identifier.

    Idempotent. A secret entity whose identifier cannot be verified in the text loses the model's discriminator (it may be
    a full IBAN or a plate) and is stored as the bare class: unresolved, takes no part in supersession.
    `rewrite_aliases` turns the legacy `bank_iban`/`iban` into `bank_account:<hash>` when the text proves the entity."""
    k = normalize_key(fact_key)
    if not k:
        return ""
    base, _, disc = k.partition(":")
    c = C.lookup(base)
    if c is None:
        return k if ":" not in k or not _looks_secret(disc) else base[:KEY_MAX]
    if c.disc in ("iban", "id"):
        if ":" not in k and not (rewrite_aliases and c.disc == "iban"):
            return k
        e = _identity_disc(c, disc, text)
        name = c.name if (":" in k or rewrite_aliases) else base
        return f"{name}:{e}" if e else base
    if c.disc == "period" and ":" in k:
        p = _period(disc)
        return f"{base}:{p}" if p else base
    if c.disc == "entity" and ":" in k:
        e = plain_entity(c, disc)
        return f"{c.name if rewrite_aliases else base}:{e}" if e else base
    if c.policy == C.SINGLE and ":" in k:
        return base                                  # a discriminator on a single class carries nothing
    return k


def _looks_secret(disc: str) -> bool:
    """An unknown class with a long alphanumeric discriminator: do not keep it in a key."""
    return len(_alnum(disc)) >= MIN_ID_LEN and not _PERIOD.match(disc or "")


def variants(fact_key: str) -> List[str]:
    """Every stored spelling that can share a bucket with this key (SQL `fact_key = ANY(...)`)."""
    k = normalize_key(fact_key)
    base = k.partition(":")[0]
    c = C.lookup(base)
    out = [k]
    if c is not None:
        out += C.spellings(c)
    return list(dict.fromkeys(out))


# ── who retires whom ──────────────────────────────────────────────────────────────────────────────────────────────

def has_doc(p: Dict[str, Any]) -> bool:
    return bool((p.get("source") or "").strip() and (p.get("source_doc_id") or "").strip())


def resolve_payload(p: Dict[str, Any]) -> Resolved:
    return resolve(p.get("fact_key") or "", p.get("data") or "", p.get("valid_from") or "", has_doc(p))


def _sort_key(item) -> Tuple[str, str]:
    p = item[1]
    return (p.get("valid_from") or "", p.get("created_at") or "")


def pick_winner(items: Sequence[Tuple[str, Dict[str, Any]]], person: Set[str]) -> Tuple[Tuple[str, Dict[str, Any]], str]:
    """The surviving row of ONE bucket. `items` sorted by (valid_from, created_at).

    `vincitore` keeps the consensus rule for fact-dated classes (a date of birth: many documents agree, one error is a
    minority). A value the PERSON stated or confirmed (`person` = ids) beats that majority, because without this a
    correction typed by the person would be retired by the documents that carry the old value."""
    rows = [(i, p.get("data"), p.get("valid_from"), p.get("created_at")) for i, p in items]
    by_id = {i: (i, p) for i, p in items}
    pri = [r for r in rows if r[0] in person]
    if pri and len(pri) < len(rows):
        from .supersede import e_datato_dal_fatto
        if e_datato_dal_fatto(rows):
            top = max(pri, key=lambda r: (r[3] or ""))
            return by_id[top[0]], "persona (batte il consenso)"
    win, rule = vincitore(rows)
    return by_id[win[0]], rule


@dataclass
class Plan:
    retire: List[Tuple[str, str, str, str]]       # (loser id, winner id, policy, rule)
    unlinked: List[str]                           # live ids that coexist under the same key but take no part
    buckets: Dict[Bucket, List[str]]


def plan(items: Sequence[Tuple[str, Dict[str, Any]]], person: Optional[Set[str]] = None,
         target: Optional[Set[Bucket]] = None) -> Plan:
    """items: LIVE rows (id, payload) of ONE person. `target` limits the work to one bucket (a write), None = all (a sweep)."""
    person = person or set()
    groups: Dict[Bucket, List[Tuple[str, Dict[str, Any]]]] = {}
    unlinked: List[str] = []
    pol: Dict[Bucket, str] = {}
    for i, p in items:
        r = resolve_payload(p)
        if r.competes:
            groups.setdefault(r.bucket, []).append((i, p))
            pol[r.bucket] = r.policy
        else:
            unlinked.append(str(i))
    retire: List[Tuple[str, str, str, str]] = []
    for b, rows in groups.items():
        if len(rows) < 2 or (target is not None and b not in target):
            continue
        rows.sort(key=_sort_key)
        win, rule = pick_winner(rows, person)
        retire += [(str(i), str(win[0]), pol[b], rule) for i, _ in rows if i != win[0]]
    return Plan(retire, unlinked, {b: [str(i) for i, _ in r] for b, r in groups.items()})


NEWEST_WINDOW_S = 60


def _ts(v: str) -> Optional[float]:
    from datetime import datetime, timezone
    try:
        d = datetime.fromisoformat((v or "")[:19])
        return d.replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def newest_buckets(items: Sequence[Tuple[str, Dict[str, Any]]]) -> Set[Bucket]:
    """The bucket(s) a write just touched: those of the row(s) written within a minute of the most recent row OF THE KEY.
    If the row just written has no bucket (unknown key, entity not identifiable) the target is empty: the write must not
    settle some older row's bucket. A write never settles other buckets of the same key (that is the sweep's job)."""
    stamped = [((p.get("created_at") or ""), resolve_payload(p)) for _, p in items]
    if not stamped:
        return set()
    best = max(c for c, _ in stamped)
    t0 = _ts(best)
    return {r.bucket for c, r in stamped
            if r.competes and (c == best or (t0 is not None and _ts(c) is not None and t0 - _ts(c) <= NEWEST_WINDOW_S))}


# ── restore classification ───────────────────────────────────────────────────────────────────────────────────────

def _digits(text: str) -> str:
    from .lineage import digit_signature
    return digit_signature(text)


def classify_restore(loser: Tuple[str, Dict[str, Any]], survivor: Optional[Dict[str, Any]], same_person: bool,
                     live: Sequence[Tuple[str, Dict[str, Any]]], person: Optional[Set[str]] = None,
                     others: Sequence[Tuple[str, Dict[str, Any]]] = ()) -> Tuple[str, str]:
    """(bucket, policy) of a retired row: would the policy rules have retired it? Never returns text.

    `live` are the live rows of the same person that could share its bucket; `others` are the other retired rows being
    judged in the same run (a row is only restored if the rules would not retire it again at the next write or sweep)."""
    lid, lp = loser
    if survivor is None:
        return "skip_survivor_missing", "-"
    if not same_person:
        return "skip_cross_person", "-"
    if (survivor.get("fact_key") or "").strip().lower() != (lp.get("fact_key") or "").strip().lower():
        return "skip_other_path", "-"                # not retired by the fact_key rule
    r = resolve_payload(lp)
    if r.competes:
        pool = [(i, p) for i, p in live if str(i) != str(lid)] + [(i, p) for i, p in others if str(i) != str(lid)]
        pool.append((lid, lp))
        res = plan(pool, person, target={r.bucket})
        if any(x[0] == str(lid) for x in res.retire):
            return f"keep_policy_{r.policy}", r.policy
        live_ids = {str(i) for i, _ in live}
        if any(x in live_ids for x in res.buckets.get(r.bucket, []) if x != str(lid)):
            return "skip_would_displace_live", r.policy     # it would win and retire a live value: a person decides
    if r.competes:
        # a value in a bucket of its own (another period, another entity) is a different fact even when the text and the
        # digits are identical: the same net pay two months running is two payslips, not a restatement
        return "restore_candidate", r.policy
    if (lp.get("data") or "").strip() == (survivor.get("data") or "").strip():
        return "keep_same_text", r.policy
    a, b = _digits(lp.get("data") or ""), _digits(survivor.get("data") or "")
    if a and a == b:
        return "keep_same_digits", r.policy
    if not a and not b:
        return "undecidable_no_digits", r.policy
    return "restore_candidate", r.policy


def summarize(items: Iterable[Dict[str, str]]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    for it in items:
        out.setdefault(it["bucket"], {})
        out[it["bucket"]][it["class"]] = out[it["bucket"]].get(it["class"], 0) + 1
    return out
