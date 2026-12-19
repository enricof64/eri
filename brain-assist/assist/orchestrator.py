# SPDX-License-Identifier: MPL-2.0
"""Assist orchestrator (SPEC 1.4): sessions, router, agentic loop.

One turn:
  1. keyword router -> the tools offered (server + phone);
  2. if the question is personal, prefetch of the memories (~50 ms) injected into
     the turn, and the full /v1/ask started early in case the model asks for it
     (its documents layer costs ~1.5 s of CPU);
  3. loop: LLM -> server tools in parallel (with timeout) -> LLM ...,
     at most `max_steps` steps;
  4. if the model calls a PHONE tool the turn is suspended: the calls go back to
     the app as `device_actions`, and the turn resumes when all the
     `action_result`s arrive.

Sessions live in the process memory (TTL 30 min): with several uvicorn workers a
session would live in one process only, so the service must be started with ONE
worker (see the Dockerfile).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from . import reply_quote, agents, attachments, brain, egress, idempotency, lifecycle, llm, longjob, memory_end, project_folders, prompt, research_brief, steps, thinking, toollog, undo_log, vision, warmcache
from .history import service as history
from .auth import Principal, is_shared_account, shared_principal
from . import spaces as spaces_mod
from .tickets import tools as ticket_tools
from .tools import code_task as code_task_tool
from .tools import code_arch, code_diagram
from .tools import packs as packs_mod
from .tools import agent_notes as agent_notes_tool
from .agents import notes as agent_notes
from .tools import github as github_tools
from .mcp_client import broker as broker_mod
from .config import settings, tool_packs_mode
from .errors import ApiError
from .router import Route, route, think_command
from .tools import CANONICAL, REGISTRY, ToolContext, close_report, enabled, open_report, schemas, visible
from .artifacts import tool as artifact_tool
from .convert import tool as _convert_tool  # noqa: F401 — registers `convert_file` (SPEC §81)
from .office import tool as _office_tool  # noqa: F401 — registers `create_office_file` (SPEC §435)
from . import send_file as _send_file_tool  # noqa: F401 — registers `send_file` (SPEC §867)
from . import ask_user, busy_offer, followups, openui, prompt_blocks, quality, skills, sources, suspended, timers, toolcall_text, untrusted, verify
from . import here as here_mod
from . import owner as _owner
from . import context as budget
from .turns import BACKGROUND_CLIENTS
from .tools.brain_tools import fast_lane, fmt_memories, start_speculative_ask
from .mcp_client import is_mcp_selector, tools_for as mcp_tools_for
from .agents import consult as consult_mod
from . import share as share_mod
from .eval import policy as eval_policy

# The implementation lives in the `orchestration` package, split by responsibility:
#   state         Session / TurnState / TurnResult and the session table
#   context       model + template selection, token budget, history compaction, prewarm
#   tooling       tool execution, device-tool round trips, idempotency settlement
#   loop          the agentic loop (`_run`, `_llm_step`) and end-of-turn bookkeeping
#   continuation  resume_turn, the guarded runner, interrupted/failed turn notes
#   turn          `start_turn`
# This module stays the single import point (`from . import orchestrator`): every public and
# private name other modules and the tests use is re-exported below. Tests patch seams such as
# `_llm_step`, `_exec_tool`, `route`, `mcp_tools_for` and `CONTEXT_KV_WAIT_S` on this module,
# so the moved code reads those through `orchestrator.<name>` at call time.
from .orchestration.state import (  # noqa: E402
    CARD_KINDS,
    _confirm_text,
    DeltaCb,
    _device_schema,
    _drain_inbox,
    drop_session,
    get_session,
    _ironic,
    new_ephemeral_session,
    log,
    note_to_sessions,
    _purge,
    Session,
    SESSIONS,
    set_device_tools,
    STATUS_TEXT,
    StatusCb,
    TurnResult,
    TurnState,
)
from .orchestration.context import (  # noqa: E402
    _attachments_meta,
    _callable,
    _compact_turn,
    _condensed_event,
    DEFAULT_FILE_QUESTION,
    DEFAULT_IMAGE_QUESTION,
    DEVICE_RESULT_CHARS,
    _explicit_model_ok,
    _for_llm,
    HISTORY_TOOL_CHARS,
    HISTORY_SEARCH_CHARS,
    _manual_condense,
    _max_tokens,
    _packs_for_turn,
    _pick_model,
    _pick_template_kwargs,
    prewarm,
    _prune_images,
    _reserve,
    _stored_meta,
    _sync_summary,
    _thinks,
    _thought_echo,
    _tool_images_message,
    _trim_history,
    _turn_preloads,
    _usage_after,
    _user_content,
    _who_person,
)
from .orchestration.tooling import (  # noqa: E402
    _agent_ok,
    _args_error_text,
    _call_args,
    _deep_research_block,
    DEEP_RESEARCH_MODE,
    _device_guard,
    _device_requests,
    _error_code,
    _exec_tool,
    _idem_scope,
    _pack_call,
    _parse_args,
    _phone_location_outcome,
    PHONE_WAIT_TEXT,
    _prepared_card,
    _refuse,
    _reject_args,
    _settle_device,
    _settle_idempotency,
    _shown,
    _timer_outcome,
    _tool_output,
    _use_tool,
)
from .orchestration.loop import (  # noqa: E402
    _BACKGROUND,
    _condense_now,
    CONTEXT_KV_WAIT_S,
    _context_retry,
    _fingerprint,
    _finish_timings,
    _keep_background,
    LAST_STEP_NOTE,
    CONSULT_LAST_STEP_NOTE,
    LENGTH_RETRY_NOTE,
    _llm_step,
    LOOP_HELP_HINT,
    LOOP_SKIPPED,
    LOOP_WRAPUP_NOTE,
    NEAR_LAST_STEP_NOTE,
    _record_paid,
    _run,
    STOPPED_TEXT,
    _summary_step,
    TRUNCATED_NOTE,
    _truncated_text,
    _verify,
)
from .orchestration.continuation import (  # noqa: E402
    _close_dangling,
    note_failed,
    note_interrupted,
    RESTART_NOTE,
    resume_turn,
    _run_guarded,
)
from .orchestration.turn import (  # noqa: E402
    start_turn,
)
