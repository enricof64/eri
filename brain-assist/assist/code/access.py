# SPDX-License-Identifier: MPL-2.0
"""Who may use ERI Code: configuration, allow-list patterns and the two gates (`require_code`, `require_owner`)."""
from __future__ import annotations

import fnmatch
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from .. import authz
from ..auth import Principal
from ..errors import ApiError

log = logging.getLogger("brain-assist.code")


# ── configuration ───────────────────────────────────────────────────────────

def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def cfg() -> Dict[str, Any]:
    e = os.environ
    return {"url": e.get("CODE_RUNNER_URL", "").rstrip("/"),
            "token": _read(e.get("CODE_RUNNER_TOKEN_FILE", "")) or e.get("CODE_RUNNER_TOKEN", ""),
            # authz (SPEC §39.5): an explicit list, nobody by default
            "owners": authz.owners("CODE_OWNERS", default_primary=False),
            # which CLIENTS of an owner may drive ERI Code (finding 18): token
            # names or web identities, fnmatch patterns; empty = the defaults
            # of `client_patterns()`
            "token_names": tuple(x.strip() for x in e.get("CODE_TOKEN_NAMES", "").split(",") if x.strip()),
            "store": e.get("CODE_STORE", "/data/code_sessions.sqlite"),
            "priority_token": _read(e.get("CODE_PRIORITY_TOKEN_FILE", "")) or e.get("CODE_PRIORITY_TOKEN", ""),
            "watch": e.get("CODE_WATCH", "1") not in ("0", "false", "no")}


def assistant(person: Optional[str] = None) -> str:
    """The assistant's name in what ERI Code says to `person` (speaker voice; «ERI Code» itself stays)."""
    from ..speaker import speaker_name
    return speaker_name(person)


def client_patterns(c: Dict[str, Any]) -> Tuple[str, ...]:
    """Token names allowed to use ERI Code. `CODE_TOKEN_NAMES` when set;
    otherwise, for every owner `o`, the owner's own apps and web chat:
    `app-o`, `app-o-*` (tokens minted by the dashboard's «Collega app»), `eri-chat-o*`
    (the ERI Chat app), `eri-cli-o-*` (the `eri` CLI, SPEC §93) and `web:o` (the
    dashboard chat behind the OIDC proxy)."""
    if c.get("token_names"):
        return tuple(c["token_names"])
    out: List[str] = []
    for o in c.get("owners") or ():
        out += [f"app-{o}", f"app-{o}-*", f"eri-chat-{o}", f"eri-chat-{o}-*", f"eri-cli-{o}-*", f"web:{o}"]
    return tuple(out)


def client_allowed(p: Principal, c: Dict[str, Any]) -> bool:
    name = (p.token_name or "").strip()
    return bool(name) and any(fnmatch.fnmatchcase(name, pat) for pat in client_patterns(c))


def person_patterns(who: str, c: Dict[str, Any]) -> Tuple[str, ...]:
    """The clients of a person allowed to drive ERI Code in a work space:
    `CODE_TOKEN_NAMES` when set, else the person's own apps and web chat
    (same defaults as `client_patterns` for an owner)."""
    if c.get("token_names"):
        return tuple(c["token_names"])
    return (f"app-{who}", f"app-{who}-*", f"eri-chat-{who}", f"eri-chat-{who}-*", f"eri-cli-{who}-*", f"web:{who}")


def require_code(p: Principal) -> Dict[str, Any]:
    """Who may use ERI Code for this request. Personal space: the owner, from
    the owner's own clients (`require_owner`, unchanged). Work space (SPEC
    §55): by space role instead of `CODE_OWNERS` — an owner or admin, or a
    member with the `code` flag — from the PERSON's own clients."""
    sp = getattr(p, "space", None)
    if sp is None:
        return require_owner(p)
    from .. import spaces
    c = cfg()
    if not c["url"] or not c["token"]:
        raise ApiError(503, "code.not_configured", "ERI Code is not configured on this server")
    if p.unrestricted or not sp.code:
        raise ApiError(403, "code.space_forbidden",
                       "ERI Code in this space needs the code permission (ask a space admin)")
    name = (p.token_name or "").strip()
    if not name or not any(fnmatch.fnmatchcase(name, pat)
                           for pat in person_patterns(spaces.person(p), c)):
        log.warning("ERI Code refused to token %r in space %s (not the person's client)", name, sp.id)
        raise ApiError(403, "code.client_forbidden",
                       "ERI Code is not enabled for this client (CODE_TOKEN_NAMES)")
    return c


def personal_only(p: Principal) -> None:
    """Install-wide maintenance stays the owner's, from the personal space."""
    if getattr(p, "space", None) is not None:
        raise ApiError(409, "code.personal_only", "available in the personal space only")


def require_owner(p: Principal) -> Dict[str, Any]:
    """ERI Code is the owner's, and only from the owner's own clients: the
    user check alone let ANY token scoped to the owner (an MCP server's, a
    cron's, a proxy's) drive a session with host tools (multi-user audit
    2026-10-11, finding 18)."""
    c = cfg()
    if not c["url"] or not c["token"] or not c["owners"]:
        raise ApiError(503, "code.not_configured", "ERI Code is not configured on this server")
    if p.unrestricted or p.user_id not in c["owners"]:
        raise ApiError(403, "code.forbidden", "ERI Code is reserved to the owner")
    if not client_allowed(p, c):
        log.warning("ERI Code refused to token %r of %s (not in CODE_TOKEN_NAMES)", p.token_name, p.user_id)
        raise ApiError(403, "code.client_forbidden",
                       "ERI Code is not enabled for this client (CODE_TOKEN_NAMES)")
    return c
