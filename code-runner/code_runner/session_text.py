# SPDX-License-Identifier: AGPL-3.0-only
"""Plain-text renderings of session state (PR text, host grants, artifacts)."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional

from .session_common import (
    _clip,
)


def pr_text(st: Dict[str, Any]) -> str:
    """The pr_status tool's answer for the agent."""
    if not st.get("available"):
        return {"no_pr": "No pull request for this session's branch yet (the owner opens it with «Apri PR», "
                         "or it was never pushed).",
                "not_supported": "The repository's origin is neither on GitHub nor on a Forgejo of a saved "
                                 "connection: no PR status here."}.get(
            str(st.get("reason")), f"PR status unavailable: {st.get('message') or st.get('reason')}")
    pr, ci = st["pr"], st["ci"]
    lines = [f"PR #{pr['number']} {pr.get('state')}{' (draft)' if pr.get('draft') else ''}"
             f"{' merged' if pr.get('merged') else ''}: {pr.get('title') or ''}",
             f"{pr.get('head')} → {pr.get('base')} · head {str(pr.get('head_sha') or '')[:12]} · "
             f"mergeable: {pr.get('mergeable_state')}",
             f"CI {ci.get('state')}: {ci.get('passed')}/{ci.get('total')} passed, {ci.get('failed')} failed, "
             f"{ci.get('pending')} pending"]
    for c in ci.get("failed_checks") or []:
        lines.append(f"- FAILED {c.get('name')}: {c.get('summary') or ''} {c.get('url') or ''}".rstrip())
    lines.append("ready to merge (the owner approves merge_pr on the phone)" if st.get("merge_ready")
                 else "not ready: " + ", ".join(st.get("blockers") or []))
    return "\n".join(lines)


def host_grant(sess: Any) -> Optional[Dict[str, Any]]:
    """The session's host-tools grant (SPEC §27.9) while it is valid, else None."""
    g = (getattr(sess, "meta", None) or {}).get("host_grant")
    if not isinstance(g, dict):
        return None
    try:
        return g if float(g.get("until") or 0) > time.time() else None
    except (TypeError, ValueError):
        return None


def host_grant_applies(sess: Any) -> Optional[Dict[str, Any]]:
    """The valid grant that applies NOW: in a work space (SPEC §143) only while
    the person who got it drives the session (root on the owner's server is
    never handed to another member)."""
    from .sessions import Manager  # lazy: sessions imports this module
    g = host_grant(sess)
    if g is None or not (getattr(sess, "meta", None) or {}).get("space_id"):
        return g
    who = Manager.host_person(sess)
    return g if who and str(g.get("by") or "").strip().lower() == who else None


def host_access_public(sess: Any, grant: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """`host_access` of a session for the clients: always | on | off | unavailable."""
    if getattr(sess, "host_always", False):
        return {"state": "always"}
    grant = grant if grant is not None else host_grant_applies(sess)
    if grant is not None:
        return {"state": "on", "until": grant.get("until"), "by": grant.get("by")}
    if getattr(sess, "host_tools", False):
        return {"state": "on"}                    # SPEC §25.22: on from the start
    why = getattr(sess, "host_request_why", "")
    return {"state": "unavailable", "why": why} if why else {"state": "off"}


ARTIFACT_ID_RX = re.compile(r"^art_[0-9a-f]{1,32}$")


def _when(ts: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.gmtime(float(ts)))
    except (TypeError, ValueError, OverflowError):
        return "?"


def artifacts_text(d: Dict[str, Any]) -> str:
    """project_artifacts' answer (SPEC §147): one line per artifact."""
    rows = d.get("artifacts") or []
    if not rows:
        if not d.get("project"):
            return ("This session is not on an ERI project, so it has no project artifacts "
                    "(only an artifact sent to it with «Manda a ERI Code» would be listed).")
        return "No artifacts in this project's chats yet."
    lines = [f"{len(rows)} artifact(s) of this project, newest first (read one with read_artifact(id)):"]
    for a in rows:
        kind = str(a.get("type") or "") + (f"/{a['language']}" if a.get("language") else "")
        chat = f" — chat «{_clip(str(a.get('conversation_title') or ''), 80)}»" if a.get("conversation_title") else ""
        lines.append(f"- {a.get('id')} v{a.get('latest_version')} {kind} «{_clip(str(a.get('title') or ''), 120)}»"
                     f", updated {_when(a.get('updated_at'))} UTC{chat}" + (" (sent to this session)" if a.get("attached") else ""))
    return "\n".join(lines)


def artifact_text(d: Dict[str, Any]) -> str:
    """read_artifact's answer (SPEC §147): a header, the text, how to go on."""
    vs = d.get("versions") or []
    head = (f"{d.get('id')} v{d.get('version')} of {d.get('latest_version')} {d.get('version_type') or d.get('type')} "
            f"«{d.get('version_title') or d.get('title')}» ({d.get('length')} characters"
            + (f", from {d.get('offset')}" if d.get("offset") else "") + ")"
            + (f"; versions: {', '.join(str(v) for v in vs)}" if len(vs) > 1 else "")
            + (". A binary file: this is its text summary" if d.get("binary") else "") + ":\n")
    tail = (f"\n[continues: call read_artifact again with offset={d['next_offset']}]"
            if d.get("next_offset") is not None else "")
    return head + str(d.get("content") or "") + tail
