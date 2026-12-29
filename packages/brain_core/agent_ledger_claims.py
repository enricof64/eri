# SPDX-License-Identifier: MPL-2.0
"""Agent ledger: advisory claims for parallel agents (migration 0048).

An agent declares "I am working on <subject>" with a lease (default 15 minutes, at most 60). A second agent that
claims something that overlaps is TOLD who has it and since when, and goes on: a claim is information, never a lock
and never a refusal. Everything is decided here by code:

* OVERLAP. The same subject, or a file and a directory that contains it (either way round). Two different files of one
  directory do not overlap; nor do different projects, owners or kinds of subject.
* HOLDER. (agent, run_id). The same holder claiming the same subject again RENEWS its claim (a heartbeat); a different
  holder gets its own claim and the list of the overlapping ones.
* LEASE. A claim is live while `released_at IS NULL AND expires_at > now()`; nothing needs to clean up after a crashed
  agent, the lease just runs out. Released claims and expired ones are never reported.
* SCOPE. Every statement filters (owner, scope_kind, scope_key) in the WHERE, like the entries.
* QUOTA. At most 50 live claims per project.
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence

from .agent_ledger import LedgerError, _flat, normalise_subject, scope_key

DEFAULT_MINUTES = 15
MAX_MINUTES = 60
MAX_LIVE = 50
MAX_NOTE = 120


def _like_prefix(key: str) -> str:
    return key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"


def _public(r: Sequence[Any]) -> Dict[str, Any]:
    cid, kind, key, agent, run_id, note, created, secs = r
    return {"id": int(cid), "subject": f"{kind}:{key}", "agent": agent, "run_id": run_id, "note": note,
            "since": created.isoformat(timespec="seconds") if hasattr(created, "isoformat") else str(created),
            "expires_in_s": max(0, int(secs))}


_COLS = "id, subject_kind, subject_key, agent, run_id, note, created_at, EXTRACT(EPOCH FROM (expires_at - now()))"
_LIVE = "released_at IS NULL AND expires_at > now()"


def _overlapping(cur, owner: str, scope_kind: str, scope: str, kind: str, key: str) -> List[Dict[str, Any]]:
    """Live claims whose subject overlaps (kind, key), newest first."""
    if kind == "file":
        parents = ["/".join(key.split("/")[:i]) for i in range(1, len(key.split("/")))]
        cur.execute(f"""SELECT {_COLS} FROM agent_ledger_claim
                        WHERE owner = %s AND scope_kind = %s AND scope_key = %s AND {_LIVE} AND subject_kind = 'file'
                          AND (subject_key = %s OR subject_key = ANY(%s) OR subject_key LIKE %s ESCAPE '\\')
                        ORDER BY created_at DESC, id DESC""",
                    (owner, scope_kind, scope, key, parents, _like_prefix(key)))
    else:
        cur.execute(f"""SELECT {_COLS} FROM agent_ledger_claim
                        WHERE owner = %s AND scope_kind = %s AND scope_key = %s AND {_LIVE}
                          AND subject_kind = %s AND subject_key = %s ORDER BY created_at DESC, id DESC""",
                    (owner, scope_kind, scope, kind, key))
    return [_public(r) for r in cur.fetchall()]


def claim(conn, *, owner: str, scope_kind: str = "project", scope: str, subject: str, agent: str = "",
          run_id: str = "", note: str = "", minutes: int = DEFAULT_MINUTES) -> Dict[str, Any]:
    """Declare (or renew) a claim. Returns {id, renewed, expires_in_s, overlaps: [claims of OTHER holders]}."""
    scope = scope_key(scope)
    kind, key = normalise_subject(subject)
    agent, run_id, note = _flat(agent)[:64], _flat(run_id)[:128], _flat(note)[:MAX_NOTE]
    mins = max(1, min(int(minutes or DEFAULT_MINUTES), MAX_MINUTES))
    with conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ledger-claim:{owner}:{scope_kind}:{scope}",))
        others = [c for c in _overlapping(cur, owner, scope_kind, scope, kind, key)
                  if not (c["subject"] == f"{kind}:{key}" and c["agent"] == agent and c["run_id"] == run_id)]
        cur.execute(f"""UPDATE agent_ledger_claim SET renewed_at = now(), expires_at = now() + %s * interval '1 minute',
                               note = CASE WHEN %s <> '' THEN %s ELSE note END
                        WHERE owner = %s AND scope_kind = %s AND scope_key = %s AND {_LIVE}
                          AND subject_kind = %s AND subject_key = %s AND agent = %s AND run_id = %s
                        RETURNING id, EXTRACT(EPOCH FROM (expires_at - now()))""",
                    (mins, note, note, owner, scope_kind, scope, kind, key, agent, run_id))
        row = cur.fetchone()
        renewed = bool(row)
        if not row:
            cur.execute(f"SELECT count(*) FROM agent_ledger_claim WHERE owner = %s AND scope_kind = %s AND scope_key = %s AND {_LIVE}",
                        (owner, scope_kind, scope))
            if int(cur.fetchone()[0]) >= MAX_LIVE:
                raise LedgerError("ledger.quota", "too many live claims on this project", 429)
            cur.execute("""INSERT INTO agent_ledger_claim (owner, scope_kind, scope_key, subject_kind, subject_key, agent, run_id,
                                                           note, expires_at)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s, now() + %s * interval '1 minute')
                           RETURNING id, EXTRACT(EPOCH FROM (expires_at - now()))""",
                        (owner, scope_kind, scope, kind, key, agent, run_id, note, mins))
            row = cur.fetchone()
    return {"id": int(row[0]), "renewed": renewed, "expires_in_s": int(row[1]), "subject": f"{kind}:{key}",
            "overlaps": others, "conflict": bool(others)}


def release(conn, *, owner: str, scope_kind: str = "project", scope: str, claim_id: int) -> Dict[str, Any]:
    """End a claim early. Another owner's or project's claim is simply "not found"."""
    scope = scope_key(scope)
    with conn, conn.cursor() as cur:
        cur.execute("""UPDATE agent_ledger_claim SET released_at = now()
                       WHERE id = %s AND owner = %s AND scope_kind = %s AND scope_key = %s AND released_at IS NULL
                       RETURNING id""", (int(claim_id), owner, scope_kind, scope))
        if not cur.fetchone():
            raise LedgerError("ledger.not_found", "no such live claim in this project", 404)
    return {"released": int(claim_id)}


def live(conn, *, owner: str, scope_kind: str = "project", scope: str, subject: str = "") -> List[Dict[str, Any]]:
    """The live claims of the project, or only those that overlap `subject`."""
    scope = scope_key(scope)
    with conn, conn.cursor() as cur:
        if subject.strip():
            kind, key = normalise_subject(subject)
            return _overlapping(cur, owner, scope_kind, scope, kind, key)
        cur.execute(f"""SELECT {_COLS} FROM agent_ledger_claim
                        WHERE owner = %s AND scope_kind = %s AND scope_key = %s AND {_LIVE}
                        ORDER BY created_at DESC, id DESC LIMIT 100""", (owner, scope_kind, scope))
        return [_public(r) for r in cur.fetchall()]


def render(claims: List[Dict[str, Any]], max_chars: int = 800) -> str:
    """Plain text (the caller fences it as untrusted data). Advisory wording: it informs, it does not forbid."""
    if not claims:
        return "No one else has claimed this."
    lines = ["Other agents are working on something that overlaps (advisory, you may still go on):"]
    for c in claims:
        who = c["agent"] or "an agent"
        note = f" - {c['note']}" if c["note"] else ""
        lines.append(f"[claimed] #{c['id']} {c['subject']} by {who}, since {c['since']}, "
                     f"about {max(1, c['expires_in_s'] // 60)} min left{note}")
    out, size = [], 0
    for ln in lines:
        if size + len(ln) + 1 > max_chars:
            out.append("... (more claims omitted)")
            break
        out.append(ln)
        size += len(ln) + 1
    return "\n".join(out)
