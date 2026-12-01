# SPDX-License-Identifier: AGPL-3.0-only
"""Per-project LLM budget tracking and enforcement (SPEC §106.3).

Tracks token and cost usage per project from three sources:
- code: ERI Code sessions (cumulative deltas per session)
- routine: scheduled routine runs
- schedule: scheduled task templates
- maps: code-map runs of the project (SPEC §181.16), local and cloud

Local models: tokens only, no cost.
Paid models: tokens + cost from the provider's registry (via paid_models).
Seconds: measured only when a source provides them (seconds per model in
code sessions).

Alerts notify when usage crosses threshold percentages or hard limits;
notifications send once per level per month.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import notify, paid_models, spaces, work_hub
from .auth import Principal, require_principal
from .errors import ApiError
from .work_hub import _in_space, _project

log = logging.getLogger("brain-assist.work_budget")


# ── configuration ────────────────────────────────────────────────────────────


def _store_path() -> str:
    explicit = os.getenv("WORK_BUDGET_STORE", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///") :]
    return os.path.join(os.path.dirname(hist) or ".", "work_budget.sqlite")


_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS project_usage (
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, space_id TEXT NOT NULL,
      project_id TEXT NOT NULL, source TEXT NOT NULL, ref TEXT, model TEXT, paid INTEGER NOT NULL,
      input INTEGER NOT NULL, output INTEGER NOT NULL, amount REAL NOT NULL, currency TEXT,
      seconds REAL NOT NULL DEFAULT 0, person TEXT)""",
    "CREATE INDEX IF NOT EXISTS project_usage_key ON project_usage(space_id, project_id, ts)",
    """CREATE TABLE IF NOT EXISTS usage_marks (
      ref TEXT NOT NULL, model TEXT NOT NULL, input INTEGER NOT NULL, output INTEGER NOT NULL,
      PRIMARY KEY(ref, model))""",
    """CREATE TABLE IF NOT EXISTS project_budget (
      space_id TEXT NOT NULL, project_id TEXT NOT NULL, monthly_tokens INTEGER, monthly_amount REAL,
      currency TEXT NOT NULL DEFAULT 'USD', alert_pct INTEGER NOT NULL DEFAULT 80,
      hard_stop INTEGER NOT NULL DEFAULT 0, override_month TEXT, alerted TEXT, updated_by TEXT,
      updated REAL NOT NULL, PRIMARY KEY(space_id, project_id))""",
)


def _db() -> sqlite3.Connection:
    path = _store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    for s in _SCHEMA:
        c.execute(s)
    return c


# ── public API ───────────────────────────────────────────────────────────────


def record(space_id: str, project_id: str, source: str, ref: str, model: str,
           input_tokens: int, output_tokens: int, seconds: float = 0.0,
           person: Optional[str] = None, cache_read: int = 0, cache_write: int = 0) -> None:
    """Record token/cost usage for a project.

    source: "code" | "routine" | "schedule" | "maps"
    ref: session/run id or similar
    model: model id (checked against paid_models.model())
    input/output tokens: non-negative
    seconds: elapsed time (not attributed per model; default 0)
    person: who triggered this (optional)

    Never raises; logs on failure. After recording, checks alert/over/paused
    thresholds and schedules async notifications.
    """
    try:
        m = paid_models.model(model)
        if m is None:
            amount = 0.0
            currency = "USD"
            paid = 0
        else:
            cost_obj = json.loads(m.get("cost") or "{}") or {}
            amount = paid_models.cost_of(cost_obj, input_tokens, output_tokens, cache_read, cache_write)
            currency = cost_obj.get("currency") or m.get("currency") or "USD"
            paid = 1

        c = _db()
        try:
            with c:
                c.execute(
                    "INSERT INTO project_usage "
                    "(ts, space_id, project_id, source, ref, model, paid, input, output, amount, "
                    "currency, seconds, person) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (time.time(), space_id, project_id, source, ref, model, paid,
                     int(input_tokens), int(output_tokens), amount, currency, float(seconds),
                     person)
                )
            _notify_if_threshold(space_id, project_id, person)
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        log.exception("work_budget: record failed for %s/%s", space_id, project_id)


def record_code_run(r: Dict[str, Any], usage_by_model: Dict[str, Any],
                    elapsed_s: float = 0.0) -> None:
    """Record an ERI Code run of a work session as DELTAS of the runner's
    per-session cumulative counters (input + cache_read, output), kept in
    `usage_marks` per (session, model). Seconds are not split per model (0).
    Never raises."""
    space_id, project_id, session_id = r.get("space_id"), r.get("project_id"), r.get("id")
    if not (space_id and project_id and session_id and usage_by_model):
        return
    deltas = []
    try:
        c = _db()
        try:
            with c:
                for model, u in (usage_by_model or {}).items():
                    tin = int((u or {}).get("input") or 0) + int((u or {}).get("cache_read") or 0)
                    tout = int((u or {}).get("output") or 0)
                    row = c.execute("SELECT input, output FROM usage_marks WHERE ref=? AND model=?",
                                    (session_id, model)).fetchone()
                    d_in = max(0, tin - int(row["input"] or 0)) if row else tin
                    d_out = max(0, tout - int(row["output"] or 0)) if row else tout
                    if d_in or d_out:
                        deltas.append((model, d_in, d_out))
                    c.execute("INSERT INTO usage_marks (ref, model, input, output) VALUES (?,?,?,?) "
                              "ON CONFLICT(ref, model) DO UPDATE SET input=excluded.input, "
                              "output=excluded.output", (session_id, model, tin, tout))
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        log.exception("work_budget: record_code_run failed for %s/%s", space_id, project_id)
        return
    # recorded after the marks' transaction: record() opens its own connection
    for model, d_in, d_out in deltas:
        record(space_id, project_id, "code", session_id, model, d_in, d_out,
               person=r.get("driver") or r.get("author"))


def recorded(source: str, ref: str) -> bool:
    """A run (`ref`) of `source` is already recorded (any project): the
    idempotence of runs recorded when a client or the runner next looks."""
    try:
        c = _db()
        try:
            return c.execute("SELECT 1 FROM project_usage WHERE source=? AND ref=? LIMIT 1",
                             (source, ref)).fetchone() is not None
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        log.exception("work_budget: recorded check failed")
        return True                     # unknown: never record twice


def source_month(space_id: str, project_id: str, source: str) -> Dict[str, Any]:
    """This month's use of one source of a project: tokens (input + output),
    amount (paid models only), currency, LLM seconds and runs."""
    out: Dict[str, Any] = {"tokens": 0, "input": 0, "output": 0, "amount": 0.0, "currency": None,
                           "seconds": 0.0, "runs": 0}
    try:
        c = _db()
        try:
            rows = c.execute("SELECT input, output, amount, currency, seconds, ref FROM project_usage "
                             "WHERE space_id=? AND project_id=? AND source=? AND ts>=?",
                             (space_id, project_id, source, paid_models.month_start())).fetchall()
        finally:
            c.close()
    except Exception:  # noqa: BLE001
        log.exception("work_budget: source_month failed")
        return out
    refs = set()
    for u in rows:
        out["input"] += int(u["input"] or 0)
        out["output"] += int(u["output"] or 0)
        out["amount"] += float(u["amount"] or 0)
        out["seconds"] += float(u["seconds"] or 0)
        if float(u["amount"] or 0) > 0:
            out["currency"] = u["currency"] or "USD"
        refs.add(u["ref"])
    out["tokens"] = out["input"] + out["output"]
    out["amount"] = round(out["amount"], 6)
    out["seconds"] = round(out["seconds"], 1)
    out["runs"] = len(refs)
    return out


def over(space_id: str, project_id: str) -> Optional[str]:
    """`budget.project_paused` (hard stop holds) or `budget.project_over`
    (over a monthly limit) when the project has spent its budget, else None:
    a CLOUD code-map run is then refused and runs on the local model
    (SPEC §181.16)."""
    try:
        st = summary(space_id, project_id).get("state")
    except Exception:  # noqa: BLE001
        log.exception("work_budget: over check failed")
        return None
    return {"paused": "budget.project_paused", "over": "budget.project_over"}.get(str(st))


def blocked(space_id: str, project_id: str) -> Optional[str]:
    """A short Italian reason when the hard stop holds the project (over a
    limit, hard stop on, no override this month), else None."""
    try:
        v = summary(space_id, project_id)
    except Exception:  # noqa: BLE001
        log.exception("work_budget: blocked check failed")
        return None
    if v.get("state") != "paused":
        return None
    return "Budget mensile del progetto esaurito: nuove esecuzioni in pausa"


def ensure_runnable(space_id: str, project_id: str) -> None:
    """Raise 402 budget.project_paused when hard stop active and no override."""
    reason = blocked(space_id, project_id)
    if reason:
        raise ApiError(402, "budget.project_paused", reason)


def summary(space_id: str, project_id: str, can_manage: bool = False
            ) -> Dict[str, Any]:
    """BudgetView: full summary for a project."""
    try:
        c = _db()
        try:
            # Get budget config
            rows = c.execute(
                "SELECT * FROM project_budget WHERE space_id=? AND project_id=?",
                (space_id, project_id)
            ).fetchall()
            budget_row = rows[0] if rows else None
            monthly_tokens = budget_row["monthly_tokens"] if budget_row else None
            monthly_amount = budget_row["monthly_amount"] if budget_row else None
            alert_pct = (budget_row["alert_pct"] if budget_row else 80) or 80
            hard_stop = bool(budget_row["hard_stop"] if budget_row else False)
            override_month = budget_row["override_month"] if budget_row else None
            currency = budget_row["currency"] if budget_row else "USD"
            updated_by = budget_row["updated_by"] if budget_row else None

            month_ts = paid_models.month_start()
            month_str = _ts_to_month_str(month_ts)

            # Usage this month
            usage_rows = c.execute(
                "SELECT * FROM project_usage "
                "WHERE space_id=? AND project_id=? AND ts>=?",
                (space_id, project_id, month_ts)
            ).fetchall()

            # Aggregate
            total_input = 0
            total_output = 0
            total_amount = 0.0
            total_seconds = 0.0
            by_model: Dict[str, Any] = {}
            by_source: Dict[str, int] = {"code": 0, "routine": 0, "schedule": 0, "maps": 0}
            run_count = 0

            for u in usage_rows:
                inp = int(u["input"] or 0)
                out = int(u["output"] or 0)
                total_input += inp
                total_output += out
                amt = float(u["amount"] or 0)
                total_amount += amt
                total_seconds += float(u["seconds"] or 0)
                src = u["source"] or "code"
                by_source[src] = by_source.get(src, 0) + (inp + out)
                run_count += 1

                mdl = u["model"]
                if mdl not in by_model:
                    by_model[mdl] = {"model": mdl, "paid": bool(u["paid"]),
                                     "input": 0, "output": 0, "tokens": 0, "amount": 0.0, "seconds": 0.0}
                by_model[mdl]["input"] += inp
                by_model[mdl]["output"] += out
                by_model[mdl]["tokens"] += inp + out
                by_model[mdl]["amount"] += amt
                by_model[mdl]["seconds"] += float(u["seconds"] or 0)

            # State computation
            state = "ok"
            if monthly_tokens or monthly_amount:
                # Check over
                if (monthly_tokens and total_input + total_output >= monthly_tokens) or \
                   (monthly_amount and total_amount >= monthly_amount):
                    state = "over"
                    if hard_stop:
                        month_now = _current_month_str()
                        if override_month != month_now:
                            state = "paused"
                # Check alert
                elif alert_pct and alert_pct < 100:
                    if monthly_tokens:
                        pct = 100.0 * (total_input + total_output) / max(1, monthly_tokens)
                        if pct >= alert_pct:
                            state = "alert"
                    if state == "ok" and monthly_amount and monthly_amount > 0:
                        pct = 100.0 * total_amount / monthly_amount
                        if pct >= alert_pct:
                            state = "alert"

            return {
                "space_id": space_id,
                "project_id": project_id,
                "month": month_str,
                "usage": {
                    "input": total_input,
                    "output": total_output,
                    "tokens": total_input + total_output,
                    "amount": round(total_amount, 6),
                    "currency": currency if total_amount > 0 else None,
                    "seconds": round(total_seconds, 1),
                    "runs": run_count,
                },
                "by_model": list(by_model.values()),
                "by_source": by_source,
                "limits": {
                    "monthly_tokens": monthly_tokens,
                    "monthly_amount": monthly_amount,
                    "currency": currency,
                    "alert_pct": alert_pct,
                    "hard_stop": hard_stop,
                },
                "state": state,
                "override": override_month == _current_month_str(),
                "can_manage": can_manage,
                "attribution": {
                    "sources": ["code", "routine", "schedule", "maps"],
                    "complete": False,
                },
            }
        finally:
            c.close()
    except Exception as e:
        log.exception("work_budget: summary failed")
        return {"error": str(e), "space_id": space_id, "project_id": project_id}


def _current_month_str() -> str:
    """YYYY-MM format."""
    t = time.localtime()
    return f"{t.tm_year:04d}-{t.tm_mon:02d}"


def _ts_to_month_str(ts: float) -> str:
    """YYYY-MM format from timestamp."""
    t = time.localtime(ts)
    return f"{t.tm_year:04d}-{t.tm_mon:02d}"


def _notify_if_threshold(space_id: str, project_id: str, person: Optional[str] = None) -> None:
    """Check if we crossed an alert/over threshold and schedule notification."""
    try:
        c = _db()
        try:
            rows = c.execute(
                "SELECT hard_stop, alert_pct, monthly_tokens, monthly_amount, "
                "alerted, updated_by FROM project_budget "
                "WHERE space_id=? AND project_id=?",
                (space_id, project_id)
            ).fetchall()
            if not rows:
                return
            budget = dict(rows[0])
        finally:
            c.close()

        alert_pct = (budget["alert_pct"] or 80) or 80
        monthly_tokens = budget["monthly_tokens"]
        monthly_amount = budget["monthly_amount"]
        if not monthly_tokens and not monthly_amount:
            return  # No limits set

        # Recompute usage
        view = summary(space_id, project_id, can_manage=False)
        state = view.get("state")
        if state == "ok":
            return

        # Check if we already notified this month for this level
        month_now = _current_month_str()
        alerted = budget["alerted"] or ""
        level = "alert" if state == "alert" else "over"
        alert_key = f"{month_now}:{level}"
        if alert_key in alerted:
            return  # Already notified

        # Schedule async notification
        target = budget.get("updated_by") or person
        if not target:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(_notify_push(space_id, project_id, state, target, view))
        except RuntimeError:
            pass               # no running loop (a sync caller): no push

        # Mark as alerted
        try:
            c = _db()
            try:
                with c:
                    new_alerted = alerted + (", " if alerted else "") + alert_key
                    c.execute(
                        "UPDATE project_budget SET alerted=? WHERE space_id=? AND project_id=?",
                        (new_alerted, space_id, project_id)
                    )
            finally:
                c.close()
        except Exception:  # noqa: BLE001
            log.exception("work_budget: failed to update alerted status")

    except Exception:  # noqa: BLE001
        log.exception("work_budget: threshold check failed")


async def _notify_push(space_id: str, project_id: str, state: str,
                       person: str, view: Dict[str, Any]) -> None:
    """Push notification for budget alert/over/paused."""
    try:
        usage = view.get("usage") or {}
        limits = view.get("limits") or {}

        parts = []
        if limits.get("monthly_tokens"):
            parts.append(f"{int(usage.get('tokens') or 0):,} / {int(limits['monthly_tokens']):,} token"
                         .replace(",", "."))
        if limits.get("monthly_amount"):
            parts.append(f"{float(usage.get('amount') or 0):.2f} / {float(limits['monthly_amount']):.2f} "
                         f"{limits.get('currency') or 'USD'}")
        used = " · ".join(parts)
        if state == "alert":
            body = f"Il progetto ha raggiunto il {limits.get('alert_pct') or 80}% del budget mensile ({used})."
        elif state == "paused":
            body = f"Budget mensile esaurito ({used}): nuove esecuzioni di agenti e routine in pausa."
        else:
            body = f"Budget mensile superato ({used})."

        await notify.notify(
            person,
            {
                "title": "Budget del progetto",
                "body": body,
                "type": "system",
                "deep_link": f"brain://work/{space_id}/projects/{project_id}",
            },
            category="job",
            source="work-budget",
            space={"id": space_id, "name": space_id},
        )
    except Exception:  # noqa: BLE001
        log.exception("work_budget: notification failed")


# ── HTTP routes ──────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/app")


class BudgetUpdateIn(BaseModel):
    monthly_tokens: Optional[int] = None
    monthly_amount: Optional[float] = None
    currency: Optional[str] = None
    alert_pct: Optional[int] = None
    hard_stop: Optional[bool] = None


@router.get("/spaces/{space_id}/projects/{project_id}/budget")
async def get_budget(space_id: str, project_id: str, p: Principal = Depends(require_principal)):
    """Get the budget configuration and current usage for a project."""
    who = _in_space(p, space_id)
    await _project(space_id, project_id, who)
    view = summary(space_id, project_id, can_manage=spaces.manager(p))
    return view


@router.put("/spaces/{space_id}/projects/{project_id}/budget")
async def put_budget(space_id: str, project_id: str, req: BudgetUpdateIn,
                     p: Principal = Depends(require_principal)):
    """Update the budget configuration for a project (owner/admin only)."""
    if not spaces.manager(p):
        raise ApiError(403, "budget.forbidden", "only owner/admin can edit budget")
    who = _in_space(p, space_id)
    await _project(space_id, project_id, who)

    # Validate input
    if req.monthly_tokens is not None and req.monthly_tokens < 1:
        raise ApiError(422, "budget.invalid", "monthly_tokens must be >= 1")
    if req.monthly_amount is not None and req.monthly_amount <= 0:
        raise ApiError(422, "budget.invalid", "monthly_amount must be > 0")
    if req.alert_pct is not None and (req.alert_pct < 1 or req.alert_pct > 100):
        raise ApiError(422, "budget.invalid", "alert_pct must be 1..100")
    if req.currency is not None and not re.match(r"^[A-Z]{3}$", req.currency):
        raise ApiError(422, "budget.invalid", "currency must be 3 uppercase letters")

    currency = req.currency or "USD"
    now = time.time()

    try:
        c = _db()
        try:
            with c:
                # Check if row exists
                rows = c.execute(
                    "SELECT 1 FROM project_budget WHERE space_id=? AND project_id=?",
                    (space_id, project_id)
                ).fetchall()

                if rows:
                    # Update existing
                    updates = []
                    args = []
                    if req.monthly_tokens is not None:
                        updates.append("monthly_tokens=?")
                        args.append(req.monthly_tokens)
                    if req.monthly_amount is not None:
                        updates.append("monthly_amount=?")
                        args.append(req.monthly_amount)
                    if req.currency is not None:
                        updates.append("currency=?")
                        args.append(req.currency)
                    if req.alert_pct is not None:
                        updates.append("alert_pct=?")
                        args.append(req.alert_pct)
                    if req.hard_stop is not None:
                        updates.append("hard_stop=?")
                        args.append(1 if req.hard_stop else 0)
                    updates.extend(["updated_by=?", "updated=?"])
                    args.extend([who, now])
                    args.extend([space_id, project_id])
                    if updates:
                        c.execute(
                            f"UPDATE project_budget SET {', '.join(updates)} "
                            "WHERE space_id=? AND project_id=?",
                            args
                        )
                else:
                    # Insert new
                    c.execute(
                        "INSERT INTO project_budget "
                        "(space_id, project_id, monthly_tokens, monthly_amount, currency, "
                        "alert_pct, hard_stop, updated_by, updated) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (space_id, project_id, req.monthly_tokens, req.monthly_amount, currency,
                         req.alert_pct or 80, 1 if req.hard_stop else 0, who, now)
                    )
        finally:
            c.close()
    except sqlite3.Error as e:
        log.exception("budget: update failed")
        raise ApiError(500, "budget.error", str(e)) from e

    return summary(space_id, project_id, can_manage=True)


@router.post("/spaces/{space_id}/projects/{project_id}/budget/override")
async def post_override(space_id: str, project_id: str,
                        p: Principal = Depends(require_principal)):
    """Enable override for the rest of the current month (owner/admin only)."""
    if not spaces.manager(p):
        raise ApiError(403, "budget.forbidden", "only owner/admin can override budget")
    who = _in_space(p, space_id)
    await _project(space_id, project_id, who)

    month_now = _current_month_str()
    try:
        c = _db()
        try:
            with c:
                rows = c.execute(
                    "SELECT 1 FROM project_budget WHERE space_id=? AND project_id=?",
                    (space_id, project_id)
                ).fetchall()
                if rows:
                    c.execute(
                        "UPDATE project_budget SET override_month=? "
                        "WHERE space_id=? AND project_id=?",
                        (month_now, space_id, project_id)
                    )
                else:
                    c.execute(
                        "INSERT INTO project_budget "
                        "(space_id, project_id, override_month, currency, updated_by, updated) "
                        "VALUES (?,?,?,?,?,?)",
                        (space_id, project_id, month_now, "USD", who, time.time())
                    )
        finally:
            c.close()
    except sqlite3.Error as e:
        log.exception("budget: override failed")
        raise ApiError(500, "budget.error", str(e)) from e

    return summary(space_id, project_id, can_manage=True)
