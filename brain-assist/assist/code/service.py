# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Code in brain-assist: the bridge to code-runner (SPEC §25).

brain-assist never runs code and never holds Docker. It owns what it owns for
chat: who may use Code (`CODE_OWNERS`, never an unrestricted token), the
conversation in the history (category `code`), phone approvals (SPEC §15,
kind `code`), notifications, and the model registry (§25.4).

Per active session a WATCHER task follows the runner's event stream (from the
last seq seen, so a restart resumes where it stopped) and:
- `approval_pending` -> `approvals.create_custom(kind="code")`: push with
  Approve/Deny, biometric unlock, nonce, TTL; the decision goes back to the
  runner (`EXECUTORS["code"]` on approve, `DENY_HANDLERS["code"]` on deny);
- `done` -> assistant message in the conversation (text + the step timeline)
  and `notify()` when no client is attached (background-safe);
- `finished` / `status` -> local status.
The watcher stops when the session is idle again and restarts on the next
message: an idle session costs nothing (a `done` with `more: true` means a
queued follow-up runs next: the watcher keeps going).

P3 (SPEC §25.14): project context before a session (`memory.py`), summary to
the coding journal after it, paid-model spend per session (§25.15), richer
notifications, stale-worktree maintenance through the runner.

Session modes (SPEC §25.16): `session_mode` classic|plan|task|auto is the
runner's business (policy, OpenSpec pipeline, Auto caps); here: the column,
the review/mode endpoints, a push when a plan is ready for review (nobody
attached) and plan-aware end-of-run notifications (a stop on an Auto cap is
always pushed).

Work spaces (SPEC §55): in a work space ERI Code opens by SPACE ROLE
(`require_code`, `spaces.SpaceContext.code`) on a project's primary repo
(`work.py`). The row's `owner` is the work scope (as every work row, §54);
the person who started it is `author`, the one who drove the latest run
`driver` — the phone approvals and the pushes go to that PERSON, with the
space. A session is `project` (every project member with ERI Code there
reads, continues and acts in it) or `private` (its author's). Work that runs
later re-checks the membership (`acting`): a person who left, or lost ERI
Code in the project, stops the run (`space.member_gone`).
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
import os
import sqlite3
import sys
import time
import types
from dataclasses import replace
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from fastapi.responses import Response, StreamingResponse
from starlette.background import BackgroundTask

from .. import approvals, authz, http, notify, steps as _steps
from ..auth import Principal
from ..errors import ApiError
from .texts import TEXTS, t

from .access import (  # noqa: F401
    _read, cfg, assistant, client_patterns, client_allowed, person_patterns, require_code, personal_only, require_owner,
)
from .runner_client import (  # noqa: F401
    RunnerError, runner, runner_bytes, runner_file, STREAM_HEADERS, runner_stream, runner_events,
)
from .session_store import (  # noqa: F401
    ACTIVE, CLOSED, SESSION_APPROVALS, _SCHEMA, _COLUMNS, _db, _q, row, update, sees, owned, can_manage, drive, driver_fields, payer, GONE, acting, _conversation_live, list_visible, _principal_json, principal_of, insert, list_rows,
)
from .advisor import (  # noqa: F401
    ADVISOR_MAX_USES, advisor_view, ADVISOR_CRASH_TOOL, NO_ADVISOR_MODEL, _advisor_usable, advisor_offer_model, set_advisor,
)
from .session_view import (  # noqa: F401
    public, session_cost, record_paid, steps_of, _last_check, _mmss, done_notification, resolve_mode, mode_label, row_model_id, context_policy,
)
from .session_history import (  # noqa: F401
    _project_folder, history_start, conversation_visibility, _CODE_IMAGE_EXT, _code_att, history_add,
)
from .session_close import (  # noqa: F401
    _BG, CLOSE_INLINE, closed, drain, close_keep,
)
from .viewers import (  # noqa: F401
    ATTACHED, VIEWERS, attached, viewers_of, add_viewer, drop_viewer,
)
from .pr_state import (  # noqa: F401
    REMEMBER, _compact_pr, pr_status, _keep_notified, _remember_approval,
)
from .watcher import (  # noqa: F401
    TOOL_APPROVAL_S, WATCHERS, _RUN_EVENTS, watch, stop_watchers, _watch, _by_base, handle, _on_plan, on_review, _ask_phone, _LIMIT_NOTIFIED, _LIMIT_PUSHED, limit_pushed, limit_reason, _approval_limited, _answer_runner, _on_done, _on_done_work, stop_gone,
)
from .pr_watch import (  # noqa: F401
    PR_WATCH, _pr_watch_interval, _pr_watch_max_age, _sleep, _pr_watch, watch_pr,
)
from .maintenance import (  # noqa: F401
    maintenance, run_gc, request_gc,
)
from .session_requests import (  # noqa: F401
    request_pr, request_publish, request_full_auto, request_host_access, request_direct_exec, request_merge, extend_session,
)
from .approved import (  # noqa: F401
    _advisor_crash_yes, execute_approved, on_denied,
)
from .sessions import (  # noqa: F401
    _start_on_runner, create, first_message, first_message_sent, set_model, recover, interactive_turns,
)

_PUBLIC_BY_MODULE = {
    'access': ['_read', 'cfg', 'assistant', 'client_patterns', 'client_allowed', 'person_patterns', 'require_code', 'personal_only', 'require_owner'],
    'runner_client': ['RunnerError', 'runner', 'runner_bytes', 'runner_file', 'STREAM_HEADERS', 'runner_stream', 'runner_events'],
    'session_store': ['ACTIVE', 'CLOSED', 'SESSION_APPROVALS', '_SCHEMA', '_COLUMNS', '_db', '_q', 'row', 'update', 'sees', 'owned', 'can_manage', 'drive', 'driver_fields', 'payer', 'GONE', 'acting', '_conversation_live', 'list_visible', '_principal_json', 'principal_of', 'insert', 'list_rows'],
    'advisor': ['ADVISOR_MAX_USES', 'advisor_view', 'ADVISOR_CRASH_TOOL', 'NO_ADVISOR_MODEL', '_advisor_usable', 'advisor_offer_model', 'set_advisor'],
    'session_view': ['public', 'session_cost', 'record_paid', 'steps_of', '_last_check', '_mmss', 'done_notification', 'resolve_mode', 'mode_label', 'row_model_id', 'context_policy'],
    'session_history': ['_project_folder', 'history_start', 'conversation_visibility', '_CODE_IMAGE_EXT', '_code_att', 'history_add'],
    'session_close': ['_BG', 'CLOSE_INLINE', 'closed', 'drain', 'close_keep'],
    'viewers': ['ATTACHED', 'VIEWERS', 'attached', 'viewers_of', 'add_viewer', 'drop_viewer'],
    'pr_state': ['REMEMBER', '_compact_pr', 'pr_status', '_keep_notified', '_remember_approval'],
    'watcher': ['TOOL_APPROVAL_S', 'WATCHERS', '_RUN_EVENTS', 'watch', 'stop_watchers', '_watch', '_by_base', 'handle', '_on_plan', 'on_review', '_ask_phone', '_LIMIT_NOTIFIED', '_LIMIT_PUSHED', 'limit_pushed', 'limit_reason', '_approval_limited', '_answer_runner', '_on_done', '_on_done_work', 'stop_gone'],
    'pr_watch': ['PR_WATCH', '_pr_watch_interval', '_pr_watch_max_age', '_sleep', '_pr_watch', 'watch_pr'],
    'maintenance': ['maintenance', 'run_gc', 'request_gc'],
    'session_requests': ['request_pr', 'request_publish', 'request_full_auto', 'request_host_access', 'request_direct_exec', 'request_merge', 'extend_session'],
    'approved': ['_advisor_crash_yes', 'execute_approved', 'on_denied'],
    'sessions': ['_start_on_runner', 'create', 'first_message', 'first_message_sent', 'set_model', 'recover', 'interactive_turns'],
}


log = logging.getLogger("brain-assist.code")

_SPLIT = ('access', 'runner_client', 'session_store', 'advisor', 'session_view', 'session_history', 'session_close', 'viewers', 'pr_state', 'watcher', 'pr_watch', 'maintenance', 'session_requests', 'approved', 'sessions')


def _homes() -> Dict[str, types.ModuleType]:
    homes: Dict[str, types.ModuleType] = {}
    for m in _SPLIT:
        mod = sys.modules[f"{__package__}.{m}"]
        for name in _PUBLIC_BY_MODULE[m]:
            homes[name] = mod
    return homes


class _Facade(types.ModuleType):
    """Setting a name here (a test's `monkeypatch.setattr(svc, "runner", fake)`) also sets it
    on the module that owns it, so the code that moved out of this file sees the patch as it
    did when everything lived in one module."""

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        home = _HOMES.get(name)
        if home is not None:
            setattr(home, name, value)


_HOMES = _homes()
sys.modules[__name__].__class__ = _Facade
