# SPDX-License-Identifier: MPL-2.0
"""Nightly insights (/v1/insights)."""

import os
import spaces as _spaces_api
from brain_core.auth.deps import require_scope as require_scope_dep
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Optional
from .store import get_pg_conn
from .identity import _actor, clamp_in_request, merge_scopes, require_known_user
from .overview import _SUPPORT_CACHE, _cached

router = APIRouter()

# ── Brain insights ───────────────────────────────────────────────────────────
# The home card that the refactoring plan (§8.1) advised NOT to
# build, and the reason for the advice still holds: «a false-positive "contradiction"
# shown on the home every morning erodes trust in the whole
# product more than the card is worth». What follows is that advice taken
# seriously instead of ignored, and it shows in three points:
#
#   1. OFF BY DEFAULT. `BRAIN_INSIGHTS_ENABLED=0` is the factory value.
#      Whoever upgrades without asking sees nothing new appear:
#      the route answers 200 with an empty list and `status: "disabled"`, and the
#      home card shows the empty state it already showed. A 404 or a 503
#      would have been wrong: the route exists and works, it is the feature
#      that is off, and the interface must be able to tell the two apart without
#      reading the text of an error.
#   2. NO EVIDENCE, NO INSIGHT. Each insight carries its `evidence_ids` and
#      this route resolves them at read time, not only at generation: if a
#      memory has been deleted in the meantime, the insight disappears instead of
#      staying on the home citing something that no longer exists. It is the only way
#      the viewer can verify a flag, so it is a requirement and not
#      a refinement.
#   3. «IGNORA» (IGNORE) MUST LAST. See migration 0004 and
#      `brain_core.facts.insights`: the id is derived from the content, the dismissal
#      survives regeneration of the row.
#
# What this route does NOT do: it generates nothing. Generation is a
# nightly job (`scripts/insights.py`), outside the request path — a
# local LLM in front of a home card would have put eight seconds of
# reasoning between the user and their day.
INSIGHTS_ENABLED = (os.getenv("BRAIN_INSIGHTS_ENABLED") or "0").strip().lower() \
                   not in ("", "0", "false", "no", "off")

def _ensure_insights_tables():
    """The two tables of §4.3, with the same `CREATE TABLE IF NOT EXISTS`
    at startup that `_ensure_users_tables` and `_ensure_projects_table` use.

    Duplicates migration `0004_brain_insights.sql`, and it is deliberate as long as the
    project is in the state that `packages/brain_core/db/README.md` describes at
    the end: the `_ensure_*` have not yet been removed, `migrate.py` does not yet run
    at container startup, and the two say the same thing. Whoever removes the
    `_ensure_*` will remove this too.
    """
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS brain_insights (
                    id             TEXT PRIMARY KEY,
                    user_id        TEXT NOT NULL,
                    type           TEXT NOT NULL,
                    insight_key    TEXT NOT NULL,
                    text           TEXT NOT NULL,
                    action_kind    TEXT,
                    action_payload JSONB NOT NULL DEFAULT '{}',
                    evidence_ids   TEXT[] NOT NULL DEFAULT '{}',
                    generated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
                    model          TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS brain_insights_user_key
                    ON brain_insights (user_id, insight_key);
                CREATE INDEX IF NOT EXISTS brain_insights_user_generated
                    ON brain_insights (user_id, generated_at DESC);
                CREATE TABLE IF NOT EXISTS insight_dismissals (
                    insight_id TEXT NOT NULL,
                    user_id    TEXT NOT NULL,
                    at         TIMESTAMPTZ NOT NULL DEFAULT now(),
                    reason     TEXT,
                    PRIMARY KEY (insight_id, user_id));
            """)
    finally:
        conn.close()

@router.get("/v1/insights")
def list_insights(user_id: str = "", limit: int = 5,
                  act = Depends(require_scope_dep())):
    """The live insights for this user, evidence resolved, dismissals excluded.

    `status` always says what state the feature is in — `disabled`, `empty` or
    `ok` — and the list is empty in the first two cases. An empty list and a
    disabled feature are not the same thing for whoever looks at the home («I have nothing
    to report» versus «I am not looking»), and distinguishing them in the payload
    spares the interface from having to guess.
    """
    # SPEC §60: in a work space the insights are the space's (its scope), shown
    # to each member whose projects cover ALL their evidence (a project-scoped
    # member sees only those), and dismissed per person.
    user = require_known_user(user_id, project_filtered=True)
    act = _actor()
    viewer = act.user_id if act.space is not None else user
    scopes = [user] if act.space is not None else clamp_in_request(merge_scopes(user))
    pfilter = act.space if act.space is not None and act.space.project_filter is not None else None
    limit = max(1, min(limit, 20))
    if not INSIGHTS_ENABLED:
        return {"user_id": user, "status": "disabled", "insights": [],
                "generated_at": None}

    def _produce():
        _ensure_insights_tables()
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                # The dismissal filtered is that of WHOEVER IS LOOKING (`user`), not
                # that of the scope's owner: on `family` two people
                # see the same flag and each dismisses it for themselves.
                cur.execute("""SELECT i.id, i.user_id, i.type, i.insight_key, i.text,
                                      i.action_kind, i.action_payload, i.evidence_ids,
                                      i.generated_at, i.model
                                 FROM brain_insights i
                                WHERE i.user_id = ANY(%s)
                                  AND NOT EXISTS (SELECT 1 FROM insight_dismissals d
                                                   WHERE d.insight_id = i.id
                                                     AND d.user_id = %s)
                                ORDER BY i.generated_at DESC
                                LIMIT %s""", (scopes, viewer, limit * 4))
                rows = cur.fetchall()
                if not rows:
                    return {"user_id": user, "status": "empty", "insights": [],
                            "generated_at": None}
                # The evidence, resolved in one go against the memories visible
                # to this user. An insight whose memories have been
                # deleted — or belong to a scope this user does not
                # read — is not shown: it would be a flag the viewer
                # can neither check nor refute.
                wanted = sorted({e for r in rows for e in (r[7] or [])})
                alive = set()
                if wanted and pfilter is None:
                    cur.execute("SELECT id::text FROM mem0_memories "
                                "WHERE id::text = ANY(%s) AND payload->>'user_id' = ANY(%s)",
                                (wanted, scopes))
                    alive = {r[0] for r in cur.fetchall()}
                elif wanted:
                    # a project-scoped member: only evidence tagged with one of
                    # their projects is «alive» for them (spaces.project_visible)
                    cur.execute("SELECT id::text, payload->>'project', "
                                "payload->'metadata'->>'project' FROM mem0_memories "
                                "WHERE id::text = ANY(%s) AND payload->>'user_id' = ANY(%s)",
                                (wanted, scopes))
                    alive = {r[0] for r in cur.fetchall()
                             if _spaces_api.sp.project_visible(
                                 {"project": r[1], "metadata": {"project": r[2]}}, pfilter)}
        finally:
            conn.close()

        out, dropped = [], 0
        for r in rows:
            ev = list(r[7] or [])
            if not ev or not all(e in alive for e in ev):
                dropped += 1
                continue
            out.append({"id": r[0], "user_id": r[1], "type": r[2], "key": r[3],
                        "text": r[4],
                        "action": {"kind": r[5], "payload": r[6] or {}} if r[5] else None,
                        "evidence_ids": ev,
                        "generated_at": r[8].isoformat() if r[8] else None,
                        "model": r[9]})
            if len(out) >= limit:
                break
        return {"user_id": user, "status": "ok" if out else "empty",
                "insights": out,
                # Honest and not decorative: it tells whoever reads the logs that the
                # generator produced something that no longer holds up.
                "unresolved": dropped,
                "generated_at": out[0]["generated_at"] if out else None}

    pkey = ",".join(sorted(pfilter.project_slugs or ())) if pfilter is not None else "*"
    return _cached(f"insights:{user}:{viewer}:{pkey}:{limit}", 60.0, _produce)

class InsightDismissRequest(BaseModel):
    user_id: str = Field(default="", max_length=80)
    reason: Optional[str] = Field(default=None, max_length=200)

@router.post("/v1/insights/{insight_id}/dismiss")
def dismiss_insight(insight_id: str, req: InsightDismissRequest,
                    act = Depends(require_scope_dep())):
    """«Ignora» (Ignore): hides a flag for this user, forever.

    Idempotent (`ON CONFLICT DO NOTHING`): pressing twice is not an error,
    and the date of the first «Ignora» is the one that counts.
    """
    user = require_known_user(req.user_id, project_filtered=True)
    act = _actor()
    viewer = act.user_id if act.space is not None else user      # SPEC §60: per person
    scopes = [user] if act.space is not None else clamp_in_request(merge_scopes(user))
    if not INSIGHTS_ENABLED:
        raise HTTPException(409, "insights are disabled on this deployment",
                            headers={"X-Error-Code": "insight.disabled"})
    _ensure_insights_tables()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            # It exists AND falls in a scope this user reads: without the
            # second check an id would be enough to dismiss anyone else's insight.
            # Same rule as the UPDATE in /v1/memories/fact-key.
            cur.execute("SELECT 1 FROM brain_insights WHERE id=%s AND user_id = ANY(%s)",
                        (insight_id, scopes))
            if not cur.fetchone():
                raise HTTPException(404, "insight not found for this user",
                                    headers={"X-Error-Code": "insight.not_found"})
            cur.execute("INSERT INTO insight_dismissals (insight_id, user_id, reason) "
                        "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        (insight_id, viewer, (req.reason or "")[:200] or None))
    finally:
        conn.close()
    # The home re-reads right after the click: without this it would see for a minute
    # the previous list, i.e. the insight just dismissed still in place.
    for k in [k for k in _SUPPORT_CACHE if k.startswith(f"insights:{user}:{viewer}:")]:
        _SUPPORT_CACHE.pop(k, None)
    return {"status": "dismissed", "insight_id": insight_id, "user_id": user}
