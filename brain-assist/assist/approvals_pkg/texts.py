# SPDX-License-Identifier: MPL-2.0
"""Human texts of an approval: the outcome summary, request origin, secret-key redaction and the
fingerprint used for duplicate checks."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ..auth import Principal


# ── human outcome (2026-10-08) ──────────────────────────────────────────────

_NAME_KEYS = ("title", "titolo", "name", "nome", "label", "path", "id")
_SUMMARY_KEYS = ("summary", "riepilogo", "message", "messaggio")
_HEADER_RX = re.compile(r"^\[[^\]\n]{1,120}\]\s*\n")


def _names(items: list, n: int = 4) -> List[str]:
    out = []
    for it in items:
        if isinstance(it, str):
            name = it
        elif isinstance(it, dict):
            name = next((str(it[k]) for k in _NAME_KEYS if isinstance(it.get(k), (str, int)) and it.get(k) != ""), "")
        else:
            name = str(it) if isinstance(it, (int, float)) else ""
        name = " ".join(name.split())
        if name:
            out.append(name[:60])
        if len(out) >= n:
            break
    return out


def _label(key: str) -> str:
    k = str(key).replace("_", " ").strip()
    return k[:1].upper() + k[1:]


def summarize(result: Any, limit: int = 300) -> str:
    """A short human outcome of a tool result: its own `summary` if it has
    one, else counts and a few names from JSON; plain text as is (clipped).
    Never raw JSON."""
    if result is None:
        return ""
    text = str(result).strip()
    text = _HEADER_RX.sub("", text, count=1).strip()
    data: Any = None
    if text[:1] in "{[":
        try:
            data = json.loads(text)
        except ValueError:
            data = None
            if text[:1] in "{[":
                return ""            # truncated JSON: nothing readable to say
    if data is None:
        line = " ".join(text.split())
        return line if len(line) <= limit else line[:limit - 1] + "…"
    parts: List[str] = []
    if isinstance(data, dict):
        for k in _SUMMARY_KEYS:
            if isinstance(data.get(k), str) and data[k].strip():
                v = " ".join(data[k].split())
                return v if len(v) <= limit else v[:limit - 1] + "…"
        for k, v in data.items():
            if isinstance(v, bool):
                if str(k).lower() in ("ok", "success") and v is False:
                    parts.append("non riuscito")
                continue
            if isinstance(v, (int, float)):
                parts.append(f"{_label(k)}: {v:g}" if isinstance(v, float) else f"{_label(k)}: {v}")
            elif isinstance(v, list):
                if not v:
                    continue
                names = _names(v)
                more = "…" if len(v) > len(names) and names else ""
                parts.append(f"{_label(k)}: {len(v)}" + (f" ({', '.join(names)}{more})" if names else ""))
            elif isinstance(v, str) and k in ("status", "stato", "error", "errore") and v:
                parts.append(f"{_label(k)}: {' '.join(v.split())[:80]}")
    elif isinstance(data, list):
        names = _names(data)
        parts.append(f"{len(data)} elementi" + (f": {', '.join(names)}{'…' if len(data) > len(names) else ''}"
                                                 if names else ""))
    out = " · ".join(parts)
    return out if len(out) <= limit else out[:limit - 1] + "…"


def assistant_name(person: Optional[str] = None) -> str:
    """The assistant's name in a request addressed to `person` (speaker voice)."""
    from ..speaker import speaker_name
    return speaker_name(person)


def origin(ctx: Any) -> Dict[str, Any]:
    """Where a tool call asking for an approval comes from (merged into the
    `channel` dict given to `create`/`create_custom`): the conversation, the
    declared client (`chat`, `assist`...) and the agent of the turn."""
    sess = getattr(ctx, "session", None)
    conv = getattr(ctx, "conversation", None) or {}
    out = {"conversation_id": conv.get("id") or getattr(sess, "conversation_id", None),
           "client": getattr(sess, "client", "") or "",
           "agent": getattr(ctx, "agent_name", "") or ""}
    if (getattr(ctx, "channel", None) or {}).get("auto_resume"):
        out["auto_resume"] = True
    return out


def origin_app(kind: str, channel: Dict[str, Any]) -> str:
    """The app the request belongs to. Since SPEC §769 every approval is ERI Chat's
    (`NOTIFY_APPROVALS_APP`), whatever asked it; delivery still falls back to Second Brain
    when no Chat phone can approve (`delivery._approver_app`). With
    `NOTIFY_OWNERSHIP=legacy`: server actions -> Second Brain; ERI Code and anything
    asked from a chat -> ERI Chat; the rest -> Second Brain."""
    from .. import notify_owner
    if not notify_owner.legacy():
        return notify_owner.approvals_app()
    if kind == "ops":
        return "brain"
    ch = str((channel or {}).get("channel") or "").lower()
    client = str((channel or {}).get("client") or "").lower()
    if kind == "code" or ch == "code" or client == "chat":
        return "chat"
    return "brain"


# Parameter names that carry a confirmation token, a code or a secret: they
# never reach an approval text, a notification or a card (2026-10-24: the
# fallback label printed a preview's «gettone»).
SECRET_KEY_RX = re.compile(r"(^|_)(token|tokens|gettone|gettoni|codice|code|nonce|secret|segreto|"
                           r"password|passwd|api_?key|otp|"
                           # §394: «codice_conferma» (media server) ended in «conferma», not in a
                           # secret word: its preview was never stored and the confirm was
                           # labelled by the model. Only the compounds, never a bare «confirm» flag.
                           r"(codice|code|token|gettone)_(conferma|confirm|confirmation)|"
                           r"(conferma|confirm|confirmation)_(codice|code|token|gettone))$", re.I)


def is_secret_key(key: Any) -> bool:
    return bool(SECRET_KEY_RX.search(str(key or "").strip()))


def _fingerprint(kind: str, verb: str, arg: str, payload_json: Optional[str]) -> str:
    """Fingerprint for duplicate/recently-refused checks: verb, arg, and payload hash.

    For MCP (kind='mcp'): parses payload to extract server, tool, redacted args.
    For others: verb + arg + payload."""
    if kind == "mcp" and payload_json:
        try:
            payload = json.loads(payload_json)
            server_id = payload.get("server_id") or ""
            tool = payload.get("tool") or ""
            args = payload.get("args") or {}
            args_redacted = redact_params(args)
            preview = payload.get("preview") or {}
            preview_redacted = {k: v for k, v in preview.items()
                               if k != "args"}
            if "args" in preview:
                preview_redacted["args"] = redact_params(preview.get("args", {}))
            key = [server_id, tool, args_redacted, preview_redacted]
        except (ValueError, TypeError, AttributeError):
            key = [verb, arg, payload_json]
    else:
        key = [verb, arg, payload_json or ""]
    return json.dumps(key, sort_keys=True, ensure_ascii=False)


# Time window for recently_refused check (2026-10-25): 30 minutes
RECENT_REFUSED_S = 1800.0


def redact_params(params: Any) -> Dict[str, Any]:
    """`params` without the token/code/secret keys (top level), for any text
    a person or a model reads. The frozen payload keeps them."""
    if not isinstance(params, dict):
        return {}
    return {k: v for k, v in params.items() if not is_secret_key(k)}


def params_text(params: Any, limit: int = 6) -> str:
    """Human lines for the parameters: `name: value`, nothing when empty
    (never a raw `{}`). Token, code and secret keys are left out."""
    params = redact_params(params)
    if not params:
        return ""
    out = []
    for k, v in list(params.items())[:limit]:
        if v in (None, "", [], {}):
            continue
        if isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False)
        v = " ".join(str(v).split())
        out.append(f"{str(k).replace('_', ' ')}: {v[:80] + '…' if len(v) > 80 else v}")
    if len(params) > limit:
        out.append(f"(+{len(params) - limit})")
    return "\n".join(out)


def _requester(p: Principal, channel: Dict[str, Any]) -> Tuple[str, str]:
    ch = str((channel or {}).get("channel") or "app")[:20]
    who = p.display_name or p.user_id.capitalize()
    return f"{assistant_name(p.user_id)} per {who} ({ch})", ch
