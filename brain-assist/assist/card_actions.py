# SPDX-License-Identifier: MPL-2.0
"""Actions in OpenUI cards (#354): «Segna fatto», «Sposta a domani», small
forms. A card NEVER executes anything: a tapped action becomes an approval
request (approvals.py, kind `ui_action`), the same Approva/Nega card or phone
push as the other writes, and only an approval runs the tool.

Where each check happens:
1. Store time (`mostra_ui`, openui.parse → `check`): the tool is in CARD_TOOLS
   (a short whitelist), the turn could call it itself (offered, allowed by
   the agent and the space: `ToolContext.may_call`), every argument is in the
   tool's schema below with a valid value, nothing looks like a secret, at
   most MAX_ACTIONS. The validated actions are FROZEN in the artifact
   (`actions`, ids a1…): the page only shows them. So is the turn's custom
   agent (`agent_id`), if any.
2. Click (`request`, from the app/web route or a numbered WhatsApp reply):
   the caller must see the artifact and own it; the action id must be one of
   the frozen ones; form values only for the fields that action declared
   (`campi`), validated like the arguments, never overriding a frozen one;
   the tool is re-checked against the CALLER's principal (visible tools,
   space rules) AND against the card's custom agent as it is NOW (`agent_ok`:
   an agent whose tools no longer include it, deleted or no longer usable by
   the caller refuses it). The person and the space come from the authenticated
   caller, never from the card. An action already executed is refused
   (replay); one already waiting is the same request (approvals dedup).
3. Approval (`approvals.decide`): nonce, the approver's token, expiry,
   single use. Execution (`execute_approved`) rebuilds the principal (a work
   space's only while the person still belongs to it), re-checks the tool and
   the agent's permission again (it may have changed while waiting) and runs
   it through the dispatcher (`orchestrator._exec_tool`, SPEC §218: idempotency key per approval), then notes the outcome in the conversation.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from . import approvals

log = logging.getLogger("brain-assist.card_actions")

KIND = "ui_action"
MAX_ACTIONS = 6
LABEL_CHARS = 60
FORM_CHARS = 200

# tool -> argument -> kind; `required`; `form`: the arguments a form may fill;
# `ok`: how the tool's answer starts when it did the write.
CARD_TOOLS: Dict[str, Dict[str, Any]] = {
    "task_update": {"args": {"id": "ref", "done": "bool", "due_date": "date", "time": "time"},
                    "required": ("id",), "form": ("due_date", "time"),
                    "ok": ("Task completato", "Task aggiornato", "Fatto:")},
    "task_add": {"args": {"title": "text", "due_date": "date", "time": "time", "list": "name"},
                 "required": ("title",), "form": ("title", "due_date", "time"),
                 "ok": ("Task creato",)},
}

_REF = re.compile(r"^[A-Za-z0-9#:_.\-]{1,40}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_ID = re.compile(r"^a[1-9]\d?$")
# What a credential looks like (keys, tokens, JWTs, long opaque strings):
# a card shows its arguments, so nothing of the sort may ride in one.
_SECRET = re.compile(r"(sk-[A-Za-z0-9]|gh[pousr]_|github_pat_|xox[abprs]-|AKIA[0-9A-Z]{8}|bearer\s|"
                     r"eyJ[\w-]{8,}\.|-----BEGIN|[A-Za-z0-9+/_=\-]{32,})", re.I)


class ActionInvalid(ValueError):
    """Why an action is refused (for the model at store time, the client at click)."""


def _value(kind: str, v: Any, name: str) -> Any:
    if kind == "bool":
        if not isinstance(v, bool):
            raise ActionInvalid(f"{name}: true or false")
        return v
    if not isinstance(v, str):
        raise ActionInvalid(f"{name}: a string")
    v = " ".join(v.split())
    if _SECRET.search(v):
        raise ActionInvalid(f"{name}: looks like a secret, not allowed in a card")
    if kind == "ref" and _REF.match(v):
        return v
    if kind == "date" and _DATE.match(v):
        try:
            date.fromisoformat(v)
            return v
        except ValueError:
            pass
    if kind == "time" and _TIME.match(v):
        return v
    if kind == "text" and 0 < len(v) <= 200:
        return v
    if kind == "name" and 0 < len(v) <= 80:
        return v
    raise ActionInvalid(f"{name}: not a valid {kind}")


def check(label: Any, ctx: Any, may_call: Any = None) -> Dict[str, Any]:
    """A card action as the model wrote it -> the frozen action (no id yet)."""
    if not isinstance(label, str) or not 0 < len(label.strip()) <= LABEL_CHARS:
        raise ActionInvalid(f"the button text is 1-{LABEL_CHARS} characters")
    if not isinstance(ctx, dict) or set(ctx) - {"tool", "args", "campi"}:
        raise ActionInvalid("the action is {tool: \"...\", args: {...}, campi?: [...]}")
    tool = ctx.get("tool")
    spec = CARD_TOOLS.get(tool) if isinstance(tool, str) else None
    if spec is None:
        raise ActionInvalid(f"tool not allowed in a card: use one of {', '.join(CARD_TOOLS)}")
    if may_call is not None and not may_call(tool):
        raise ActionInvalid(f"{tool} is not available in this conversation")
    raw = ctx.get("args") or {}
    if not isinstance(raw, dict):
        raise ActionInvalid("args is an object")
    extra = set(raw) - set(spec["args"])
    if extra:
        raise ActionInvalid(f"{tool}: argument(s) not allowed in a card: {', '.join(sorted(extra))}")
    args = {k: _value(spec["args"][k], v, k) for k, v in raw.items()}
    campi = ctx.get("campi") or []
    if not isinstance(campi, list) or not all(isinstance(c, str) for c in campi):
        raise ActionInvalid("campi is a list of field names")
    bad = [c for c in campi if c not in spec["form"] or c in args]
    if bad:
        raise ActionInvalid(f"{tool}: form fields allowed: {', '.join(spec['form'])} "
                            f"(not already in args), not {', '.join(bad)}")
    missing = [r for r in spec["required"] if r not in args and r not in campi]
    if missing:
        raise ActionInvalid(f"{tool}: missing {', '.join(missing)}")
    return {"label": " ".join(label.split()), "tool": tool, "args": args,
            "campi": list(dict.fromkeys(campi))}


def frozen(content: str) -> List[Dict[str, Any]]:
    """The actions frozen in a stored `ui` artifact ([] when none)."""
    try:
        acts = json.loads(content).get("actions") or []
    except (ValueError, AttributeError):
        return []
    return [a for a in acts if isinstance(a, dict) and _ID.match(str(a.get("id") or ""))] \
        if isinstance(acts, list) else []


def resolve(content: str, action_id: Any, form: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(action, final args) for a click, or ActionInvalid. Everything is
    re-validated: the stored content is ours, but checks are cheap."""
    if not isinstance(action_id, str) or not _ID.match(action_id):
        raise ActionInvalid("unknown action")
    act = next((a for a in frozen(content) if a.get("id") == action_id), None)
    if act is None:
        raise ActionInvalid("unknown action")
    again = check(act.get("label"), {"tool": act.get("tool"), "args": act.get("args") or {},
                                     "campi": act.get("campi") or []})
    form = form or {}
    if not isinstance(form, dict) or len(form) > 4:
        raise ActionInvalid("form: at most 4 fields")
    extra = set(form) - set(again["campi"])
    if extra:
        raise ActionInvalid(f"form field(s) not declared by this action: {', '.join(sorted(extra))}")
    spec = CARD_TOOLS[again["tool"]]
    args = dict(again["args"])
    for k in again["campi"]:
        v = form.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            raise ActionInvalid(f"fill in: {k}")
        if isinstance(v, str) and len(v) > FORM_CHARS:
            raise ActionInvalid(f"{k}: too long")
        args[k] = _value(spec["args"][k], v, k)
    missing = [r for r in spec["required"] if r not in args]
    if missing:
        raise ActionInvalid(f"fill in: {', '.join(missing)}")
    return again, args


def _payload_key(art_id: str, version: int, action_id: str, args: Dict[str, Any]) -> str:
    return json.dumps({"artifact": art_id, "version": version, "action": action_id, "args": args},
                      sort_keys=True, ensure_ascii=False)


def _executed(p: Any, payload: Dict[str, Any]) -> bool:
    """Replay: this exact action (same card, version, arguments) already ran."""
    who_w, who_a = approvals._mine_sql(p)
    rows = approvals._rows(f"SELECT payload FROM approvals WHERE {who_w} AND kind=? AND status='executed'",
                           (*who_a, KIND))
    key = payload["card"]
    for r in rows:
        try:
            if json.loads(r.get("payload") or "{}").get("card") == key:
                return True
        except ValueError:
            continue
    return False


def tool_ok(p: Any, tool: str) -> bool:
    """The caller could have this tool called for them (same filters as a turn)."""
    from . import spaces
    from .tool_core import REGISTRY, visible
    return tool in CARD_TOOLS and tool in REGISTRY and bool(visible([tool], p)) \
        and spaces.tool_allowed(p, tool)


def card_agent(content: str, art: Dict[str, Any]) -> str:
    """The custom agent the card was made by: frozen in it (`agent_id`), or —
    for cards stored before that — the agent the conversation is bound to."""
    try:
        aid = json.loads(content).get("agent_id")
    except (ValueError, AttributeError):
        aid = None
    if isinstance(aid, str) and aid:
        return aid
    cid = art.get("conversation_id")
    if not cid:
        return ""
    from .history import service as history
    conv = history.store().get_conversation(cid) or {}
    aid = (conv.get("meta") or {}).get("agent_id")
    return aid if isinstance(aid, str) else ""


async def agent_ok(p: Any, agent_id: str, tool: str) -> bool:
    """The card's custom agent still allows `tool` (no agent = no extra limit).
    Checked at the tap and again at execution, not only when the card was
    stored: an agent deleted, archived, no longer usable by the caller or
    whose tool list dropped the tool refuses it."""
    if not agent_id:
        return True
    from .agents import service as agents
    from .history import service as history
    a = agents.store().get(agent_id)
    if a is None or a.get("archived") or not agents.can_use(a, await history.access(p)):
        return False
    return agents._turn_of(a).allows(tool)


EXEC_TIMEOUT_S = 30.0       # the card's own cap, as before the dispatcher (the model default is shorter)


def _raised_text(tool: str, out: str) -> str:
    """The text a card showed when the handler RAISED, kept as it was before the dispatcher:
    `errore (<ExceptionType>)`. The dispatcher words it `<tool>: errore (code: message).`,
    `<tool>: errore (Type).` or `<tool>: tempo scaduto (N s).`; anything else (a refusal the
    handler returned) is the handler's own text and stays."""
    if out.startswith(f"{tool}: tempo scaduto"):
        return "errore (TimeoutError)"
    pre = f"{tool}: errore ("
    if out.startswith(pre) and out.endswith(")."):
        inner = out[len(pre):-2]
        return "errore (ApiError)" if ": " in inner else f"errore ({inner})"
    return out


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


async def request(p: Any, art: Dict[str, Any], version: Dict[str, Any], action_id: Any, form: Any,
                  channel: Dict[str, Any]) -> Dict[str, Any]:
    """A tapped action -> an approval request. `art`/`version` already
    checked as visible to `p` by the caller. Raises Refused."""
    from . import spaces
    if (art.get("type") or version.get("type")) != "ui":
        raise Refused(422, "card.not_a_card", "not an OpenUI card")
    if art.get("owner") != p.user_id or (art.get("space_id") or None) != spaces.space_id(p):
        raise Refused(403, "card.not_yours", "only the person the card was made for can use its actions")
    try:
        act, args = resolve(str(version.get("content") or ""), action_id, form)
    except ActionInvalid as e:
        raise Refused(422, "card.action_invalid", str(e))
    if not tool_ok(p, act["tool"]):
        raise Refused(403, "card.tool_not_allowed", f"{act['tool']} is not available to you here")
    agent_id = card_agent(str(version.get("content") or ""), art)
    if not await agent_ok(p, agent_id, act["tool"]):
        raise Refused(403, "card.agent_not_allowed",
                      f"{act['tool']} is not allowed for the agent that made this card")
    if not approvals.available():
        raise Refused(503, "card.no_approvals", "approvals are not configured on this server")
    v = int(version.get("version") or 0)
    payload = {"tool": act["tool"], "args": args, "artifact_id": art["id"], "version": v,
               "action_id": action_id, "conversation_id": art.get("conversation_id"),
               "agent_id": agent_id,
               "card": _payload_key(art["id"], v, action_id, args)}
    if _executed(p, payload):
        raise Refused(409, "card.already_done", "this action was already approved and executed")
    params = dict(args)
    res = await approvals.create_custom(
        p, {**channel, "conversation_id": art.get("conversation_id")}, None, KIND, act["tool"],
        act["label"], act["label"], payload,
        f"{approvals.assistant_name(p.user_id)}: «{act['label']}»",
        "Dalla scheda nella chat. Non è stato eseguito nulla: si esegue solo se approvi.",
        "openui", params=params)
    out = {"status": res.get("status")}
    row = res.get("row") or {}
    if row.get("id"):
        out["approval_id"] = row["id"]
    if "inline" in res:
        out["inline"] = bool(res.get("inline"))
    return out


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Executor of kind `ui_action`: the FROZEN tool and arguments, as the
    person who asked, with the same checks as a model call."""
    from . import spaces
    from .auth import Principal
    from .errors import ApiError
    from .tool_core import ToolContext
    pl = json.loads(row.get("payload") or "{}")
    label = row.get("label") or "azione"
    tool, args = str(pl.get("tool") or ""), pl.get("args") or {}
    try:
        if row.get("space_id"):
            p = await spaces.for_person(str(row.get("requested_by") or ""), row["space_id"],
                                        row.get("token_name") or "card")
        else:
            o = row["owner"]
            p = Principal(user_id=o, scopes=(o,), token_name=row.get("token_name") or "", declared_scope=o,
                          display_name=o)
    except ApiError as e:
        return False, f"Non riuscito: {label}", e.message
    if not tool_ok(p, tool):
        return False, f"Non riuscito: {label}", "strumento non più disponibile"
    if not await agent_ok(p, str(pl.get("agent_id") or ""), tool):
        return False, f"Non riuscito: {label}", "strumento non più consentito all'agente"
    # SPEC §218 / undo-log design: the SAME dispatcher as a model call (`orchestrator._exec_tool`),
    # never `handler(...)` directly: idempotency claim, space context, timeout, the tool log line
    # and whatever the dispatcher gains later. The scope is the approval row, so a second run of
    # the same approval (a re-sent decide, a flaky client) is answered, not executed again.
    from . import orchestrator
    scope = f"card:{row['id']}"
    ctx = ToolContext(principal=p, turn_id=f"card-{row['id'][:8]}", idem_scope=scope,
                      channel={"channel": "card", "conversation_id": pl.get("conversation_id"),
                               "idem_scope": scope, "tool_timeout_s": EXEC_TIMEOUT_S})
    call = {"id": f"card-{row['id']}", "function": {"name": tool, "arguments": json.dumps(args, ensure_ascii=False)}}
    try:
        _cid, _name, out, ok, _ms, entry = await orchestrator._exec_tool(ctx, call)
        idem = entry.get("idempotency")
        # a replay is the first run's outcome (the dispatcher says «already ran»), not a failure
        ok = (idem == "replay") if idem else bool(ok) and str(out).startswith(CARD_TOOLS[tool]["ok"])
        if not ok and not idem:
            out = _raised_text(tool, str(out))
    except Exception as e:  # noqa: BLE001 - the outcome must reach the person
        log.exception("card action %s failed", tool)
        out, ok = f"errore ({type(e).__name__})", False
    cid = pl.get("conversation_id")
    if cid:
        from .history import service as history
        history.append_note(cid, row["owner"], f"{'Fatto' if ok else 'Non riuscito'}: {label}\n\n{out}",
                            "card_action", {"approval_id": row["id"], "ok": ok})
    return ok, f"{'Fatto' if ok else 'Non riuscito'}: {label}", str(out)


approvals.register_executor(KIND, execute_approved)
