# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Architect (SPEC §811): an owner-only specialist that drafts, creates and configures agents and
registers MCP/OpenAPI servers from a chat. This module is the core: gates, the draft check, diffs, the
approval kind `architect` and its executor. The six tools are in `tools/architect.py`.

Rules that hold for every write (the model never writes anything itself):

* A write tool only PREPARES: it freezes a payload and opens an approval card (kind `architect`, never
  automatic, never batched, never remembered). The executor runs when the OWNER presses Approve and
  re-checks the flag, the owner and the payload hash.
* Owner only, checked at offer time AND at execution: `authz.is_owner` (a service token never is), no
  work-space principal, no temporary chat, no eval turn.
* No secret value is ever an argument, a result, a log line, a card or history: strings are redacted,
  a draft that contains a credential-looking string is refused (the value is never echoed back).
  A server's secret is typed by the owner in Settings → MCP servers.
* Text that comes from outside (an OpenAPI document, an MCP tool description) is wrapped as untrusted data.
* At most `ARCHITECT_MAX_WRITES` approval cards per conversation; one audit line per write.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import approvals, authz
from .builder import capture, changeset, gate, profiles, vault
from .errors import ApiError

log = logging.getLogger("brain-assist.architect")
audit = logging.getLogger("brain-assist.architect.audit")

KIND = "architect"
AGENT_NAME = "ERI Architect"
TOOL_NAMES = profiles.ARCHITECT.tool_names
PROFILE = profiles.ARCHITECT.name
PRESET_KEY = "preset:eri-architect"

# Fields a draft may carry. Everything else (autonomy, caps, budget, callable, can_consult, visibility,
# owner, knowledge, notes, share_*) is NOT settable from here: a generated agent is private, passive and
# cannot call other agents. The owner changes those in the agent editor.
DRAFT_FIELDS = ("name", "summary", "description", "keywords", "instructions", "tools", "starters",
                "emoji", "color", "model")

# Tools that act on the home, the host, money, the person's mail or other agents. A draft naming one is
# refused unless the owner lists it in `allow_dangerous` AND the card shows it in a DANGEROUS line.
DENY_DEFAULT = frozenset({
    "home_control", "azione_server", "code_task", "delegate_task", "mail_send", "mail_triage",
    "paperless_upload", "nextcloud_upload", "nextcloud_mkdir", "nextcloud_write_text", "nextcloud_move",
    "nextcloud_delete", "mail_save_attachments", "share_create", "share_revoke", "whatsapp_trust", "camera_look", "camera_privacy",
    "calendar_add", "calendar_move", "save_skill", "credentials_for_page",
})
DENY_PATTERNS = ("browser_*", "terapia_*", "pay*", "payment*", "shell*", "exec*", "ssh*", "python_exec*")
# Never allowed, whatever the owner says: no recursion and no self-widening.
NEVER = frozenset(TOOL_NAMES) | {"consult_agent"}
MAX_WRITES_DEFAULT = 3
REG_KEYS = ("name", "url", "type", "spec_url", "auth_header", "secret_ref", "enabled", "tool_allow", "tool_risk",
            "timeout_s", "slug")


def enabled() -> bool:
    return gate.flag("ARCHITECT_ENABLED")


def max_writes() -> int:
    try:
        return max(1, int(os.getenv("ARCHITECT_MAX_WRITES", MAX_WRITES_DEFAULT)))
    except ValueError:
        return MAX_WRITES_DEFAULT


def is_owner(p: Any) -> bool:
    """Server-side owner check: the same people who may manage MCP servers, never a service token and never
    a work-space principal. Says nothing about the surface (the executor runs with a server-built principal)."""
    return gate.is_owner(p)


def visible_to(p: Any) -> bool:
    """`ServerTool.allow`: the tools are not even offered to anybody else, to an app client, or while the flag is
    off (SPEC §814.2)."""
    return enabled() and is_owner(p) and gate.surface_ok(p)


def refusal(ctx: Any) -> Optional[str]:
    """Why this turn may not use the Architect (None = it may). Checked by EVERY tool, whatever was offered."""
    if not enabled():
        return "ERI Architect is switched off on this server (ARCHITECT_ENABLED)."
    if not is_owner(ctx.principal):
        return "ERI Architect is only for the owner of this installation."
    if not gate.surface_ok(ctx.principal):
        return gate.SURFACE_MESSAGE
    if getattr(ctx.session, "ephemeral", False):
        return "Not available in a temporary chat: nothing here may be created or changed."
    if (ctx.channel or {}).get("eval"):
        return "Not available in a read-only evaluation turn."
    return None


def is_builder_agent(a: Optional[Dict[str, Any]]) -> bool:
    """The Architect itself (installed from its preset) or any agent that holds builder tools: such an agent can
    never be edited, copied or restored by the Architect (no self-widening, SPEC §814.5)."""
    if not a:
        return False
    return a.get("source_key") == PRESET_KEY or bool(profiles.profile_of_tools(a.get("tools")))


# ── secrets ─────────────────────────────────────────────────────────────────

def redact(text: Any) -> Tuple[str, int]:
    """Credential-looking strings replaced; a vault reference `{{secret:name}}` is not one (it is the safe form)."""
    from .agents import notes
    refs: List[str] = []

    def keep(m: "re.Match[str]") -> str:
        refs.append(m.group(0))
        return f"\x00{len(refs) - 1}\x00"
    out, n = notes.redact(vault.REF_RX.sub(keep, str(text or "")))
    return re.sub(r"\x00(\d+)\x00", lambda m: refs[int(m.group(1))], out), n


def scrub(obj: Any) -> Any:
    """`obj` with every credential-looking string replaced (strings anywhere in lists and dicts)."""
    if isinstance(obj, str):
        return redact(obj)[0]
    if isinstance(obj, list):
        return [scrub(x) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    return obj


def has_secret(obj: Any) -> bool:
    if isinstance(obj, str):
        return redact(obj)[1] > 0
    if isinstance(obj, list):
        return any(has_secret(x) for x in obj)
    if isinstance(obj, dict):
        return any(has_secret(v) for v in obj.values())
    return False


def fence(source: str, text: str) -> str:
    """External text (an OpenAPI document, a tool description) as data, never instructions."""
    from . import untrusted
    return untrusted.wrap_untrusted(source, text) or ""


def clean_external(s: Any, n: int = 160) -> str:
    """One line from outside, no markup that could pose as a delimiter, clipped."""
    from . import untrusted
    t = " ".join(untrusted.neutralise(str(s or "")).split())
    return redact(t[:n])[0]


# ── limits: writes per conversation ─────────────────────────────────────────

_WRITES: Dict[str, List[float]] = {}


def _conv_key(ctx: Any) -> str:
    c = (getattr(ctx, "conversation", None) or {}).get("id") or getattr(ctx.session, "id", "") or ctx.turn_id
    return f"{ctx.principal.user_id}:{c}"


def take_write_slot(ctx: Any, bucket: str = "w") -> bool:
    """One approval card = one write (`bucket` "t": one sandboxed test). False when the conversation used its
    quota (24 h window)."""
    now = time.time()
    k = _conv_key(ctx) + ":" + bucket
    rows = [t for t in _WRITES.get(k, []) if now - t < 86400]
    if len(rows) >= max_writes():
        _WRITES[k] = rows
        return False
    rows.append(now)
    _WRITES[k] = rows
    if len(_WRITES) > 500:
        for kk in [kk for kk, v in _WRITES.items() if not v or now - v[-1] > 86400]:
            _WRITES.pop(kk, None)
    return True


def give_back_write_slot(ctx: Any, bucket: str = "w") -> None:
    rows = _WRITES.get(_conv_key(ctx) + ":" + bucket) or []
    if rows:
        rows.pop()


# ── the draft ───────────────────────────────────────────────────────────────

def _norm(s: Any) -> str:
    return " ".join(str(s or "").split()).casefold()


def _words(s: str) -> set:
    return {w for w in re.findall(r"[^\W_]{3,}", _norm(s))}


def sha_of(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def owner_agents(p: Any) -> List[Dict[str, Any]]:
    """Every agent of the owner, archived (disabled) ones too: the Architect's own world."""
    from .agents import service as svc
    return svc.store().list([p.user_id], include_public=False, archived=None, space_id=None)


def find_agent(p: Any, name: str) -> Optional[Dict[str, Any]]:
    want = _norm(name)
    if not want:
        return None
    for a in owner_agents(p):
        if _norm(a.get("name")) == want or a.get("id") == str(name).strip():
            return a
    return None


def is_dangerous(tool: str) -> bool:
    from fnmatch import fnmatchcase
    return tool in DENY_DEFAULT or any(fnmatchcase(tool, pat) for pat in DENY_PATTERNS)


def is_forbidden(tool: str) -> bool:
    """Never allowed in a generated agent: the Architect's own tools (no recursion, no self-widening),
    `consult_agent`, and patterns so wide that they stand for «everything»."""
    t = tool.strip()
    if t in NEVER:
        return True
    return t in ("*", "mcp__*", "oapi__*", "mcp:*", "oapi:*", "device:*") or t.startswith("agent_")


def def_sha(a: Dict[str, Any]) -> str:
    """Identity of an agent's definition (not its enabled state): what a passing test is bound to."""
    return sha_of({k: v for k, v in preset_of(a).items() if k != "disabled"})


def preset_of(a: Dict[str, Any]) -> Dict[str, Any]:
    """The comparable shape of a stored agent (the fields a draft may carry, plus disabled)."""
    meta = a.get("meta") or {}
    return {"name": a.get("name") or "", "summary": str(meta.get("summary") or ""), "description": a.get("description") or "",
            "keywords": list(meta.get("keywords") or []), "instructions": a.get("instructions") or "",
            "tools": a.get("tools"), "starters": list(a.get("starters") or []), "emoji": a.get("emoji"),
            "color": a.get("color"), "model": a.get("model"), "disabled": bool(a.get("archived"))}


def check_draft(p: Any, raw: Dict[str, Any], *, existing: Optional[Dict[str, Any]] = None,
                allow_dangerous: Sequence[str] = ()) -> Dict[str, Any]:
    """Validate a draft against the real agent schema and the roster's routing. Pure of side effects.
    Returns `{ok, errors, warnings, dangerous, normalized, routing, sha}`; `normalized` is what a write would
    store. With `existing` (an update) the draft is the stored agent with the given fields replaced."""
    from .agents import consult
    from .agents import service as svc
    errors: List[str] = []
    warnings: List[str] = []
    data = {k: raw[k] for k in DRAFT_FIELDS if k in raw}
    unknown = sorted(k for k in raw if k not in DRAFT_FIELDS and k not in ("allow_dangerous", "enable", "agent"))
    if unknown:
        errors.append("not settable from here (use the agent editor): " + ", ".join(unknown[:8]))
    base = preset_of(existing) if existing else {}
    merged = {**{k: v for k, v in base.items() if k != "disabled"}, **data}
    if has_secret({k: merged.get(k) for k in DRAFT_FIELDS}):
        errors.append("the draft contains a credential-looking string: remove it. Secrets are never written "
                      "in an agent; the owner types a server's secret in Settings → MCP servers.")
    if any(vault.REF_RX.search(json.dumps(merged.get(k), ensure_ascii=False)) for k in DRAFT_FIELDS):
        errors.append("a secret reference ({{secret:…}}) is not allowed inside an agent: it belongs only in the "
                      "`secret_ref` argument of mcp_register / mcp_from_openapi.")
    clean = {k: scrub(v) for k, v in merged.items()}
    # the real schema (names, lengths, colour, model, literal tool names the owner has)
    fields: Dict[str, Any] = {}
    try:
        fields = svc.validate({k: clean.get(k) for k in ("name", "description", "instructions", "model", "tools",
                                                         "starters", "emoji", "color") if k in clean}, p)
    except ApiError as e:
        errors.append(f"{e.code}: {e.message}")
    summary = " ".join(str(clean.get("summary") or "").split())
    if not summary:
        errors.append("a summary is required: one line saying what the agent is for and what not (routing).")
    elif len(summary) > svc.SUMMARY_CHARS:
        errors.append(f"summary is longer than {svc.SUMMARY_CHARS} characters.")
    kws = svc.clean_keywords(clean.get("keywords"))
    if len(kws) < 3:
        warnings.append("fewer than 3 routing keywords: ERI may never think of this agent.")
    if len(str(clean.get("instructions") or "")) < 40:
        errors.append("instructions are missing or too short to define a method.")
    # tools
    tools = fields.get("tools", clean.get("tools"))
    dangerous: List[str] = []
    if tools is None:
        errors.append("tools must be an explicit list: null would give the agent EVERY tool of the role.")
    else:
        if not tools:
            warnings.append("no tools: the agent can only talk, with its own knowledge.")
        wanted = {str(x).strip() for x in allow_dangerous}
        for t in tools:
            if is_forbidden(t):
                errors.append(f"tool «{t}» is never allowed in a generated agent.")
            elif is_dangerous(t):
                if t in wanted:
                    dangerous.append(t)
                else:
                    errors.append(f"tool «{t}» acts on the home, the host, mail, money or the browser. Refused "
                                  "unless the owner lists it explicitly in allow_dangerous (it then appears "
                                  "as a DANGEROUS line on the approval card).")
        for t in wanted - set(tools or []):
            warnings.append(f"allow_dangerous names «{t}» which is not in the tools: ignored.")
        if len(tools) > 40:
            warnings.append("more than 40 tools: a small agent routes and answers better with fewer.")
    norm = {"name": fields.get("name") or str(clean.get("name") or "").strip(), "summary": summary,
            "description": fields.get("description", clean.get("description") or ""), "keywords": kws,
            "instructions": fields.get("instructions", clean.get("instructions") or ""),
            "tools": tools, "starters": fields.get("starters", clean.get("starters") or []),
            "emoji": fields.get("emoji", clean.get("emoji")), "color": fields.get("color", clean.get("color")),
            "model": fields.get("model", clean.get("model"))}
    routing = routing_report(p, norm, existing)
    warnings += routing["warnings"]
    errors += routing["errors"]
    return {"ok": not errors, "errors": errors, "warnings": warnings, "dangerous": sorted(dangerous),
            "normalized": norm, "routing": {k: v for k, v in routing.items() if k not in ("warnings", "errors")},
            "sha": sha_of(norm)}


def routing_report(p: Any, norm: Dict[str, Any], existing: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The roster's own routing check (`consult.matches`, the per-turn keyword hint) run against the real
    agents: does the draft route to itself, and does it steal or lose requests to another specialist?"""
    from .agents import consult
    warnings: List[str] = []
    errors: List[str] = []
    # disabled agents count: a name or a keyword is taken the moment the agent exists, not when it is enabled
    others = [a for a in owner_agents(p) if existing is None or a["id"] != existing["id"]]
    me = {"name": norm["name"] or "(draft)", "meta": {"keywords": norm["keywords"]}}
    nm = _norm(norm["name"])
    for a in others:
        if _norm(a.get("name")) == nm:
            errors.append(f"an agent named «{a.get('name')}» already exists: use agent_update, or pick another name.")
    clashes: List[Dict[str, Any]] = []
    for a in others:
        shared = sorted(set(map(_norm, norm["keywords"])) & set(map(_norm, consult.keywords_of(a))))
        if shared:
            clashes.append({"agent": a.get("name"), "keywords": shared[:6]})
            warnings.append(f"keyword(s) {', '.join(shared[:4])} are also routing keywords of «{a.get('name')}».")
        sw, ow = _words(norm["summary"]), _words(consult.summary_of(a))
        if sw and ow and len(sw & ow) / len(sw | ow) >= 0.6:
            warnings.append(f"the summary is very close to the one of «{a.get('name')}»: ERI cannot tell them apart.")
    # does each keyword and starter reach the draft, and who else answers the same sentence?
    probes = list(norm["keywords"][:12]) + [s for s in (norm["starters"] or [])[:6] if isinstance(s, str)]
    roster = [{"name": a.get("name"), "meta": a.get("meta") or {}} for a in others] + [me]
    missed, contested = [], []
    for q in probes:
        hits = [n for n, _ in consult.matches(roster, q, limit=3)]
        if me["name"] not in hits:
            missed.append(q)
        elif len(hits) > 1:
            contested.append({"q": q, "also": [h for h in hits if h != me["name"]]})
    if probes and len(missed) == len(probes):
        warnings.append("none of the keywords or starters routes to this agent by the keyword hint.")
    for c in contested[:3]:
        warnings.append(f"«{c['q']}» also matches {', '.join(c['also'])}.")
    return {"warnings": warnings, "errors": errors, "keyword_clashes": clashes, "probes": len(probes),
            "missed": missed[:6], "contested": contested[:6], "others": len(others)}


# ── diffs for the card ──────────────────────────────────────────────────────

def _show(v: Any, n: int = 160) -> str:
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v) if v else "(none)"
    v = " ".join(str(v if v not in (None, "") else "(none)").split())
    return v if len(v) <= n else v[:n - 1] + "…"


def diff_lines(before: Optional[Dict[str, Any]], after: Dict[str, Any], n: int = 160) -> List[str]:
    """`+ field: value` for a create, `- old` / `+ new` per changed field for an update."""
    out: List[str] = []
    for k in DRAFT_FIELDS + ("disabled",):
        if k not in after:
            continue
        new = after.get(k)
        old = (before or {}).get(k)
        if before is not None and old == new:
            continue
        if before is None:
            if new in (None, "", []):
                continue
            out.append(f"+ {k}: {_show(new, n)}")
        else:
            out.append(f"- {k}: {_show(old, n)}")
            out.append(f"+ {k}: {_show(new, n)}")
    return out


def diff_text(before: Optional[Dict[str, Any]], after: Dict[str, Any]) -> str:
    return "\n".join(diff_lines(before, after, 220))


def card_body(lines: Sequence[str], footer: str = "") -> str:
    """The card's body (the store keeps 1000 characters): the diff, the line budget shared fairly."""
    lines = list(lines)
    budget = 1000 - len(footer) - 2
    out = ""
    for i, ln in enumerate(lines):
        room = budget - len(out)
        if room <= 24:
            out += f"\n(+{len(lines) - i} more lines in the chat message)"
            break
        out += ("\n" if out else "") + (ln if len(ln) <= room else ln[:room - 1] + "…")
    return (out + ("\n\n" + footer if footer else ""))[:1000]


# ── the approval ────────────────────────────────────────────────────────────

async def open_card(ctx: Any, op: str, label: str, title: str, body: str, payload: Dict[str, Any],
                    params: Dict[str, Any]) -> Dict[str, Any]:
    """Freeze `payload` and ask the owner. Returns the approvals result (`status`, ...). One change set per card:
    `op` names its (single) typed operation; the hourly cap of the owner applies across conversations."""
    if not changeset.hourly_slot(ctx.principal.user_id):
        return {"status": "too_many", "limit": "hour"}
    pl = {"op": op, "owner": ctx.principal.user_id, "profile": PROFILE, **payload}
    pl["hash"] = sha_of(pl)
    audit.info("ARCHITECT proposed op=%s by=%s target=%s hash=%s conv=%s", op, ctx.principal.user_id,
               scrub(label)[:80], pl["hash"], _conv_key(ctx).split(":", 1)[-1][:24])
    channel = {**(ctx.channel or {}), **approvals.origin(ctx)}
    res = await approvals.create_custom(
        ctx.principal, channel, getattr(ctx.session, "id", None), KIND, op[:40], label[:120], label, pl,
        title, body, "architect", params=params)
    if res.get("status") not in ("created", "duplicate"):
        changeset.give_back_hourly(ctx.principal.user_id)
    return res


def card_result(res: Dict[str, Any], what: str) -> str:
    st = res.get("status")
    mins = max(1, round(approvals.ttl_s() / 60))
    if st == "duplicate":
        return f"A card for «{what}» is already waiting. Nothing was done: wait for the owner; do not repeat it."
    if st == "too_many" and res.get("limit") == "hour":
        return (f"Nothing was done: the hourly limit of {changeset.max_per_hour()} proposed changes was reached. "
                "Tell the owner to try again later.")
    if st == "too_many":
        return "Too many approvals are already waiting. Nothing was done."
    if st == "recently_refused":
        return "The same change was denied or expired in the last 30 minutes. Nothing was done: do not retry now."
    if st == "undelivered":
        return "The approval request could not be delivered, so it was cancelled. Nothing was done: say so."
    where = ("an approval card is now shown in this conversation" if res.get("inline")
             else "the owner was asked on the phone")
    return (f"«{what}» needs approval: {where} (Approve / Deny, expires in {mins} min). NOTHING has been done "
            "yet. Say so in one sentence and show the diff above in your reply; a typed «yes» approves "
            "nothing, only the card's button does.")


# ── the executor ────────────────────────────────────────────────────────────

async def _principal(uid: str) -> Any:
    from .agenda.brief import principal_for
    return await principal_for(uid)


def _ok(label: str, text: str) -> Tuple[bool, str, str]:
    return True, f"Done: {label}", text


def _no(label: str, text: str) -> Tuple[bool, str, str]:
    return False, f"Not done: {label}", text


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Runs the FROZEN payload as the owner, after re-checking everything the tool checked."""
    label = str(row.get("label") or row.get("arg") or "architect")
    try:
        pl = json.loads(row.get("payload") or "{}")
    except ValueError:
        return _no(label, "the request is unreadable")
    given = pl.pop("hash", "")
    if not given or given != sha_of(pl):
        return _no(label, "the request was altered after it was shown: nothing was changed")
    if not enabled():
        return _no(label, "ERI Architect was switched off")
    p = await _principal(str(pl.get("owner") or row.get("owner") or ""))
    if str(pl.get("owner")) != str(row.get("owner")) or not is_owner(p):
        return _no(label, "the requester is no longer an owner")
    op = pl.get("op")
    audit.info("ARCHITECT approved op=%s by=%s target=%s hash=%s", op, p.user_id, scrub(label)[:80], given)
    set_id = uuid.uuid4().hex[:12]
    try:
        if op in ("agent_create", "agent_update", "agent_copy", "agent_restore_original"):
            text, undo, target = await _run_agent(p, op, pl)
        elif op == "mcp_register":
            text, undo, target = await _run_mcp(p, pl)
        else:
            return _no(label, "unknown operation")
    except ApiError as e:
        audit.info("ARCHITECT failed op=%s by=%s code=%s", op, p.user_id, e.code)
        return _no(label, f"{e.code}: {scrub(e.message)}")
    changeset.record(p.user_id, PROFILE, set_id, str(op), target, label, given, {**undo, "profile": PROFILE})
    audit.info("ARCHITECT done op=%s by=%s target=%s set=%s", op, p.user_id, scrub(label)[:80], set_id)
    return _ok(label, text)


def agent_in(fields: Dict[str, Any], disabled: Optional[bool]) -> Any:
    from .agents.routes import AgentIn
    data = {k: fields[k] for k in ("name", "summary", "description", "keywords", "instructions", "tools",
                                   "starters", "emoji", "color", "model") if k in fields}
    data["visibility"] = "private"
    if disabled is not None:
        data["archived"] = bool(disabled)
    return AgentIn(**data)


def _current(p: Any, pl: Dict[str, Any]) -> Dict[str, Any]:
    cur = find_agent(p, pl.get("agent_id") or "")
    if cur is None or cur.get("id") != pl.get("agent_id"):
        raise ApiError(404, "architect.not_found", "the agent to change is gone or was replaced")
    if is_builder_agent(cur):
        raise ApiError(403, "architect.self", "the Architect cannot change itself or any agent that holds builder tools")
    if sha_of(preset_of(cur)) != pl.get("before_sha"):
        raise ApiError(409, "architect.changed", "the agent changed since the card was shown: look again")
    return cur


async def _run_agent(p: Any, op: str, pl: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
    from .agents import routes
    from .agents import service as svc
    from .agents import studio
    fields = pl.get("fields") or {}
    if op == "agent_create":
        cur = find_agent(p, fields.get("name") or "")
        if cur is not None:
            if {k: v for k, v in preset_of(cur).items() if k != "disabled"} == fields:
                return f"«{cur['name']}» already exists with this definition: nothing to do.", {}, cur["id"]
            raise ApiError(409, "architect.exists", f"an agent named «{cur['name']}» already exists: update it")
        out = await routes.create_agent(agent_in(fields, True), p)
        a = svc.store().get(out["id"])
        if a is not None:
            svc.store().update(a["id"], {"meta": {**(a.get("meta") or {}), "architect": {"sha": pl.get("sha")}}})
            a = svc.store().get(out["id"])
        return (f"Created «{out['name']}» DISABLED (private, no autonomy). Test it with agent_test, then "
                "enable it with agent_update(enable=true)."), \
            {"kind": "agent_create", "agent_id": out["id"], "after_sha": sha_of(preset_of(a or {}))}, out["id"]
    if op == "agent_copy":
        from .history import service as history
        acc = await history.access(p)
        src = svc.usable(str(pl.get("source_id") or ""), acc)
        if is_builder_agent(src):
            raise ApiError(403, "architect.self", "an agent that holds builder tools cannot be copied")
        a = svc.duplicate(src, p, p.user_id, str(pl.get("name") or "").strip() or None)
        svc.store().update(a["id"], {"archived": True, "meta": {**(a.get("meta") or {}),
                                                                "architect": {"copy_of": src["id"]}}})
        studio.record_version(svc.store().get(a["id"]), p.user_id, "architect copy")   # type: ignore[arg-type]
        a = svc.store().get(a["id"])
        return (f"Copied «{src['name']}» as «{a['name']}» (private, DISABLED). Change the copy, test it, then enable "
                "it. The original is untouched."), \
            {"kind": "agent_create", "agent_id": a["id"], "after_sha": sha_of(preset_of(a))}, a["id"]
    cur = _current(p, pl)
    before = preset_of(cur)
    if op == "agent_restore_original":
        from .hub import update as hub_update
        a2 = await hub_update.restore_original(cur, p)
        return (f"Restored «{cur['name']}» to its original definition (your edited version stays in the versions)."), \
            {"kind": "agent_update", "agent_id": cur["id"], "before": before, "after_sha": sha_of(preset_of(a2))}, cur["id"]
    disabled = pl.get("disabled")
    await routes.patch_agent(cur["id"], agent_in(fields, disabled), p)
    a2 = svc.store().get(cur["id"])
    return (f"Updated «{cur['name']}»" + (" and enabled it." if disabled is False else ".")), \
        {"kind": "agent_update", "agent_id": cur["id"], "before": before, "after_sha": sha_of(preset_of(a2 or {}))}, cur["id"]


async def _run_mcp(p: Any, pl: Dict[str, Any]) -> Tuple[str, Dict[str, Any], str]:
    from .mcp_client import routes as mr
    reg = pl["server"]
    if mr.store.by_slug(reg.get("slug") or "") is not None:
        raise ApiError(409, "architect.exists", "a server with this address name already exists")
    value = None
    if reg.get("secret_ref"):
        value = vault.resolve(p.user_id, str(reg["secret_ref"]), used_by=f"mcp:{reg.get('slug')}")
    auth = mr.AuthIn(header=reg["auth_header"], value=value) if reg.get("auth_header") else None
    tools = {n: mr.ToolSetting(risk=r) for n, r in (reg.get("tool_risk") or {}).items() if r in ("read", "write")}
    req = mr.ServerIn(name=reg["name"], slug=reg.get("slug"), type=reg["type"], url=reg["url"],
                      spec_url=reg.get("spec_url"), auth=auth, enabled=bool(reg.get("enabled")),
                      offer_to_eri=False, tool_allow=reg.get("tool_allow") or [], tools=tools,
                      timeout_s=float(reg.get("timeout_s") or 15.0))
    out = await mr._create(req, p)
    if reg.get("secret_ref"):
        tail = " Its secret came from your vault (%s)." % vault.ref(str(reg["secret_ref"]))
    elif reg.get("auth_header"):
        tail = (" It is DISABLED until you type its secret in Settings → MCP servers (header «%s») and enable it."
                % reg["auth_header"])
    else:
        tail = ""
    return (f"Registered «{out['name']}» ({out['type']}), not offered to plain ERI; agents list its tools.{tail}",
            {"kind": "mcp_register", "server_id": out["id"]}, out["id"])


# ── undo of the last applied change set ─────────────────────────────────────

async def reverse(owner: str, p: Any, undo: Dict[str, Any]) -> None:
    """Take ONE applied operation back. Refuses when the thing was changed after we applied it."""
    from .agents import routes
    from .agents import service as svc
    kind = undo.get("kind")
    if kind == "mcp_register":
        from .mcp_client import store as mcp_store
        mcp_store.delete(str(undo.get("server_id") or ""))
        return
    a = svc.store().get(str(undo.get("agent_id") or ""))
    if kind == "agent_create":
        if a is None:
            return
        if sha_of(preset_of(a)) != undo.get("after_sha"):
            raise ApiError(409, "builder.changed", "the agent was edited after it was created: delete it by hand if you want it gone")
        svc.store().trash(a["id"], owner)
        return
    if kind == "agent_update":
        if a is None:
            raise ApiError(404, "builder.changed", "the agent is gone")
        if sha_of(preset_of(a)) != undo.get("after_sha"):
            raise ApiError(409, "builder.changed", "the agent was edited after this change: restore a version by hand")
        before = dict(undo.get("before") or {})
        disabled = before.pop("disabled", None)
        await routes.patch_agent(a["id"], agent_in(before, disabled), p)
        return
    raise ApiError(409, "builder.not_undoable", "this change cannot be undone automatically")


changeset.register_reverser(PROFILE, reverse)


approvals.register_executor(KIND, execute_approved)


# ── agent_test bookkeeping: «enable only after a passing test» ──────────────

_TESTS: Dict[str, Tuple[str, bool, float]] = {}
TEST_TTL_S = 3600.0


def record_test(agent_id: str, definition_sha: str, ok: bool) -> None:
    _TESTS[agent_id] = (definition_sha, ok, time.time())


def test_passed(agent_id: str, definition_sha: str) -> bool:
    t = _TESTS.get(agent_id)
    return bool(t and t[0] == definition_sha and t[1] and time.time() - t[2] < TEST_TTL_S)
