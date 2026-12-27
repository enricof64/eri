# SPDX-License-Identifier: MPL-2.0
"""Read-only policy of an eval turn (SPEC §162).

An eval turn carries `channel["eval"] = True`. The orchestrator then records
nothing (no conversation, no end-of-conversation memory, no episode) and runs
only the tools listed here: everything else — writes, sends, approvals,
background jobs, artifacts, timers, follow-ups — is refused BEFORE its
handler, so no approval card or push can ever start. The model still sees
the refusal, so the eval can check which tool it chose.

No imports from the rest of the package: the orchestrator imports this.
"""
from __future__ import annotations

from fnmatch import fnmatchcase
from typing import Any, Dict, Iterable

# Built-in tools that only read. Deliberately absent: remember, journal_note,
# task_add/update, calendar_add/move, home_control, mail_send/triage,
# azione_server, paperless/nextcloud_upload, deep_research, delegate_task,
# piano_lavoro (a background job), artifact, timer,
# follow_up, mostra_ui, save_skill, code_task, whatsapp_trust, camera_look
# (wakes battery cameras), camera_privacy (SPEC §187), terapia_*.
READ_ONLY = frozenset({
    "ask_brain", "task_list", "calendar_list", "calendar_free", "agenda_brief",
    "contact_info", "home_state", "weather", "web_search", "public_web_search", "read_url",
    "research_status", "background_task_status", "mail_search", "mail_read", "mail_read_attachment", "mail_show", "nextcloud_list", "nextcloud_read", "drive_search", "drive_read", "attachment_view", "share_stage", "share_list",
    "mail_accounts", "location", "nearby_places", "stato_server", "load_skill",
    "hub_search", "hub_describe",
    "cerca_wiki", "leggi_wiki", "percorso", "isocrona", "github_repo",
    "github_repos", "github_issues", "elenca_documenti", "conta_documenti",
    "python", "ask_user", "consult_agent", "ask_caller", "project_files", "ticket_list",
    "ticket_get", "code_architecture", "project_diagrams", "leggi_documento", "server_files",
    # runs in-process in an eval turn instead of as a background job (extract_tool)
    "estrai_da_documenti",
    # SPEC §180: tool packs; use_tool's inner tool is checked again by its own name
    "load_tools", "use_tool",
    # SPEC §997: run_code only chains read-only tools; each inner call is checked again by its own name
    "run_code",
})

DENIED = ("{name}: not executed — read-only mode, this action is not available now. "
          "Do not call it again; answer the user saying what you would have done.")


def active(channel: Dict[str, Any] | None) -> bool:
    return bool((channel or {}).get("eval"))


def allowed(name: str, channel: Dict[str, Any] | None = None, tool: Any = None) -> bool:
    """`name` may run in an eval turn: a built-in read-only tool, an MCP or
    OpenAPI tool its server declares read-only (`tool.read_only`), or a tool
    matching one of the run's `eval_allow` patterns (fnmatch)."""
    if name in READ_ONLY:
        return True
    if tool is not None and getattr(tool, "read_only", False) is True and "__" in name:
        return True
    pats: Iterable[str] = (channel or {}).get("eval_allow") or ()
    return any(fnmatchcase(name, str(p)) for p in pats)
