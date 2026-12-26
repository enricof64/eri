# SPDX-License-Identifier: MPL-2.0
"""Project status written by ERI and activity timeline (SPEC §105).

Two endpoints:

`GET /spaces/{space_id}/projects/{project_id}/status` — the project's status
summary, generated and cached by ERI. Refreshes in background if stale
(older than `WORK_STATUS_TTL_S`, default 86400 s). If already refreshing,
answers with `refreshing: true`.

`POST /spaces/{space_id}/projects/{project_id}/status/refresh` — force a
refresh of the project status. If the stored row is younger than
`WORK_STATUS_MIN_REFRESH_S` (default 300 s), returns it as is; else awaits
the generation (timeout `WORK_STATUS_TIMEOUT_S` default 90 s).

`GET /spaces/{space_id}/projects/{project_id}/activity` — merged activity
timeline: ticket events, forge (commits, PRs, CI), and ERI Code sessions
(only with code permission). Paginated with `before` (ISO 8601 UTC string)
and `limit` (1-100, default 30); answers `next` for the next pagination.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from . import assistant_identity, llm
from .lang import localize
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError
from .work_hub import (
    _PROJECT_RE,
    _call,
    _in_space,
    _project,
    _tickets,
    _activity,
    _code,
)
from .tickets import client as tclient

log = logging.getLogger("brain-assist.work_status")
router = APIRouter(prefix="/v1/app")

# ── configuration ────────────────────────────────────────────────────────────


def _speaker() -> str:
    from .speaker import speaker_name
    return speaker_name()


def _ttl_s() -> float:
    try:
        return max(300.0, float(os.getenv("WORK_STATUS_TTL_S", "86400")))
    except ValueError:
        return 86400.0


def _min_refresh_s() -> float:
    try:
        return max(10.0, float(os.getenv("WORK_STATUS_MIN_REFRESH_S", "300")))
    except ValueError:
        return 300.0


def _timeout_s() -> float:
    try:
        return max(10.0, float(os.getenv("WORK_STATUS_TIMEOUT_S", "90")))
    except ValueError:
        return 90.0


def _store_path() -> str:
    explicit = os.getenv("WORK_STATUS_STORE", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///") :]
    return os.path.join(os.path.dirname(hist) or ".", "work_status.sqlite")


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS project_status (space_id TEXT NOT NULL, "
    "project_id TEXT NOT NULL, text TEXT NOT NULL, generated_at REAL NOT NULL, "
    "model TEXT, by TEXT, PRIMARY KEY (space_id, project_id))",
)

#: (space_id, project_id) -> asyncio.Task of generate()
_RUNNING_TASKS: Dict[Tuple[str, str], asyncio.Task] = {}
_TASK_LOCK = asyncio.Lock()


def _db() -> sqlite3.Connection:
    path = _store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=10)
    c.row_factory = sqlite3.Row
    for s in _SCHEMA:
        c.execute(s)
    return c


def _row(space_id: str, project_id: str) -> Optional[Dict[str, Any]]:
    c = _db()
    try:
        r = c.execute(
            "SELECT space_id, project_id, text, generated_at, model, by FROM project_status "
            "WHERE space_id=? AND project_id=?",
            (space_id, project_id),
        ).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def _store(space_id: str, project_id: str, text: str, model: str, by: str) -> None:
    c = _db()
    try:
        now = time.time()
        c.execute(
            "INSERT OR REPLACE INTO project_status (space_id, project_id, text, generated_at, model, by) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (space_id, project_id, text, now, model, by),
        )
        c.commit()
    finally:
        c.close()


def _iso_utc(t: Optional[float]) -> Optional[str]:
    if t is None:
        return None
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _is_stale(row: Optional[Dict[str, Any]]) -> bool:
    if row is None:
        return True
    return time.time() - row["generated_at"] > _ttl_s()


# ── generation ───────────────────────────────────────────────────────────────


async def generate(
    p: Principal, space_id: str, project_id: str, project: Dict[str, Any], who: str
) -> str:
    """Generate a project status summary. Returns the generated text (may be
    empty on LLM failure). On failure, returns "", the caller keeps the
    previous row."""
    try:
        # Gather inputs in parallel, skip any that fail
        results = await asyncio.gather(
            _tickets(space_id, project_id, who),
            _activity(space_id, project_id, who),
            _code(p, project_id, project),
            return_exceptions=True,
        )

        tickets_data = results[0] if not isinstance(results[0], Exception) else {}
        activity_data = results[1] if not isinstance(results[1], Exception) else {"events": []}
        code_data = results[2] if not isinstance(results[2], Exception) else {}

        # Build a compact digest
        lines: List[str] = []

        # Project name
        name = project.get("name") or project.get("slug") or ""
        if name:
            lines.append(f"Progetto: {name}")

        # Tickets summary
        if tickets_data:
            open_count = tickets_data.get("open", 0)
            by_cat = tickets_data.get("by_category", {})
            cat_str = ", ".join(f"{k}: {v}" for k, v in sorted(by_cat.items()))
            lines.append(f"Ticket aperti: {open_count}" + (f" ({cat_str})" if cat_str else ""))

            # Recent ticket titles
            recent = tickets_data.get("recent", [])
            if recent:
                titles = [
                    f"{t.get('key', '')} {t.get('title', '')} [{t.get('status', '')}, {t.get('assignee') or '-'}]" for t in recent[:10]
                ]
                lines.append("Recenti: " + "; ".join(titles))

        # Activity events
        events = activity_data.get("events", [])
        if events:
            event_brief = [f"{(e.get('at') or '')[:10]} {e.get('kind', '')} {e.get('key') or ''} {(e.get('title') or '')[:60]} ({e.get('actor') or '-'})" for e in events[:15]]
            lines.append("Attività: " + "; ".join(event_brief))

        # Forge data (commits, PRs, CI)
        forge = code_data.get("forge", {})
        if forge.get("available"):
            # Commits
            commits = forge.get("commits", [])
            if commits:
                commit_brief = [
                    f"{c.get('short', '')[:10]} {(c.get('message') or '')[:80]} ({c.get('author') or '-'}, {(c.get('date') or '')[:10]})" for c in commits[:5]
                ]
                lines.append("Commit: " + "; ".join(commit_brief))

            # Open PRs
            pulls = forge.get("pulls", [])
            if pulls:
                pr_brief = [f"#{p.get('number', '')} {(p.get('title') or '')[:80]} [{(p.get('ci') or {}).get('conclusion') or (p.get('ci') or {}).get('status') or 'ci ?'}]" for p in pulls[:10]]
                lines.append("PR aperte: " + "; ".join(pr_brief))

            # CI runs
            ci = forge.get("ci", [])
            if ci:
                ci_brief = [
                    f"{c.get('name', '')} {c.get('branch') or ''}: {c.get('conclusion') or c.get('status') or ''}"
                    for c in ci[:5]
                ]
                lines.append("CI: " + "; ".join(ci_brief))

        digest = "\n".join(lines)[:6000]

        # Prompt the LLM
        model = os.getenv("WORK_STATUS_MODEL", "").strip() or os.getenv("CONDENSE_MODEL", "").strip() or settings().batch_model
        system_msg = (
            f"You are {assistant_identity.name_for(None)}. Write the status of a work project for the team: "
            "at most 5 short lines, in <<language>>, no preamble. "
            "One line each for: what changed recently, what is blocked or failing "
            "(red CI, blocked tickets), what comes next. Use only the data provided, "
            "do not invent. No personal data that is not in the data."
        )
        messages = [
            {"role": "system", "content": localize(system_msg)},
            {"role": "user", "content": digest},
        ]

        try:
            result = await llm.chat(
                messages, None, model, max_tokens=600, timeout=_timeout_s()
            )
            content = (result.get("message") or {}).get("content") or ""
        except Exception as e:
            log.warning("work_status LLM call failed: %s", type(e).__name__)
            return ""

        # Strip thinking tags
        text = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        # Cap at 1200 chars
        text = text[:1200]
        return text

    except Exception as e:
        log.exception("work_status generation failed")
        return ""


# ── responses ────────────────────────────────────────────────────────────────


class ProjectStatusResponse(BaseModel):
    space_id: str
    project_id: str
    available: bool = Field(
        description="whether a previous status exists"
    )
    text: Optional[str] = Field(None, description="the status text, or None if not available")
    generated_at: Optional[str] = Field(None, description="ISO 8601 UTC")
    stale: bool = Field(description="no row or older than WORK_STATUS_TTL_S")
    refreshing: bool = Field(description="a background generation is running")
    error: Optional[str] = Field(None, description="error code on LLM failure, e.g. 'llm_unavailable'")


# ── endpoints ────────────────────────────────────────────────────────────────


@router.get("/spaces/{space_id}/projects/{project_id}/status")
async def get_status(
    space_id: str, project_id: str, p: Principal = Depends(require_principal)
) -> ProjectStatusResponse:
    """Fetch the cached project status. If stale and not already refreshing,
    starts a background refresh and answers refreshing: true."""
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)

    row = _row(space_id, project_id)
    stale = _is_stale(row)
    available = row is not None
    text = row.get("text") if row else None
    generated_at = _iso_utc(row.get("generated_at")) if row else None

    refreshing = False
    task_key = (space_id, project_id)

    async with _TASK_LOCK:
        if task_key in _RUNNING_TASKS:
            task = _RUNNING_TASKS[task_key]
            if task.done():
                del _RUNNING_TASKS[task_key]
            else:
                refreshing = True

    if stale and not refreshing:
        # Start a background generation
        async def bg_gen():
            try:
                text_out = await generate(p, space_id, project_id, project, who)
                if text_out:
                    model = os.getenv("WORK_STATUS_MODEL", "").strip() or os.getenv("CONDENSE_MODEL", "").strip() or settings().batch_model
                    _store(space_id, project_id, text_out, model, who)
            except Exception as e:
                log.exception("background status generation failed")

        task = asyncio.create_task(bg_gen())
        async with _TASK_LOCK:
            _RUNNING_TASKS[task_key] = task
        refreshing = True

    return ProjectStatusResponse(
        space_id=space_id,
        project_id=project_id,
        available=available,
        text=text,
        generated_at=generated_at,
        stale=stale,
        refreshing=refreshing,
    )


@router.post("/spaces/{space_id}/projects/{project_id}/status/refresh")
async def refresh_status(
    space_id: str, project_id: str, p: Principal = Depends(require_principal)
) -> ProjectStatusResponse:
    """Force a refresh of the project status. If the stored row is younger
    than WORK_STATUS_MIN_REFRESH_S, returns it as is. Otherwise, awaits the
    generation (timeout WORK_STATUS_TIMEOUT_S) and returns the result. On
    LLM failure, keeps the previous row and adds error: 'llm_unavailable'."""
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)

    row = _row(space_id, project_id)
    now = time.time()

    # Check if we need to refresh
    if row and now - row["generated_at"] < _min_refresh_s():
        # Too recent, return as is
        return ProjectStatusResponse(
            space_id=space_id,
            project_id=project_id,
            available=True,
            text=row.get("text"),
            generated_at=_iso_utc(row.get("generated_at")),
            stale=False,
            refreshing=False,
        )

    # Generate now
    error = None
    try:
        text = await asyncio.wait_for(
            generate(p, space_id, project_id, project, who),
            timeout=_timeout_s(),
        )
        if text:
            model = os.getenv("WORK_STATUS_MODEL", "").strip() or os.getenv("CONDENSE_MODEL", "").strip() or settings().batch_model
            _store(space_id, project_id, text, model, who)
            row = _row(space_id, project_id)
        else:
            # Generation failed, keep previous row
            error = "llm_unavailable"
    except asyncio.TimeoutError:
        error = "llm_unavailable"
    except Exception as e:
        log.exception("refresh status generation failed")
        error = "llm_unavailable"

    return ProjectStatusResponse(
        space_id=space_id,
        project_id=project_id,
        available=row is not None,
        text=row.get("text") if row else None,
        generated_at=_iso_utc(row.get("generated_at")) if row else None,
        stale=_is_stale(row),
        refreshing=False,
        error=error,
    )


# ── activity timeline ────────────────────────────────────────────────────────


def _normalize_iso(iso_str: Any) -> str:
    """Any ISO 8601 date (offset, `Z`, fractions) -> `YYYY-MM-DDTHH:MM:SSZ` in
    UTC, so items of different sources sort and compare as strings; "" if
    unparseable."""
    from datetime import datetime, timezone
    try:
        d = datetime.fromisoformat(str(iso_str or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/spaces/{space_id}/projects/{project_id}/activity")
async def get_activity(
    space_id: str,
    project_id: str,
    before: Optional[str] = Query(None, description="ISO 8601 UTC timestamp"),
    limit: int = Query(30, ge=1, le=100),
    p: Principal = Depends(require_principal),
) -> Dict[str, Any]:
    """Fetch the merged activity timeline: ticket events, forge (commits, PRs, CI),
    and ERI Code sessions (only with code permission). Sorted newest first, paginated."""
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)

    items: List[Dict[str, Any]] = []
    errors: Dict[str, str] = {}

    # Gather from all sources in parallel
    results = await asyncio.gather(
        _call(who, "GET", tclient.space_path(space_id, "tickets", "feed"), params={"project": project_id, "latest": 200}),
        _code(p, project_id, project),
        return_exceptions=True,
    )

    # Ticket events
    if not isinstance(results[0], Exception):
        try:
            events = (results[0] or {}).get("events") or []
            for e in events:
                at = e.get("at")
                if not at:
                    continue
                via = e.get("via") or ""
                actor_kind = "agent" if via not in (None, "", "app", "web") or (e.get("actor") or "").startswith("agent:") else "person"
                items.append(
                    {
                        "kind": f"ticket_{e.get('kind', '')}",
                        "at": at,
                        "actor": e.get("actor", ""),
                        "actor_kind": actor_kind,
                        "title": e.get("title"),
                        "ref": e.get("key"),
                        "url": None,
                        # ERI or an agent acting for the person (`via` eri…, mcp:…)
                        **({"for": e.get("actor"), "via": via} if actor_kind == "agent" else {}),
                    }
                )
        except Exception:
            errors["tickets"] = "error"
    elif isinstance(results[0], Exception):
        errors["tickets"] = getattr(results[0], "code", "error")

    # Forge data (commits, PRs, CI)
    if not isinstance(results[1], Exception):
        try:
            code_data = results[1]
            forge = code_data.get("forge", {})
            if forge.get("available"):
                # Commits
                for c in (forge.get("commits") or []):
                    if c.get("date"):
                        items.append(
                            {
                                "kind": "commit",
                                "at": c.get("date", ""),
                                "actor": c.get("author", ""),
                                "actor_kind": "agent" if (c.get("author") or "").endswith("[bot]") else "person",
                                "title": c.get("message"),
                                "ref": c.get("short"),
                                "url": c.get("url"),
                            }
                        )

                # Open PRs
                for pr in (forge.get("pulls") or []):
                    if pr.get("updated_at"):
                        items.append(
                            {
                                "kind": "pr_open",
                                "at": pr.get("updated_at", ""),
                                "actor": pr.get("author", ""),
                                "actor_kind": "person",
                                "title": f"#{pr.get('number', '')} {pr.get('title', '')}",
                                "ref": None,
                                "url": pr.get("url"),
                            }
                        )

                # CI runs
                for run in (forge.get("ci") or []):
                    if run.get("created_at"):
                        items.append(
                            {
                                "kind": "ci",
                                "at": run.get("created_at", ""),
                                "actor": "CI",
                                "actor_kind": "agent",
                                "title": f"{run.get('name', '')} · {run.get('conclusion') or run.get('status', '')}",
                                "ref": run.get("branch"),
                                "url": run.get("url"),
                            }
                        )
        except Exception:
            errors["forge"] = "error"
    elif isinstance(results[1], Exception):
        errors["forge"] = getattr(results[1], "code", "error")

    # ERI Code sessions (only with code permission)
    if p.space.code_in(project_id):
        try:
            from .code import service as csvc
            sessions = csvc.list_visible(p, None, 200)
            for s in sessions:
                if s.get("project_id") == project_id and s.get("updated"):
                    updated_epoch = s.get("updated")
                    if isinstance(updated_epoch, (int, float)):
                        at_iso = _iso_utc(updated_epoch)
                    else:
                        at_iso = str(updated_epoch)

                    item = {
                        "kind": "code_session",
                        "at": at_iso,
                        "actor": s.get("author", ""),
                        "actor_kind": "agent",
                        "title": s.get("title") or s.get("path"),
                        "ref": s.get("id"),
                        "url": s.get("pr_url"),
                        "for": s.get("author"),
                    }
                    items.append(item)
        except Exception:
            errors["code"] = "error"

    # SPEC §106.2: routine runs (every reader of the project sees the tickets they create)
    try:
        from .schedules import store as sstore
        for routine in sstore.routines_for(space_id, project_id):
            for run in sstore.runs_for(routine["id"], 50):
                at = run.get("finished") or run.get("created")
                if not at or run.get("status") in ("queued", "running"):
                    continue
                ok = run.get("status") == "ok" and run.get("result")
                items.append({
                    "kind": "routine_run", "at": _iso_utc(at), "actor": _speaker(), "actor_kind": "agent",
                    "for": routine.get("run_as"),
                    "title": f"{routine['name']} · " + (run["result"] if ok else
                                                         f"{run.get('status')}: {run.get('error') or ''}".strip(": ")),
                    "ref": run.get("result") if ok else None, "url": None})
    except Exception:  # noqa: BLE001
        errors["routines"] = "error"

    # Normalise, filter by `before`, sort newest first, paginate
    for it in items:
        it["at"] = _normalize_iso(it.get("at"))
        it["actor"] = it.get("actor") or None
    items = [it for it in items if it["at"]]
    before_norm = _normalize_iso(before) if before else ""
    if before_norm:
        items = [it for it in items if it["at"] < before_norm]
    items.sort(key=lambda it: it["at"], reverse=True)
    page = items[:limit]
    return {"space_id": space_id, "project_id": project_id, "items": page,
            "next": page[-1]["at"] if len(items) > limit else None,
            "errors": errors, "partial": bool(errors)}
