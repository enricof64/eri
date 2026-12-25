# SPDX-License-Identifier: MPL-2.0
"""ERI Finance raw ledger (SPEC §925, phase R2): the stores and `RawSink`, the funnel every source will go through.

`RawSink.append(person, batch, inputs)` runs the dedup of `dedup.py` and writes exactly its plan, in ONE transaction held
under a per-person lock: a sighting joins its record, a new transaction becomes a record with its first sighting, a doubtful
row waits for the person. Nothing is ever updated or deleted by this module; the database refuses it too (schema_raw.sql).
No feed calls this yet (R3), and nothing calls it with the flag off.

Privacy: payloads are encrypted before they reach a store and are read back only by `RawSession.payloads`, which no route
or tool calls in this phase. Errors name a code, never a row, a payload, a key or a DSN.
"""
from __future__ import annotations

import abc
import asyncio
import copy
import dataclasses
import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Mapping, Optional, Sequence, Tuple

from . import dedup, rawcrypto
from .dedup import Coverage, Item, Record, Row, Sighting
from .rawcrypto import MasterKey, RawLedgerUnavailable
from .store import CONN_OPTIONS, StoreError

SCHEMA_RAW_FILE = Path(__file__).with_name("schema_raw.sql")
ROLLBACK_RAW_FILE = Path(__file__).with_name("schema_raw_rollback.sql")
KINDS = ("sync", "backfill", "file", "rawdb_import", "migration", "preview")
LOOKAROUND_DAYS = dedup.PENDING_WINDOW_DAYS + 1


@dataclass
class RawInput:
    """One incoming transaction: the neutral row for the dedup plus everything a sighting keeps."""
    row: Row
    payload: Any = None                      # the ORIGINAL provider object (JSON-able), None for a reconstructed row
    counterparty: str = ""
    provider_account_uid: str = ""
    institution: str = ""
    connection_id: Optional[str] = None
    source_meta: Dict[str, Any] = field(default_factory=dict)
    own_numbers: Tuple[str, ...] = ()        # the person's own full account numbers: cut to four characters in the payload
    adapter_version: str = ""


@dataclass
class BatchSpec:
    provider: str
    kind: str = "sync"
    connection_id: Optional[str] = None
    window_from: Optional[date] = None
    window_to: Optional[date] = None
    file_sha256: Optional[str] = None


@dataclass
class PersonKeys:
    data_key: bytes
    salt: bytes


@dataclass
class Write:
    """One thing the commit does: a new record with its first sighting, or one more sighting of a record."""
    item: Item
    raw_id: Optional[int]                    # None = a new record
    description: str
    counterparty: str
    value_at: Optional[date]
    input: RawInput
    payload_blob: Optional[bytes]
    payload_sha256: str
    redacted: List[str]


@dataclass
class AppendResult:
    batch_id: int
    counts: Dict[str, int]
    stats: Dict[str, int]
    doubtful: List[Item]


class RawConflict(Exception):
    """A concurrent writer got there first (a unique key refused): the transaction is rolled back, the caller re-plans."""


class PlanChanged(Exception):
    """The plan a person approved (preview) is not the plan the ledger would apply now: nothing was written (SPEC §925.2 rule 7)."""


class BadDecision(ValueError):
    """A decision names a pair the plan does not ask about (another record, another row, another person's record)."""


DECISIONS = ("same", "different")


@dataclass(frozen=True)
class Decision:
    """The person's answer for one doubtful pair, remembered for good (`raw_match_decision`)."""
    incoming_key: str
    raw_id: int
    decision: str                            # same | different


@dataclass
class ImportPlan:
    """What a file import would do, read-only. `digest` binds a commit to exactly this plan (no row, no payload in it)."""
    plan: dedup.Plan
    counts: Dict[str, int]
    digest: str
    records: Dict[int, Record]
    decisions: List[Decision]
    covered: bool = False
    work: List[Tuple[RawInput, Any, str, List[str]]] = field(default_factory=list, repr=False)

    def writable(self) -> bool:
        return any(i.outcome in (dedup.MATCHED, dedup.NEW) for i in self.plan.items)


@dataclass
class CommitResult:
    batch_id: Optional[int]
    counts: Dict[str, int]
    stats: Dict[str, int]
    doubtful: List[Item]
    decided: int = 0
    nothing_to_write: bool = False           # nothing was written: the plan is already in the ledger (or only undecided questions are left)


# -- the session contract -----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class BookedRecord:
    """What the derived layer (`derive.py`) reads of a raw record: the neutral columns only, never a payload."""
    raw_id: int
    account_ref: str
    booked_at: date
    cents: int
    currency: str
    description: str
    counterparty: str
    provider: str                    # the provider of the record's first BOOKED sighting
    provider_account_uid: str


class RawSession(abc.ABC):
    """One transaction of one person, under that person's lock. Nothing is visible to others until it ends cleanly."""

    @abc.abstractmethod
    async def keys(self, master_loader, create: bool = True) -> PersonKeys:
        """`create=False` (a preview) never stores a key: a person with none gets throw-away ones, and their ledger is empty."""
    @abc.abstractmethod
    async def records(self, account_refs: Sequence[str], dal: date, al: date) -> List[Record]: ...
    async def booked_records(self, account_refs: Sequence[str]) -> List[BookedRecord]:
        """Records with at least one BOOKED sighting (a pending-only record is not derived), oldest first. Read only."""
        raise NotImplementedError

    @abc.abstractmethod
    async def decisions(self, incoming_keys: Sequence[str]) -> Dict[Tuple[str, int], str]: ...
    @abc.abstractmethod
    async def start_batch(self, spec: BatchSpec) -> int: ...
    @abc.abstractmethod
    async def write(self, batch_id: int, writes: Sequence[Write], plan_account_refs: Sequence[str]) -> Dict[str, int]: ...
    @abc.abstractmethod
    async def finish_batch(self, batch_id: int, fetched: int, counts: Dict[str, int]) -> None: ...
    @abc.abstractmethod
    async def feed_state(self, account_ref: str, provider: str) -> Tuple[Optional[date], int]:
        """(`high_water`, pending records) of one account as seen by ONE provider: the latest day of a booked sighting of
        that provider (a record only exists once its whole batch committed, so a failed chunk never advances it), and how
        many of the account's records are still pending. A file imported later never moves a feed's high water."""
    @abc.abstractmethod
    async def feed_windows(self, account_ref: str, lo: date, hi: date) -> List[Tuple[date, date]]:
        """The finished feed batches (sync, backfill) that listed this account and overlap [lo, hi]: what «a complete feed
        window covered that day» is made of (a file's surplus twin is doubtful only on such a day)."""
    @abc.abstractmethod
    async def ref_for_uid(self, provider_account_uid: str, connection_id: str) -> Optional[str]:
        """The `account_ref` a feed already wrote for this provider account (so a file lands on the feed's record), or None."""
    @abc.abstractmethod
    async def save_decisions(self, account_ref: str, decided_by: str, decisions: Sequence[Decision]) -> int: ...
    async def map_get(self, provider: str, uid: str) -> Optional[str]:
        """The `account_ref` the person confirmed for this provider account, or None (`account_ref_map`)."""
        raise NotImplementedError

    async def map_put(self, provider: str, uid: str, account_ref: str, confirmed_by: str) -> str:
        """`created` | `same` | `conflict`. An existing mapping is NEVER re-pointed: later rows would land on another account."""
        raise NotImplementedError

    async def map_list(self) -> List[Tuple[str, str, str]]:
        """(provider, provider account uid, account_ref) of every confirmed mapping of this person."""
        raise NotImplementedError

    async def account_refs(self) -> List[str]:
        """Every `account_ref` the person's ledger holds a record for."""
        raise NotImplementedError

    async def provider_overlap(self, provider_a: str, provider_b: str, lo: date, hi: date) -> List[Tuple[str, int, int, int]]:
        """Per account: (account_ref, records only `a` saw, records only `b` saw, records both saw) with `lo <= day <= hi`. Counts only."""
        raise NotImplementedError

    @abc.abstractmethod
    async def audit(self, actor: str, scope: str, action: str) -> None:
        """One `finance.audit` row in THIS transaction: it exists if and only if what it says happened. Never a row's content."""
    @abc.abstractmethod
    async def payloads(self, raw_id: int) -> List[Tuple[Sighting, Optional[bytes], str, List[str]]]:
        """(sighting, ciphertext, account_ref, redacted paths) of one record: the export of the owner reads this, nothing else."""


class RawStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    def session(self, person: str): ...        # async context manager yielding a RawSession


# -- memory store (tests, and the reference of the semantics) -----------------------------------------------------

class MemoryRawStore(RawStore):
    """Same contract as Postgres, including the unique keys and the append-only rule, with no I/O."""

    def __init__(self) -> None:
        self.keys: Dict[str, Tuple[str, bytes, bytes]] = {}
        self.records: Dict[int, dict] = {}
        self.sources: List[dict] = []
        self.batches: Dict[int, dict] = {}
        self.decided: List[dict] = []
        self.audits: List[dict] = []
        self.refmap: Dict[Tuple[str, str, str], Tuple[str, str]] = {}
        self._locks: Dict[str, asyncio.Lock] = {}
        self._rid = self._sid = self._bid = 0

    async def ensure_schema(self) -> None:
        return None

    @asynccontextmanager
    async def session(self, person: str) -> AsyncIterator["MemorySession"]:
        lock = self._locks.setdefault(person, asyncio.Lock())
        async with lock:
            snap = copy.deepcopy((self.keys, self.records, self.sources, self.batches, self.decided, self.audits, self.refmap, self._rid, self._sid, self._bid))
            try:
                yield MemorySession(self, person)
            except BaseException:
                (self.keys, self.records, self.sources, self.batches, self.decided, self.audits, self.refmap, self._rid, self._sid, self._bid) = snap
                raise


class MemorySession(RawSession):
    def __init__(self, st: MemoryRawStore, person: str):
        self.st, self.person = st, person

    async def keys(self, master_loader, create: bool = True) -> PersonKeys:
        master: MasterKey = master_loader()
        row = self.st.keys.get(self.person)
        if row is None:
            wrapped, data, salt = rawcrypto.new_person_keys(master, self.person)
            if create:
                self.st.keys[self.person] = (master.key_id, wrapped, salt)
            return PersonKeys(data, salt)
        kid, wrapped, salt = row
        return PersonKeys(rawcrypto.unwrap(master, self.person, wrapped, kid), salt)

    async def records(self, account_refs, dal, al):
        out = []
        for r in self.st.records.values():
            if r["person"] != self.person or r["account_ref"] not in account_refs:
                continue
            if not (dal - timedelta(days=LOOKAROUND_DAYS) <= r["booked_at"] <= al + timedelta(days=LOOKAROUND_DAYS)):
                continue
            sg = tuple(Sighting(s["provider"], s["txn_id"], s["status"], s["sha"]) for s in self.st.sources if s["raw_id"] == r["id"])
            out.append(Record(r["id"], r["account_ref"], r["booked_at"], r["cents"], r["currency"], r["fp"], r["occurrence"],
                              r["description"], r["value_at"], sg))
        return out

    async def booked_records(self, account_refs):
        out = []
        for r in sorted(self.st.records.values(), key=lambda r: (r["booked_at"], r["id"])):
            if r["person"] != self.person or r["account_ref"] not in account_refs:
                continue
            booked = [x for x in self.st.sources if x["raw_id"] == r["id"] and x["status"] == "booked"]
            if booked:
                out.append(BookedRecord(r["id"], r["account_ref"], r["booked_at"], r["cents"], r["currency"], r["description"],
                                        r["counterparty"], booked[0]["provider"], booked[0]["uid"]))
        return out

    async def decisions(self, incoming_keys):
        keys = set(incoming_keys)
        return {(d["incoming_key"], d["raw_id"]): d["decision"] for d in self.st.decided
                if d["person"] == self.person and d["incoming_key"] in keys}

    async def start_batch(self, spec):
        self.st._bid += 1
        self.st.batches[self.st._bid] = {"person": self.person, "provider": spec.provider, "kind": spec.kind, "state": "running",
                                         "file_sha256": spec.file_sha256, "window_from": spec.window_from, "window_to": spec.window_to}
        return self.st._bid

    async def write(self, batch_id, writes, plan_account_refs):
        created = added = 0
        for w in writes:
            it, inp = w.item, w.input
            if w.raw_id is None:
                if any(r["person"] == self.person and r["account_ref"] == inp.row.account_ref and r["fp"] == it.fp
                       and r["occurrence"] == it.occurrence for r in self.st.records.values()):
                    raise RawConflict()
                self.st._rid += 1
                rid = self.st._rid
                self.st.records[rid] = {"id": rid, "person": self.person, "account_ref": inp.row.account_ref,
                                        "booked_at": inp.row.booked_at, "value_at": w.value_at, "cents": it.cents,
                                        "currency": inp.row.currency.upper(), "description": w.description,
                                        "counterparty": w.counterparty, "fp": it.fp, "occurrence": it.occurrence,
                                        "batch": batch_id}
                created += 1
            else:
                rid = w.raw_id
            key = (inp.row.provider, inp.row.account_ref, it.txn_id, inp.row.status, w.payload_sha256)
            if any((s["provider"], s["account_ref"], s["txn_id"], s["status"], s["sha"]) == key and s["person"] == self.person
                   for s in self.st.sources):
                raise RawConflict()
            self.st._sid += 1
            self.st.sources.append({"id": self.st._sid, "raw_id": rid, "person": self.person, "account_ref": inp.row.account_ref,
                                    "batch": batch_id, "provider": inp.row.provider, "txn_id": it.txn_id, "id_kind": it.id_kind,
                                    "status": inp.row.status, "payload": w.payload_blob, "sha": w.payload_sha256,
                                    "redacted": list(w.redacted), "meta": dict(inp.source_meta),
                                    "institution": inp.institution, "uid": inp.provider_account_uid,
                                    "conn": inp.connection_id})
            if w.raw_id is not None:
                added += 1
        return {"records_created": created, "sightings_added": added}

    async def finish_batch(self, batch_id, fetched, counts):
        self.st.batches[batch_id].update(state="done", fetched=fetched, **counts)

    async def feed_state(self, account_ref, provider):
        days = [r["booked_at"] for r in self.st.records.values() if r["person"] == self.person and r["account_ref"] == account_ref
                and any(s["raw_id"] == r["id"] and (s["provider"] == provider or s["provider"].startswith("migration:"))
                        and s["status"] == "booked" for s in self.st.sources)]
        pending = sum(1 for r in self.st.records.values() if r["person"] == self.person and r["account_ref"] == account_ref
                      and not any(s["raw_id"] == r["id"] and s["status"] == "booked" for s in self.st.sources))
        return (max(days) if days else None), pending

    async def feed_windows(self, account_ref, lo, hi):
        out = set()
        for bid, b in self.st.batches.items():
            if (b["person"] == self.person and b["kind"] in ("sync", "backfill") and b["state"] == "done"
                    and b.get("window_from") and b.get("window_to") and b["window_to"] >= lo and b["window_from"] <= hi
                    and any(s["batch"] == bid and s["account_ref"] == account_ref for s in self.st.sources)):
                out.add((b["window_from"], b["window_to"]))
        return sorted(out)

    async def ref_for_uid(self, provider_account_uid, connection_id):
        mine = [s for s in self.st.sources if s["person"] == self.person and s["uid"] == provider_account_uid]
        feed = [s for s in mine if not s["provider"].startswith("import:") and s.get("conn") == (connection_id or None)]
        pick = feed or [s for s in mine if s["provider"].startswith("import:")]
        return pick[0]["account_ref"] if pick else None

    async def save_decisions(self, account_ref, decided_by, decisions):
        n = 0
        for d in decisions:
            if any(x["person"] == self.person and x["incoming_key"] == d.incoming_key and x["raw_id"] == d.raw_id for x in self.st.decided):
                continue
            self.st.decided.append({"person": self.person, "account_ref": account_ref, "incoming_key": d.incoming_key,
                                    "raw_id": d.raw_id, "decision": d.decision, "by": decided_by})
            n += 1
        return n

    async def map_get(self, provider, uid):
        row = self.st.refmap.get((self.person, provider, uid))
        return row[0] if row else None

    async def map_put(self, provider, uid, account_ref, confirmed_by):
        key = (self.person, provider, uid)
        if key in self.st.refmap:
            return "same" if self.st.refmap[key][0] == account_ref else "conflict"
        self.st.refmap[key] = (account_ref, confirmed_by)
        return "created"

    async def map_list(self):
        return sorted((p, u, v[0]) for (who, p, u), v in self.st.refmap.items() if who == self.person)

    async def account_refs(self):
        return sorted({r["account_ref"] for r in self.st.records.values() if r["person"] == self.person})

    async def provider_overlap(self, provider_a, provider_b, lo, hi):
        out: Dict[str, List[int]] = {}
        for r in self.st.records.values():
            if r["person"] != self.person or not (lo <= r["booked_at"] <= hi):
                continue
            seen = {s["provider"] for s in self.st.sources if s["raw_id"] == r["id"]}
            a, b = provider_a in seen, provider_b in seen
            if a or b:
                c = out.setdefault(r["account_ref"], [0, 0, 0])
                c[2 if a and b else (0 if a else 1)] += 1
        return sorted((ref, c[0], c[1], c[2]) for ref, c in out.items())

    async def audit(self, actor, scope, action):
        self.st.audits.append({"actor": actor, "scope": scope, "action": action})

    async def payloads(self, raw_id):
        rec = self.st.records[raw_id]
        if rec["person"] != self.person:
            return []
        return [(Sighting(s["provider"], s["txn_id"], s["status"], s["sha"]), s["payload"], s["account_ref"], s["redacted"])
                for s in self.st.sources if s["raw_id"] == raw_id]


# -- Postgres -----------------------------------------------------------------------------------------------------

SQL_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(%(k)s, 925))"
SQL_KEY_GET = "SELECT key_id, wrapped_key, account_salt FROM finance.raw_key WHERE person = %(person)s"
SQL_KEY_PUT = ("INSERT INTO finance.raw_key (person, key_id, wrapped_key, account_salt) VALUES (%(person)s, %(key_id)s, "
               "%(wrapped)s, %(salt)s) ON CONFLICT (person) DO NOTHING")
SQL_RECORDS = ("SELECT id, account_ref, booked_at, value_at, amount, currency, fp, occurrence, description "
               "FROM finance.raw_transaction WHERE person = %(person)s AND account_ref = ANY(%(refs)s) "
               "AND booked_at >= %(dal)s AND booked_at <= %(al)s ORDER BY id")
SQL_SIGHTINGS = ("SELECT s.raw_id, s.provider, s.provider_txn_id, s.status, s.payload_sha256 FROM finance.raw_source s "
                 "WHERE s.raw_id = ANY(%(ids)s) ORDER BY s.id")
SQL_EXTRA_FPS = "SELECT raw_id, fp_version, fp FROM finance.raw_fingerprint WHERE raw_id = ANY(%(ids)s)"
SQL_DECISIONS = ("SELECT incoming_key, raw_id, decision FROM finance.raw_match_decision WHERE person = %(person)s "
                 "AND incoming_key = ANY(%(keys)s)")
SQL_BATCH_START = ("INSERT INTO finance.raw_batch (person, provider, kind, connection_id, window_from, window_to, file_sha256) "
                   "VALUES (%(person)s, %(provider)s, %(kind)s, %(connection_id)s, %(window_from)s, %(window_to)s, "
                   "%(file_sha256)s) RETURNING id")
SQL_BATCH_FINISH = ("UPDATE finance.raw_batch SET finished_at = now(), state = 'done', fetched = %(fetched)s, "
                    "matched = %(matched)s, inserted = %(inserted)s, doubtful = %(doubtful)s WHERE id = %(id)s")
SQL_INSERT_RECORD = ("INSERT INTO finance.raw_transaction (person, account_ref, booked_at, value_at, amount, currency, "
                     "description, counterparty, fp, fp_version, occurrence, first_batch_id) VALUES (%(person)s, "
                     "%(account_ref)s, %(booked_at)s, %(value_at)s, %(amount)s, %(currency)s, %(description)s, "
                     "%(counterparty)s, %(fp)s, %(fp_version)s, %(occurrence)s, %(batch)s) "
                     "ON CONFLICT (person, account_ref, fp, occurrence) DO NOTHING RETURNING id")
SQL_INSERT_SOURCE = ("INSERT INTO finance.raw_source (raw_id, person, account_ref, batch_id, provider, institution, "
                     "connection_id, provider_account_uid, provider_txn_id, id_kind, status, payload, payload_sha256, "
                     "payload_redacted, source_meta, adapter_version) VALUES (%(raw_id)s, %(person)s, %(account_ref)s, "
                     "%(batch)s, %(provider)s, %(institution)s, %(connection_id)s, %(uid)s, %(txn_id)s, %(id_kind)s, "
                     "%(status)s, %(payload)s, %(sha)s, %(redacted)s, %(meta)s::jsonb, %(adapter)s) "
                     "ON CONFLICT (person, provider, account_ref, provider_txn_id, status, payload_sha256) DO NOTHING RETURNING id")
SQL_PAYLOADS = ("SELECT s.provider, s.provider_txn_id, s.status, s.payload_sha256, s.payload, s.account_ref, s.payload_redacted "
                "FROM finance.raw_source s WHERE s.raw_id = %(raw_id)s AND s.person = %(person)s ORDER BY s.id")
SQL_HIGH_WATER = ("SELECT max(t.booked_at) AS high_water FROM finance.raw_transaction t JOIN finance.raw_source s ON s.raw_id = t.id "
                  "WHERE t.person = %(person)s AND t.account_ref = %(ref)s AND (s.provider = %(provider)s OR s.provider LIKE 'migration:%%') "
                  "AND s.status = 'booked'")
SQL_PENDING = ("SELECT count(*) AS n FROM finance.raw_record_state WHERE person = %(person)s AND account_ref = %(ref)s "
               "AND state = 'pending'")
SQL_FEED_WINDOWS = ("SELECT DISTINCT b.window_from, b.window_to FROM finance.raw_batch b JOIN finance.raw_source s ON s.batch_id = b.id "
                    "WHERE b.person = %(person)s AND s.account_ref = %(ref)s AND b.kind IN ('sync', 'backfill') AND b.state = 'done' "
                    "AND b.window_from IS NOT NULL AND b.window_to IS NOT NULL AND b.window_to >= %(lo)s AND b.window_from <= %(hi)s "
                    "ORDER BY b.window_from")
SQL_REF_FOR_UID = ("SELECT account_ref FROM finance.raw_source WHERE person = %(person)s AND provider_account_uid = %(uid)s "
                   "AND ((provider NOT LIKE 'import:%%' AND connection_id IS NOT DISTINCT FROM %(conn)s) OR provider LIKE 'import:%%') "
                   "ORDER BY (provider LIKE 'import:%%'), id LIMIT 1")
SQL_DECISION_PUT = ("INSERT INTO finance.raw_match_decision (person, account_ref, incoming_key, raw_id, decision, decided_by) "
                    "VALUES (%(person)s, %(ref)s, %(key)s, %(raw_id)s, %(decision)s, %(by)s) "
                    "ON CONFLICT (person, incoming_key, raw_id) DO NOTHING RETURNING id")
SQL_MAP_GET = ("SELECT account_ref FROM finance.account_ref_map WHERE person = %(person)s AND provider = %(provider)s "
               "AND provider_account_uid = %(uid)s")
SQL_MAP_PUT = ("INSERT INTO finance.account_ref_map (person, provider, provider_account_uid, account_ref, confirmed_by) "
               "VALUES (%(person)s, %(provider)s, %(uid)s, %(ref)s, %(by)s) ON CONFLICT (person, provider, provider_account_uid) "
               "DO NOTHING RETURNING account_ref")
SQL_MAP_LIST = ("SELECT provider, provider_account_uid, account_ref FROM finance.account_ref_map WHERE person = %(person)s "
                "ORDER BY provider, provider_account_uid")
SQL_OVERLAP = ("SELECT account_ref, count(*) FILTER (WHERE a AND NOT b) AS only_a, count(*) FILTER (WHERE b AND NOT a) AS only_b, "
               "count(*) FILTER (WHERE a AND b) AS both FROM (SELECT t.id, t.account_ref, bool_or(s.provider = %(a)s) AS a, "
               "bool_or(s.provider = %(b)s) AS b FROM finance.raw_transaction t JOIN finance.raw_source s ON s.raw_id = t.id "
               "WHERE t.person = %(person)s AND t.booked_at >= %(lo)s AND t.booked_at <= %(hi)s GROUP BY t.id, t.account_ref) x "
               "WHERE a OR b GROUP BY account_ref ORDER BY account_ref")
SQL_BOOKED = ("SELECT t.id, t.account_ref, t.booked_at, t.amount, t.currency, t.description, t.counterparty, b.provider, "
              "b.provider_account_uid FROM finance.raw_transaction t JOIN LATERAL (SELECT s.provider, s.provider_account_uid "
              "FROM finance.raw_source s WHERE s.raw_id = t.id AND s.status = 'booked' ORDER BY s.id LIMIT 1) b ON true "
              "WHERE t.person = %(person)s AND t.account_ref = ANY(%(refs)s) ORDER BY t.booked_at, t.id")
SQL_ACCOUNT_REFS = "SELECT DISTINCT account_ref FROM finance.raw_transaction WHERE person = %(person)s ORDER BY account_ref"
SQL_AUDIT = "INSERT INTO finance.audit (actor, scope, action) VALUES (%(actor)s, %(scope)s, %(action)s)"
SQL_ROLE_CHECK = ("SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user")
STATEMENTS = (SQL_LOCK, SQL_KEY_GET, SQL_KEY_PUT, SQL_RECORDS, SQL_SIGHTINGS, SQL_EXTRA_FPS, SQL_DECISIONS, SQL_BATCH_START,
              SQL_BATCH_FINISH, SQL_INSERT_RECORD, SQL_INSERT_SOURCE, SQL_PAYLOADS, SQL_HIGH_WATER, SQL_PENDING, SQL_FEED_WINDOWS, SQL_REF_FOR_UID, SQL_DECISION_PUT, SQL_AUDIT, SQL_ROLE_CHECK,
              SQL_MAP_GET, SQL_MAP_PUT, SQL_MAP_LIST, SQL_ACCOUNT_REFS, SQL_OVERLAP, SQL_BOOKED)


# read-only statements other modules (the migration's parity) vet and register: SELECTs only, enforced here
EXTRA_READ_STATEMENTS: set = set()


def register_read_statements(*statements: str) -> None:
    for sql in statements:
        if not sql.lstrip().upper().startswith("SELECT"):
            raise ValueError("only SELECT statements can be registered")
        EXTRA_READ_STATEMENTS.add(sql)


class PgRawStore(RawStore):
    """Postgres through psycopg 3 (imported lazily). The application statements are the fixed list above: none updates or
    deletes a ledger row (the only UPDATE is on `raw_batch`, the bookkeeping table), and the triggers refuse it anyway."""

    def __init__(self, dsn: str):
        self.dsn = dsn

    async def _connect(self):
        if not self.dsn:
            raise StoreError("FINANCE_NATIVE_PG_DSN is not set: the native store is not available")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover - in requirements.txt
            raise StoreError("psycopg is missing") from e
        try:
            return await psycopg.AsyncConnection.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8, row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise StoreError(f"the native store is not reachable ({type(e).__name__})") from None

    async def ensure_schema(self) -> None:
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_RAW_FILE.read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the raw ledger schema ({type(e).__name__})") from None
        finally:
            await conn.close()

    @asynccontextmanager
    async def session(self, person: str) -> AsyncIterator["PgSession"]:
        conn = await self._connect()
        try:
            s = PgSession(conn, person)
            await s.run(SQL_LOCK, {"k": f"finance.raw:{person}"})
            yield s
            await conn.commit()
        except RawConflict:
            await conn.rollback()
            raise
        except (StoreError, RawLedgerUnavailable):
            await conn.rollback()
            raise
        except BaseException:
            await conn.rollback()
            raise
        finally:
            await conn.close()


class PgSession(RawSession):
    def __init__(self, conn: Any, person: str):
        self.conn, self.person = conn, person

    async def run(self, sql: str, params: Mapping[str, Any], fetch: bool = True) -> List[Dict[str, Any]]:
        if sql not in STATEMENTS and sql not in EXTRA_READ_STATEMENTS:
            raise StoreError("statement not allowed")
        try:
            async with self.conn.cursor() as cur:
                await cur.execute(sql, params)
                return list(await cur.fetchall()) if fetch and cur.description else []
        except Exception as e:  # noqa: BLE001 - never echo SQL parameters (they hold ledger rows)
            raise StoreError(f"raw ledger query failed ({type(e).__name__})") from None

    async def keys(self, master_loader, create: bool = True) -> PersonKeys:
        master: MasterKey = master_loader()
        rows = await self.run(SQL_KEY_GET, {"person": self.person})
        if not rows and not create:
            _wrapped, data, salt = rawcrypto.new_person_keys(master, self.person)
            return PersonKeys(data, salt)
        if not rows:
            wrapped, data, salt = rawcrypto.new_person_keys(master, self.person)
            await self.run(SQL_KEY_PUT, {"person": self.person, "key_id": master.key_id, "wrapped": wrapped, "salt": salt})
            rows = await self.run(SQL_KEY_GET, {"person": self.person})        # we hold the lock: this is ours
        r = rows[0]
        return PersonKeys(rawcrypto.unwrap(master, self.person, bytes(r["wrapped_key"]), r["key_id"]), bytes(r["account_salt"]))

    async def records(self, account_refs, dal, al):
        recs = await self.run(SQL_RECORDS, {"person": self.person, "refs": list(account_refs),
                                            "dal": dal - timedelta(days=LOOKAROUND_DAYS), "al": al + timedelta(days=LOOKAROUND_DAYS)})
        if not recs:
            return []
        ids = [r["id"] for r in recs]
        sight: Dict[int, List[Sighting]] = {}
        for s in await self.run(SQL_SIGHTINGS, {"ids": ids}):
            sight.setdefault(s["raw_id"], []).append(Sighting(s["provider"], s["provider_txn_id"], s["status"], s["payload_sha256"]))
        extra: Dict[int, Dict[int, str]] = {}
        for f in await self.run(SQL_EXTRA_FPS, {"ids": ids}):
            extra.setdefault(f["raw_id"], {})[f["fp_version"]] = f["fp"]
        return [Record(r["id"], r["account_ref"], r["booked_at"], int((Decimal(r["amount"]) * 100).to_integral_value()),
                       str(r["currency"]).strip(), r["fp"], r["occurrence"], r["description"], r["value_at"],
                       tuple(sight.get(r["id"], ())), extra.get(r["id"], {})) for r in recs]

    async def booked_records(self, account_refs):
        if not account_refs:
            return []
        rows = await self.run(SQL_BOOKED, {"person": self.person, "refs": list(account_refs)})
        return [BookedRecord(r["id"], r["account_ref"], r["booked_at"], int((Decimal(r["amount"]) * 100).to_integral_value()),
                             str(r["currency"]).strip(), r["description"], r["counterparty"], r["provider"] or "",
                             r["provider_account_uid"] or "") for r in rows]

    async def decisions(self, incoming_keys):
        if not incoming_keys:
            return {}
        rows = await self.run(SQL_DECISIONS, {"person": self.person, "keys": list(incoming_keys)})
        return {(r["incoming_key"], r["raw_id"]): r["decision"] for r in rows}

    async def start_batch(self, spec):
        r = await self.run(SQL_BATCH_START, {"person": self.person, "provider": spec.provider, "kind": spec.kind,
                                             "connection_id": spec.connection_id, "window_from": spec.window_from,
                                             "window_to": spec.window_to, "file_sha256": spec.file_sha256})
        return int(r[0]["id"])

    async def write(self, batch_id, writes, plan_account_refs):
        import json
        created = added = 0
        for w in writes:
            it, inp = w.item, w.input
            raw_id = w.raw_id
            if raw_id is None:
                r = await self.run(SQL_INSERT_RECORD, {
                    "person": self.person, "account_ref": inp.row.account_ref, "booked_at": inp.row.booked_at,
                    "value_at": w.value_at, "amount": Decimal(it.cents) / 100, "currency": inp.row.currency.upper(),
                    "description": w.description, "counterparty": w.counterparty, "fp": it.fp, "fp_version": dedup.FP_VERSION,
                    "occurrence": it.occurrence, "batch": batch_id})
                if not r:
                    raise RawConflict()
                raw_id = int(r[0]["id"])
                created += 1
            r = await self.run(SQL_INSERT_SOURCE, {
                "raw_id": raw_id, "person": self.person, "account_ref": inp.row.account_ref, "batch": batch_id,
                "provider": inp.row.provider, "institution": inp.institution, "connection_id": inp.connection_id,
                "uid": inp.provider_account_uid, "txn_id": it.txn_id, "id_kind": it.id_kind, "status": inp.row.status,
                "payload": w.payload_blob, "sha": w.payload_sha256, "redacted": list(w.redacted),
                "meta": json.dumps(inp.source_meta, sort_keys=True), "adapter": inp.adapter_version})
            if not r:
                raise RawConflict()
            if w.raw_id is not None:
                added += 1
        return {"records_created": created, "sightings_added": added}

    async def finish_batch(self, batch_id, fetched, counts):
        await self.run(SQL_BATCH_FINISH, {"id": batch_id, "fetched": fetched, "matched": counts["present"],
                                          "inserted": counts["new"], "doubtful": counts["doubtful"]}, fetch=False)

    async def feed_state(self, account_ref, provider):
        hw = (await self.run(SQL_HIGH_WATER, {"person": self.person, "ref": account_ref, "provider": provider}))[0]["high_water"]
        n = (await self.run(SQL_PENDING, {"person": self.person, "ref": account_ref}))[0]["n"]
        return hw, int(n)

    async def feed_windows(self, account_ref, lo, hi):
        rows = await self.run(SQL_FEED_WINDOWS, {"person": self.person, "ref": account_ref, "lo": lo, "hi": hi})
        return [(r["window_from"], r["window_to"]) for r in rows]

    async def ref_for_uid(self, provider_account_uid, connection_id):
        rows = await self.run(SQL_REF_FOR_UID, {"person": self.person, "uid": provider_account_uid, "conn": connection_id or None})
        return rows[0]["account_ref"] if rows else None

    async def save_decisions(self, account_ref, decided_by, decisions):
        n = 0
        for d in decisions:
            n += len(await self.run(SQL_DECISION_PUT, {"person": self.person, "ref": account_ref, "key": d.incoming_key,
                                                      "raw_id": d.raw_id, "decision": d.decision, "by": decided_by}))
        return n

    async def map_get(self, provider, uid):
        rows = await self.run(SQL_MAP_GET, {"person": self.person, "provider": provider, "uid": uid})
        return rows[0]["account_ref"] if rows else None

    async def map_put(self, provider, uid, account_ref, confirmed_by):
        rows = await self.run(SQL_MAP_PUT, {"person": self.person, "provider": provider, "uid": uid, "ref": account_ref,
                                            "by": confirmed_by})
        if rows:
            return "created"
        return "same" if await self.map_get(provider, uid) == account_ref else "conflict"

    async def map_list(self):
        return [(r["provider"], r["provider_account_uid"], r["account_ref"])
                for r in await self.run(SQL_MAP_LIST, {"person": self.person})]

    async def account_refs(self):
        return [r["account_ref"] for r in await self.run(SQL_ACCOUNT_REFS, {"person": self.person})]

    async def provider_overlap(self, provider_a, provider_b, lo, hi):
        rows = await self.run(SQL_OVERLAP, {"person": self.person, "a": provider_a, "b": provider_b, "lo": lo, "hi": hi})
        return [(r["account_ref"], int(r["only_a"]), int(r["only_b"]), int(r["both"])) for r in rows]

    async def audit(self, actor, scope, action):
        await self.run(SQL_AUDIT, {"actor": actor, "scope": scope, "action": action}, fetch=False)

    async def payloads(self, raw_id):
        out = []
        for r in await self.run(SQL_PAYLOADS, {"raw_id": raw_id, "person": self.person}):
            out.append((Sighting(r["provider"], r["provider_txn_id"], r["status"], r["payload_sha256"]),
                        bytes(r["payload"]) if r["payload"] is not None else None, r["account_ref"], list(r["payload_redacted"])))
        return out


# -- the funnel ---------------------------------------------------------------------------------------------------

class RawSink:
    """`append` is the only way a transaction enters the ledger. `master` is read lazily (when something is written or
    read), so a missing key file stops the ledger and nothing else, and never at start-up or with the flag off."""

    def __init__(self, store: RawStore, master=rawcrypto.load_master):
        self.store, self._master = store, master

    async def account_ref(self, person: str, full_number: str, *, create: bool = True) -> str:
        """The stable `account_ref` of one of the person's accounts, from its FULL number (never kept). `create=False` (a
        preview) does not store the person's key when they have none yet."""
        async with self.store.session(person) as s:
            keys = await s.keys(self._master, create)
        return rawcrypto.account_ref(keys.salt, full_number)

    async def known_account_ref(self, person: str, provider_account_uid: str, connection_id: Optional[str]) -> Optional[str]:
        """The `account_ref` a feed (or an earlier file) already used for this provider account, so a statement lands on the
        feed's records instead of a second set. None when the ledger has never seen the account."""
        if not provider_account_uid:
            return None
        async with self.store.session(person) as s:
            return await s.ref_for_uid(provider_account_uid, connection_id or "")

    async def mapped_ref(self, person: str, provider: str, provider_account_uid: str) -> Optional[str]:
        """The `account_ref` the person confirmed for this provider's account (read-only: nothing is created, no key is stored)."""
        if not provider_account_uid:
            return None
        async with self.store.session(person) as s:
            return await s.map_get(provider, provider_account_uid)

    async def map_account(self, person: str, provider: str, provider_account_uid: str, account_ref: str, actor: str) -> str:
        """Confirms that this provider account IS the ledger account `account_ref` (many provider accounts may share one ref).
        `created` | `same` | `conflict`: a mapping is never re-pointed (that would split an account's history in two)."""
        if not provider or not provider_account_uid or not account_ref:
            raise ValueError("a mapping needs a provider, a provider account and an account_ref")
        async with self.store.session(person) as s:
            out = await s.map_put(provider, provider_account_uid, account_ref, actor or person)
            if out == "created":
                await s.audit(actor or person, "finance.raw.map", f"map provider={provider} ref={account_ref[:8]}")
            return out

    async def mappings(self, person: str) -> List[Tuple[str, str, str]]:
        async with self.store.session(person) as s:
            return await s.map_list()

    async def overlap(self, person: str, provider_a: str, provider_b: str, lo: date, hi: date) -> List[Tuple[str, int, int, int]]:
        async with self.store.session(person) as s:
            return await s.provider_overlap(provider_a, provider_b, lo, hi)

    async def account_refs(self, person: str) -> List[str]:
        async with self.store.session(person) as s:
            return await s.account_refs()

    async def _retry(self, fn, attempts: int):
        for n in range(attempts):
            try:
                return await fn()
            except RawConflict:
                if n == attempts - 1:
                    raise RawLedgerUnavailable("raw_conflict", "the raw ledger was written by another job at the same time: "
                                               "nothing was changed, run it again") from None
        raise AssertionError("unreachable")  # pragma: no cover

    async def append(self, person: str, spec: BatchSpec, inputs: Sequence[RawInput], *, coverage: Optional[Coverage] = None,
                     attempts: int = 3, fuzzy_days: int = dedup.FUZZY_DAYS) -> AppendResult:
        if spec.kind not in KINDS:
            raise ValueError("unknown batch kind")
        return await self._retry(lambda: self._append_once(person, spec, inputs, coverage, fuzzy_days), attempts)

    async def _plan(self, s: RawSession, person: str, keys: PersonKeys, inputs: Sequence[RawInput], *,
                    coverage: Optional[Coverage] = None, feed_coverage: bool = False, decisions: Sequence[Decision] = (),
                    bind: str = "", fuzzy_days: int = dedup.FUZZY_DAYS) -> ImportPlan:
        """The ONE planning step of append, preview and commit: the same input and the same ledger give the same plan, so a
        preview and the commit that follows it cannot disagree. Writes nothing."""
        # redact, canonicalise and hash BEFORE planning: the hash is part of what a sighting is
        prepared: List[Tuple[RawInput, Any, str, List[str]]] = []
        for inp in inputs:
            payload, paths = rawcrypto.redact_own_numbers(inp.payload, inp.own_numbers)
            sha = rawcrypto.payload_sha256(payload)
            prepared.append((inp, payload, sha, paths))
        # one sighting twice in one batch (the same id, status and payload) is one sighting
        seen: Dict[tuple, int] = {}
        for i, (inp, _p, sha, _x) in enumerate(prepared):
            r = inp.row
            if r.txn_id and r.id_stability == dedup.STABLE:
                seen[(r.provider, r.account_ref, r.txn_id, r.status, sha)] = i
        keep = [i for i, (inp, _p, sha, _x) in enumerate(prepared)
                if not inp.row.txn_id or inp.row.id_stability != dedup.STABLE
                or seen[(inp.row.provider, inp.row.account_ref, inp.row.txn_id, inp.row.status, sha)] == i]
        work = [prepared[i] for i in keep]
        rows = [dataclasses.replace(inp.row, payload_sha256=sha) for inp, _p, sha, _x in work]
        records: List[Record] = []
        if rows:
            refs = sorted({r.account_ref for r in rows})
            lo, hi = min(r.booked_at for r in rows), max(r.booked_at for r in rows)
            records = await s.records(refs, lo, hi)
            if feed_coverage and coverage is None:
                wins = {ref: await s.feed_windows(ref, lo, hi) for ref in refs}
                coverage = lambda ref, day: any(f <= day <= t for f, t in wins.get(ref, ()))   # noqa: E731
        stored = await s.decisions(dedup.incoming_keys(rows)) if rows else {}
        provided = list(decisions)
        merged = dict(stored)
        if provided:
            ask = {(it.incoming_key, c) for it in dedup.plan(rows, records, decisions=stored, coverage=coverage, fuzzy_days=fuzzy_days).doubtful()
                   for c in it.candidates}
            for d in provided:
                if d.decision not in DECISIONS or (d.incoming_key, d.raw_id) not in ask:
                    raise BadDecision("a decision names a pair that is not in question")
                merged[(d.incoming_key, d.raw_id)] = d.decision
        plan = dedup.plan(rows, records, decisions=merged, coverage=coverage, fuzzy_days=fuzzy_days)
        counts = plan.counts()
        counts["total"] += len(inputs) - len(rows)
        counts["present"] += len(inputs) - len(rows)
        # no fingerprint, no id in the digest: they hold the person's salted `account_ref`, and a first preview (no key stored
        # yet, throw-away salt) must give the digest the commit will give. What is bound: the file, the account, every row's outcome.
        digest = hashlib.sha256(json.dumps(
            [bind, len(inputs), [[it.index, it.outcome, it.tier, it.raw_id, it.occurrence] for it in plan.items],
             sorted([d.incoming_key, d.raw_id, d.decision] for d in provided)], sort_keys=True).encode()).hexdigest()
        return ImportPlan(plan, counts, digest, {r.raw_id: r for r in records}, provided, coverage is not None, work)

    def _writes(self, person: str, keys: PersonKeys, ip: ImportPlan) -> List[Write]:
        writes: List[Write] = []
        for it in ip.plan.items:
            if it.outcome not in (dedup.MATCHED, dedup.NEW):
                continue
            inp, payload, sha, paths = ip.work[it.index]
            blob = None
            if payload is not None:
                blob = rawcrypto.encrypt_payload(keys.data_key, payload, person=person, account_ref=inp.row.account_ref,
                                                 provider=inp.row.provider, txn_id=it.txn_id, status=inp.row.status, sha=sha)
            writes.append(Write(it, it.raw_id if it.outcome == dedup.MATCHED else None, inp.row.description,
                                inp.counterparty, inp.row.value_at, inp, blob, sha, paths))
        return writes

    async def _append_once(self, person: str, spec: BatchSpec, inputs: Sequence[RawInput],
                           coverage: Optional[Coverage], fuzzy_days: int = dedup.FUZZY_DAYS) -> AppendResult:
        async with self.store.session(person) as s:
            keys = await s.keys(self._master)
            ip = await self._plan(s, person, keys, inputs, coverage=coverage, fuzzy_days=fuzzy_days)
            batch_id = await s.start_batch(spec)
            stats = await s.write(batch_id, self._writes(person, keys, ip), [])
            await s.finish_batch(batch_id, len(inputs), ip.counts)
            return AppendResult(batch_id, ip.counts, stats, ip.plan.doubtful())

    # -- statement files through the ledger (SPEC §925.2 rule 7, phase R4) ----------------------------------------

    async def preview(self, person: str, inputs: Sequence[RawInput], *, decisions: Sequence[Decision] = (), bind: str = "",
                      fuzzy_days: int = dedup.FUZZY_DAYS, feed_coverage: bool = True) -> ImportPlan:
        """What importing these rows would do: N already present, M new, K doubtful. READ-ONLY: no batch, record, sighting,
        decision, audit row or key is written. `decisions` are what the person would answer to the doubtful pairs; they
        are only applied in the plan, and remembered when the same plan is committed."""
        async with self.store.session(person) as s:
            keys = await s.keys(self._master, False)
            return await self._plan(s, person, keys, inputs, feed_coverage=feed_coverage, decisions=decisions, bind=bind,
                                   fuzzy_days=fuzzy_days)

    async def commit(self, person: str, spec: BatchSpec, inputs: Sequence[RawInput], *, expect: str, decisions: Sequence[Decision] = (),
                     bind: str = "", actor: str = "", attempts: int = 3) -> CommitResult:
        """Applies the plan whose digest the person approved, in ONE transaction under the person's lock: the decisions, the
        batch, the records, the sightings and the audit row all exist or none does. If the ledger moved since the preview
        (another job, another file) and there is still something to write, `PlanChanged` and nothing is written; if there is
        nothing left to write (a retry of a commit that already went through) the answer is `nothing_to_write` and nothing is written
        either. No path updates or deletes a ledger row."""
        if spec.kind != "file":
            raise ValueError("a statement import is a `file` batch")

        async def once() -> CommitResult:
            async with self.store.session(person) as s:
                keys = await s.keys(self._master)
                ip = await self._plan(s, person, keys, inputs, feed_coverage=True, decisions=decisions, bind=bind)
                if not ip.writable() and not ip.decisions:
                    return CommitResult(None, ip.counts, {"records_created": 0, "sightings_added": 0}, ip.plan.doubtful(), 0, True)
                if ip.digest != expect:
                    if not ip.writable():
                        return CommitResult(None, ip.counts, {"records_created": 0, "sightings_added": 0}, ip.plan.doubtful(), 0, True)
                    raise PlanChanged("the ledger changed since the preview: nothing was written")
                decided = 0
                for d in ip.decisions:
                    decided += await s.save_decisions(ip.records[d.raw_id].account_ref, actor or person, [d])
                batch_id = await s.start_batch(spec)
                stats = await s.write(batch_id, self._writes(person, keys, ip), [])
                await s.finish_batch(batch_id, len(inputs), ip.counts)
                c = ip.counts
                await s.audit(actor or person, "finance.raw.import",
                              f"commit batch={batch_id} file={spec.file_sha256 or ''} new={c['new']} present={c['present']} "
                              f"doubtful={c['doubtful']} decided={decided}")
                return CommitResult(batch_id, ip.counts, stats, ip.plan.doubtful(), decided, False)

        return await self._retry(once, attempts)

    async def feed_window(self, person: str, account_ref: str, provider: str, today: date, *, first_days: int = 90,
                          overlap_days: int = 7, pending_days: int = 14) -> date:
        """Where the next download of this account starts: seven days before the feed's high water (banks book late; the
        overlap is free because the append is idempotent), at least `pending_days` back while pending movements exist, and
        `first_days` back on the first pass."""
        async with self.store.session(person) as s:
            hw, pending = await s.feed_state(account_ref, provider)
        if hw is None:
            return today - timedelta(days=first_days)
        since = hw - timedelta(days=overlap_days)
        if pending:
            since = min(since, today - timedelta(days=pending_days))
        return since

    async def read_payloads(self, person: str, raw_id: int) -> List[Dict[str, Any]]:
        """The decrypted originals of ONE record of this person: for the owner's own export only (no route in R2)."""
        async with self.store.session(person) as s:
            keys = await s.keys(self._master)
            out = []
            for sg, blob, ref, paths in await s.payloads(raw_id):
                obj = None if blob is None else rawcrypto.decrypt_payload(
                    keys.data_key, blob, person=person, account_ref=ref, provider=sg.provider, txn_id=sg.txn_id,
                    status=sg.status, sha=sg.payload_sha256)
                out.append({"provider": sg.provider, "txn_id": sg.txn_id, "status": sg.status, "payload": obj, "redacted": paths})
            return out
