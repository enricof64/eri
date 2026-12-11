# SPDX-License-Identifier: AGPL-3.0-only
"""Baseline tools of every agent (SPEC §868).

Agents carry an allowlist (`tools`). A few tools an agent is useless without (opening the chat's
attachments again, web research, exact calculation, the Brain, question cards) used to have to be listed
in every preset and every agent a person created. They are now ADDED at resolve time to every agent that
runs in an open (typed, signed-in) chat surface; the stored tool list, the preset's hash and its version
are never touched.

- `AGENT_BASELINE_TOOLS`: comma list (default `DEFAULT`); `off`/`none`/empty-with-`off` = nobody.
- Per agent: `meta.baseline_tools: false` opts out (an agent that must stay offline or private).
- NEVER for: a closed channel profile (`allowed_tools` set: secretary, WhatsApp, mail profiles, unattended
  follow-ups, locked asks), a channel token, a non-owner channel role, an eval turn, a consulted sub-turn,
  a builder-profile agent. Whatever the tool's own policy says still applies (egress rules, `nobrain`,
  per-person permissions, tool packs, read-only evals): the baseline only lifts the agent's allowlist.
- Tools that are not registered or not offered to the person are skipped (`enabled`/`visible` run later).
"""
from __future__ import annotations

import logging
import os
from typing import Any, List, Optional, Sequence

log = logging.getLogger("brain-assist.agent-baseline")

DEFAULT = ("attachment_view", "web_search", "read_url", "python", "cerca_wiki", "leggi_wiki", "mostra_ui",
           "artifact", "ask_user", "ask_caller", "search_history", "expand_history", "load_skill", "ask_brain", "ticket_report")


def names() -> List[str]:
    raw = os.getenv("AGENT_BASELINE_TOOLS")
    if raw is None:
        return list(DEFAULT)
    raw = raw.strip()
    if raw.lower() in ("off", "none", "0", "false", ""):
        return []
    return [n.strip() for n in raw.split(",") if n.strip()]


def opted_out(meta: Any) -> bool:
    return isinstance(meta, dict) and meta.get("baseline_tools") is False


def applies(agent: Any, allowed_tools: Optional[Sequence[str]] = None, channel: Optional[dict] = None,
            principal: Any = None, consult: bool = False) -> bool:
    if agent is None or not agent.tools or agent.consult or consult:
        return False       # no agent; «every tool of the role» already; an empty list means «no tools» on purpose
    if allowed_tools is not None or opted_out(getattr(agent, "meta", None)):
        return False
    ch = channel or {}
    if ch.get("role") not in (None, "", "owner", "partner") or ch.get("eval") or ch.get("auto_resume"):
        return False
    if principal is not None:
        uid = getattr(principal, "user_id", "")
        if uid in ("", "family", "secretary") or str(getattr(principal, "token_name", "")).startswith("channel:"):
            return False
    from ..builder import profiles
    return not profiles.profile_of_tools(agent.tools)


def resolve(agent: Any, registry: Any, **kw: Any) -> frozenset:
    """The baseline names this turn's agent gets (empty when it does not apply)."""
    if not applies(agent, **kw):
        return frozenset()
    got = [n for n in names() if n in registry and n not in (agent.tools or [])]
    if got:
        log.debug("baseline tools for agent %s: %s", getattr(agent, "id", "?"), ",".join(got))
    return frozenset(got)


def listing(tools: Optional[Sequence[str]], meta: Any, registry: Any) -> List[str]:
    """What an agent's detail shows (read-only): the baseline it would get, [] for an opt-out or «all tools»."""
    if tools is None or opted_out(meta):
        return []
    return [n for n in names() if n in registry and n not in tools]
