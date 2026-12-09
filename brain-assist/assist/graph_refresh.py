# SPDX-License-Identifier: AGPL-3.0-only
"""Refresh the code graph of ONE repository, after an approval (SPEC §854.14).

Graphs are built by the host's nightly job (`update-graphs.sh`, bounded LLM budgets). An agent cannot build one. This module lets a
PERSON ask for one now: `POST /v1/graphs/refresh {repo}` creates an approval card (it spends LLM calls); only the card's «Approve»
runs the executor, which writes a one-repository request file into a queue directory. The host consumer
(`graphify-refresh-queue.sh`, installed by the operator) reads it and runs the update for that repository only.

The request carries nothing but a repository slug, validated here against the graphs index (the repositories that exist) and
again by the consumer; no path, no command, no free text. Off unless `GRAPH_REFRESH_QUEUE` names the queue directory."""
from __future__ import annotations

import json
import os
import re
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from . import approvals
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/graphs")
KIND = "graph_refresh"
SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_ASKED: Dict[str, Deque[float]] = defaultdict(deque)


def queue_dir() -> str:
    return os.getenv("GRAPH_REFRESH_QUEUE", "").strip()


def index_path() -> str:
    return os.getenv("GRAPH_REFRESH_INDEX", "/graphs/index.json").strip()


def per_hour() -> int:
    try:
        return max(1, int(os.getenv("GRAPH_REFRESH_PER_HOUR", "3")))
    except ValueError:
        return 3


def known_repos() -> List[str]:
    """The repositories the graphs index lists (the coding MCP's own list); [] when it cannot be read."""
    try:
        with open(index_path(), encoding="utf-8") as f:
            rows = json.load(f)
        return sorted({str(r["id"]) for r in rows if isinstance(r, dict) and SLUG.match(str(r.get("id") or ""))})
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _on() -> None:
    if not queue_dir():
        raise ApiError(404, "graphs.refresh_off", "graph refresh is not enabled on this server")


def check_repo(repo: str) -> str:
    repo = str(repo or "").strip()
    if not SLUG.match(repo) or repo not in known_repos():
        raise ApiError(404, "graphs.unknown_repo", "that repository has no entry in the graphs index")
    return repo


def write_request(repo: str, who: str, approval_id: str) -> str:
    """One file per repository (a second approval replaces it, never queues twice); atomic."""
    d = queue_dir()
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{repo}.req")
    tmp = path + f".tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"repo": repo, "requested_by": who, "approval": approval_id, "at": int(time.time())}, f)
    os.replace(tmp, path)
    return path


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    label = str(row.get("label") or "Graph refresh")
    try:
        pl = json.loads(row.get("payload") or "{}")
    except ValueError:
        return False, f"Not requested: {label}", "the request is unreadable"
    if pl.get("op") != "graph_refresh" or str(pl.get("owner")) != str(row.get("owner")):
        return False, f"Not requested: {label}", "the request does not belong to its requester"
    try:
        _on()
        repo = check_repo(str(pl.get("repo") or ""))
        write_request(repo, str(pl["owner"]), str(row.get("id") or ""))
    except (ApiError, OSError) as e:
        return False, f"Not requested: {label}", str(getattr(e, "message", e))[:160]
    return True, f"Requested: {label}", (f"The graph of «{repo}» will be rebuilt the next time the host runs its refresh "
                                         "queue (the nightly job at the latest).")


approvals.register_executor(KIND, execute_approved)


class RefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str


def _personal(p: Principal) -> None:
    """Asked from the person's own session only: not a work space, not an unrestricted or service token."""
    if getattr(p, "space", None) is not None or p.unrestricted:
        raise ApiError(403, "graphs.personal_only", "a graph refresh is asked from your own session")


@router.get("/refresh")
async def refresh_config(p: Principal = Depends(require_principal)):
    """What the clients may offer: whether it is on and the repositories one can ask for."""
    _personal(p)
    return {"enabled": bool(queue_dir()), "repos": known_repos() if queue_dir() else []}


@router.post("/refresh", status_code=202)
async def refresh(body: RefreshIn, p: Principal = Depends(require_principal)):
    _on()
    from . import spaces
    _personal(p)
    repo = check_repo(body.repo)
    who = str(spaces.person(p) or p.user_id)
    q, now = _ASKED[who], time.time()
    while q and q[0] < now - 3600:
        q.popleft()
    if len(q) >= per_hour():
        raise ApiError(429, "graphs.too_many", "too many graph refresh requests this hour")
    q.append(now)
    pl = {"op": "graph_refresh", "owner": who, "repo": repo}
    res = await approvals.create_custom(
        p, {"channel": "graphs"}, None, KIND, "graph_refresh", repo, f"Graph: {repo}", pl,
        f"Refresh the code graph of «{repo}»?",
        "Rebuilding a graph spends LLM calls on the host (within its nightly budgets). Only this repository is queued; "
        "nothing else is read or run.", "graphs")
    if res.get("status") not in ("created", "duplicate"):               # `undelivered`: no push reached a phone, the request was cancelled
        raise ApiError(503, "graphs.approval_unavailable", f"cannot ask for the approval ({res.get('status')}: {res.get('reason') or res.get('error') or ''})"[:200])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}
