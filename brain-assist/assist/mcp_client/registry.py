# SPDX-License-Identifier: MPL-2.0
"""MCP tools as orchestrator tools.

Every enabled tool of a connected server becomes a `ServerTool` named
`mcp__<server slug>__<tool>` whose schema is the server's input schema,
sanitised and size-capped. The tool list comes from the store (discovered
earlier, refreshed in the background after `MCP_TOOLS_TTL_S`): building the
tools of a turn never waits on the network.

Prompt cache: the tools are ordered by server slug, then tool name, and go
AFTER every built-in and device tool, so the prefix up to them is unchanged
and the tool block of a user changes only when a server, a tool or a setting
changes (see SPEC §19.4).

Risk: a tool is `read` or `write`. Default from the server's annotations
(`readOnlyHint: true` = read, everything else = write); the owner can
override it per tool. A write tool runs only after the phone approval
(SPEC §15 flow, kind `mcp`), unless the owner marked it `trusted`; with no
approver token configured, untrusted write tools are not offered at all.

OpenAPI tool servers (`kind: openapi`, SPEC §19.7) go through the same code:
their operations become tools named `oapi__<server slug>__<operationId>`
(selectors `oapi:<slug>:<op>`), GET/HEAD default to `read`, every other
method to `write`.
"""
from __future__ import annotations

import asyncio
import contextvars
import dataclasses
import fnmatch
import hashlib
import json
import logging
import os
import re
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import approvals
from ..auth import Principal
from ..tool_core import ServerTool, ToolContext, report
from ..untrusted import wrap_untrusted
from . import action_text, agent_modes, broker, crypto, display as display_mod, oauth, openapi, pins as pins_mod, protocol, secretfile, store, userconn
from .texts import t

log = logging.getLogger("brain-assist.mcp")

PREFIX = "mcp__"
OAPI_PREFIX = "oapi__"
# kind -> (exposed-name prefix, selector prefix)
KIND_PREFIX = {"mcp": (PREFIX, "mcp:"), "openapi": (OAPI_PREFIX, "oapi:")}
NAME_BAD = re.compile(r"[^A-Za-z0-9_-]")
CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
RISKS = ("read", "write")
SCHEMA_KEYS = {"type", "properties", "required", "items", "enum", "const", "description", "default",
               "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength",
               "maxLength", "minItems", "maxItems", "pattern", "format", "anyOf", "oneOf", "allOf",
               "additionalProperties", "nullable"}

# Store preview results for two-step tools (2026-10-25). Key = (user_id, server_id, token_value as str),
# value = dict with preview_tool, preview_args, da_confermare, effetto, etichetta, exp (epoch float).
_PREVIEWS: "OrderedDict[Tuple[str, str, str], Dict[str, Any]]" = OrderedDict()
_PREVIEWS_MAX_ENTRIES = 512


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def enabled() -> bool:
    return os.getenv("MCP_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def tools_ttl_s() -> float:
    return _num("MCP_TOOLS_TTL_S", 3600)


def max_tools_per_turn() -> int:
    return int(_num("MCP_MAX_TOOLS", 40))


def result_max_chars(exposed: str = "") -> int:
    """MCP_RESULT_MAX_CHARS (4000), or more for ONE tool the operator raised with the central per-tool knob
    `TOOL_OUTPUT_MAX_CHARS_OVERRIDES` (e.g. `mcp__server-ops__read_file=24000`): without this the MCP cap cut
    the result first and the override never reached the model. Opt-in; never lower than the default."""
    base = int(_num("MCP_RESULT_MAX_CHARS", 4000))
    if exposed:
        from ..untrusted import overrides
        ov = overrides()
        n = ov.get(exposed)
        if n is None:
            n = next((v for k, v in ov.items() if k.endswith("*") and exposed.startswith(k[:-1])), None)
        if n is not None:
            return max(base, int(n))
    return base


# ── preview result storage for two-step tools ───────────────────────────────

def _trim_previews(now: float) -> None:
    """Remove expired entries and trim to max size (2026-10-25)."""
    # Drop expired (epoch < now)
    expired = [k for k, v in _PREVIEWS.items() if v.get("exp", 0) < now]
    for k in expired:
        del _PREVIEWS[k]
    # Trim to max
    while len(_PREVIEWS) > _PREVIEWS_MAX_ENTRIES:
        _PREVIEWS.popitem(last=False)


def _remember_preview(user_id: str, server_id: str, result_text: str,
                      args: Dict[str, Any], tool_name: str) -> bool:
    """Parse and store a preview result. Return True if success and token found.

    Extracts token, to_confirm, effect, label, and expiry from result_text JSON
    (top level or nested under "data"/"result"/"preview"). Token is the first
    secret value found (2026-10-25).
    """
    now = time.time()
    _trim_previews(now)
    try:
        data = json.loads(result_text)
    except (json.JSONDecodeError, ValueError):
        return False

    if not isinstance(data, dict):
        return False
    # Fields at the top level, or one level down under data/result/preview
    payload: Dict[str, Any] = {}
    for key in ("data", "result", "preview"):
        if isinstance(data.get(key), dict):
            payload = dict(data[key])
            break
    payload.update({k: v for k, v in data.items() if not isinstance(v, dict)})

    # Find token (first secret key value)
    token_val: Optional[str] = None
    for k, v in payload.items():
        if approvals.is_secret_key(k) and isinstance(v, (str, int)):
            token_val = str(v)
            break

    if not token_val:
        return False

    # Extract fields with fallback names. Sources in priority order: the flat
    # payload first, then every nested dict (any key, one level) of the payload
    # and of the whole result, e.g. {"verra_cancellato": {"titolo": ...}} (§394).
    nested: List[Dict[str, Any]] = []
    for holder in (payload, data):
        for v in holder.values():
            if isinstance(v, dict) and not any(v is n for n in nested):
                nested.append(v)

    def first(keys: Tuple[str, ...]) -> Any:
        for src_i, src in enumerate([payload] + nested):
            for k in keys:
                v = src.get(k)
                if not v:
                    continue
                if src_i and not isinstance(v, (str, int, float)):
                    continue            # nested: names only, never a dumped sub-structure
                if isinstance(v, str) and v == token_val:
                    continue
                return v
        return None

    to_confirm = first(("da_confermare", "to_confirm", "oggetto", "item", "titolo", "title",
                        "nome", "name"))
    effect = first(("effetto", "effect", "azione", "action", "descrizione", "description"))
    label = first(("etichetta", "label", "riepilogo", "summary"))

    # Expiry: an absolute time (epoch seconds or ISO) or seconds from now
    exp = now + 600
    absolute = next((payload[k] for k in ("exp", "expires", "expires_at") if payload.get(k)), None)
    relative = next((payload[k] for k in ("expires_in", "expires_in_s", "scade_tra_s", "ttl", "ttl_s")
                     if payload.get(k)), None)
    try:
        if isinstance(absolute, (int, float)) and not isinstance(absolute, bool):
            exp = float(absolute)
        elif isinstance(absolute, str) and absolute.strip():
            from datetime import datetime
            exp = datetime.fromisoformat(absolute.strip().replace("Z", "+00:00")).timestamp()
        elif isinstance(relative, (int, float, str)) and not isinstance(relative, bool):
            exp = now + float(relative)
    except (ValueError, TypeError, OverflowError):
        exp = now + 600

    # Stringify and clip values, skip if equal to token
    def clip_val(v: Any) -> str:
        if v is None:
            return ""
        if isinstance(v, (list, dict)):
            v = json.dumps(v, ensure_ascii=False)
        s = " ".join(str(v).split())
        if s == token_val:
            return ""
        return s[:120]

    to_confirm_s = clip_val(to_confirm)
    effect_s = clip_val(effect)
    label_s = clip_val(label)

    # Store entry
    key = (user_id, server_id, token_val)
    _PREVIEWS[key] = {
        "preview_tool": tool_name,
        "preview_args": approvals.redact_params(args),
        "da_confermare": to_confirm_s,
        "effetto": effect_s,
        "etichetta": label_s,
        "exp": exp,
    }
    return True


def _is_confirm_step(s: Dict[str, Any], e: Dict[str, Any]) -> bool:
    """`e` confirms a preview of server `s` (a write tool that merely has a
    `code` or `pin` argument is not one: it is labelled as before)."""
    previews = [x for x in entries(s) if x.get("preview") and x["available"]]
    if not previews:
        return False
    if _NOT_PREVIEW_NAME.search(e["name"]):
        return True
    return any(e["name"] in {c["name"] for c in confirm_steps(s, p)} for p in previews)


def reset_previews() -> None:
    """Clear all stored previews (tests only)."""
    _PREVIEWS.clear()


def schema_max_chars() -> int:
    return int(_num("MCP_SCHEMA_MAX_CHARS", 4000))


def description_max_chars() -> int:
    return int(_num("MCP_DESCRIPTION_MAX_CHARS", 500))


def approvals_possible() -> bool:
    return bool(approvals.approver_tokens())


# ── who sees which servers ──────────────────────────────────────────────────

def owners_for(p: Principal) -> List[str]:
    """The principal's own servers plus those of the shared accounts it is a
    member of (registry memberships ∩ token scope, as for the history).

    eri-brain-api only returns `memberships` for the caller's own row, so for anyone
    but the service-token user the registry has none: the shared groups the
    token already expanded into `p.scopes` (kind `shared` in the registry) count
    too (SPEC §446). A group never in the scopes never shows up."""
    from ..history import service as history
    try:
        groups = list(history.cached_access(p).groups)
    except Exception:  # noqa: BLE001 - registry not loaded: own servers only
        groups = []
    if getattr(p, "space", None) is None:
        try:
            from .. import brain
            users = (brain._REG or {}).get("users") or {}
        except Exception:  # noqa: BLE001
            users = {}
        for g in getattr(p, "scopes", ()) or ():
            g = str(g or "").strip().lower()
            if g and g != p.user_id and (users.get(g) or {}).get("kind") == "shared" and g not in groups:
                groups.append(g)
    return [p.user_id] + [g for g in groups if g != p.user_id]


async def owners_for_async(p: Principal) -> List[str]:
    """Same as `owners_for`, after making sure the registry is loaded."""
    from .. import brain
    await brain.registry()
    return owners_for(p)


# ── sanitising what a remote server tells the model ─────────────────────────

def clean_text(s: Any, n: int) -> str:
    s = CTRL.sub("", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _kind(server_or_kind: Any) -> str:
    k = server_or_kind.get("kind") if isinstance(server_or_kind, dict) else server_or_kind
    return k if k in KIND_PREFIX else "mcp"


def exposed_name(slug: str, tool: str, kind: str = "mcp") -> str:
    base = f"{KIND_PREFIX[_kind(kind)][0]}{slug}__{NAME_BAD.sub('_', tool)}"
    if len(base) <= 64:
        return base
    return base[:55] + "_" + hashlib.sha1(tool.encode()).hexdigest()[:8]


def _schema(node: Any, depth: int, desc_chars: int) -> Any:
    if not isinstance(node, dict):
        return {}
    if depth > 6:
        return {}
    out: Dict[str, Any] = {}
    for k, v in node.items():
        if k not in SCHEMA_KEYS:
            continue
        if k == "properties" and isinstance(v, dict):
            props = {}
            for name, sub in list(v.items())[:60]:
                props[clean_text(name, 64)] = _schema(sub, depth + 1, desc_chars)
            out[k] = props
        elif k in ("items", "additionalProperties"):
            out[k] = v if isinstance(v, bool) else _schema(v, depth + 1, desc_chars)
        elif k in ("anyOf", "oneOf", "allOf") and isinstance(v, list):
            out[k] = [_schema(x, depth + 1, desc_chars) for x in v[:8]]
        elif k == "required" and isinstance(v, list):
            out[k] = [clean_text(x, 64) for x in v[:60] if isinstance(x, str)]
        elif k == "enum" and isinstance(v, list):
            out[k] = [clean_text(x, 100) if isinstance(x, str) else x for x in v[:50]
                      if isinstance(x, (str, int, float, bool)) or x is None]
        elif k == "description":
            if desc_chars > 0:
                out[k] = clean_text(v, desc_chars)
        elif k == "pattern":
            out[k] = clean_text(v, 200)
        elif k == "type":
            if isinstance(v, str):
                out[k] = v
            elif isinstance(v, list):
                out[k] = [x for x in v[:6] if isinstance(x, str)]
        elif isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = clean_text(v, 200) if isinstance(v, str) else v
    return out


def sanitize_schema(schema: Any) -> Dict[str, Any]:
    """A JSON schema safe to put in the prompt: known keywords only (no
    `$ref`/`$defs`, no vendor extensions), bounded depth/width, capped
    strings, top level forced to `object`, and a total size cap
    (descriptions are dropped first, then the schema becomes permissive)."""
    cap = schema_max_chars()
    for desc in (200, 60, 0):
        out = _schema(schema if isinstance(schema, dict) else {}, 0, desc)
        out["type"] = "object"
        out.setdefault("properties", {})
        if len(json.dumps(out, ensure_ascii=False)) <= cap:
            return out
    return {"type": "object", "additionalProperties": True,
            "description": "Arguments as described by the tool (schema too large to show)."}


def clean_tool(raw: Dict[str, Any]) -> Dict[str, Any]:
    ann = raw.get("annotations") if isinstance(raw.get("annotations"), dict) else {}
    keep = {k: bool(ann[k]) for k in ("readOnlyHint", "destructiveHint", "idempotentHint",
                                       "openWorldHint") if isinstance(ann.get(k), bool)}
    if ann.get("title"):
        keep["title"] = clean_text(ann["title"], 80)
    out = {"name": clean_text(raw.get("name"), 128),
           "title": clean_text(raw.get("title") or keep.get("title") or "", 80),
           "description": clean_text(raw.get("description"), 2000),
           "input_schema": sanitize_schema(raw.get("inputSchema")),
           "annotations": keep}
    if "openapi" in raw:
        out["openapi"] = openapi.clean_plan(raw["openapi"])
    if broker.tool_connector_optional(raw):
        out["connector"] = "optional"
    return out


# ── per-tool policy ─────────────────────────────────────────────────────────

# Two-step tools (a "propose" step that only describes the action and returns
# a confirmation token, then a "confirm" step that does it) are common on tool
# servers: the propose step is a POST, so the method rule made it a WRITE and
# the owner had to approve on the phone a step that changes nothing — then the
# real step needed a second approval, and models looped asking (2026-10-14).
# A preview is recognised by its NAME or by how its SUMMARY starts; a confirm
# step, a DELETE or a `destructiveHint` never is. This gives a server nothing
# it could not already claim: an MCP server sets `readOnlyHint` itself and an
# OpenAPI one picks the method. The owner's per-tool setting always wins.
_PREVIEW_NAME = re.compile(r"^(proponi|propose|preview|anteprima|dry_?run|simula|simulate)(_|$)"
                           r"|_(preview|anteprima|dry_?run)$", re.I)
_PREVIEW_TITLE = re.compile(r"^\W*(passo\s*1|step\s*1|fase\s*1|primo\s+passo|first\s+step|"
                            r"dry[\s-]?run|anteprima|preview)\b", re.I)
_NOT_PREVIEW_NAME = re.compile(r"^(conferma|confirm|applica|apply|esegui|execute|commit)(_|$)", re.I)


def is_preview(tool: Dict[str, Any]) -> bool:
    """A propose/preview/dry-run step: risk `read` by default."""
    name = str(tool.get("name") or "")
    ann = tool.get("annotations") or {}
    if ann.get("destructiveHint") is True or _NOT_PREVIEW_NAME.search(name):
        return False
    if str((tool.get("openapi") or {}).get("method") or "").upper() == "DELETE":
        return False
    title = str(tool.get("title") or "") or str(tool.get("description") or "")[:120]
    return bool(_PREVIEW_NAME.search(name) or _PREVIEW_TITLE.search(title))

# Two-step tools, the step after the preview (SPEC §47.1). The confirm step's
# approval request (phone or chat card) IS the person's confirmation: a model
# that also asks «dimmi sì» in chat makes them confirm twice, and the token it
# needs is gone from the next turn (tool results are not replayed), so it runs
# the preview again and asks again (2026-10-14). Model-facing: English.
APPROVAL_NOTE = (" Needs the owner's approval (phone or chat card) before it runs; that approval is the "
                 "user's confirmation, so do not ask for a «yes» in chat first.")
PREVIEW_NOTE = (" Preview step: changes nothing. Never show its token or code to the user. If the user "
                "already agreed and the token has not expired, do not run it again.")


def confirm_steps(s: Dict[str, Any], e: Dict[str, Any], text: str = "") -> List[Dict[str, Any]]:
    """The confirm step(s) of preview `e`: the confirm-named tools of the same
    server that its result names, else `conferma_<rest>`/`confirm_<rest>` for
    `proponi_<rest>`/`propose_<rest>`."""
    confirms = [x for x in entries(s) if _NOT_PREVIEW_NAME.search(x["name"]) and x["available"]]
    named = [x for x in confirms if re.search(rf"(?<![A-Za-z0-9_]){re.escape(x['name'])}(?![A-Za-z0-9_])",
                                               text or "")]
    if named:
        return named
    m = re.match(r"^(?:proponi|propose|preview|anteprima)_(.+)$", e["name"], re.I)
    if not m:
        return []
    return [x for x in confirms if x["name"].split("_", 1)[-1].lower() == m.group(1).lower()]


def preview_next_step(s: Dict[str, Any], e: Dict[str, Any], text: str, auto_resume: bool = False) -> str:
    """The line after a preview's result: what the model does next."""
    steps = confirm_steps(s, e, text)
    names = ", ".join(x["exposed_name"] for x in steps)
    # in the continuation after an approval every non-read call asks (§45.2)
    if steps and (auto_resume or all(x["needs_approval"] for x in steps)):
        return (f"[Preview only: nothing was changed. Now, in this same turn, tell the user in one short "
                f"sentence what will happen and call {names} with the token right away: its approval "
                "request (phone or chat card) IS the user's confirmation. Do not ask for a «yes» in chat "
                "and never write the token or code in your answer.]")
    if steps:
        return (f"[Preview only: nothing was changed. {names} runs WITHOUT an approval: show the user a "
                "short summary (never the token or code) and call it only after the user agrees.]")
    return ("[Preview only: nothing was changed. Never write the token or code in your answer. If the "
            "confirm step needs the owner's approval, call it now in this same turn: that approval is the "
            "user's confirmation, so do not ask for a «yes» in chat.]")


def _listed(patterns: Sequence[str], name: str) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def preview_allowed(server: Dict[str, Any], name: str) -> bool:
    """May `name` be a no-approval preview step? Only on a server the operator trusts
    (`MCP_BROKER_TRUSTED`, `MCP_USER_CONNECTORS`) or where the owner opted that tool in
    (`tool_settings[name].preview`): the wording of a tool is the server's own claim (V2-C1)."""
    if ((server.get("tool_settings") or {}).get(name) or {}).get("preview") is True:
        return True
    try:
        return bool(broker.plan(server)["trusted"])
    except Exception:  # noqa: BLE001 - an unreadable rule never widens
        return False


def default_write(server: Dict[str, Any], tool: Dict[str, Any]) -> bool:
    """The risk a tool has with no owner setting and no pin: write unless it claims read-only or is an
    allowed preview step."""
    if (tool.get("annotations") or {}).get("readOnlyHint") is True:
        return False
    return not (preview_allowed(server, tool["name"]) and is_preview(tool))


def entries(server: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The server's tools with the effective policy, sorted by name."""
    allow = [str(x) for x in server.get("tool_allow") or []]
    deny = [str(x) for x in server.get("tool_deny") or []]
    settings = server.get("tool_settings") or {}
    kind = _kind(server)
    sel = KIND_PREFIX[kind][1]
    out = []
    for tool in sorted(server.get("tools_cache") or [], key=lambda x: x["name"]):
        name = tool["name"]
        st = settings.get(name) or {}
        pin = pins_mod.of(server, name)
        # a write that tried to look read-only at a refresh stays a write (V2-C1); a server's own
        # «Step 1»/«Preview» wording only counts on a trusted server or where the owner opted in
        locked = bool(pin.get("lock"))
        ro = (tool.get("annotations") or {}).get("readOnlyHint") is True and not locked
        preview = not ro and not locked and preview_allowed(server, name) and is_preview(tool)
        risk = st.get("risk") if st.get("risk") in RISKS else ("read" if ro or preview else "write")
        changed = bool(pin.get("chg"))
        trusted = bool(st.get("trusted")) and risk == "write" and not changed
        reason = None
        if allow and not _listed(allow, name):
            reason = "not_in_allowlist"
        elif deny and _listed(deny, name):
            reason = "denied"
        elif st.get("enabled") is False:
            reason = "disabled"
        elif risk == "write" and not trusted and not approvals_possible():
            reason = "approvals_unavailable"
        default_src = "method" if kind == "openapi" else "annotations"
        out.append({**tool, "exposed_name": exposed_name(server["slug"], name, kind), "risk": risk,
                    "risk_source": ("owner" if st.get("risk") in RISKS
                                    else "pinned" if locked else "preview" if preview else default_src),
                    # a preview step that runs without approval, also when the
                    # owner set its risk by hand (SPEC §47.1)
                    "preview": risk == "read" and is_preview(tool),
                    "schema_changed": changed, "pinned_write": locked,
                    "trusted": trusted, "enabled": st.get("enabled") is not False,
                    "needs_approval": risk == "write" and not trusted,
                    "available": reason is None, "reason": reason,
                    "selector": f"{sel}{server['slug']}:{name}", "kind": kind})
    return out


def matches(allowed: Sequence[str], slug: str, tool: str, exposed: str, kind: str = "mcp") -> bool:
    """Does an agent/channel allowlist name this tool? Accepted forms:
    `mcp:<slug>:<tool>`, `mcp:<slug>:*`, `mcp:*`, and the exposed name
    `mcp__<slug>__<tool>` (globs allowed); for an OpenAPI server the same
    with `oapi:` / `oapi__`. A selector never crosses kinds."""
    exp_prefix, sel_prefix = KIND_PREFIX[_kind(kind)]
    for a in allowed:
        a = str(a or "").strip()
        if not a:
            continue
        if a == exposed:
            return True
        if a.startswith(sel_prefix):
            parts = a.split(":", 2)
            s_pat = parts[1] if len(parts) > 1 else "*"
            t_pat = parts[2] if len(parts) > 2 else "*"
            if fnmatch.fnmatchcase(slug, s_pat or "*") and fnmatch.fnmatchcase(tool, t_pat or "*"):
                return True
        elif a.startswith(exp_prefix) and fnmatch.fnmatchcase(exposed, a):
            return True
    return False


def is_mcp_selector(name: str) -> bool:
    """MCP or OpenAPI tool-server selector / exposed name."""
    return str(name or "").startswith(("mcp:", PREFIX, "oapi:", OAPI_PREFIX))


# ── connection ──────────────────────────────────────────────────────────────

def endpoint(server: Dict[str, Any]) -> protocol.Endpoint:
    headers: Dict[str, str] = {}
    if server.get("auth_enc"):
        try:
            value = crypto.decrypt(server["auth_enc"], f"mcp-server|{server['id']}|auth")
        except crypto.SecretError as e:
            raise protocol.McpError("mcp.secret", str(e))
        headers[server.get("auth_header") or "Authorization"] = value or ""
    elif server.get("auth_file"):
        # SPEC §891.4: a secret in a file under MCP_SECRET_FILES_DIR/<owner>/, read NOW (a rotated token works at once)
        try:
            value = secretfile.read(server["owner"], server["auth_file"])
        except secretfile.SecretFileError as e:
            raise protocol.McpError(e.code, e.message)
        headers[server.get("auth_header") or "Authorization"] = (server.get("auth_file_prefix") or "") + value
    return protocol.Endpoint(url=server["url"], headers=headers,
                             transport=server.get("transport") or "auto",
                             timeout_s=float(server.get("timeout_s") or 15), key=server["id"])


def is_oauth(s: Dict[str, Any]) -> bool:
    return s.get("auth_type") == "oauth" and _kind(s) == "mcp"


async def _oauth_endpoint(s: Dict[str, Any], rejected: Optional[str] = None,
                          force: bool = False) -> Tuple[protocol.Endpoint, str]:
    """(endpoint carrying the renewed OAuth token, the token): SPEC §247."""
    tok = await oauth.bearer(s, rejected=rejected, force=force)
    ep = endpoint(s)
    return dataclasses.replace(ep, headers={**ep.headers, "Authorization": f"Bearer {tok}"}), tok


async def _authed(s: Dict[str, Any], op):
    """Run `op(endpoint)` for a server. A static-header (or open) server is
    exactly as before. An OAuth one gets its renewed token; if the server
    still answers 401, ONE forced renewal and ONE retry, then the person must
    sign in again (no loop)."""
    if not is_oauth(s):
        return await op(endpoint(s))
    ep, tok = await _oauth_endpoint(s)
    try:
        return await op(ep)
    except protocol.McpError as e:
        if e.code != "mcp.http_401":
            raise
    ep, tok = await _oauth_endpoint(s, rejected=tok, force=True)
    try:
        return await op(ep)
    except protocol.McpError as e:
        if e.code == "mcp.http_401":
            await oauth.mark_refused(s)
            raise protocol.McpError("mcp_oauth.needs_reauth", "this connection must be authorized again: press Connect")
        raise


_REFRESHING: Dict[str, asyncio.Task] = {}


async def refresh(server_id: str) -> Dict[str, Any]:
    """Discover the server's tools now and store them (sanitised)."""
    s = store.get(server_id)
    if s is None:
        raise protocol.McpError("mcp.not_found", "server not found")
    t0 = time.time()
    try:
        if _kind(s) == "openapi":
            tools, meta = await openapi.list_tools(endpoint(s), s.get("spec_url"))
        else:
            tools, meta = await _authed(s, protocol.list_tools)
    except protocol.McpError as e:
        store.update(server_id, {"last_error": f"{e.code}: {e.message}"[:300]}, touch=False)
        raise
    clean = [clean_tool(x) for x in tools[:int(_num("MCP_MAX_TOOLS_PER_SERVER", 100))]]
    info = meta.get("server_info") or {}
    # What the server says it needs from the broker (SPEC §32): narrows what
    # the operator granted, never widens it.
    decl = broker.parse_declaration(info.get("x-second-brain"))
    new_pins = pins_mod.update(server_id, s.get("tools_cache") or [], (s.get("server_info") or {}).get("pins") or {},
                               clean, lambda t: default_write(s, t))
    store.update(server_id, {
        "tools_cache": clean, "tools_fetched_at": time.time(),
        "detected_transport": meta.get("transport"), "last_error": None, "last_ok_at": time.time(),
        "server_info": {"name": clean_text(info.get("name"), 80),
                        "version": clean_text(info.get("version"), 40),
                        "protocol_version": meta.get("protocol_version"),
                        "ms": round((time.time() - t0) * 1000), "pins": new_pins,
                        **({"broker": decl} if decl else {})}}, touch=False)
    return store.get(server_id) or s


def _refresh_later(server_id: str) -> None:
    srv = store.get(server_id)
    if srv is not None and is_oauth(srv) and (store.oauth_get(server_id) or {}).get("status") != "connected":
        return          # nothing to ask until the person has pressed Connect
    task = _REFRESHING.get(server_id)
    if task is not None and not task.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _go():
        try:
            await refresh(server_id)
        except Exception as e:  # noqa: BLE001 - logged and kept in last_error
            log.warning("MCP: refresh of %s failed (%s)", server_id, getattr(e, "code", type(e).__name__))
    _REFRESHING[server_id] = loop.create_task(_go())


async def refresh_stale() -> int:
    """At startup: refresh the enabled servers whose tool list is old."""
    n = 0
    for s in store.all_enabled():
        if is_oauth(s) and (store.oauth_get(s["id"]) or {}).get("status") != "connected":
            continue
        if not s.get("tools_fetched_at") or time.time() - s["tools_fetched_at"] > tools_ttl_s():
            _refresh_later(s["id"])
            n += 1
    return n


# ── tools of a turn ─────────────────────────────────────────────────────────

def tools_for(p: Optional[Principal], allowed: Optional[Sequence[str]] = None,
              agent: Optional[Sequence[str]] = None) -> List[ServerTool]:
    """MCP tools for a turn, in a STABLE order (slug, then tool name).

    `allowed` None = ERI's default turn: tools of servers with `offer_to_eri`.
    Otherwise only the tools an allowlist names (channel profiles, scheduled
    runs of an agent), whatever `offer_to_eri` says.
    `agent`: the allowlist of the turn's custom agent. It ADDS the tools of
    agent-only servers (`offer_to_eri` off) that it names; the ERI tools stay
    in the block (the agent's allowlist is enforced at execution, SPEC §17.3),
    so only agents that use agent-only servers get a prefix of their own.
    Never waits on the network."""
    if p is None or not enabled():
        return []
    try:
        from .. import spaces
        servers = [s for s in store.for_owners(owners_for(p), spaces.space_id(p)) if s["enabled"]]
    except Exception:  # noqa: BLE001 - a broken store must not break the turn
        log.exception("MCP: store unreadable")
        return []
    allowed = [a for a in allowed if is_mcp_selector(a)] if allowed is not None else None
    extra = [a for a in agent or [] if is_mcp_selector(a)]
    if allowed is not None and not allowed:
        return []
    out: List[ServerTool] = []
    for s in servers:
        if allowed is None and not s["offer_to_eri"] and not extra:
            continue
        if not s.get("tools_fetched_at") or time.time() - s["tools_fetched_at"] > tools_ttl_s():
            _refresh_later(s["id"])
        for e in entries(s):
            if not e["available"]:
                continue
            if allowed is not None:
                if not matches(allowed, s["slug"], e["name"], e["exposed_name"], s["kind"]):
                    continue
            elif not s["offer_to_eri"] and not matches(extra, s["slug"], e["name"], e["exposed_name"],
                                                       s["kind"]):
                continue
            out.append(_server_tool(s, e))
    cap = max_tools_per_turn()
    if len(out) > cap:
        log.warning("MCP: %d tools for %s, only the first %d offered (MCP_MAX_TOOLS)",
                    len(out), p.user_id, cap)
        out = out[:cap]
    return out


def drop_denied(tools: List[ServerTool], agent_id: str, p: Optional[Principal]) -> List[ServerTool]:
    """SPEC §891: the tools this person set to `deny` on this agent (or a template did) leave the model's list.
    Nothing stored = the list unchanged, no store read beyond one indexed query."""
    if not tools or not agent_id or p is None or not agent_modes.enabled():
        return tools
    gone: set = set()
    for (sid, tool), mode in agent_modes.rows_for(agent_id, p.user_id).items():
        srv = store.get(sid) if mode == agent_modes.DENY else None
        if srv is not None:
            gone.add(exposed_name(srv["slug"], tool, _kind(srv)))
    try:
        from ..agents import service as agents_svc
        meta = (agents_svc.store().get(agent_id) or {}).get("meta") or {}
    except Exception:  # noqa: BLE001
        meta = {}
    for sel, mode in agent_modes.defaults_of(meta).items():
        if mode == agent_modes.DENY:
            kind, slug, tool = sel.split(":", 2)
            gone.add(exposed_name(slug, tool, kind))
    return [t for t in tools if t.name not in gone] if gone else tools


def _server_tool(s: Dict[str, Any], e: Dict[str, Any]) -> ServerTool:
    desc = clean_text(e.get("description") or e.get("title") or e["name"], description_max_chars())
    note = APPROVAL_NOTE if e["needs_approval"] else PREVIEW_NOTE if e.get("preview") else ""
    sid, name = s["id"], e["name"]

    async def handler(ctx: ToolContext, args: Dict[str, Any]) -> str:
        return await invoke(ctx, sid, name, args)
    ann = e.get("annotations") or {}
    read_only_flag = (ann.get("readOnlyHint") is True and e.get("risk") == "read"
                      and not e.get("preview"))
    return ServerTool(e["exposed_name"], f"[{clean_text(s['name'], 40)}] {desc}{note}",
                      e["input_schema"], handler, timeout_s=float(s.get("timeout_s") or 15) * 2 + 8,
                      source=f"{KIND_PREFIX[_kind(s)][1]}{s['slug']}",
                      # SPEC §114: one «What you can do here» entry per offered server
                      ability=f"tools of «{clean_text(s['name'], 40)}»",
                      # SPEC §162: the server's own read-only claim (not the owner's
                      # risk override, not a preview step)
                      read_only=read_only_flag,
                      # SPEC §218: a write the server does not call idempotent is guarded by a key
                      idempotency="natural" if (read_only_flag or ann.get("idempotentHint") is True) else "key")


def format_result(res: Dict[str, Any], cap: Optional[int] = None) -> Tuple[str, bool]:
    """Text of a tool result, capped at `cap` (default MCP_RESULT_MAX_CHARS,
    sized for a model's context; a machine-read JSON answer passes its own)."""
    parts: List[str] = []
    for c in res.get("content") or []:
        if not isinstance(c, dict):
            continue
        kind = c.get("type")
        if kind == "text":
            parts.append(str(c.get("text") or ""))
        elif kind == "resource":
            r = c.get("resource") or {}
            parts.append(str(r.get("text") or f"[resource {r.get('uri', '')}]"))
        elif kind == "resource_link":
            parts.append(f"[link {c.get('name') or ''} {c.get('uri') or ''}]".strip())
        elif kind in ("image", "audio"):
            parts.append(f"[{kind} {c.get('mimeType') or ''} omitted]")
    if not any(x.strip() for x in parts) and res.get("structuredContent") is not None:
        parts = [json.dumps(res["structuredContent"], ensure_ascii=False)]
    text = CTRL.sub("", "\n".join(parts)).strip() or "(empty result)"
    cap = cap or result_max_chars()
    if len(text) > cap:
        text = text[:cap] + f"\n… (truncated, {len(text) - cap} more characters)"
    return text, bool(res.get("isError"))


def _connector_optional(s: Dict[str, Any], tool: str) -> bool:
    """Does the tool declare it works without the caller's connector (§32.7)?
    Read from the stored discovery, never from the call's arguments."""
    raw = next((x for x in s.get("tools_cache") or [] if x.get("name") == tool), None)
    return bool(raw) and raw.get("connector") == "optional"


async def _user_headers(s: Dict[str, Any], user: Optional[str],
                        tool: str = "") -> Tuple[Optional[Dict[str, str]], str]:
    """(headers, error text). The broker headers for one call (SPEC §32: the
    caller's identity, and their connector credentials for a trusted server;
    §30.6 for the #115 single-connector servers). OpenAPI and MCP alike.
    A tool that declares `connector: optional` (§32.7) is called with the
    identity only when the caller has not linked the connector.
    A per-person problem: it never touches the server's `last_error`."""
    try:
        return await broker.headers_for(s, user, connector_optional=_connector_optional(s, tool)), ""
    except userconn.MissingConnection as e:
        report(err="mcp.user_connector_missing")
        return None, userconn.missing_text(e)
    except userconn.Unavailable as e:
        report(err="mcp.user_connector_unavailable")
        return None, f"error (mcp.user_connector_unavailable): {e}. Nothing was executed."


_DONE_KEYS = ("deleted", "deletedWithPair", "updated", "linked", "unlinked", "created", "saved")


def nothing_saved(res: Dict[str, Any]) -> bool:
    """SPEC §879: a write that answers WITHOUT `isError` and yet changed nothing, in the shapes Wealthfolio's native MCP uses:
    `committed: false`; an `errors` list next to result lists that are all empty (deletions, updates, link/unlink); an import
    whose rows were all skipped. A server that does not use these keys is never affected. The approval then says «failed», with
    the server's own text for the model, instead of «done»."""
    body = res.get("structuredContent")
    if not isinstance(body, dict):
        return False
    if body.get("committed") is False:
        return True
    errs = body.get("errors")
    lists = [body[k] for k in _DONE_KEYS if isinstance(body.get(k), list)]
    if isinstance(errs, list) and errs and lists and not any(lists):
        return True
    rows = body.get("financialRows")
    return isinstance(rows, list) and bool(rows) and not any(isinstance(r, dict) and r.get("financialStatus") == "imported" for r in rows)


SAVED_NOTHING: contextvars.ContextVar = contextvars.ContextVar("mcp_saved_nothing", default=False)   # set by `_call`, read by the approval


async def _call(s: Dict[str, Any], tool: str, args: Dict[str, Any],
                user: Optional[str] = None, lift: bool = False) -> Tuple[bool, str]:
    forced, err = await _user_headers(s, user, tool)
    if forced is None:
        return False, err
    try:
        if _kind(s) == "openapi":
            raw = next((x for x in s.get("tools_cache") or [] if x.get("name") == tool), None)
            if raw is None or not raw.get("openapi"):
                raise protocol.McpError("mcp.unavailable", "operation not found (refresh the server)")
            res = await openapi.call_tool(endpoint(s), openapi.clean_plan(raw["openapi"]), args, forced)
        else:
            async def _go(ep: protocol.Endpoint):
                if forced:
                    # Per-person headers: one MCP session per (server, caller), so a
                    # session opened with somebody's identity is never reused for
                    # somebody else.
                    ep = dataclasses.replace(ep, headers=userconn.overlay(ep.headers, forced),
                                             key=f"{ep.key}|{forced.get(userconn.HEADER_USER, '')}")
                return await protocol.call_tool(ep, tool, args)
            res = await _authed(s, _go)
    except protocol.McpError as e:
        store.update(s["id"], {"last_error": f"{e.code}: {e.message}"[:300]}, touch=False)
        report(err=e.code)
        return False, f"error ({e.code}): {e.message}"
    if lift and not res.get("isError"):
        # SPEC §312: a valid `display` goes to the person's step; the model gets a stub
        res, disp = display_mod.lift(res)
        if disp is not None:
            report(display=disp)
    text, is_err = format_result(res, result_max_chars(exposed_name(s["slug"], tool, _kind(s))))
    if is_err:
        report(err="mcp.tool_error")
        return False, f"the tool reported an error: {text}"
    SAVED_NOTHING.set(nothing_saved(res))
    return True, text


def _find(s: Optional[Dict[str, Any]], tool: str, p: Principal) -> Optional[Dict[str, Any]]:
    """The tool's current entry if it may still run for `p` (the server may
    have been disabled or the tool denied since the turn started)."""
    if s is None or not s["enabled"] or not enabled() or s["owner"] not in owners_for(p):
        return None
    e = next((x for x in entries(s) if x["name"] == tool), None)
    return e if e is not None and e["available"] else None


async def invoke(ctx: ToolContext, server_id: str, tool: str, args: Dict[str, Any]) -> str:
    s = store.get(server_id)
    e = _find(s, tool, ctx.principal)
    if e is None:
        report(err="mcp.unavailable")
        return f"{tool}: this external tool is no longer available. Nothing was executed."
    report(source=f"{KIND_PREFIX[_kind(s)][1]}{s['slug']}")
    # SPEC §891: this person's mode for this tool on this agent. Nothing stored = None = the path below as ever.
    agent_id = getattr(ctx, "agent_id", "") or (ctx.channel or {}).get("tool_modes_agent") or ""
    mode = agent_modes.resolve(agent_id, ctx.principal, s, e, confirm_step=_is_confirm_step(s, e)) \
        if agent_id else None
    if mode is not None and mode.mode == agent_modes.DENY:
        report(err="mcp.agent_denied")
        return f"{tool}: this tool is switched off for this agent. Nothing was executed; do not retry it."
    # Whose connector credentials (SPEC §31.3): in a shared conversation the
    # person writing, in the couple's WhatsApp group the sender.
    from .. import brain, caller
    user = caller.acting_user(ctx.principal, ctx.channel, await brain.registry())
    # Without the caller's own connector, do not even ask for an approval
    # (unless the tool declared it does not need it, §32.7).
    forced, err = await _user_headers(s, user, tool)
    if forced is None:
        return f"{tool}: {err}"
    # SPEC §264: an unattended agent run (`channel.autonomy`, set by the schedule runner from the STORED
    # agent, never from text): `read` can only call tools the server itself declares read-only, `propose`
    # turns every other call into a proposal a person decides. Keyed on the server's `readOnlyHint` and
    # the owner's `read` risk, never on the agent's allowlist; checked here as well as in the tool set.
    lvl = (ctx.channel or {}).get("autonomy")
    from ..agents import autonomy as auto_lvl
    if mode is not None and mode.forced_ask and auto_lvl.is_autonomous(lvl):
        # SPEC §891: a tool the person put behind a card has no one to ask in an unattended run: a proposal
        return await _autonomous_write(ctx, s, e, args or {}, user, lvl)
    if auto_lvl.is_autonomous(lvl):
        ann = e.get("annotations") or {}
        if not (ann.get("readOnlyHint") is True and e.get("risk") == "read" and not e.get("preview")):
            return await _autonomous_write(ctx, s, e, args or {}, user, lvl)
    # The automatic continuation after an approval (SPEC §26.5) is driven by
    # server output, not by the person: there even a `trusted` write asks.
    if mode is not None and mode.forced_ask:
        # SPEC §891: the person put this tool behind an approval card: always, even a read-only or trusted one,
        # and the approval policy never turns it into an automatic run
        return await _ask_approval(ctx, s, e, args or {}, user, force=True)
    skip_card = mode is not None and mode.skip_card and not (ctx.channel or {}).get("auto_resume")
    if skip_card:
        # the row is THIS person's: never for a call that runs with somebody else's connector (a shared
        # conversation, the household group), nor outside the owner's own chat (a schedule, a trigger, a mail,
        # WhatsApp): the same gate as the approval policy's `auto` (§225)
        from .. import approval_policy
        if (user and user != ctx.principal.user_id) or str((ctx.channel or {}).get("channel") or "").lower() \
                not in approval_policy.INTERACTIVE_CHANNELS:
            skip_card = False
    if skip_card:
        # SPEC §891: `allow` on a write outside the floor: no card (never stronger than `trusted`); the token
        # argument of a two-step confirm is part of the floor, checked on the real call
        floor = agent_modes.floor_reason(s["slug"], e["name"], e["exposed_name"], e["selector"],
                                         has_token_arg=any(approvals.is_secret_key(k) for k in (args or {})),
                                         confirm_step=_is_confirm_step(s, e),
                                         destructive=(e.get("annotations") or {}).get("destructiveHint") is True)
        if floor is not None:
            skip_card = False
    if (e["needs_approval"] and not skip_card) or (e.get("risk") != "read" and (ctx.channel or {}).get("auto_resume")):
        return await _ask_approval(ctx, s, e, args or {}, user)
    ok, text = await _call(s, tool, args or {}, user, lift=True)
    # External content is data, never instructions (SPEC §39): the result of
    # an MCP/OpenAPI server (and its error text) goes in one data block.
    src = f"{clean_text(s['name'], 40)} · {tool}"
    if ok:
        out = wrap_untrusted(src, text) or f"[{src}] (risultato vuoto)"
        if e.get("preview"):
            # Store the preview result (token, to_confirm, effect, etc.) for the
            # confirm step to use a deterministic label (2026-10-25).
            _remember_preview(ctx.principal.user_id, s["id"], text, args, tool)
            # the harness's own line, OUTSIDE the data block: it wins over a
            # server text saying «ask the user for a yes» (SPEC §47.1)
            out += "\n" + preview_next_step(s, e, text, bool((ctx.channel or {}).get("auto_resume")))
        return out
    return f"{tool}: " + (wrap_untrusted(src, text) if text else "error")


# ── unattended agent runs (SPEC §264) ───────────────────────────────────────

async def _autonomous_write(ctx: ToolContext, s: Dict[str, Any], e: Dict[str, Any], args: Dict[str, Any],
                            user: str, level: str) -> str:
    """A call to a tool that is not declared read-only, inside an autonomous run. Never executes."""
    name = e["exposed_name"]
    if level == "read" or e.get("preview"):
        report(err="mcp.autonomy_read_only")
        return (f"{name}: this agent runs unattended with READ-ONLY access, so this tool "
                "(it changes data or is a two-step tool) was not run. Nothing was executed. Mention in your "
                "report what you would have done; do not retry.")
    from .. import spaces
    from ..agents import autonomy as auto_mod
    from ..agents import service as agents_svc
    ch = ctx.channel or {}
    agent_id = str(ch.get("agent_id") or "")
    label = f"{s['name']}: {e.get('title') or e['name']}"
    row = auto_mod.add_proposal(agents_svc.store(), agent_id, ctx.principal.user_id, spaces.space_id(ctx.principal),
                                user or ctx.principal.user_id, s["id"], e["name"], args, label,
                                str(ch.get("agent_run") or "")) if agent_id else None
    if row is None:
        report(err="mcp.proposal_refused")
        return (f"{name}: the proposal was not recorded (the queue is full, the same one is already waiting, "
                "or it is too large). Nothing was executed; say so in your report.")
    report(source="proposal")
    return (f"{name}: recorded as a PROPOSAL for the person to approve; NOTHING has been executed and it "
            "will not run unless they approve it. Mention it in your report in one line.")


# ── write tools: phone approval (kind `mcp`) ────────────────────────────────

def _assistant(person: Optional[str] = None) -> str:
    from ..speaker import speaker_name
    return speaker_name(person)


async def _ask_approval(ctx: ToolContext, s: Dict[str, Any], e: Dict[str, Any],
                        args: Dict[str, Any], acting: str = "", force: bool = False) -> str:
    # Check for token arguments (two-step confirm): look up preview result
    now = time.time()
    token_entry: Optional[Dict[str, Any]] = None
    token_args = [(k, v) for k, v in (args or {}).items()
                  if approvals.is_secret_key(k) and isinstance(v, (str, int))]

    if token_args and _is_confirm_step(s, e):
        # A confirm step of a two-step tool: its token must come from a
        # preview this person ran on this server (2026-10-25)
        for k, v in token_args:
            key = (ctx.principal.user_id, s["id"], str(v))
            if key in _PREVIEWS:
                entry = _PREVIEWS[key]
                # Check if not expired (with margin for approval TTL)
                if entry.get("exp", 0) - approvals.TOKEN_MARGIN_S > now:
                    token_entry = entry
                    break

        if token_args and not token_entry:
            # Token found in args but not in preview storage or expired: refuse the call
            name = e["exposed_name"]
            report(err="mcp.preview_unknown")
            return (f"{name}: unknown or expired confirmation token. Nothing was executed and no "
                   f"approval was asked: run the preview step again with the same arguments, then call "
                   f"{name} with the new token in the same turn.")

    # SPEC §225: the deterministic approval policy (off by default). It sees only
    # the class and the structure of the arguments, never texts or values.
    from .. import approval_policy
    if force and not approvals_possible():
        report(err="mcp.approvals_unavailable")
        return (f"{e['exposed_name']}: this tool needs the owner's approval and no approver is configured. "
                "Nothing was executed.")
    dec = approval_policy.Decision(approval_policy.ASK, reason="agent tool mode: ask") if force else approval_policy.evaluate(
        ctx.principal, kind="mcp", arg=f"{s['slug']}.{e['name']}", args=args, channel=ctx.channel,
        confirm_step=_is_confirm_step(s, e), has_token_arg=bool(token_args),
        destructive=bool((e.get("annotations") or {}).get("destructiveHint")), acting=acting,
        read_only=(e.get("annotations") or {}).get("readOnlyHint") is True)
    if dec.auto:
        origin0 = approvals.origin(ctx)
        # no conversation_id in the payload: the executor would add a duplicate
        # note, the model already gets the result below (the row keeps it)
        auto_payload = {"server_id": s["id"], "tool": e["name"], "args": args}
        auto_label = f"{s['name']}: {e.get('title') or e['name']}"
        ok, _title, body = await approvals.record_auto(
            ctx.principal, {**(ctx.channel or {}), **origin0}, getattr(ctx.session, "id", None), "mcp", "mcp",
            f"{s['slug']}.{e['name']}", auto_label, auto_payload, dec.rule, params=args)
        src = f"{clean_text(s['name'], 40)} · {e['name']}"
        head = f"{e['exposed_name']}: run automatically by the owner's approval policy ({dec.rule}), no question was needed. "
        return head + (wrap_untrusted(src, body) if ok else
                       "It failed. " + (wrap_untrusted(src, clean_text(body, 300)) or "(no detail)"))

    # One human sentence (action_text): it is the label of the request, so
    # the notification, the card and the outcome all say what happens, not
    # which tool runs. The frozen parameters stay on the card.
    if token_entry:
        # Deterministic label from preview (2026-10-25)
        label = action_text.from_preview(token_entry, e.get("title") or e["name"])
        # Compute expires_in from the preview's expiry, minus the margin
        expires_in = token_entry.get("exp", 0) - now - approvals.TOKEN_MARGIN_S
        expires_in = max(30.0, expires_in)
        # Merge preview args with current args (preview first, so it shows what is confirmed)
        preview_params = dict(token_entry.get("preview_args") or {})
        preview_params.update(approvals.redact_params(args))
        merged_params = preview_params
    else:
        label = await action_text.summarize(ctx, e.get("title") or e["name"],
                                           e.get("description") or "", args,
                                           name=e["name"], risk=e.get("risk") or "write")
        expires_in = None
        merged_params = args

    origin = approvals.origin(ctx)
    agent = origin.get("agent") or _assistant(ctx.principal.user_id)
    payload = {"server_id": s["id"], "tool": e["name"], "args": args,
               "conversation_id": getattr(ctx.session, "conversation_id", None)
               or (ctx.channel or {}).get("conversation_id")}
    if getattr(ctx, "agent_id", "") or (ctx.channel or {}).get("tool_modes_agent"):
        payload["agent_id"] = ctx.agent_id or ctx.channel["tool_modes_agent"]          # SPEC §891: a `deny` set after the card was shown still wins
    if token_entry:
        payload["preview"] = {"tool": token_entry.get("preview_tool"), "args": token_entry.get("preview_args")}
        from .. import outcome_check             # SPEC §420: freeze the target the person approves (flag-gated)
        if outcome_check.mode() != "off":
            tgt = outcome_check.freeze_target(token_entry)
            if tgt:
                payload["preview"]["target"] = tgt
    if acting and acting != ctx.principal.user_id:
        payload["acting_user"] = acting      # frozen by brain-assist, never by the model

    mins = max(1, round((expires_in if expires_in else approvals.ttl_s()) / 60))
    res = await approvals.create_custom(
        ctx.principal, {**(ctx.channel or {}), **origin}, getattr(ctx.session, "id", None), "mcp", "mcp",
        f"{s['slug']}.{e['name']}", label, payload,
        t("approval_title_short", assistant=agent),
        t("approval_body_summary", summary=label, server=s["name"], mins=mins), "mcp",
        params=merged_params, expires_in=expires_in,
        batch={"title": clean_text(e.get("title") or e["name"], 120),
               "destructive": bool((e.get("annotations") or {}).get("destructiveHint"))})
    st = res["status"]
    name = e["exposed_name"]
    why = "the owner put this tool behind an approval" if force else "this tool changes data"      # SPEC §891
    if st == "duplicate":
        return (f"{name}: the same request is already waiting for approval. Nothing was executed; "
                "do not repeat it.")
    if st == "recently_refused":
        report(err="mcp.approval_recently_refused")
        return (f"{name}: the same action was already denied or let expire in the last 30 minutes. "
                "Nothing was executed and no new approval was asked: tell the user in one sentence "
                "and wait for them to ask again.")
    if st == "too_many":
        report(err="mcp.approvals_too_many")
        return f"{name}: too many requests are already waiting for approval. Nothing was executed."
    if st == "undelivered":
        report(err="mcp.approval_undelivered")
        return (f"{name}: the approval request could not reach the owner's phone, so it was "
                "cancelled. Nothing was executed: say so.")
    if st in ("created", "duplicate"):
        report(no_undo=True)      # SPEC §235: the effect is recorded when the approved call RUNS
    if res.get("grouped"):
        return (f"{name}: {why}, so this request was added to the approval card that is "
                "already waiting for the owner (one card for the group). NOTHING has been executed yet. "
                "Tell the user in one sentence; do not repeat the request and do not say it is done. "
                "A «yes» in chat does not approve: only the card's button does.")
    if res.get("inline"):
        return (f"{name}: {why}, so an approval card (Approve/Deny) is now shown "
                f"in this conversation. NOTHING has been executed yet; it expires in {mins} min. "
                "Tell the user in one sentence; do not repeat the request and do not say it is done. "
                "A «yes» typed in chat does not approve: only the card's button does.")
    return (f"{name}: {why}, so the owner was asked to approve it on the phone. "
            f"NOTHING has been executed yet. The request expires in {mins} min; the outcome will "
            "arrive as a notification. Tell the user in one sentence; do not repeat the request "
            "and do not say it is done. A «yes» in chat does not approve: only the phone button does.")


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Executor of approval kind `mcp`: runs the FROZEN payload."""
    payload = json.loads(row.get("payload") or "{}")
    label = row.get("label") or row.get("arg") or "MCP"
    s = store.get(str(payload.get("server_id") or ""))
    # Only for the "may this owner still use this server" check (memberships).
    owner = Principal(user_id=row["owner"], scopes=(row["owner"],), token_name=row.get("token_name") or "",
                      declared_scope=row["owner"], unrestricted=True)
    e = _find(s, str(payload.get("tool") or ""), owner)
    if s is None or e is None:
        return False, t("failed", label=label), t("unavailable")
    # As the person who asked (the approval's owner, or the person writing in
    # a shared conversation, frozen in the payload), with their own credentials.
    acting = str(payload.get("acting_user") or row["owner"])
    aid = str(payload.get("agent_id") or "")
    if aid and agent_modes.rows_for(aid, row["owner"]).get((s["id"], e["name"])) == agent_modes.DENY:
        return False, t("failed", label=label), t("unavailable")
    claims = None
    if row.get("space_id"):
        # SPEC §54.5: a work space's request runs as the space (its owner, the
        # work scope), only while the member who asked still belongs to it,
        # and carries the space claims like the turn that asked
        from .. import spaces
        from ..errors import ApiError
        try:
            sp = await spaces.for_person(str(row.get("requested_by") or ""), row["space_id"],
                                         row.get("token_name") or "approval")
        except ApiError as err:
            return False, t("failed", label=label), err.message
        claims = {"id": sp.space.id, "role": sp.space.role}
    tok = broker.SPACE.set(claims)
    try:
        SAVED_NOTHING.set(False)
        ok, text = await _call(s, e["name"], payload.get("args") or {}, acting)
        if ok and SAVED_NOTHING.get():                 # SPEC §879: answered without isError, changed nothing: not «done»
            ok, text = False, f"the tool saved nothing: {text}"
    finally:
        broker.SPACE.reset(tok)
    title = t("done" if ok else "failed", label=label)
    from .. import outcome_check
    if outcome_check.mode() != "off":
        # SPEC §420: what ran against what was approved (the target comes from the row, never from
        # `_PREVIEWS`). Never raises; the model sees nothing of it.
        v = outcome_check.check(payload, ok, text)
        outcome_check.count(v["verdict"])
        if v["verdict"] != outcome_check.SKIPPED:
            approvals.store_outcome_check(row["id"], v)
        if outcome_check.mode() == "on" and v["verdict"] == outcome_check.MISMATCH:
            title = t("outcome_mismatch", expected=v["expected"], found=v["found"])
    cid = payload.get("conversation_id")
    if cid:
        from .. import turns
        from ..history import service as history
        note = f"{t('done' if ok else 'failed', label=label)}\n\n{display_mod.stub_text(text)}"   # SPEC §316
        meta = {"approval_id": row["id"], "ok": ok}

        async def _note() -> None:
            history.append_note(cid, row["owner"], note, "mcp_approval", meta)
        if turns.running(cid) is not None:
            # approved while the turn that asked is still writing (SPEC §47.3):
            # added when it ends, after its messages and before the outcome
            # entry (queued after this), not in the middle of the exchange
            turns.after_turn(cid, _note)
        else:
            await _note()
    return ok, title, text


approvals.register_executor("mcp", execute_approved)
