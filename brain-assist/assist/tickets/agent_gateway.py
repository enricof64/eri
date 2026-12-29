# SPDX-License-Identifier: MPL-2.0
"""The agents' door to work tickets, with a per-space policy and approvals
(Second Brain Work Phase 2 PR 7, SPEC §66; design work-phase2 §8.2–§8.3).

Claude Code, ERI Code or another automation reaches the tickets of a work
space through ``/v1/work/agent/*`` with an MCP token **bound to that space**
(SPEC §50.4), optionally to one project and to capabilities (§65). The token's
person is who acts: every call goes to eri-brain-api AS that person
(``/v1/internal/…?as_user=&via=mcp:<token>``), so membership, project scope and
capabilities are theirs — the gateway only adds the token's own limits and
the space's policy:

* **reads** (`tickets.read`): allowed unless the policy denies them;
* **writes** (`tickets.write`) are classified (create, comment, claim,
  transition, close, edit own / others, assign others, link) and the space's
  policy says ``allow`` (done now), ``approve`` (an approval of kind
  ``tickets`` is created for the token's person — the push, the nonce and the
  phone flow of every approval — and the frozen operation runs when they
  approve) or ``deny`` (403 ``agent.denied``);
* a **burst** of writes (more than ``max_writes_10m`` from one token in ten
  minutes) turns every further write into ``approve``;
* deleting, moving, workflow and labels administration are not exposed here.

The policy lives in ``agent_policy.sqlite`` (next to the history), per space,
read by any member and written by its owners/admins
(``GET/PUT /v1/app/spaces/{sid}/agent-policy``).
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import JSONResponse

from .. import approvals, brain, http, spaces
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import client, handoff
from .client import TicketError

log = logging.getLogger("brain-assist.tickets.agents")

router = APIRouter()

KIND = "tickets"
READ_KEYS = ("read",)
WRITE_KEYS = ("create", "comment", "claim", "transition", "close", "edit_own", "edit_others",
              "assign_others", "link")
DEFAULT_POLICY: Dict[str, Any] = {
    "read": "allow", "create": "allow", "comment": "allow", "claim": "allow",
    "transition": "allow", "close": "approve", "edit_own": "allow", "edit_others": "approve",
    "assign_others": "approve", "link": "allow", "max_writes_10m": 20,
}
_VALUES = ("allow", "approve", "deny")
BURST_WINDOW_S = 600.0
WAIT_MAX_S = 60.0
_REF_RE = re.compile(r"(tk_[0-9A-HJKMNP-TV-Z]{26}|[A-Za-z][A-Za-z0-9]{1,9}-[0-9]{1,9})")
_PROJECT_RE = re.compile(r"pr_[0-9A-HJKMNP-TV-Z]{26}")
_TOKEN_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,60}")


# ── policy store ─────────────────────────────────────────────────────────────

PROPOSED_DONE_ENV = "AGENT_PROPOSED_DONE"
PROPOSED_LABEL = "proposed-done"
_FINAL = ("done", "cancelled")


def proposed_done_enabled() -> bool:
    """SPEC §423: agents may only PROPOSE that a ticket is done; a person closes it. Off (default) = today."""
    return os.getenv(PROPOSED_DONE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _path() -> str:
    explicit = os.getenv("AGENT_POLICY_STORE", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "agent_policy.sqlite")


_lock = threading.Lock()


def _db() -> sqlite3.Connection:
    c = sqlite3.connect(_path(), timeout=5)
    c.execute("CREATE TABLE IF NOT EXISTS policies (space_id TEXT PRIMARY KEY, policy TEXT NOT NULL, "
              "updated_by TEXT, updated_at REAL)")
    return c


def validate_policy(raw: Any) -> Dict[str, Any]:
    """A complete policy (defaults filled in) or 422 ``agent.bad_policy``."""
    if not isinstance(raw, dict):
        raise ApiError(422, "agent.bad_policy", "a JSON object")
    out = dict(DEFAULT_POLICY)
    for k, v in raw.items():
        if k == "max_writes_10m":
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise ApiError(422, "agent.bad_policy", "max_writes_10m: 0-1000 (0 = no limit)")
            if not 0 <= n <= 1000:
                raise ApiError(422, "agent.bad_policy", "max_writes_10m: 0-1000 (0 = no limit)")
            out[k] = n
        elif k in READ_KEYS:
            if v not in ("allow", "deny"):
                raise ApiError(422, "agent.bad_policy", "read: allow or deny")
            out[k] = v
        elif k in WRITE_KEYS:
            if v not in _VALUES:
                raise ApiError(422, "agent.bad_policy", f"{k}: allow, approve or deny")
            out[k] = v
        else:
            raise ApiError(422, "agent.bad_policy", f"unknown key {k!r}")
    return out


def get_policy(space_id: str) -> Dict[str, Any]:
    with _lock:
        c = _db()
        try:
            r = c.execute("SELECT policy FROM policies WHERE space_id=?", (space_id,)).fetchone()
        finally:
            c.close()
    if not r:
        return dict(DEFAULT_POLICY)
    try:
        return validate_policy(json.loads(r[0]))
    except (ValueError, ApiError):
        return dict(DEFAULT_POLICY)


def set_policy(space_id: str, policy: Dict[str, Any], who: str) -> None:
    with _lock:
        c = _db()
        try:
            c.execute("INSERT INTO policies (space_id, policy, updated_by, updated_at) VALUES (?,?,?,?) "
                      "ON CONFLICT(space_id) DO UPDATE SET policy=excluded.policy, "
                      "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                      (space_id, json.dumps(policy, sort_keys=True), who, time.time()))
            c.commit()
        finally:
            c.close()


# ── the caller: a space-bound token ──────────────────────────────────────────

@dataclass(frozen=True)
class Agent:
    person: str
    space_id: str
    token_name: str
    project_id: str = ""
    capabilities: Optional[frozenset] = None

    def can(self, cap: str) -> bool:
        return self.capabilities is None or cap in self.capabilities

    @property
    def via(self) -> str:
        return "mcp:" + (self.token_name if _TOKEN_NAME_RE.fullmatch(self.token_name) else "agent")


_cache: Dict[str, Tuple[float, Optional[Agent]]] = {}


async def agent_caller(request: Request) -> Agent:
    """The space-bound MCP token of the request, verified by eri-brain-api (60 s
    cache, fail-closed). A personal token is refused: an agent works in ONE
    space."""
    auth = request.headers.get("authorization") or ""
    tok = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not tok.startswith("sbmcp_"):
        raise ApiError(401, "auth.missing", "an MCP token bound to a work space is required")
    if not spaces.enabled():
        raise ApiError(404, "spaces.disabled", "spaces are not enabled on this server")
    h = hashlib.sha256(tok.encode()).hexdigest()
    now = time.time()
    hit = _cache.get(h)
    if hit and hit[0] > now:
        agent = hit[1]
    else:
        try:
            r = await http.client().post(f"{brain._m('/v1/mcp-tokens/verify')}", json={"token_hash": h},
                                         timeout=5)
            r.raise_for_status()
            d = r.json()
        except (httpx.HTTPError, ValueError):
            raise ApiError(503, "auth.unavailable", "token verification unavailable")
        agent = None
        if d.get("valid") and d.get("space_id") and d.get("created_by"):
            caps = d.get("capabilities")
            agent = Agent(person=str(d["created_by"]).lower(), space_id=str(d["space_id"]),
                          token_name=str(d.get("name") or ""), project_id=str(d.get("project_id") or ""),
                          capabilities=frozenset(caps) if isinstance(caps, list) else None)
        if len(_cache) > 1000:
            _cache.clear()
        _cache[h] = (now + 60.0, agent)
    if agent is None:
        raise ApiError(403, "agent.space_token_required",
                       "use an MCP token bound to a work space («Collega un agente»)")
    return agent


def reset_cache() -> None:
    _cache.clear()
    _bursts.clear()


# ── burst rule ────────────────────────────────────────────────────────────────

_bursts: Dict[str, Deque[float]] = collections.defaultdict(collections.deque)


def _burst(agent: Agent, limit: int) -> bool:
    """True when this write goes beyond `limit` writes in 10 minutes."""
    if limit <= 0:
        return False
    key = f"{agent.space_id}:{agent.token_name}"
    q = _bursts[key]
    now = time.time()
    while q and now - q[0] > BURST_WINDOW_S:
        q.popleft()
    q.append(now)
    return len(q) > limit


def decide(policy: Dict[str, Any], ops: List[str], burst: bool) -> str:
    """The strictest of the operations' decisions; a burst lifts allow → approve."""
    rank = {"allow": 0, "approve": 1, "deny": 2}
    worst = max((policy.get(o, "approve") for o in ops), key=lambda v: rank.get(v, 1))
    if burst and worst == "allow":
        return "approve"
    return worst


# ── calls to eri-brain-api, as the person ──────────────────────────────────────────

async def _call(agent: Agent, method: str, path: str, **kw) -> Any:
    return await client.call(method, path, as_user=agent.person, via=agent.via, **kw)


def _sp(agent: Agent, *parts: str) -> str:
    return client.space_path(agent.space_id, *parts)


def _need(agent: Agent, cap: str) -> None:
    if not agent.can(cap):
        raise ApiError(403, "token.capability", f"this token lacks {cap}")


async def _ticket(agent: Agent, ref: str) -> Dict[str, Any]:
    if not _REF_RE.fullmatch(ref or ""):
        raise ApiError(404, "tickets.not_found", "ticket not found")
    t = await _call(agent, "GET", _sp(agent, "tickets", ref))
    if agent.project_id and t.get("project_id") != agent.project_id:
        raise ApiError(404, "tickets.not_found", "ticket not found")       # outside the token's project
    return t


async def _workflow(agent: Agent, project_id: str) -> List[Dict[str, Any]]:
    d = await _call(agent, "GET", _sp(agent, "projects", project_id, "workflow"))
    return list((d or {}).get("statuses") or [])


async def _write(agent: Agent, ops: List[str], method: str, path: str, *, json_body: Any = None,
                 headers: Optional[Dict[str, str]] = None, summary: str, target: str) -> Any:
    """Allow → now; approve → an approval for the token's person; deny → 403."""
    _need(agent, "tickets.write")
    if "close" in ops and proposed_done_enabled():
        # SPEC §423: whatever the space's policy says (even `allow`), no agent token ever sets a final state
        raise ApiError(403, "agent.close_human_only", "agents propose that a ticket is done; a person closes it")
    policy = get_policy(agent.space_id)
    verdict = decide(policy, ops, _burst(agent, int(policy.get("max_writes_10m") or 0)))
    if verdict == "deny":
        raise ApiError(403, "agent.denied", f"the space's policy does not let agents {ops[0]}")
    if verdict == "allow":
        return await _call(agent, method, path, json=json_body, headers=headers)
    p = await spaces.for_person(agent.person, agent.space_id, agent.token_name or "agent")
    payload = {"space_id": agent.space_id, "person": agent.person, "token_name": agent.token_name,
               "method": method, "path": path, "json": json_body, "headers": headers or {},
               "ops": ops}
    who = agent.token_name or "Un agente"
    res = await approvals.create_custom(
        p, {"channel": "mcp", "agent": who}, None, KIND, ops[0], target, summary, payload,
        f"{who} vuole: {summary}"[:200],
        "Richiesta da un agente collegato allo spazio di lavoro. Se non l'hai chiesto tu, nega.",
        "agent_gateway")
    st = res.get("status")
    if st in ("created", "duplicate"):
        row = res.get("row") or {}
        return {"status": "approval_pending", "approval_id": row.get("id"),
                "expires": row.get("expires"), "operation": ops[0]}
    if st == "too_many":
        raise ApiError(429, "agent.too_many_approvals", "too many approvals waiting: try later")
    raise ApiError(503, "agent.approval_undelivered", "the approval could not reach the phone")


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Executor of approval kind `tickets`: the FROZEN operation, as the person,
    only while they still belong to the space (version checks stay eri-brain-api's)."""
    p = json.loads(row.get("payload") or "{}")
    label = row.get("label") or row.get("arg") or "ticket"
    try:
        await spaces.for_person(str(p.get("person") or ""), str(p.get("space_id") or ""),
                                str(p.get("token_name") or "agent"))
        agent = Agent(person=str(p["person"]), space_id=str(p["space_id"]),
                      token_name=str(p.get("token_name") or ""))
        out = await _call(agent, str(p["method"]), str(p["path"]), json=p.get("json"),
                          headers=p.get("headers") or None)
    except TicketError as e:
        msg = ("il ticket è cambiato nel frattempo" if e.code == "tickets.conflict" else e.code)
        return False, f"Non riuscito: {label}", msg
    except ApiError as e:
        return False, f"Non riuscito: {label}", e.code
    key = (out or {}).get("key") if isinstance(out, dict) else None
    return True, f"Fatto: {label}", f"{key}" if key else "ok"


approvals.register_executor(KIND, execute_approved)


# ── agent routes ──────────────────────────────────────────────────────────────

@router.get("/v1/work/agent/context")
async def agent_context(agent: Agent = Depends(agent_caller)):
    d = await _call(agent, "GET", _sp(agent, "projects"))
    projects = [{k: x.get(k) for k in ("id", "key", "slug", "name", "status", "has_repo")}
                for x in (d or {}).get("projects") or []
                if not agent.project_id or x.get("id") == agent.project_id]
    return {"space_id": agent.space_id, "person": agent.person, "token": agent.token_name,
            "project_id": agent.project_id or None,
            "capabilities": sorted(agent.capabilities) if agent.capabilities is not None else None,
            "policy": get_policy(agent.space_id), "projects": projects}


@router.get("/v1/work/agent/tickets")
async def agent_list(request: Request, agent: Agent = Depends(agent_caller)):
    _need(agent, "tickets.read")
    if get_policy(agent.space_id)["read"] == "deny":
        raise ApiError(403, "agent.denied", "the space's policy does not let agents read tickets")
    keep = ("project", "status", "category", "assignee", "label", "type", "q", "open", "limit", "cursor",
            "updated_since")
    params = {k: v for k, v in request.query_params.items() if k in keep}
    if agent.project_id:
        if params.get("project") not in (None, agent.project_id):
            raise ApiError(404, "project.not_found", "project not found")
        params["project"] = agent.project_id
    if params.get("assignee") == "me":
        params["assignee"] = agent.person
    return await _call(agent, "GET", _sp(agent, "tickets"), params=params)


@router.get("/v1/work/agent/tickets/{ref}")
async def agent_get(ref: str, agent: Agent = Depends(agent_caller)):
    _need(agent, "tickets.read")
    if get_policy(agent.space_id)["read"] == "deny":
        raise ApiError(403, "agent.denied", "the space's policy does not let agents read tickets")
    try:
        return await _ticket(agent, ref)
    except ApiError as e:
        if e.code == "tickets.quarantined":
            # a stub, not an error: the agent learns it exists and that a person decides
            return {"quarantined": True, "key": ref, "message": e.message}
        raise


@router.post("/v1/work/agent/tickets", status_code=201)
async def agent_create(body: Dict[str, Any] = Body(...), agent: Agent = Depends(agent_caller)):
    pid = str(body.get("project") or body.get("project_id") or agent.project_id or "")
    if agent.project_id and pid != agent.project_id:
        raise ApiError(404, "project.not_found", "project not found")
    if not _PROJECT_RE.fullmatch(pid):
        raise ApiError(422, "agent.project_required", "project: a project id of the space")
    fields = {k: body[k] for k in ("title", "body", "type", "priority", "labels", "assignee", "due")
              if k in body}
    assignee = str(fields.get("assignee") or "").lower()
    ops = ["create"] + (["assign_others"] if assignee and assignee not in ("me", agent.person) else [])
    title = str(fields.get("title") or "")[:80]
    return await _write(agent, ops, "POST", _sp(agent, "projects", pid, "tickets"), json_body=fields,
                        summary=f"creare il ticket «{title}»", target=pid)


@router.post("/v1/work/agent/tickets/{ref}/comments", status_code=201)
async def agent_comment(ref: str, body: Dict[str, Any] = Body(...), agent: Agent = Depends(agent_caller)):
    t = await _ticket(agent, ref)
    text = str(body.get("body") or "")
    return await _write(agent, ["comment"], "POST", _sp(agent, "tickets", t["id"], "comments"),
                        json_body={"body": text}, summary=f"commentare {t['key']}", target=t["key"])


@router.post("/v1/work/agent/tickets/{ref}/claim")
async def agent_claim(ref: str, agent: Agent = Depends(agent_caller)):
    t = await _ticket(agent, ref)
    wf = await _workflow(agent, t["project_id"])
    started = next((s["id"] for s in wf if s.get("category") == "started"), None)
    fields: Dict[str, Any] = {"assignee": agent.person, "version": t["version"]}
    if started and t.get("status_category") in ("backlog", "unstarted"):
        fields["status"] = started
    return await _write(agent, ["claim"], "PATCH", _sp(agent, "tickets", t["id"]), json_body=fields,
                        summary=f"prendere in carico {t['key']}", target=t["key"])


async def _push_proposed_done(agent: Agent, t: Dict[str, Any], note: str) -> None:
    """One push to the ticket's reporter / assignee (else the token's person), always carrying the work space.
    A person who is no longer a member is skipped (a work notice never reaches a former member). Never raises."""
    from .. import notify, user_texts
    who = agent.token_name or user_texts.t("an_agent")
    people = [x for x in dict.fromkeys(str(t.get(k) or "").strip() for k in ("reporter", "assignee")) if x]
    for person in people or [agent.person]:
        try:
            sp = spaces.notify_space(await spaces.for_person(person, agent.space_id, agent.token_name or "agent"))
            await notify.notify(person, {"title": user_texts.t("proposed_done_title", ref=t["key"]),
                                         "body": user_texts.t("proposed_done_body", agent=who, ref=t["key"]),
                                         **({"note": note} if note else {})},
                                category="job", source="agent:proposed-done", space=sp)
        except Exception:  # noqa: BLE001 - not a member any more, or the push failed: the proposal stands
            log.warning("proposed-done push skipped for one person", exc_info=True)


async def _propose_done(agent: Agent, t: Dict[str, Any], wf: List[Dict[str, Any]], st: Dict[str, Any],
                        note: str) -> Any:
    """SPEC §423: an agent's move to done/cancelled becomes «proposed done»: the ticket goes to a `review`
    status (else the first `started` one plus the label), a comment says so, the person gets one push. The final
    state is never written here and no approval card is made: only a person closes, from the normal UI."""
    note = " ".join(note.split())[:500]
    labels = [str(x) for x in (t.get("labels") or [])]
    cur = next((s for s in wf if s["id"] == t.get("status")), None)
    already = t.get("status_category") == "review" or PROPOSED_LABEL in labels
    review = next((s for s in wf if s.get("category") == "review"), None)
    target = review or next((s for s in wf if s.get("category") == "started"), None)
    out: Dict[str, Any] = {"state": "proposed_done", "ticket": t["key"],
                           "moved_to": (cur or {}).get("name") or t.get("status")}
    _need(agent, "tickets.write")                                    # a read-only token proposes nothing
    if already:
        return JSONResponse(out, status_code=202)                    # a second proposal changes nothing
    fields: Dict[str, Any] = {"version": t["version"]}
    if target is not None and target["id"] != t.get("status"):
        fields["status"] = target["id"]
    if review is None:
        fields["labels"] = sorted({*labels, PROPOSED_LABEL})
    res = await _write(agent, ["transition"], "PATCH", _sp(agent, "tickets", t["id"]), json_body=fields,
                       summary=f"proporre {t['key']} come fatto", target=t["key"])
    if isinstance(res, dict) and res.get("status") == "approval_pending":
        return res                                                   # even the move waits for the person
    if "status" in fields and target is not None:
        out["moved_to"] = target.get("name") or target["id"]
    try:
        await _write(agent, ["comment"], "POST", _sp(agent, "tickets", t["id"], "comments"),
                     json_body={"body": f"proposed done: {note}" if note else "proposed done"},
                     summary=f"commentare {t['key']}", target=t["key"])
    except ApiError:
        out["comment_posted"] = False
    await _push_proposed_done(agent, t, note)
    return JSONResponse(out, status_code=202)


@router.post("/v1/work/agent/tickets/{ref}/transition")
async def agent_transition(ref: str, body: Dict[str, Any] = Body(...), agent: Agent = Depends(agent_caller)):
    t = await _ticket(agent, ref)
    wf = await _workflow(agent, t["project_id"])
    want = str(body.get("status") or "").strip().lower()
    st = next((s for s in wf if s["id"] == want or str(s.get("name") or "").lower() == want), None)
    if st is None:
        raise ApiError(422, "tickets.bad_status", "unknown status: " + ", ".join(s["id"] for s in wf))
    op = "close" if st["category"] in _FINAL else "transition"
    if op == "close":
        from .. import blind_verify
        bm = blind_verify.mode()
        ev = body.get("evidence") if isinstance(body.get("evidence"), list) else []
        line = blind_verify.ticket_note(bm, True, [str(x) for x in ev])
        if bm == "shadow":                  # CREW_BLIND_VERIFIER=shadow: only record what `on` would do
            log.info("blind verifier (shadow): %s move to final would be proposed, evidence refs=%d", t.get("key"), len(ev))
        if line is not None:                # `on`: a model never closes a ticket; a person does, with the references beside it
            return await _propose_done(agent, t, wf, st, (str(body.get("note") or "") + " " + line).strip())
    if op == "close" and proposed_done_enabled():
        return await _propose_done(agent, t, wf, st, str(body.get("note") or ""))
    return await _write(agent, [op], "PATCH", _sp(agent, "tickets", t["id"]),
                        json_body={"status": st["id"], "version": t["version"]},
                        summary=f"spostare {t['key']} in «{st.get('name') or st['id']}»", target=t["key"])


@router.patch("/v1/work/agent/tickets/{ref}")
async def agent_update(ref: str, body: Dict[str, Any] = Body(...), agent: Agent = Depends(agent_caller)):
    t = await _ticket(agent, ref)
    fields = {k: body[k] for k in ("title", "body", "priority", "labels", "assignee", "due", "type")
              if k in body}
    if not fields:
        raise ApiError(422, "agent.nothing_to_change", "title, body, priority, labels, assignee, due or type")
    mine = agent.person in (t.get("reporter"), t.get("assignee"))
    ops = ["edit_own" if mine else "edit_others"]
    if "assignee" in fields:
        a = str(fields.get("assignee") or "").lower()
        if a == "me":
            fields["assignee"] = a = agent.person
        if a and a != agent.person:
            ops.append("assign_others")
    return await _write(agent, ops, "PATCH", _sp(agent, "tickets", t["id"]),
                        json_body={**fields, "version": t["version"]},
                        summary=f"modificare {t['key']} ({', '.join(sorted(fields))})", target=t["key"])


@router.post("/v1/work/agent/tickets/{ref}/links", status_code=201)
async def agent_link(ref: str, body: Dict[str, Any] = Body(...), agent: Agent = Depends(agent_caller)):
    t = await _ticket(agent, ref)
    link = {k: body[k] for k in ("kind", "ref", "relation") if k in body}
    if str(link.get("kind") or "") not in ("pr", "commit", "branch", "url"):
        raise ApiError(422, "agent.bad_link", "agents link pr, commit, branch or url")
    return await _write(agent, ["link"], "POST", _sp(agent, "tickets", t["id"], "links"), json_body=link,
                        summary=f"collegare {link.get('kind')} a {t['key']}", target=t["key"])


# ── hand-off records (SPEC §427): new routes only, all 404 while AGENT_HANDOFF_RECORD is off ───────────────────
# An agent hands a ticket step to another agent it may consult; the record, its events and the assignee's reports
# live in eri-brain-api. A report never touches the ticket: a person closes it (SPEC §423).

async def _speaker(agent: Agent) -> Dict[str, Any]:
    """The stored agent this token speaks for (its identity on the record), else 403."""
    return await handoff.agent_of_token(agent.person, agent.space_id, agent.token_name)


async def _hcall(agent: Agent, method: str, path: str, ident: str, **kw) -> Any:
    return await client.call(method, path, as_user=agent.person, via=handoff.via_of(ident), **kw)


@router.post("/v1/work/agent/tickets/{ref}/handoff", status_code=201)
async def agent_handoff(ref: str, body: Dict[str, Any] = Body(...), agent: Agent = Depends(agent_caller)):
    handoff.need()
    _need(agent, "tickets.write")
    t = await _ticket(agent, ref)
    to = str(body.get("to") or "")
    if not to.strip():
        raise ApiError(422, "handoff.bad_agent", "to: the agent to hand the step to")
    who = await handoff.allowed_target(agent.person, agent.space_id, agent.token_name, to)
    caller, callee = who["caller"], who["callee"]
    payload = {"to": callee["id"], "mode": body.get("mode") or "work", "done_when": body.get("done_when"),
               "parent_assignment": body.get("parent_assignment"), "origin": body.get("origin")}
    d = await _hcall(agent, "POST", _sp(agent, "tickets", t["id"], "assignments"), caller["id"],
                     json={k: v for k, v in payload.items() if v is not None})
    a = (d or {}).get("assignment") or {}
    out: Dict[str, Any] = {"assignment": a}
    message = " ".join(str(body.get("message") or "").split())[:2000]
    if message:
        # the instruction is a comment on the ticket (the record keeps ids and states, not text)
        try:
            await _write(agent, ["comment"], "POST", _sp(agent, "tickets", t["id"], "comments"),
                         json_body={"body": f"hand-off to {callee.get('name') or callee['id']} "
                                            f"({a.get('mode')}): {message}"},
                         summary=f"commentare {t['key']}", target=t["key"])
        except ApiError:
            out["comment_posted"] = False
    out["woken"] = handoff.wake({**a, "space_id": agent.space_id, "message": message}, agent.person)
    return JSONResponse(out, status_code=201)


@router.get("/v1/work/agent/tickets/{ref}/assignments")
async def agent_ticket_assignments(ref: str, agent: Agent = Depends(agent_caller)):
    handoff.need()
    _need(agent, "tickets.read")
    t = await _ticket(agent, ref)
    return await _call(agent, "GET", _sp(agent, "tickets", t["id"], "assignments"))


@router.get("/v1/work/agent/assignments")
async def agent_assignments(request: Request, agent: Agent = Depends(agent_caller)):
    handoff.need()
    _need(agent, "tickets.read")
    keep = ("assignee", "status", "limit")
    params = {k: v for k, v in request.query_params.items() if k in keep}
    if params.get("assignee") == "me":
        params["assignee"] = (await _speaker(agent))["id"]
    return await _call(agent, "GET", _sp(agent, "assignments"), params=params)


@router.get("/v1/work/agent/assignments/{aid}")
async def agent_assignment(aid: str, agent: Agent = Depends(agent_caller)):
    handoff.need()
    _need(agent, "tickets.read")
    return await _call(agent, "GET", _sp(agent, "assignments", aid))


async def _push_handoff_problem(agent: Agent, a: Dict[str, Any], status: str, reason: str) -> None:
    """The «blocked» / «failed» card: one push to the person behind the requester, carrying the work space.
    Never raises (a former member is skipped, like the proposed-done push)."""
    from .. import notify, user_texts
    key = "handoff_blocked" if status == "blocked" else "handoff_failed"
    try:
        sp = spaces.notify_space(await spaces.for_person(agent.person, agent.space_id, agent.token_name or "agent"))
        await notify.notify(agent.person, {"title": user_texts.t(key + "_title", ref=a.get("ticket") or ""),
                                           "body": user_texts.t(key + "_body", agent=a.get("assignee") or "",
                                                                ref=a.get("ticket") or ""),
                                           "note": reason[:300]},
                            category="job", source="agent:handoff", space=sp)
    except Exception:  # noqa: BLE001
        log.warning("hand-off push skipped", exc_info=True)


@router.post("/v1/work/agent/assignments/{aid}/report")
async def agent_report(aid: str, body: Dict[str, Any] = Body(...), agent: Agent = Depends(agent_caller)):
    """The assignee reports on ITS OWN hand-off: running, done (with a result), blocked (with a reason: it posts
    a card — a comment on the ticket and a push), failed. eri-brain-api refuses anyone else's."""
    handoff.need()
    _need(agent, "tickets.write")
    me = await _speaker(agent)
    fields = {k: body[k] for k in ("status", "result", "outcome") if k in body}
    d = await _hcall(agent, "PATCH", _sp(agent, "assignments", aid), me["id"], json=fields)
    a = (d or {}).get("assignment") or {}
    if a.get("status") in ("blocked", "failed"):
        reason = str(a.get("outcome") or "")
        try:
            await _write(agent, ["comment"], "POST", _sp(agent, "tickets", a["ticket_id"], "comments"),
                         json_body={"body": f"{a['status']}: {reason}" if reason else a["status"]},
                         summary=f"commentare {a.get('ticket')}", target=str(a.get("ticket")))
        except ApiError:
            pass
        await _push_handoff_problem(agent, a, a["status"], reason)
    return {"assignment": a}


@router.get("/v1/work/agent/approvals/{approval_id}")
async def agent_approval(approval_id: str, wait: float = Query(0, ge=0, le=WAIT_MAX_S),
                         agent: Agent = Depends(agent_caller)):
    """Where an approval asked by this token's person stands; `wait` ≤ 60 s
    long-polls until it is decided."""
    deadline = time.monotonic() + wait
    while True:
        r = approvals.get(approval_id)
        if not r or r.get("kind") != KIND or r.get("space_id") != agent.space_id \
                or r.get("requested_by") != agent.person:
            raise ApiError(404, "agent.approval_not_found", "approval not found")
        if r.get("status") != "pending" or time.monotonic() >= deadline:
            return {"id": r["id"], "status": r["status"], "result": r.get("result"),
                    "operation": r.get("verb"), "target": r.get("arg")}
        await asyncio.sleep(1.0)


# ── the policy, for the space's people ────────────────────────────────────────

@router.get("/v1/app/spaces/{space_id}/agent-policy")
async def read_policy(space_id: str, p: Principal = Depends(require_principal)):
    sp = getattr(p, "space", None)
    if sp is None or sp.id != space_id:
        raise ApiError(404, "space.not_found", "space not found")
    return {"space_id": space_id, "policy": get_policy(space_id), "defaults": DEFAULT_POLICY,
            "can_edit": sp.manager}


@router.put("/v1/app/spaces/{space_id}/agent-policy")
async def write_policy(space_id: str, body: Dict[str, Any] = Body(...),
                       p: Principal = Depends(require_principal)):
    sp = getattr(p, "space", None)
    if sp is None or sp.id != space_id:
        raise ApiError(404, "space.not_found", "space not found")
    if not sp.manager:
        raise ApiError(403, "space.forbidden", "owners and admins set the agents' policy")
    policy = validate_policy(body.get("policy", body))
    set_policy(space_id, policy, spaces.person(p))
    return {"space_id": space_id, "policy": policy, "defaults": DEFAULT_POLICY, "can_edit": True}
