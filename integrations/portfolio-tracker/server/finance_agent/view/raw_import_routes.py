# SPDX-License-Identifier: MPL-2.0
"""ERI Finance statement import through the raw ledger (SPEC §925.2 rule 7, phase R4): `raw/import/preview` and `raw/import/commit`.

Preview is read-only: it says «N already present, M new, K doubtful» for a statement file, writes nothing (no record, sighting,
decision, audit row or key) and returns a `plan` digest. Commit applies exactly that plan in one ledger transaction (the answers
to the doubtful pairs, the batch, the records and sightings, one audit row) or refuses with 409 when the ledger moved since the
preview. Importing the same file again changes nothing. No route here can update or delete a ledger row.

Same rules as the other native writes (§919): identity from the signed header, only the caller's own accounts (anybody else's
is a 404), hidden from the OpenAPI document, so none of them is an agent tool; they are called after the approval card. They
need the raw ledger (`FINANCE_RAW_ENABLED`, which needs the native mode) and a person whose source is native: in wrapper mode ERI
keeps no raw copy (§925.4, §924), so the answer is 404. The response carries counts, dates and an opaque digest by default; row
text only with `detail: true`, for the owner's own screen: each row's date, amount, currency and DESCRIPTION (for OFX and QIF that is
the name plus the memo, so it may name the merchant; long digit runs and IBAN-like tokens are cut to their last four characters), a
category guess, and the two sides of a doubtful pair. The bank's original object (the payload), the counterparty column and any full
account number are never in a response, a log or the audit row. No agent tool reaches these routes (hidden, called after a card).

Who may call: the same rule as the older statement route, `st.accounts(person)`: an account the caller owns or is a holder of
(`titolari`). A co-holder of a joint account therefore imports into THEIR OWN ledger (the ledger is per person); somebody else is 404.
The token rules of §936 (a secretary, channel, space-restricted or unrestricted token never writes) are enforced by brain-assist
before a card is shown (`assist/finance/writes.py`); this service sees only the signed person header, as for every §919 write.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import re
from collections import Counter
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import cashflow
from ..identity import Caller
from ..native import dedup, importer, rawcrypto, rawimport, service, wiring as native
from ..native.rawledger import BadDecision, BatchSpec, Decision, ImportPlan, PlanChanged, RawInput, RawSink
from ..native.store import StoreError
from . import routes as R
from .writes import SHA_RX, _guard, _own, _store

router = APIRouter(prefix="/app/view/v1/native/raw/import", include_in_schema=False)
log = logging.getLogger("finance-agent.view.raw-import")
ROWS_SHOWN = 200
B64_MAX = importer.MAX_BYTES * 4 // 3 + 16


class _Dec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    incoming_key: str = Field(min_length=1, max_length=300)
    raw_id: int = Field(ge=1)
    decision: Literal["same", "different"]


class _Preview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(min_length=1, max_length=100)
    format: str = Field(default="", max_length=4)
    content_b64: str = Field(min_length=1, max_length=B64_MAX)       # the statement file, base64
    decisions: List[_Dec] = Field(default_factory=list, max_length=500)
    detail: bool = False


class _Commit(_Preview):
    sha256: str = Field(max_length=64)       # the digest of the file the person approved
    plan: str = Field(max_length=64)         # the digest of the plan the preview returned


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


def _decode(body: _Preview) -> bytes:
    try:
        data = base64.b64decode(body.content_b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "content_b64: not valid base64") from None
    if not data:
        raise HTTPException(422, "the statement file is empty")
    if len(data) > importer.MAX_BYTES:
        raise HTTPException(413, f"the file is larger than {importer.MAX_BYTES // (1024 * 1024)} MB")
    return data


async def _sink(request: Request, who: Caller) -> RawSink:
    """The raw ledger of this process (tests put one on `app.state.raw_sink`). 404 unless the ledger is on and the caller's own
    source is the native one: in wrapper mode ERI keeps no raw copy."""
    if not rawcrypto.raw_enabled():
        raise HTTPException(404, "the raw ledger is not enabled on this server (FINANCE_RAW_ENABLED)")
    if native.mode_for(who.user, who.wealthfolio() is not None) != "native":
        raise HTTPException(404, "the native mode is not used for you: ERI keeps no raw copy of a wrapper-mode person")
    sink = getattr(request.app.state, "raw_sink", None)
    if sink is None:
        from ..native.rawledger import PgRawStore
        from ..native.store import dsn_from_env
        store = PgRawStore(dsn_from_env())
        await store.ensure_schema()
        sink = request.app.state.raw_sink = RawSink(store)
    return sink


async def _prepare(request: Request, who: Caller, body: _Preview, create: bool):
    st = _store(request)
    sink = await _sink(request, who)
    a = await _own(st, who, body.account)                       # somebody else's account is just as unknown
    data = _decode(body)
    try:
        res = importer.parse(data, a.id, body.format)
    except importer.ImportError_ as e:
        raise HTTPException(422, str(e)[:300])
    if not res.rows:
        raise HTTPException(422, "the file has no readable rows" + (f" ({len(res.errors)} line(s) refused)" if res.errors else ""))
    person = who.user.lower()
    sha = hashlib.sha256(data).hexdigest()
    ref = (await sink.known_account_ref(person, a.source_uid, a.connection_id)
           or await sink.account_ref(person, f"eri-account:{a.id}", create=create))
    inputs = rawimport.statement_inputs(a, ref, res)
    decisions = [Decision(d.incoming_key, d.raw_id, d.decision) for d in body.decisions]
    return st, sink, a, data, res, sha, inputs, decisions, rawimport.bind(sha, a.id, res.format)


def _rows(ip: ImportPlan, inputs: List[RawInput], rules) -> Dict[str, Any]:
    """The owner's detail view: neutral columns only (date, amount, currency, description), a category guess, and for a doubtful
    row the records it may be, side by side. Never the counterparty, the payload or an account number."""
    shown: List[Dict[str, Any]] = []
    doubtful: List[Dict[str, Any]] = []
    for it in ip.plan.items:
        r = ip.work[it.index][0].row
        cat, _tipo = cashflow.categorize(r.description, it.cents / 100, rules)
        row = {"date": r.booked_at.isoformat(), "amount": dedup.amount_text(it.cents), "currency": r.currency.upper(),
               "description": _text(r.description), "outcome": it.outcome, "tier": it.tier, "category_guess": cat,
               "needs_review": it.needs_review, "key": it.incoming_key}
        if it.outcome == dedup.DOUBTFUL:
            row["candidates"] = [_side(ip.records[c]) for c in it.candidates if c in ip.records]
            row["score"] = it.score
            doubtful.append(row)
        if len(shown) < ROWS_SHOWN:
            shown.append(row)
    return {"rows": shown, "rows_truncated": len(ip.plan.items) > ROWS_SHOWN, "doubtful_rows": doubtful[:ROWS_SHOWN]}


_IBAN = re.compile(r"\b[A-Za-z]{2}\d{2}[A-Za-z0-9]{10,30}\b")
_LONG = re.compile(r"\b\d{9,}\b")


def _text(s: str) -> str:
    """Description for the owner's screen: an account-number-like token keeps its last four characters only."""
    cut = lambda m: "\u2026" + m.group()[-4:]    # noqa: E731
    return _LONG.sub(cut, _IBAN.sub(cut, s or ""))[:120]


def _side(rec) -> Dict[str, Any]:
    return {"raw_id": rec.raw_id, "date": rec.booked_at.isoformat(), "amount": dedup.amount_text(rec.amount),
            "currency": rec.currency.upper(), "description": _text(rec.description)}


def _summary(ip: ImportPlan, res, a, sha: str, detail: bool, inputs: List[RawInput]) -> Dict[str, Any]:
    days = sorted(r.booked_at for r in (i.row for i in inputs))
    c = ip.counts
    out: Dict[str, Any] = {
        "account": a.id, "format": res.format, "sha256": sha, "plan": ip.digest, "rows": len(inputs), "parse_errors": len(res.errors),
        "first": days[0].isoformat(), "last": days[-1].isoformat(),
        "present": c["present"], "new": c["new"], "doubtful": c["doubtful"],
        "conflicts": sum(1 for i in ip.plan.items if i.needs_review),
        "outcomes": dict(sorted(Counter(i.outcome for i in ip.plan.items).items())),
        "tiers": dict(sorted(Counter(i.tier for i in ip.plan.items).items())),
        "feed_coverage_known": ip.covered}
    if detail:
        out.update(_rows(ip, inputs, cashflow.load_rules()))
    return out


@router.post("/preview", dependencies=[Depends(R._on)])
async def preview(body: _Preview, request: Request, who: Caller = Depends(_caller)):
    """What importing this file would do. Writes nothing and makes no bank call."""
    _st, sink, a, _data, res, sha, inputs, decisions, bind = await _prepare(request, who, body, create=False)
    try:
        ip = await sink.preview(who.user.lower(), inputs, decisions=decisions, bind=bind)
    except BadDecision as e:
        raise HTTPException(422, str(e))
    return _summary(ip, res, a, sha, body.detail, inputs)


@router.post("/commit", dependencies=[Depends(R._on)])
async def commit(body: _Commit, request: Request, who: Caller = Depends(_caller)):
    """Applies the plan the person approved, atomically and idempotently. 409 when the file or the ledger is not what was approved."""
    _guard(SHA_RX, body.sha256, "sha256")
    _guard(SHA_RX, body.plan, "plan")
    st, sink, a, data, res, sha, inputs, decisions, bind = await _prepare(request, who, body, create=True)
    if sha != body.sha256:
        raise HTTPException(409, "the file is not the one that was approved")
    person = who.user.lower()
    days = sorted(r.booked_at for r in (i.row for i in inputs))
    spec = BatchSpec("import:" + res.format, "file", a.connection_id or None, days[0], days[-1], sha)
    try:
        done = await sink.commit(person, spec, inputs, expect=body.plan, decisions=decisions, bind=bind, actor=person)
    except BadDecision as e:
        raise HTTPException(422, str(e))
    except PlanChanged as e:
        raise HTTPException(409, str(e))
    # The ledger transaction is over. The statement then feeds `finance.transaction` as before (§904: derived from the ledger is
    # a later step): its own fingerprints make it idempotent, so a retry after a failure here (answered `nothing_to_write`) finishes it.
    try:
        legacy = await service.import_statement(st, person, a.id, data, body.format, None, True, R._A().oggi())
        legacy = {"ok": True, "inserted": legacy["inserted"], "already_there": legacy["already_there"]}
    except (StoreError, importer.ImportError_):
        legacy = {"ok": False}
    c = done.counts
    return {"account": a.id, "format": res.format, "sha256": sha, "batch": done.batch_id, "nothing_to_write": done.nothing_to_write,
            "present": c["present"], "new": c["new"], "doubtful_left": c["doubtful"], "decided": done.decided,
            "records_created": done.stats["records_created"], "sightings_added": done.stats["sightings_added"], "legacy": legacy}
