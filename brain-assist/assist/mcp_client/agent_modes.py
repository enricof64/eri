# SPDX-License-Identifier: AGPL-3.0-only
"""Per-agent tool authorisation (SPEC §891): `allow` | `ask` | `deny` for each tool of a tool server, per person.

What it decides, and where (the one dispatch point is `registry.invoke`):

| mode    | effect                                                                                           |
|---------|--------------------------------------------------------------------------------------------------|
| `deny`  | the tool is not offered to the agent's model and a call is refused                               |
| `ask`   | EVERY call produces the phone/computer approval card, also for a tool the server calls read-only |
|         | or the owner marked `trusted`, and the approval policy never turns it into an automatic run      |
| `allow` | no card for a tool that would need one, but ONLY outside the safety floor                        |

No row for a tool = today's behaviour, byte for byte (a write asks, a read or a trusted tool runs): the default is
never recomputed from annotations here, so an agent that nobody configured cannot change.

Who may set what. Rows belong to ONE person (`user_id`) and one agent: another person using the same shared agent
is not affected. `ask` and `deny` only tighten, so any person who can use the agent may set them for themselves;
`allow` on a tool that needs approval today widens, so it needs the same right as marking a tool `trusted`
(`mcp_client.routes.can_manage`). Template/preset defaults (`meta.tool_modes_default`) can only tighten as well.

The safety floor: a tool that needs approval today stays `ask`, whatever its row says, when its name says it
deletes, sends, pays, shares, touches credentials or controls hardware or the host, when it is the confirm step of
a two-step tool, when the call carries a confirmation token, when the operator listed it (`AGENT_TOOL_FLOOR`,
globs) or marked it `never` in the approval policy, or when its description/schema changed since the owner
accepted it (the same rule that suspends `trusted`). The floor never touches a tool that runs without a card today.
"""
from __future__ import annotations

import fnmatch
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

log = logging.getLogger("brain-assist.agent_modes")

ALLOW, ASK, DENY = "allow", "ask", "deny"
MODES = (ALLOW, ASK, DENY)
SELECTOR_RX = re.compile(r"^(mcp|oapi):[a-z0-9][a-z0-9-]{0,23}:[^\s]{1,128}$")


def enabled() -> bool:
    """`AGENT_TOOL_MODES=off` is the kill switch: nothing is enforced, the routes answer 404."""
    return os.getenv("AGENT_TOOL_MODES", "on").strip().lower() not in ("off", "0", "false", "no")


# ── the safety floor ────────────────────────────────────────────────────────

# Whole words of a tool name (split on `_`, `-`, `.`, camelCase); a trailing `*` is a prefix match.
_FLOOR_WORDS = {
    "destructive": ("delet*", "remov*", "purg*", "wip*", "drop*", "destroy*", "trash*", "forget*", "void*", "erase*",
                    "revok*", "truncat*", "elimin*", "cancell*", "suppr*", "rimoz*", "cancel", "unlink*"),
    "outbound": ("send*", "mail*", "email*", "publish*", "pubblic*", "post", "share*", "condivid*", "tweet*", "forward*",
                 "inoltr*", "invia*", "invio", "invit*", "reply", "broadcast*", "notify", "sms"),
    "payment": ("pay", "pays", "payment*", "paga*", "pagament*", "buy", "acquist*", "purchase*", "checkout",
                "transfer*", "withdraw*", "wire", "refund*", "donat*"),
    "credential": ("password*", "passwd", "credential*", "secret*", "token*", "apikey", "key", "keys", "login",
                   "logout", "grant*", "permission*", "oauth", "impersonat*"),
    "hardware": ("unlock", "lock", "turn", "toggle", "power", "reboot", "restart", "shutdown", "install*", "deploy*",
                 "format", "flash", "arm", "disarm", "dial", "press", "activate", "deactivate", "exec*", "shell",
                 "command", "eval", "sudo", "run"),
}
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _words(name: str) -> List[str]:
    return [w for w in re.split(r"[^a-z0-9]+", _CAMEL.sub("_", str(name or "")).lower()) if w]


def name_category(name: str) -> Optional[str]:
    """The floor category a tool name falls in (`destructive`, `outbound`, `payment`, `credential`, `hardware`)."""
    ws = _words(name)
    for cat, pats in _FLOOR_WORDS.items():
        for pat in pats:
            if pat.endswith("*"):
                if any(w.startswith(pat[:-1]) for w in ws):
                    return cat
            elif pat in ws:
                return cat
    return None


def operator_globs() -> List[str]:
    """`AGENT_TOOL_FLOOR`: comma-separated globs on the exposed name or the selector that stay `ask` for everybody."""
    return [g.strip() for g in os.getenv("AGENT_TOOL_FLOOR", "").split(",") if g.strip()]


# Families an owner may let run without the card although the server marks them destructive or they are the
# confirm step of a two-step tool: reversible, low-risk bookkeeping (SPEC §891.3). Keyed by server slug, fnmatch on the
# tool name. A name in the name lists (delete, send, pay...) is NEVER freed by this list. Everything else on these
# servers (deletions, void/unlink, account changes, holdings snapshots, activity updates/imports/transfers/links, asset
# updates, quote imports) keeps the lock.
REVERSIBLE_FAMILIES = {
    "wealthfolio": ("*categoriz*", "*transaction_categor*", "*classification*", "*spending_*", "*budget*", "refresh_market_data"),
}


def reversible(slug: str, tool: str) -> bool:
    return any(fnmatch.fnmatchcase(tool, pat) for pat in REVERSIBLE_FAMILIES.get(str(slug or "").lower(), ()))


def floor_reason(slug: str, tool: str, exposed: str, selector: str, *, confirm_step: bool = False,
                 has_token_arg: bool = False, schema_changed: bool = False, destructive: bool = False) -> Optional[str]:
    """Why a tool that needs approval can never be `allow`, or None. A code, never prose (clients translate it)."""
    cat = name_category(tool)
    if cat:
        return f"name_{cat}"
    if has_token_arg:
        return "token_arg"
    if schema_changed:
        return "schema_changed"
    if any(fnmatch.fnmatchcase(exposed, g) or fnmatch.fnmatchcase(selector, g) for g in operator_globs()):
        return "operator_list"
    try:
        from .. import approval_policy       # function-local: approval_policy -> approvals -> registry
        if approval_policy.rules().get(f"mcp:{slug}.{tool}".lower()) == approval_policy.NEVER:
            return "operator_policy"
    except Exception:  # noqa: BLE001 - an unreadable policy file must not unlock anything, nor break the turn
        return "operator_policy"
    if reversible(slug, tool):
        return None                 # the explicit list wins over the server's conservative hints
    if confirm_step:
        return "confirm_step"
    if destructive:
        return "destructive_hint"
    return None


def may_widen(p: Any) -> bool:
    """May this person let a tool that needs approval run without the card? Same right as `trusted`."""
    if p is None or getattr(p, "unrestricted", False):
        return False
    try:
        from .routes import can_manage        # function-local: routes imports registry
        return bool(can_manage(p))
    except Exception:  # noqa: BLE001
        return False


# ── storage access (the agents store; lazily, `agents` imports this package) ─

def _store():
    from ..agents import service as agents_svc
    return agents_svc.store()


def defaults_of(meta: Any) -> Dict[str, str]:
    d = (meta or {}).get("tool_modes_default") if isinstance(meta, dict) else None
    return {k: v for k, v in (d or {}).items() if isinstance(k, str) and SELECTOR_RX.match(k) and v in (ASK, DENY)}


def clean_defaults(raw: Any) -> Dict[str, str]:
    """A template/preset's `tool_modes`: selector -> `ask` | `deny`. Anything that would widen (or is malformed) is
    dropped: what comes from a file, a hub or a template can only make an agent stricter."""
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if isinstance(k, str) and SELECTOR_RX.match(k) and v in (ASK, DENY)}


def rows_for(agent_id: str, user_id: str) -> Dict[tuple, str]:
    """{(server_id, tool): mode} the person set, plus nothing else; {} for no agent or any failure."""
    if not agent_id or not user_id or not enabled():
        return {}
    try:
        return {k: v for k, v in _store().tool_mode_rows(agent_id, user_id).items() if v in MODES}
    except Exception:  # noqa: BLE001 - an unreadable store: today's behaviour, never a broken turn
        log.exception("tool modes unreadable for agent %s", agent_id)
        return {}


@dataclass(frozen=True)
class Resolved:
    mode: str                       # the effective mode: allow | ask | deny
    explicit: Optional[str]         # what is stored (person row or template default), None = no row
    source: str                     # default | person | template
    locked: Optional[str]           # floor / cannot-widen reason code when `allow` was refused, else None
    skip_card: bool = False         # `allow` runs a tool that needs approval today WITHOUT the card

    @property
    def forced_ask(self) -> bool:
        return self.explicit == ASK


def resolve(agent_id: str, p: Any, server: Dict[str, Any], entry: Dict[str, Any], *, confirm_step: bool = False,
            has_token_arg: bool = False, rows: Optional[Dict[tuple, str]] = None,
            meta: Optional[Dict[str, Any]] = None) -> Optional[Resolved]:
    """The effective mode of ONE tool for ONE person on ONE agent; None when nothing is stored (today's path)."""
    if not agent_id or not enabled():
        return None
    user = getattr(p, "user_id", "")
    if rows is None:
        rows = rows_for(agent_id, user)
    explicit = rows.get((server["id"], entry["name"]))
    source = "person"
    if explicit is None:
        if meta is None:
            try:
                meta = (_store().get(agent_id) or {}).get("meta") or {}
            except Exception:  # noqa: BLE001
                meta = {}
        explicit = defaults_of(meta).get(entry.get("selector") or "")
        source = "template"
    if explicit is None:
        return None
    needs = bool(entry.get("needs_approval"))
    if explicit == ASK and entry.get("preview"):
        return None          # a preview step cannot be put behind a card: its approved result never reaches the model
    if explicit == DENY:
        return Resolved(DENY, explicit, source, None)
    if explicit == ASK:
        return Resolved(ASK, explicit, source, None)
    # allow
    if not needs:
        return Resolved(ALLOW, explicit, source, None)
    why = floor_reason(server["slug"], entry["name"], entry.get("exposed_name") or "", entry.get("selector") or "",
                       confirm_step=confirm_step, has_token_arg=has_token_arg,
                       schema_changed=bool(entry.get("schema_changed") or entry.get("pinned_write")),
                       destructive=(entry.get("annotations") or {}).get("destructiveHint") is True)
    if why is None and not may_widen(p):
        why = "not_manager"
    if why is not None:
        return Resolved(ASK, explicit, source, why)
    return Resolved(ALLOW, explicit, source, None, skip_card=True)
