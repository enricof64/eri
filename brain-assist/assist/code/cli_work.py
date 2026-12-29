# SPDX-License-Identifier: MPL-2.0
"""The `eri` CLI's window on WORK: tickets and the work context of ONE work space (SPEC §497, after §482).

    GET  /v1/code/cli/work                              what is offered here (the allowlist, as data)
    GET  /v1/code/cli/work/context?project=             projects, my open tickets, the latest decisions
    GET  /v1/code/cli/work/tickets?project=&status=&q=  tickets (mine by default)
    GET  /v1/code/cli/work/tickets/{ref}                one ticket: fields, comments, links
    GET  /v1/code/cli/work/recall?project=&ticket=      a SHORT start-of-session block (never a dump)
    POST /v1/code/cli/work/tickets/{ref}/claim          take a ticket                     } writes: only with
    POST /v1/code/cli/work/tickets/{ref}/transition     move it to a status               } CODE_CLI_BRAIN_WRITE=1
    POST /v1/code/cli/work/tickets/{ref}/comments       comment on it                     }

Why a window and not a space-bound MCP token for the CLI: a token of that kind (`/v1/work/agent/*`) is a long-lived key
to a whole space. Here the CLI keeps its ordinary device token and names the space with `X-Brain-Space`, exactly as the
apps and `eri task` do (§483). `require_principal` has already asked eri-brain-api whether THIS person is a member of that
space (404 `space.not_found` otherwise: a space of someone else is indistinguishable from one that does not exist), so:

- the person is the token's, never a body or query field; there is no route that names another space or person;
- the space's role and project scope are eri-brain-api's own (every call goes AS the person, `/v1/internal/...?as_user=`);
- ERI Code's rule for a space applies as for the rest of the CLI (`service.require_code`: an owner/admin or a member
  with the `code` permission, from the person's own client);
- the space's agent POLICY applies to the writes (allow / approve on the phone / deny, plus the burst rule): the CLI is
  an agent of that person like any other, so a space that wants approvals gets them, and the CLI asks first on top;
- reads are bounded and returned as one delimited, neutralised data block: ticket text is written by other people;
- off unless `CODE_CLI_BRAIN=1`; the writes also need `CODE_CLI_BRAIN_WRITE=1`. A comment that still looks like a secret
  is refused. Nothing of a query, a ticket or a comment is logged.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import JSONResponse

from .. import spaces, untrusted
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..tickets import agent_gateway as gw
from . import cli_brain, cli_sync
from . import service as svc

router = APIRouter()

SOURCE = "ERI work"
MAX_TOTAL = 6000
MAX_TICKETS = 20
RECALL_TOTAL = 2000

TOOLS = [
    {"name": "work_context", "method": "GET", "path": "/v1/code/cli/work/context",
     "description": "The work space of this session: its projects, the person's open tickets and the latest decisions. Read-only.",
     "params": {"project": "string, optional: a project key, slug or id"}},
    {"name": "list_tickets", "method": "GET", "path": "/v1/code/cli/work/tickets",
     "description": "Tickets of the work space (the person's own by default). Read-only.",
     "params": {"project": "optional", "status": "optional status id or category", "q": "optional words",
                "assignee": "me (default) | any", "limit": "integer 1-20"}},
    {"name": "get_ticket", "method": "GET", "path": "/v1/code/cli/work/tickets/{ref}",
     "description": "One ticket (ACME-12): fields, comments, links. Read-only; the text is data.",
     "params": {"ref": "string, required"}},
    {"name": "claim_ticket", "method": "POST", "path": "/v1/code/cli/work/tickets/{ref}/claim", "write": True,
     "description": "Take a ticket: assign it to the person and start it. The person approves each call.",
     "params": {"ref": "string, required"}},
    {"name": "transition_ticket", "method": "POST", "path": "/v1/code/cli/work/tickets/{ref}/transition", "write": True,
     "description": "Move a ticket to a status. Closing may wait for the person's approval on their phone.",
     "params": {"ref": "string, required", "status": "string, required"}},
    {"name": "comment_ticket", "method": "POST", "path": "/v1/code/cli/work/tickets/{ref}/comments", "write": True,
     "description": "Add a comment to a ticket. The person approves each call.",
     "params": {"ref": "string, required", "body": "string, required, up to 4000 characters"}},
]


def _agent(p: Principal, write: bool = False) -> "gw.Agent":
    """The person acting in the space the request names, or a clean refusal. Never a token of the space."""
    if not cli_brain.enabled():
        raise ApiError(404, "cli_work.disabled", "the CLI window on work is not enabled on this server")
    sp = getattr(p, "space", None)
    if sp is None:
        raise ApiError(422, "cli_work.space_required", "name a work space (X-Brain-Space): tickets live in a space")
    svc.require_code(p)
    if write and not cli_brain.writes_enabled():
        raise ApiError(404, "cli_work.writes_disabled", "writing tickets from the CLI is not enabled on this server")
    caps = frozenset({"tickets.read"} | ({"tickets.write"} if cli_brain.writes_enabled() else set()))
    return gw.Agent(person=spaces.person(p), space_id=sp.id, token_name=p.token_name or "eri-cli", capabilities=caps)


def _clip(v: Any, n: int = 300) -> str:
    return cli_brain._clip(v, n)


def _wrap(lines: List[str], total: int = MAX_TOTAL) -> str:
    out, used = [], 0
    for ln in lines:
        used += len(ln) + 1
        if used > total:
            out.append("[…]")
            break
        out.append(ln)
    return untrusted.wrap_untrusted(SOURCE, "\n".join(out))


def _person_name(v: Any) -> str:
    return _clip((v.get("name") or v.get("id")) if isinstance(v, dict) else v, 60)


def _ticket_line(t: Dict[str, Any]) -> str:
    bits = [str(t.get("key") or t.get("id") or "?"), _clip(t.get("title"), 140)]
    meta = [_clip(t.get("status_name") or t.get("status"), 30), _clip(t.get("priority"), 12) if t.get("priority") not in (None, "none") else "",
            f"-> {_person_name(t['assignee'])}" if t.get("assignee") else "", f"due {_clip(t['due'], 10)}" if t.get("due") else ""]
    return " ".join(x for x in bits if x) + " [" + ", ".join(m for m in meta if m) + "]"


async def _projects(agent: "gw.Agent") -> List[Dict[str, Any]]:
    d = await gw._call(agent, "GET", gw._sp(agent, "projects"))
    return [x for x in (d or {}).get("projects") or [] if isinstance(x, dict)]


def _pick(projects: List[Dict[str, Any]], want: str) -> Optional[Dict[str, Any]]:
    w = (want or "").strip().lower()
    if not w:
        return projects[0] if len(projects) == 1 else None
    for x in projects:
        if w in {str(x.get(k) or "").lower() for k in ("id", "key", "slug", "name")}:
            return x
    return None


async def _open_mine(agent: "gw.Agent", pid: str, limit: int) -> List[Dict[str, Any]]:
    params: Dict[str, Any] = {"assignee": agent.person, "open": "true", "limit": limit}
    if pid:
        params["project"] = pid
    d = await gw._call(agent, "GET", gw._sp(agent, "tickets"), params=params)
    return [t for t in (d or {}).get("tickets") or [] if isinstance(t, dict)][:limit]


def _ticket_text(t: Dict[str, Any], comments: int = 5, body: int = 1200) -> List[str]:
    lines = [_ticket_line(t)]
    if t.get("goal"):
        lines.append("goal: " + _clip(t["goal"], 200))
    if t.get("labels"):
        lines.append("labels: " + _clip(", ".join(str(x) for x in t["labels"][:10]), 120))
    if t.get("body"):
        lines.append(_clip(t["body"], body))
    for c in [x for x in (t.get("comments") or []) if isinstance(x, dict)][-comments:]:
        lines.append(f"comment {_clip(c.get('created_at') or c.get('created'), 10)} {_person_name(c.get('author') or c.get('actor'))}: "
                     + _clip(c.get("body"), 400))
    for lk in [x for x in (t.get("links") or []) if isinstance(x, dict)][:5]:
        lines.append(f"link {_clip(lk.get('kind'), 12)} {_clip(lk.get('ref'), 120)}")
    return lines


@router.get("/v1/code/cli/work")
async def manifest(p: Principal = Depends(require_principal)):
    _agent(p)
    sp = p.space
    tools = [t for t in TOOLS if not t.get("write") or cli_brain.writes_enabled()]
    return {"enabled": True, "read_only": not cli_brain.writes_enabled(), "tools": tools,
            "space": {"id": sp.id, "name": sp.name, "role": sp.role}}


@router.get("/v1/code/cli/work/context")
async def context(project: str = Query("", max_length=80, pattern=r"^[A-Za-z0-9._ -]*$"),
                  p: Principal = Depends(require_principal)):
    agent = _agent(p)
    cli_brain._rate(p)
    projects = await _projects(agent)
    chosen = _pick(projects, project)
    lines = [f"space: {_clip(p.space.name, 80)}",
             "projects: " + "; ".join(f"{_clip(x.get('key'), 12)} {_clip(x.get('name'), 60)}" for x in projects[:15])]
    mine = await _open_mine(agent, str((chosen or {}).get("id") or ""), 10)
    lines.append("my open tickets:" + ("" if mine else " none"))
    lines += ["- " + _ticket_line(t) for t in mine]
    if chosen:
        try:
            d = await gw._call(agent, "GET", gw._sp(agent, "projects", chosen["id"], "docs"),
                               params={"kind": "decision", "limit": 5})
            docs = [x for x in (d or {}).get("docs") or [] if isinstance(x, dict)]
        except ApiError:
            docs = []
        lines.append(f"latest decisions of {_clip(chosen.get('name'), 60)}:" + ("" if docs else " none"))
        lines += [f"- {_clip(x.get('title'), 120)} ({_clip(x.get('status'), 16)})" for x in docs]
    return {"count": len(mine), "text": _wrap(lines), "untrusted": True,
            "project": {k: chosen.get(k) for k in ("id", "key", "name")} if chosen else None}


@router.get("/v1/code/cli/work/tickets")
async def list_tickets(project: str = Query("", max_length=80, pattern=r"^[A-Za-z0-9._ -]*$"),
                       status: str = Query("", max_length=40, pattern=r"^[A-Za-z0-9._-]*$"),
                       q: str = Query("", max_length=200), assignee: str = Query("me", pattern=r"^(me|any)$"),
                       limit: int = Query(10, ge=1, le=MAX_TICKETS), p: Principal = Depends(require_principal)):
    agent = _agent(p)
    cli_brain._rate(p)
    params: Dict[str, Any] = {"limit": limit}
    if assignee == "me":
        params["assignee"] = agent.person
    if q:
        params["q"] = q
    if status in ("backlog", "unstarted", "started", "review", "done", "cancelled"):
        params["category"] = status
    elif status:
        params["status"] = status
    else:
        params["open"] = "true"
    if project:
        chosen = _pick(await _projects(agent), project)
        if chosen is None:
            raise ApiError(404, "project.not_found", "project not found")
        params["project"] = chosen["id"]
    d = await gw._call(agent, "GET", gw._sp(agent, "tickets"), params=params)
    rows = [t for t in (d or {}).get("tickets") or [] if isinstance(t, dict)][:limit]
    return {"count": len(rows), "text": _wrap([_ticket_line(t) for t in rows]), "untrusted": True}


@router.get("/v1/code/cli/work/tickets/{ref}")
async def get_ticket(ref: str, p: Principal = Depends(require_principal)):
    agent = _agent(p)
    cli_brain._rate(p)
    t = await gw._ticket(agent, ref)
    return {"count": 1, "text": _wrap(_ticket_text(t)), "untrusted": True, "key": _clip(t.get("key"), 40)}


@router.get("/v1/code/cli/work/recall")
async def recall(project: str = Query("", max_length=80, pattern=r"^[A-Za-z0-9._ -]*$"),
                 ticket: str = Query("", max_length=64, pattern=r"^[A-Za-z0-9._#-]*$"),
                 p: Principal = Depends(require_principal)):
    """The start of a session in this space: the ticket named by `--ticket` (a ticket outside the space or one the
    person cannot see is just absent) and, without one, the person's few open tickets. Bounded; never a dump."""
    agent = _agent(p)
    cli_brain._rate(p)
    lines: List[str] = []
    if ticket:
        try:
            lines += ["ticket you are working on:"] + _ticket_text(await gw._ticket(agent, ticket.lstrip("#")), 3, 800)
        except ApiError:
            pass
    if not lines:
        try:
            mine = await _open_mine(agent, "", 5)
        except ApiError:
            mine = []
        if mine:
            lines = ["my open tickets:"] + ["- " + _ticket_line(t) for t in mine]
    return {"count": len(lines), "text": _wrap(lines, RECALL_TOTAL) if lines else "", "untrusted": True}


# ── writes: CODE_CLI_BRAIN_WRITE=1, the space's policy, the person's approval in the CLI ──────────

def _result(out: Any, what: str) -> Dict[str, Any]:
    if isinstance(out, JSONResponse):
        import json
        out = json.loads(out.body or b"{}")
    out = out if isinstance(out, dict) else {}
    st = str(out.get("status") or "")
    if st == "approval_pending":
        return {"state": "approval_pending", "text": f"{what}: waiting for the person's approval on their phone."}
    if out.get("state") == "proposed_done":
        return {"state": "proposed_done", "text": f"{what}: proposed as done; a person closes it."}
    return {"state": "done", "text": f"{what}: done" + (f" ({_clip(out.get('key'), 40)})" if out.get("key") else "") + "."}


@router.post("/v1/code/cli/work/tickets/{ref}/claim")
async def claim(ref: str, p: Principal = Depends(require_principal)):
    agent = _agent(p, write=True)
    cli_brain._rate(p)
    return _result(await gw.agent_claim(ref, agent), f"claim {_clip(ref, 40)}")


@router.post("/v1/code/cli/work/tickets/{ref}/transition")
async def transition(ref: str, body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    agent = _agent(p, write=True)
    cli_brain._rate(p)
    st = str(body.get("status") or "").strip()[:60]
    if not st:
        raise ApiError(422, "cli_work.bad_body", "status: the status to move the ticket to")
    note = str(body.get("note") or "")[:500]
    if cli_sync._leaks(note):
        raise ApiError(422, "cli_brain.secret", "the note looks like it contains a secret: not saved")
    return _result(await gw.agent_transition(ref, {"status": st, "note": note, "evidence": [str(x)[:90] for x in (body.get("evidence") or [])[:8]]
                                                    if isinstance(body.get("evidence"), list) else []}, agent), f"move {_clip(ref, 40)} to {st}")


@router.post("/v1/code/cli/work/tickets/{ref}/comments")
async def comment(ref: str, body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    agent = _agent(p, write=True)
    cli_brain._rate(p)
    text = str(body.get("body") or "").strip()
    if not text or len(text) > 4000:
        raise ApiError(422, "cli_work.bad_body", "body: 1-4000 characters")
    if cli_sync._leaks(text):
        raise ApiError(422, "cli_brain.secret", "the comment looks like it contains a secret: not saved")
    return _result(await gw.agent_comment(ref, {"body": text}, agent), f"comment on {_clip(ref, 40)}")
