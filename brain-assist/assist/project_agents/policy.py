# SPDX-License-Identifier: AGPL-3.0-only
"""Who may read what in a project agent's turn (design section 11.3).

One pure function, ``decide``, from (who speaks, through which channel, who can read the
conversation, the speaker's role, the installation policy) to a ``TurnPolicy``: the tools
to declare and the memory scopes the memory tools may resolve. ``project_principal`` applies
it to the turn's ``Principal`` (scopes narrowed, no ``unrestricted``), which is what the
memory tools actually read; ``spaces.tool_allowed`` consults the same policy, so a tool that
is not declared is also refused at execution. The prompt is never the control.

Rules, in code:

* Interactive = an authenticated person (OIDC session or paired device) on an interactive
  channel. Anything else (e-mail, WhatsApp, webhook, MCP token, routine, job, the LAN
  break-glass identity, an unknown source) resolves NO memory scope, whatever it claims.
* A conversation other members can read gets no memories at all (``family`` included).
* A ``guest_readonly`` member never gets personal memories, nor does a non-member.
* The installation policy (``PROJECT_AGENT_MEMORY``): ``caller`` (default in ERI Brain) or
  ``project_only`` (the default to choose in ERI Team).
* With memories resolved, tools that persist into project-visible storage are NOT declared
  (fail closed; relaxing it needs the exact-text approval preview wired into the turn).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Any, FrozenSet, Mapping, Optional, Tuple

#: channels a person types or speaks into; all others are external or automatic
INTERACTIVE_CHANNELS = frozenset({"web", "app", "chat", "voice"})
#: identity sources that count as an authenticated person (auth.Principal.identity_source)
AUTH_SOURCES = frozenset({"oidc", "device"})
MEMORY_TOOLS = frozenset({"ask_brain", "remember", "journal_note"})
#: what a project agent may run with project data only (no personal mail, calendar, contacts,
#: home, location, phone, MCP/OpenAPI servers: the closed list of a shared folder, plus tickets)
PROJECT_TOOLS = frozenset({
    "web_search", "read_url", "deep_research", "research_status", "artifact", "convert_file",
    "create_office_file", "python", "ask_user", "load_skill", "mostra_ui", "cerca_wiki", "leggi_wiki",
    "ticket_list", "ticket_get", "ticket_create", "ticket_update", "ticket_comment", "project_files",
})
#: tools that persist into storage other members can read
PROJECT_VISIBLE_WRITES = frozenset({
    "artifact", "convert_file", "create_office_file", "ticket_create", "ticket_update",
    "ticket_comment", "journal_note",
})
MEMORY_POLICIES = ("caller", "project_only")
READER_ROLES = ("owner", "admin", "member")


@dataclass(frozen=True)
class TurnPolicy:
    project_id: str
    memory_scopes: Tuple[str, ...]
    tools: FrozenSet[str]
    reason: str

    @property
    def memory(self) -> bool:
        return bool(self.memory_scopes)


def installation_policy(env: Optional[Mapping[str, str]] = None) -> str:
    v = ((os.environ if env is None else env).get("PROJECT_AGENT_MEMORY") or "caller").strip().lower()
    return v if v in MEMORY_POLICIES else "project_only"      # a typo fails closed


def is_interactive(identity_source: str, channel: str) -> bool:
    return (identity_source or "") in AUTH_SOURCES and (channel or "").strip().lower() in INTERACTIVE_CHANNELS


def decide(project_id: str, *, identity_source: str, channel: str, conversation_private: bool,
           role: Optional[str], speaker: str, installation: str = "caller") -> TurnPolicy:
    """The policy of one turn. ``speaker`` is the authenticated person (ignored unless the
    turn is interactive). Fail-closed on every unknown."""
    reason = ""
    if not is_interactive(identity_source, channel):
        reason = "not an authenticated interactive turn"
    elif role not in READER_ROLES:
        reason = "role has no personal memories here"
    elif not conversation_private:
        reason = "conversation readable by other members"
    elif installation != "caller":
        reason = "installation policy: project data only"
    elif not (speaker or "").strip():
        reason = "no speaker"
    if reason:
        return TurnPolicy(project_id, (), PROJECT_TOOLS, reason)
    who = speaker.strip().lower()
    scopes = tuple(dict.fromkeys((who, "family")))
    return TurnPolicy(project_id, scopes, (PROJECT_TOOLS | MEMORY_TOOLS) - PROJECT_VISIBLE_WRITES,
                      "interactive, private conversation")


def tool_allowed(p: Any, name: str, *, device: bool = False, extra: bool = False) -> bool:
    """The closed list of a project agent's turn (``p.project_agent`` is its ``TurnPolicy``)."""
    pol = getattr(p, "project_agent", None)
    if pol is None or device or extra:
        return False
    return name in pol.tools


def project_principal(p: Any, pol: TurnPolicy) -> Any:
    """``p`` narrowed to what the policy allows: the memory scopes are the speaker's own and
    ``family`` (only those ``p`` can already read), writes only to the speaker's own scope,
    never ``unrestricted``. A turn without memory has no scope at all, so the memory tools
    refuse (``Principal.ensure`` -> 403) even if a stale declaration reached the model."""
    keep = tuple(s for s in pol.memory_scopes if p.allows(s)) if pol.memory else ()
    writable = tuple(s for s in keep if s == pol.memory_scopes[0]) if keep else ()
    return replace(p, scopes=keep, writable=writable, unrestricted=False, project_agent=pol)
