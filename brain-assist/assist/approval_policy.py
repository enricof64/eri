# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic approval policy (SPEC §225): fewer questions, same safety.

A request for approval is resolved to one of four actions by a TABLE, never by
a model:

| action             | meaning                                                              |
|--------------------|----------------------------------------------------------------------|
| `ask`              | the owner is asked (the default for everything)                      |
| `auto`             | runs now, recorded as approved by `policy:<rule>`                    |
| `auto_after_first` | `auto`, but only after the owner approved the SAME class by hand in  |
|                    | the last `AFTER_FIRST_WINDOW_S` and has not refused it since         |
| `never`            | always asked, nothing can widen it (also: the NEVER lists below)     |

What the decision reads: the approval kind, the class (`mcp:<server>.<tool>`),
the STRUCTURAL fingerprint of the arguments (key names and value types, never
the values), who asks and where. It never reads the label, the title, the
body, the conversation or any tool output: a prompt-injected text has no way
into it. Rules are configuration (`approval_policy.json`, changed only by the
owner's approver token through `PUT /v1/app/approval-policy`, every change
logged); a tool argument cannot create or widen one.

Only MCP tools that declare `readOnlyHint: true` can ever be `auto` (the name lists are a backstop). Server actions (`ops`), ERI Code, browser
steps and every other kind are `never`: they send, delete, publish, write on
the host or leave it. A tool whose name says it removes, sends, pays,
publishes, shares, installs, resets or touches credentials is `never` even if
a rule says `auto`; so is the confirm step of a two-step tool and any call
carrying a token argument.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from . import approvals, authz, spaces
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.approval_policy")

ASK, AUTO, AUTO_AFTER_FIRST, NEVER = "ask", "auto", "auto_after_first", "never"
ACTIONS = (ASK, AUTO, AUTO_AFTER_FIRST, NEVER)
AFTER_FIRST_WINDOW_S = 24 * 3600.0
MAX_AUTO_PER_HOUR = 30            # past this the owner is asked again
MAX_HISTORY = 100
CLASS_RX = re.compile(r"^mcp:[a-z0-9][a-z0-9_.-]{0,118}$")

# Shipped rules (SPEC §225 / docs/design/2026-11-15-approval-policy.md): EMPTY.
# In 30 days no class reached the bar «at least 5 answered, all approved, read
# only or preview», so nothing is `auto` by default. The owner may add rules.
SHIPPED_RULES: Dict[str, str] = {}

# Tool names that mean a consequence that cannot be undone, or something that
# leaves the server or touches access. Matched on the tool name (and server
# slug): `never` wins over any rule. Words in English, Italian and French.
NEVER_NAME_RX = re.compile(
    r"(delete|remove|removal|rimoz|elimin|cancell|suppr|purge|wipe|drop|destroy|trash|forget|"
    r"send|invi[ao]|mail|publish|pubblic|post(?!a)|share|condivid|tweet|"
    r"pay|pag[ao]|buy|acquist|purchase|order|checkout|transfer|"
    r"password|credential|secret|token|key|login|logout|grant|revoke|permission|oauth|"
    r"install|deploy|restart|reboot|shutdown|reset|format|migrate|push|commit|merge|"
    r"conferm|confirm|import|sync|upload|download|exec|run|shell|command|write|"
    r"crea|create|update|aggiorna|modific|set_|add_|rename|move)", re.I)

# F1 (2026-11-16 review): action verbs with no «dangerous» word in them. Anchored at the start of the tool
# name (`reply_to`, `replyTo`) so that read tools such as `get_link` still pass.
NEVER_VERB_RX = re.compile(
    r"(?:^|\.)(?:repl[yi]|forward|inoltr|messag|notif|sav[ei]|salva|append|edit|patch|submit|book|prenot|"
    r"comment|archiv|assign|assegn|clos[ei]|chiud|approv|start|avvi|stop|ferm|kill|terminat|enable|disable|"
    r"attiv|disattiv|insert|store|unlock|lock|blocc|sblocc|turn|toggle|dial|call|chiam|eval|invoke|trigger|emit|"
    r"put|apply|schedule|pianific|remind|ricord|respond|rispond|accept|accett|reject|rifiut|cancel|flag|label|"
    r"tag|mark|segn|clear|empty|svuot|restore|ripristin|rollback|revert|overwrite|open|apri|press|click|type|"
    r"fill|enter|navigat|play|pause|speak|say|dispatch|enqueue|queue|spawn|launch|fire|activate|power|mute|"
    r"unmute|subscribe|follow|unfollow|join|leave|connect|disconnect|mount|unmount|link|unlink|bind|attach|"
    r"detach|ban|block|unblock|promote|demote|escalate)", re.I)


@dataclass(frozen=True)
class Decision:
    action: str                 # ask | auto
    rule: str = ""              # «auto:mcp:media.foo» when auto
    reason: str = ""            # one short phrase for the log

    @property
    def auto(self) -> bool:
        return self.action == AUTO


# ── store: config only ──────────────────────────────────────────────────────

def _path() -> str:
    return os.getenv("APPROVAL_POLICY_STORE", "").strip() or os.path.join(
        os.getenv("DATA_DIR", "/data").strip() or "/data", "approval_policy.json")


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("approval policy unreadable: ASK for everything")
        return {}


def _save(d: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def enabled() -> bool:
    """The kill switch. Read at every decision: turning it off is instant."""
    return _load().get("enabled") is True


def rules() -> Dict[str, str]:
    """Effective table: the shipped rules, overridden by the owner's. Invalid
    entries are dropped (an unknown action is `ask`)."""
    out = dict(SHIPPED_RULES)
    mine = _load().get("rules")
    if isinstance(mine, dict):
        for k, v in mine.items():
            if isinstance(k, str) and CLASS_RX.match(k) and v in ACTIONS:
                out[k] = v
    return out


def class_of(kind: str, arg: str) -> str:
    """`mcp:<server slug>.<tool>` for an MCP tool, `<kind>:<arg>` otherwise
    (those are `never`). Built from the registry's own names, not from text."""
    return f"{kind}:{(arg or '').lower()}"[:120]


# Kinds that are never automatic and never rememberable, by NAME (SPEC §232): a credential hand-off
# releases a secret only with the person's own unlock, so no rule, no «after first», no kill-switch
# state can turn it into anything but a question.
NEVER_KINDS = frozenset({"credential"})


def never(cls: str) -> Optional[str]:
    """Why `cls` can never be automatic, or None."""
    if cls.split(":", 1)[0] in NEVER_KINDS:
        return "credential hand-off: only the person's own unlock"
    if not cls.startswith("mcp:"):
        return "kind is not an external read tool"
    if NEVER_NAME_RX.search(cls[4:]) or NEVER_VERB_RX.search(cls[4:]):
        return "name implies a change that is hard to undo"
    return None


def _not_read_only(p: Principal, cls: str) -> bool:
    """True when the caller's own registry KNOWS the tool and it does not declare `readOnlyHint: true`.
    Unknown server or tool: False (a rule may be written ahead of the connector)."""
    from .mcp_client import store
    slug, _, tool = cls[4:].partition(".")
    try:
        servers = store.for_owners([p.user_id], None)
    except Exception:  # noqa: BLE001 - the registry unreadable: do not block the owner's other rules
        return False
    for srv in servers:
        if str(srv.get("slug") or "").lower() != slug:
            continue
        for t in srv.get("tools_cache") or []:
            if str(t.get("name") or "").lower() == tool:
                return (t.get("annotations") or {}).get("readOnlyHint") is not True
    return False


def structure(args: Any) -> str:
    """The arguments' structural fingerprint: key names and value types."""
    if not isinstance(args, dict):
        return type(args).__name__
    return json.dumps(sorted((str(k), type(v).__name__) for k, v in args.items()))[:300]


def _human_approved_recently(owner: str, cls: str, now: float) -> bool:
    kind, arg = cls.split(":", 1)
    rows = approvals._rows(
        "SELECT status, decided_at, decided_by FROM approvals WHERE owner=? AND kind=? AND LOWER(arg)=? "
        "AND decided_at IS NOT NULL AND decided_at>? ORDER BY decided_at DESC",
        (owner, kind, arg, now - AFTER_FIRST_WINDOW_S))
    human = [r for r in rows if not str(r.get("decided_by") or "").startswith("policy:")]
    return bool(human) and human[0]["status"] in ("approved", "executed", "failed")


def _auto_last_hour(owner: str, now: float) -> int:
    r = approvals._rows("SELECT COUNT(*) AS n FROM approvals WHERE owner=? AND decided_by LIKE 'policy:%' "
                        "AND created>?", (owner, now - 3600))
    return int(r[0]["n"]) if r else 0


# Channels where the person typing is the authenticated owner. Everything else
# (WhatsApp senders, proactive/scheduled jobs, followups, mail auto-reply, MCP
# callers, the automatic continuation of a turn) asks, as `invoke()` does for
# even a `trusted` write (SPEC §26.5, §39): auto is never stronger than trusted.
# F4 (SPEC §420): an EMPTY channel is not interactive: a caller that names no channel asks.
INTERACTIVE_CHANNELS = ("app", "chat", "web", "voice")
# Audit V4-H1: the ONE list (credentials_for_page uses it too). The owner's own app/web chat turns
# carry no `channel` name, only the declared client: a nameless caller with no such client is
# not interactive either.
INTERACTIVE_CLIENTS = ("app", "chat", "assist", "web", "voice")


def evaluate(p: Principal, *, kind: str, arg: str, args: Any, channel: Optional[Dict[str, Any]] = None,
             confirm_step: bool = False, has_token_arg: bool = False, destructive: bool = False,
             acting: str = "", now: Optional[float] = None, read_only: bool = False) -> Decision:
    """The decision. Inputs are structural only (see the module docstring).
    `read_only` is the server's own `readOnlyHint is True`: without it nothing is ever `auto`
    (F1: the name list is a backstop, not the gate)."""
    now = now if now is not None else time.time()
    if kind in NEVER_KINDS:
        return Decision(ASK, reason="never: credential hand-off")
    if not enabled():
        return Decision(ASK, reason="policy off")
    cls = class_of(kind, arg)
    why = never(cls)
    if why:
        return Decision(ASK, reason=f"never: {why}")
    if not read_only:
        return Decision(ASK, reason="never: the tool does not declare readOnlyHint")
    if confirm_step or has_token_arg or destructive:
        return Decision(ASK, reason="never: confirm step, token argument or destructive tool")
    # Only where the requester could have approved with one tap: the owner's
    # approver token or the owner's real web login (never `lan:`, another
    # agent's token or the LiteLLM alias token), on personal scope, as themselves.
    ch = channel or {}
    if ch.get("auto_resume"):
        return Decision(ASK, reason="automatic continuation")
    if str(ch.get("channel") or "").lower() not in INTERACTIVE_CHANNELS:
        return Decision(ASK, reason="not an interactive channel")
    if p is None or p.unrestricted or not approvals.can_approve(p):
        return Decision(ASK, reason="not the owner's approver")
    if spaces.space_id(p) is not None:
        return Decision(ASK, reason="work space")
    if acting and acting != p.user_id:
        return Decision(ASK, reason="acting for someone else")
    action = rules().get(cls, ASK)
    if action in (ASK, NEVER):
        return Decision(ASK, reason=f"rule: {action}")
    if _auto_last_hour(p.user_id, now) >= MAX_AUTO_PER_HOUR:
        return Decision(ASK, reason="hourly cap")
    if action == AUTO_AFTER_FIRST and not _human_approved_recently(p.user_id, cls, now):
        return Decision(ASK, reason="no recent approval by the owner")
    return Decision(AUTO, rule=f"{action}:{cls}", reason="rule")


# ── API ─────────────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/app/approval-policy")


class PolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: Optional[bool] = None
    rules: Optional[Dict[str, str]] = None


def _recent_auto(owner: str, limit: int = 30) -> List[Dict[str, Any]]:
    rows = approvals._rows("SELECT id, arg, decided_by, created, status FROM approvals WHERE owner=? "
                           "AND decided_by LIKE 'policy:%' ORDER BY created DESC LIMIT ?", (owner, limit))
    return [{"id": r["id"], "class": class_of("mcp", r["arg"]), "rule": str(r["decided_by"])[7:],
             "at": r["created"], "status": r["status"]} for r in rows]


def view(owner: str) -> Dict[str, Any]:
    d = _load()
    return {"enabled": enabled(), "rules": rules(), "shipped": dict(SHIPPED_RULES),
            "actions": list(ACTIONS), "history": (d.get("history") or [])[-20:],
            "recent_auto": _recent_auto(owner)}


def digest_lines(owner: str, since: float) -> List[str]:
    """«What I did without asking» for the daily digest / activity view."""
    out = [f"{r['class']} ({r['rule']})" for r in _recent_auto(owner, 200) if r["at"] >= since]
    return out


def apply(p: Principal, req: PolicyIn) -> Dict[str, Any]:
    """Owner-only change (turning OFF is open to any of the person's tokens).
    Rejects what the NEVER list forbids; every change is logged."""
    owner_ok = approvals.can_approve(p)
    d = _load()
    stored = dict(d.get("rules") or {})
    changes: List[str] = []
    if req.enabled is not None and req.enabled != (d.get("enabled") is True):
        if req.enabled and not owner_ok:
            raise ApiError(403, "approval_policy.forbidden", "only the owner's approver token can turn it on")
        d["enabled"] = req.enabled
        changes.append(f"enabled={req.enabled}")
    for cls, action in (req.rules or {}).items():
        if not CLASS_RX.match(cls) or action not in ACTIONS:
            raise ApiError(422, "approval_policy.invalid", "invalid class or action")
        widens = action in (AUTO, AUTO_AFTER_FIRST)
        if widens:
            why = never(cls)
            if why:
                raise ApiError(422, "approval_policy.never", f"{cls} cannot be automatic ({why})")
            if not owner_ok:
                raise ApiError(403, "approval_policy.forbidden", "only the owner's approver token can widen a rule")
            if _not_read_only(p, cls):
                # F1 residual (SPEC §420): evaluate() never honours it, so do not store a rule that cannot fire
                raise ApiError(422, "approval_policy.not_read_only",
                               f"{cls} does not declare readOnlyHint, so it can never be automatic")
        stored[cls] = action
        changes.append(f"{cls}={action}")
    if changes:
        d["rules"] = stored
        hist = list(d.get("history") or [])
        hist.append({"at": int(time.time()), "by": p.token_name, "changes": changes})
        d["history"] = hist[-MAX_HISTORY:]
        _save(d)
        log.warning("APPROVAL POLICY changed by %s: %s", p.token_name, "; ".join(changes))
    return view(p.user_id)


def _owner_only(p: Principal) -> None:
    if p.unrestricted or not authz.is_owner(p, "OPS_OWNERS"):
        raise ApiError(403, "approval_policy.forbidden", "only the owner can see or change the policy")


@router.get("")
async def get_policy(p: Principal = Depends(require_principal)):
    _owner_only(p)
    return view(p.user_id)


@router.put("")
async def put_policy(req: PolicyIn, p: Principal = Depends(require_principal)):
    _owner_only(p)
    return apply(p, req)
