# SPDX-License-Identifier: MPL-2.0
"""Agent ledger (phase 1): what agents tried on a project and how it ended.

A shared, per-project record of outcomes (`worked` / `failed` / `partial`) so a second agent can ask
"has this already been tried?" before it starts. Tables: migration 0047_agent_ledger.

Rules, all decided HERE and never by a model:

* IDENTITY. The subject key and the approach key are computed by this module from structured input; free
  text is only a label. Two agents describing the same attempt in different words but the same
  method/target/arguments land on one row.
* SCOPE. Every row belongs to (owner, scope_kind, scope_key): the owner is a person or a work space, the scope
  a project slug (`person` is reserved for a later phase and has no route). Every statement filters on all
  three IN SQL, before any ranking. There is no global scope and no "family" scope.
* TRUST. A client can never set `trust` or `confidence`. A report from an agent is `agent_reported`
  (confidence 0.4, never above 0.5); only platform code calling `record(..., trust="machine_verified")` with a
  machine signal gets 0.7. Support is DERIVED from live evidence rows (count), never typed; evidence is
  references only (commit, PR, check, file, ticket), never a copy of content, and a report with no evidence
  is refused.
* DEDUP. The same (subject, approach, outcome) is ONE live row: a repeat adds evidence and bumps a counter.
  The evidence primary key stops a replayed event from inflating support.
* EXPIRY. Every entry has a TTL (refreshed by a repeat); an entry is withdrawn when contradicted by use twice,
  or when the same approach later WORKS at a newer code fingerprint.

The module takes a psycopg2 connection and commits nothing outside `with conn` blocks of its own: callers
pass a connection and this code opens a transaction on it. Text is expected already scrubbed (redacted,
sanitised) by the caller: the HTTP layer does it; here only lengths and formats are enforced.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

OUTCOMES = ("worked", "failed", "partial")
TRUSTS = ("machine_verified", "agent_reported", "person_confirmed")
SCOPE_KINDS = ("project", "person")
SUBJECT_KINDS = ("file", "ticket", "service", "library", "test", "host", "doc", "topic")
EVIDENCE_KINDS = ("commit", "pr", "check", "file", "ticket", "run", "test", "log", "session")

MAX_APPROACH = 300
MAX_REASON = 200
MAX_SUBJECT_KEY = 200
MAX_EVIDENCE = 8
MAX_ID = 160
MAX_LIVE_PER_SCOPE = 2000
MAX_NEW_PER_DAY = 500                       # per owner
PREFLIGHT_CHARS = 1500                      # cap of the rendered block (about 400 tokens)

TTL_DAYS = {"failed": 45, "worked": 90, "partial": 45}
BASE_CONFIDENCE = {"machine_verified": 0.7, "agent_reported": 0.4, "person_confirmed": 0.8}
AGENT_CAP = 0.5                             # an agent's own report never gets above this by itself
MIN_CONF, MAX_CONF = 0.1, 0.9               # never 1.0 and never 0: same clamp as beliefs
_OUTCOME_RANK = {"failed": 0, "partial": 1, "worked": 2}
_TRUST_RANK = {"person_confirmed": 0, "machine_verified": 1, "agent_reported": 2}

_SCOPE_KEY = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_EVID_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/#@+-]{0,159}")
_WORD = re.compile(r"[a-z0-9_]+")
_HEX = re.compile(r"\b[0-9a-f]{7,40}\b")
_NUM = re.compile(r"\b\d+\b")
_STOP = frozenset("a an and are as at be by for from in is it of on or the this that to use used using with".split())


class LedgerError(ValueError):
    """A request the ledger refuses; `code` is a stable machine-readable reason."""

    def __init__(self, code: str, message: str, status: int = 422):
        super().__init__(message)
        self.code, self.status = code, status


# ── identity (code decides, never the model) ─────────────────────────────────

def _flat(text: Any) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).split())


def scope_key(value: str) -> str:
    v = (value or "").strip().lower()
    if not _SCOPE_KEY.fullmatch(v):
        raise LedgerError("ledger.bad_scope", "project: lowercase slug (letters/digits/._-)")
    return v


def normalise_subject(subject: str) -> Tuple[str, str]:
    """`kind:key` (or just `key`, then a path-looking key is a file and anything else a topic) -> (kind, key).
    Paths lose `./`, backslashes and repeated slashes; `..` is refused."""
    raw = _flat(subject)
    if not raw:
        raise LedgerError("ledger.bad_subject", "subject is empty")
    kind, _, rest = raw.partition(":")
    if kind.lower() in SUBJECT_KINDS and rest.strip():
        kind, key = kind.lower(), rest.strip()
    else:
        key = raw
        kind = "file" if ("/" in raw and " " not in raw) else "topic"
    if kind == "file":
        key = key.replace("\\", "/")
        key = re.sub(r"/+", "/", key)
        while key.startswith("./"):
            key = key[2:]
        key = key.lstrip("/")
        if ".." in key.split("/"):
            raise LedgerError("ledger.bad_subject", "subject: '..' is not allowed in a path")
        key = key.rstrip("/")
    key = key.lower() if kind != "file" else key
    key = key[:MAX_SUBJECT_KEY]
    if not key:
        raise LedgerError("ledger.bad_subject", "subject is empty")
    return kind, key


def subject_chain(kind: str, key: str) -> List[str]:
    """The subject and, for a file, its parent directories ("kind:key" strings), most specific first."""
    out = [f"{kind}:{key}"]
    if kind == "file":
        parts = key.split("/")
        for i in range(len(parts) - 1, 0, -1):
            out.append("file:" + "/".join(parts[:i]))
    return out


def approach_key(method: str = "", target: str = "", args: str = "", label: str = "") -> str:
    """A stable key of WHAT was tried. With a `method` it is the hash of method + target + the set of
    arguments (order, case and digits do not matter). Without one it falls back to the set of significant
    words of the label. Either way the model's wording is not the identity."""
    def words(text: str) -> List[str]:
        t = _HEX.sub("#", _flat(text).lower())
        t = _NUM.sub("#", t)
        return [w for w in _WORD.findall(t) if w not in _STOP]
    m = _flat(method).lower()
    if m:
        basis = "m|" + m + "|" + _flat(target).lower().replace("\\", "/").lstrip("./") + "|" + " ".join(sorted(set(words(args))))
    else:
        ws = sorted(set(words(label)))
        if not ws:
            raise LedgerError("ledger.bad_approach", "approach: say what was tried")
        basis = "l|" + " ".join(ws[:16])
    return hashlib.sha256(basis.encode()).hexdigest()[:24]


def clean_evidence(items: Optional[Iterable[Any]]) -> List[Tuple[str, str]]:
    """[(kind, id)] from `kind:id` strings or {kind,id} dicts. References only: a value that is not a short
    identifier (it has spaces, newlines, or is long) is refused rather than trimmed."""
    out: List[Tuple[str, str]] = []
    for it in items or []:
        if isinstance(it, dict):
            kind, ident = str(it.get("kind", "")), str(it.get("id", ""))
        else:
            kind, _, ident = str(it).partition(":")
        kind, ident = kind.strip().lower(), ident.strip()
        if kind not in EVIDENCE_KINDS or not _EVID_ID.fullmatch(ident):
            raise LedgerError("ledger.bad_evidence",
                              f"evidence: 'kind:id' with kind in {', '.join(EVIDENCE_KINDS)} and a short identifier")
        if (kind, ident) not in out:
            out.append((kind, ident))
    if len(out) > MAX_EVIDENCE:
        raise LedgerError("ledger.bad_evidence", f"evidence: at most {MAX_EVIDENCE} references")
    return out


def confidence(trust: str, support: int, contradictions: int) -> float:
    c = BASE_CONFIDENCE[trust] + 0.1 * max(0, support - 1) - 0.2 * max(0, contradictions)
    if trust == "agent_reported":
        c = min(c, AGENT_CAP)
    return round(max(MIN_CONF, min(MAX_CONF, c)), 2)


# ── storage ──────────────────────────────────────────────────────────────────

def _lock(cur, owner: str, kind: str, key: str) -> None:
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ledger:{owner}:{kind}:{key}",))


def _recompute(cur, entry_id: int) -> float:
    cur.execute("""SELECT e.trust, e.contradictions, (SELECT count(*) FROM agent_ledger_evidence v WHERE v.entry_id = e.id)
                   FROM agent_ledger_entry e WHERE e.id = %s""", (entry_id,))
    trust, contra, support = cur.fetchone()
    c = confidence(trust, int(support), int(contra))
    cur.execute("UPDATE agent_ledger_entry SET confidence = %s WHERE id = %s", (c, entry_id))
    return c


def record(conn, *, owner: str, scope_kind: str = "project", scope: str, subject: str, outcome: str, approach: str,
           evidence: Sequence[Any], reason: str = "", method: str = "", target: str = "", args: str = "",
           agent: str = "", run_id: str = "", fingerprint: str = "",
           trust: str = "agent_reported") -> Dict[str, Any]:
    """Record one outcome. Returns {id, created, repeat_count, confidence, support}.

    `trust="machine_verified"` is for platform code that holds a machine signal (a test exit code, a CI
    conclusion, a merged PR); the HTTP routes never pass it."""
    if scope_kind not in SCOPE_KINDS or outcome not in OUTCOMES or trust not in TRUSTS:
        raise LedgerError("ledger.bad_request", "unknown scope_kind, outcome or trust")
    scope = scope_key(scope)
    kind, key = normalise_subject(subject)
    label = _flat(approach)[:MAX_APPROACH]
    if not label:
        raise LedgerError("ledger.bad_approach", "approach: say what was tried")
    reason = _flat(reason)[:MAX_REASON]
    if outcome == "failed" and not reason:
        raise LedgerError("ledger.reason_required", "a failed attempt needs a short reason")
    refs = clean_evidence(evidence)
    if not refs:
        raise LedgerError("ledger.evidence_required", "evidence is required: at least one reference (commit, PR, check, file...)")
    akey = approach_key(method, target, args, label)
    fp = _flat(fingerprint)[:64]
    with conn, conn.cursor() as cur:
        _lock(cur, owner, scope_kind, scope)
        cur.execute("""SELECT count(*) FROM agent_ledger_entry WHERE owner = %s AND scope_kind = %s AND scope_key = %s
                       AND withdrawn_at IS NULL AND expires_at > now()""", (owner, scope_kind, scope))
        live = int(cur.fetchone()[0] or 0)
        cur.execute("SELECT count(*) FROM agent_ledger_entry WHERE owner = %s AND created_at > now() - interval '1 day'", (owner,))
        today = int(cur.fetchone()[0] or 0)
        cur.execute("""INSERT INTO agent_ledger_subject (owner, scope_kind, scope_key, kind, key) VALUES (%s,%s,%s,%s,%s)
                       ON CONFLICT (owner, scope_kind, scope_key, kind, key) DO UPDATE SET kind = EXCLUDED.kind
                       RETURNING id""", (owner, scope_kind, scope, kind, key))
        sid = cur.fetchone()[0]
        cur.execute("""SELECT id FROM agent_ledger_entry
                       WHERE subject_id = %s AND approach_key = %s AND outcome = %s AND withdrawn_at IS NULL
                         AND owner = %s AND scope_kind = %s AND scope_key = %s FOR UPDATE""",
                    (sid, akey, outcome, owner, scope_kind, scope))
        row = cur.fetchone()
        ttl = f"{TTL_DAYS[outcome]} days"
        new_refs = 0
        if row:
            eid = row[0]
            # A repeat counts only when it brings a reference this entry has not seen: a replayed event (a watcher
            # that fires twice, a poll loop, a retry) adds nothing, so it cannot inflate `repeat_count` or the
            # "same failure again" counter. The evidence primary key is what tells the two apart.
            for k, i in refs:
                cur.execute("""INSERT INTO agent_ledger_evidence (entry_id, source_kind, source_id) VALUES (%s,%s,%s)
                               ON CONFLICT DO NOTHING""", (eid, k, i))
                new_refs += cur.rowcount
            if new_refs:
                cur.execute("""UPDATE agent_ledger_entry SET repeat_count = repeat_count + 1,
                                   repeat_shown = repeat_shown + CASE WHEN last_shown_at IS NOT NULL THEN 1 ELSE 0 END,
                                   last_seen_at = now(), expires_at = now() + %s::interval,
                                   code_fingerprint = CASE WHEN %s <> '' THEN %s ELSE code_fingerprint END,
                                   trust = CASE WHEN %s = 'machine_verified' AND trust = 'agent_reported'
                                                THEN 'machine_verified' ELSE trust END
                               WHERE id = %s""", (ttl, fp, fp, trust, eid))
            created = False
        else:
            if live >= MAX_LIVE_PER_SCOPE or today >= MAX_NEW_PER_DAY:
                raise LedgerError("ledger.quota", "ledger quota reached for this project or today", 429)
            cur.execute("""INSERT INTO agent_ledger_entry (owner, scope_kind, scope_key, subject_id, outcome, approach_key,
                               approach, reason, trust, confidence, agent, run_id, code_fingerprint, expires_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now() + %s::interval) RETURNING id""",
                        (owner, scope_kind, scope, sid, outcome, akey, label, reason, trust,
                         confidence(trust, 1, 0), _flat(agent)[:64], _flat(run_id)[:128], fp, ttl))
            eid = cur.fetchone()[0]
            created = True
            for k, i in refs:
                cur.execute("""INSERT INTO agent_ledger_evidence (entry_id, source_kind, source_id) VALUES (%s,%s,%s)
                               ON CONFLICT DO NOTHING""", (eid, k, i))
                new_refs += cur.rowcount
        if created and outcome in ("worked", "failed"):
            opposite = "failed" if outcome == "worked" else "worked"
            cur.execute("""SELECT id, code_fingerprint FROM agent_ledger_entry
                           WHERE subject_id = %s AND approach_key = %s AND outcome = %s AND withdrawn_at IS NULL
                             AND owner = %s AND scope_kind = %s AND scope_key = %s FOR UPDATE""",
                        (sid, akey, opposite, owner, scope_kind, scope))
            for oid, ofp in cur.fetchall():
                if outcome == "worked" and fp and ofp and fp != ofp:
                    # the failure was at older code: it is fixed, not contradicted
                    cur.execute("""UPDATE agent_ledger_entry SET withdrawn_at = now(),
                                   withdrawn_reason = 'worked later at a newer code fingerprint' WHERE id = %s""", (oid,))
                else:
                    cur.execute("UPDATE agent_ledger_entry SET contradictions = contradictions + 1 WHERE id = %s", (oid,))
                    cur.execute("UPDATE agent_ledger_entry SET contradictions = contradictions + 1 WHERE id = %s", (eid,))
                    _recompute(cur, oid)
        conf = _recompute(cur, eid)
        cur.execute("""SELECT repeat_count, (SELECT count(*) FROM agent_ledger_evidence WHERE entry_id = %s)
                       FROM agent_ledger_entry WHERE id = %s""", (eid, eid))
        rc, support = cur.fetchone()
    return {"id": eid, "created": created, "repeat_count": int(rc), "support": int(support), "confidence": conf,
            "trust": trust, "approach_key": akey, "counted": bool(created or new_refs)}


def _public(r: Sequence[Any], current_fp: str = "") -> Dict[str, Any]:
    (eid, skind, skey, outcome, approach, reason, trust, conf, rc, rshown, contra, seen, fp, support, latest_fp) = r
    current_fp = current_fp or latest_fp or ""
    return {"id": int(eid), "subject": f"{skind}:{skey}", "outcome": outcome, "approach": approach, "reason": reason,
            "trust": trust, "confidence": float(conf), "times": int(rc), "repeated_after_warning": int(rshown),
            "contradicted": int(contra) > 0, "support": int(support),
            "last_seen": seen.date().isoformat() if hasattr(seen, "date") else str(seen)[:10],
            "stale": bool(current_fp and fp and fp != current_fp)}


_COLS = """e.id, s.kind, s.key, e.outcome, e.approach, e.reason, e.trust, e.confidence, e.repeat_count, e.repeat_shown,
           e.contradictions, e.last_seen_at, e.code_fingerprint,
           (SELECT count(*) FROM agent_ledger_evidence v WHERE v.entry_id = e.id),
           (SELECT l.code_fingerprint FROM agent_ledger_entry l
             WHERE l.subject_id = e.subject_id AND l.code_fingerprint <> '' AND l.withdrawn_at IS NULL
             ORDER BY l.last_seen_at DESC, l.id DESC LIMIT 1)"""
_LIVE = "e.withdrawn_at IS NULL AND e.expires_at > now()"


def preflight(conn, *, owner: str, scope_kind: str = "project", scope: str, subject: str,
              limit: int = 8, fingerprint: str = "", mark_shown: bool = True) -> Dict[str, Any]:
    """What has already been tried on `subject` (and, for a file, on its parent directories) in this scope.

    The scope filter is in the WHERE of the statement, before the ordering and the LIMIT. Order: failed first,
    then partial, then worked; then trust, confidence, recency. Entries shown are stamped (`last_shown_at`) so a
    later repeat of a failure is counted as "failed again after the warning"."""
    scope = scope_key(scope)
    kind, key = normalise_subject(subject)
    chain = subject_chain(kind, key)
    limit = max(1, min(int(limit or 8), 20))
    with conn, conn.cursor() as cur:
        cur.execute(f"""SELECT {_COLS} FROM agent_ledger_entry e JOIN agent_ledger_subject s ON s.id = e.subject_id
                        WHERE e.owner = %s AND e.scope_kind = %s AND e.scope_key = %s AND {_LIVE}
                          AND (s.kind || ':' || s.key) = ANY(%s)
                        ORDER BY CASE e.outcome WHEN 'failed' THEN 0 WHEN 'partial' THEN 1 ELSE 2 END,
                                 CASE e.trust WHEN 'person_confirmed' THEN 0 WHEN 'machine_verified' THEN 1 ELSE 2 END,
                                 e.confidence DESC, e.last_seen_at DESC, e.id
                        LIMIT %s""", (owner, scope_kind, scope, chain, limit))
        rows = [_public(r, _flat(fingerprint)[:64]) for r in cur.fetchall()]
        if mark_shown and rows:
            cur.execute("""UPDATE agent_ledger_entry SET last_shown_at = now()
                           WHERE id = ANY(%s) AND owner = %s AND scope_kind = %s AND scope_key = %s""",
                        ([r["id"] for r in rows], owner, scope_kind, scope))
    return {"subject": f"{kind}:{key}", "entries": rows,
            "failed": [r for r in rows if r["outcome"] == "failed"],
            "worked": [r for r in rows if r["outcome"] == "worked"],
            "partial": [r for r in rows if r["outcome"] == "partial"]}


def search(conn, *, owner: str, scope_kind: str = "project", scope: str, query: str, limit: int = 8) -> List[Dict[str, Any]]:
    scope = scope_key(scope)
    q = _flat(query)[:200]
    if not q:
        return []
    limit = max(1, min(int(limit or 8), 20))
    with conn, conn.cursor() as cur:
        cur.execute(f"""SELECT {_COLS} FROM agent_ledger_entry e JOIN agent_ledger_subject s ON s.id = e.subject_id
                        WHERE e.owner = %s AND e.scope_kind = %s AND e.scope_key = %s AND {_LIVE}
                          AND e.fts @@ plainto_tsquery('simple', %s)
                        ORDER BY ts_rank(e.fts, plainto_tsquery('simple', %s)) DESC, e.confidence DESC, e.id
                        LIMIT %s""", (owner, scope_kind, scope, q, q, limit))
        return [_public(r) for r in cur.fetchall()]


def feedback(conn, *, owner: str, scope_kind: str = "project", scope: str, entry_id: int, helped: bool,
             agent: str = "") -> Dict[str, Any]:
    """An agent says whether a shown entry helped. Contradicted by use twice -> withdrawn. The entry must
    belong to the caller's owner and scope: anything else is simply "not found"."""
    scope = scope_key(scope)
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT id FROM agent_ledger_entry WHERE id = %s AND owner = %s AND scope_kind = %s
                       AND scope_key = %s AND withdrawn_at IS NULL FOR UPDATE""", (int(entry_id), owner, scope_kind, scope))
        if not cur.fetchone():
            raise LedgerError("ledger.not_found", "no such entry in this project", 404)
        cur.execute("INSERT INTO agent_ledger_use (entry_id, owner, agent, helped) VALUES (%s,%s,%s,%s)",
                    (int(entry_id), owner, _flat(agent)[:64], bool(helped)))
        withdrawn = False
        if not helped:
            cur.execute("UPDATE agent_ledger_entry SET contradictions = contradictions + 1 WHERE id = %s", (int(entry_id),))
            cur.execute("SELECT count(*) FROM agent_ledger_use WHERE entry_id = %s AND NOT helped", (int(entry_id),))
            if int(cur.fetchone()[0]) >= 2:
                cur.execute("""UPDATE agent_ledger_entry SET withdrawn_at = now(),
                               withdrawn_reason = 'contradicted by use twice' WHERE id = %s""", (int(entry_id),))
                withdrawn = True
            else:
                _recompute(cur, int(entry_id))
    return {"entry": int(entry_id), "recorded": True, "withdrawn": withdrawn}


def stats(conn, *, owner: str, scope_kind: str = "project", scope: str) -> Dict[str, Any]:
    """The value counter: how many failures were repeated, and how many of those AFTER a preflight showed them."""
    scope = scope_key(scope)
    with conn, conn.cursor() as cur:
        cur.execute(f"""SELECT count(*), count(*) FILTER (WHERE outcome = 'failed'),
                               COALESCE(sum(repeat_count - 1) FILTER (WHERE outcome = 'failed'), 0),
                               COALESCE(sum(repeat_shown) FILTER (WHERE outcome = 'failed'), 0)
                        FROM agent_ledger_entry e WHERE e.owner = %s AND e.scope_kind = %s AND e.scope_key = %s AND {_LIVE}""",
                    (owner, scope_kind, scope))
        total, failed, repeats, shown = (int(x or 0) for x in cur.fetchone())
    return {"entries": total, "failed_entries": failed, "same_failure_again": repeats,
            "same_failure_again_after_warning": shown}


def render(pre: Dict[str, Any], max_chars: int = PREFLIGHT_CHARS) -> str:
    """A short plain-text block (NOT fenced: the caller fences it as untrusted data) with a hard cap."""
    if not pre["entries"]:
        return f"No recorded attempts for {pre['subject']}."
    lines = [f"Recorded attempts for {pre['subject']} (reported by agents, check before trusting):"]
    for title, key in (("Already failed", "failed"), ("Partly worked", "partial"), ("Worked", "worked")):
        for e in pre[key]:
            flags = []
            if e["times"] > 1:
                flags.append(f"{e['times']} times")
            if e["stale"]:
                flags.append("code changed since")
            if e["contradicted"]:
                flags.append("contradicted")
            tail = f" ({', '.join(flags)})" if flags else ""
            why = f" - {e['reason']}" if e["reason"] else ""
            lines.append(f"[{title}] #{e['id']} {e['approach']}{why}{tail} [{e['trust']}, {e['confidence']:.1f}, {e['last_seen']}]")
    out, size = [], 0
    for ln in lines:
        if size + len(ln) + 1 > max_chars:
            out.append("... (more entries omitted)")
            break
        out.append(ln)
        size += len(ln) + 1
    return "\n".join(out)


# ── a person's view: list, confirm, correct, archive ─────────────────────────────────────────────────────────────
# The ledger is written by agents; this is where a PERSON reads it and has the last word. The routes that call these
# refuse a service credential (an agent can never "approve" its own entry), and every statement filters on owner and
# scope in SQL like the rest.

def list_projects(conn, *, owner: str, scope_kind: str = "project") -> List[Dict[str, Any]]:
    """The projects this owner has live entries in: counts of entries, failures and repeated failures."""
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT scope_key, count(*), count(*) FILTER (WHERE outcome = 'failed'),
                              COALESCE(sum(repeat_count - 1) FILTER (WHERE outcome = 'failed'), 0)
                       FROM agent_ledger_entry e WHERE e.owner = %s AND e.scope_kind = %s AND """ + _LIVE + """
                       GROUP BY scope_key ORDER BY max(last_seen_at) DESC LIMIT 200""", (owner, scope_kind))
        return [{"project": k, "entries": int(n), "failed": int(f), "same_failure_again": int(r)} for k, n, f, r in cur.fetchall()]


def list_entries(conn, *, owner: str, scope_kind: str = "project", scope: str, outcome: str = "",
                 include_inactive: bool = False, limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """The entries of a project with everything a person needs to judge them: proofs, expiry, repeats, trust. Failed
    first, then partial, then worked; the newest first inside each. `include_inactive` adds withdrawn and expired ones."""
    scope = scope_key(scope)
    if outcome and outcome not in OUTCOMES:
        raise LedgerError("ledger.bad_request", "outcome: worked, failed or partial")
    limit, offset = max(1, min(int(limit or 50), 100)), max(0, int(offset or 0))
    live = "TRUE" if include_inactive else _LIVE
    with conn, conn.cursor() as cur:
        cur.execute(f"""SELECT {_COLS}, e.expires_at, e.withdrawn_at IS NOT NULL, e.expires_at <= now(), e.withdrawn_reason, e.agent,
                               COALESCE((SELECT array_agg(v.source_kind || ':' || v.source_id ORDER BY v.added_at)
                                         FROM agent_ledger_evidence v WHERE v.entry_id = e.id), '{{}}')
                        FROM agent_ledger_entry e JOIN agent_ledger_subject s ON s.id = e.subject_id
                        WHERE e.owner = %s AND e.scope_kind = %s AND e.scope_key = %s AND {live}
                          AND (%s = '' OR e.outcome = %s)
                        ORDER BY CASE e.outcome WHEN 'failed' THEN 0 WHEN 'partial' THEN 1 ELSE 2 END,
                                 e.last_seen_at DESC, e.id DESC
                        LIMIT %s OFFSET %s""", (owner, scope_kind, scope, outcome, outcome, limit + 1, offset))
        rows = cur.fetchall()
    more = len(rows) > limit
    out = []
    for r in rows[:limit]:
        base = _public(r[:15])
        expires, archived, expired, why, agent, evidence = r[15:21]
        out.append({**base, "expires": expires.date().isoformat() if hasattr(expires, "date") else str(expires)[:10],
                    "status": "archived" if archived else ("expired" if expired else "live"),
                    "withdrawn_reason": why or "", "agent": agent or "", "evidence": list(evidence or [])})
    return {"entries": out, "more": more}


def review(conn, *, owner: str, scope_kind: str = "project", scope: str, entry_id: int, action: str,
           outcome: str = "", reason: str = "", approach: str = "") -> Dict[str, Any]:
    """A person's decision on one entry: `confirm` (it is right: trust `person_confirmed`), `correct` (change the
    outcome, the reason or the wording: also confirms it), `archive` (withdraw it). Another owner's or project's entry is
    "not found"."""
    scope = scope_key(scope)
    if action not in ("confirm", "correct", "archive"):
        raise LedgerError("ledger.bad_request", "action: confirm, correct or archive")
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT id, subject_id, approach_key, outcome, reason, approach FROM agent_ledger_entry
                       WHERE id = %s AND owner = %s AND scope_kind = %s AND scope_key = %s AND withdrawn_at IS NULL
                       FOR UPDATE""", (int(entry_id), owner, scope_kind, scope))
        row = cur.fetchone()
        if not row:
            raise LedgerError("ledger.not_found", "no such entry in this project", 404)
        eid, sid, akey, cur_outcome, cur_reason, cur_approach = row
        if action == "archive":
            cur.execute("""UPDATE agent_ledger_entry SET withdrawn_at = now(), withdrawn_reason = 'archived by a person'
                           WHERE id = %s""", (eid,))
            return {"entry": int(eid), "status": "archived"}
        new_outcome = outcome or cur_outcome
        new_reason = _flat(reason)[:MAX_REASON] if action == "correct" and reason != "" else cur_reason
        new_approach = _flat(approach)[:MAX_APPROACH] if action == "correct" and approach else cur_approach
        if new_outcome not in OUTCOMES:
            raise LedgerError("ledger.bad_request", "outcome: worked, failed or partial")
        if new_outcome == "failed" and not new_reason:
            raise LedgerError("ledger.reason_required", "a failed attempt needs a short reason")
        if new_outcome != cur_outcome:
            cur.execute("""SELECT 1 FROM agent_ledger_entry WHERE subject_id = %s AND approach_key = %s AND outcome = %s
                           AND withdrawn_at IS NULL AND id <> %s""", (sid, akey, new_outcome, eid))
            if cur.fetchone():
                raise LedgerError("ledger.conflict", "the same attempt is already recorded with that outcome", 409)
        cur.execute("""UPDATE agent_ledger_entry SET trust = 'person_confirmed', outcome = %s, reason = %s, approach = %s,
                              contradictions = 0, last_seen_at = now(), expires_at = now() + %s::interval
                       WHERE id = %s""", (new_outcome, new_reason, new_approach, f"{TTL_DAYS[new_outcome]} days", eid))
        conf = _recompute(cur, eid)
    return {"entry": int(eid), "status": "confirmed", "outcome": new_outcome, "confidence": conf}
