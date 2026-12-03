# SPDX-License-Identifier: AGPL-3.0-only
"""Code sessions: lifecycle, the run loop, budgets, approvals, the GPU slot.

A session = a workspace + an engine session (persisted in a per-session agent
dir) + an append-only event log (`events.jsonl`, replayed to clients by seq).
Each prompt runs in a fresh sandbox container; between prompts no container
exists (nothing idles holding 6 GB), and a follow-up resumes the engine
session by id (verified in P0).

Events emitted (ERI step timeline format, SPEC §23 / §25):
  status {status, position?}           queued | running | waiting_approval | idle | ...
  user_message {text, delivery}
  text_delta {delta}
  step {step: {id, kind: tool|text|loop_detected, ..., interrupted?, error?}}
                                       `interrupted`: tool aborted by user (error omitted, failed action unchanged)
  terminal {tool_call_id, text}        tail of a running bash command
  file_changed {path, added, removed, status}
  approval_pending {request_id, reason, tool, args}
  approval_resolved {request_id, approved, reason?}
  usage {llm_calls, input, output, cache_read}
  context_usage {used, window, percent, threshold, estimated, compactions,
                 last_compaction?}    the engine's context window in use (the clients' ring);
                                       `estimated`: right after a compaction, until the next
                                       LLM answer; persisted as the session's `context_usage`
  step {step: {kind: compaction, id, reason, status: running|ok|error, before?, after?,
               error?, error_code?}}  the engine condensed its context (manual|threshold|overflow)
  check {ok, rc, output}
  stopped {by: "user"}                 the session was stopped by the user (emitted before `done`)
  done {status, text, files, usage, error?, error_code?, more?, stopped_by?}
                                       status: ok|aborted|timeout|stall|loop|budget|error|interrupted
                                       `more`: a queued follow-up runs next (same watcher)
                                       `stopped_by: "user"`: user requested the stop (no error_code)
  finished {action, branch?, commit?, pr_url?}
  context {sessions, graph, lessons, doc, chars}   project context given at the first run (P3)
  workspace {state: parked|restored}               stale-worktree cleanup / restore (P3)
  clone {repo, provider, path}                     the repo was cloned for this session (§28.2)
  fetch {ok, error?, base}                         `git fetch` before the worktree (§28.2)
Session modes (SPEC §25.16, `modes.py`):
  plan {plan}                          the OpenSpec plan changed (state, tasks, progress, verify…)
  step {step: {kind: task, id: task-<n>, text, status}}   one plan task running → ok|error
  checkpoint {task, commit}            Task mode: the runner committed after a task
  mode {from, to}                      the session switched to a stricter mode
  approval_resolved {…, auto: true}    Auto mode approved a workspace-only action
  step {step: {kind: auto_approved, tool, args, text}}
  done.status `cap` + error_code auto.cap_wall|auto.cap_calls|auto.cap_failures (Auto hard caps)
Permission modes (SPEC §25.17, `modes.PERMISSION_MODES`):
  mode {from, to, code_mode, session_mode}   the owner switched the mode (SPEC §25.22; from the next tool call)
  step {step: {kind: permission_mode, id, mode, text, status: ok}}   the same, in the timeline
  approval_resolved {…, auto: true, readonly: true}   a provably read-only command (`readonly.py`)
  step {step: {kind: auto_approved, name, args, text: "read-only", readonly: true, note?}}
Pull request, limits, session approvals (SPEC §97):
  pr_status {pr}                       the compact PR status changed (number, CI, merge_ready…)
  merged {merged, sha, method, number, url, branch_deleted, worktree, local, by}
  budget_warning {limit, remaining, unit}   a limit is close (auto_wall|auto_calls|prompt_wall|prompt_calls)
  extended {by, seconds, llm_calls}    «+1 h»: the limits grew
  approval_pending {…, remember: true} «approva per questa sessione» is possible for it
  approval_resolved {…, remembered: true}   …and the owner chose it (same rule + path: no more taps)
"""

from __future__ import annotations


from .skillfiles import (  # noqa: F401  (re-exported: the public surface of this module)
    SKILLS_FILES_MAX_TOTAL,
    SKILLS_MAX_TOTAL,
    SKILL_FILES_MAX,
    SKILL_FILES_MAX_BYTES,
    SKILL_FILES_NOTE,
    SKILL_FILE_MAX_BYTES,
    SKILL_ID_CHARS,
    SKILL_NOTE,
    _SKILL_FILE_PART,
    _write_skill_files,
    _yaml_str,
    skill_file_path,
    write_skills,
)
from .session_common import (  # noqa: F401  (re-exported: the public surface of this module)
    ACTIVE,
    ADVISOR_OFFER_TEXT,
    ADVISOR_OFFER_TOOL,
    ADVISOR_RESUME_TEXT,
    ARGS_CHARS,
    COMPACT_ERRORS,
    CONTEXT_EXCEEDED,
    CONTEXT_HEAD,
    CONTEXT_HINT,
    CONTEXT_TAIL,
    DEFAULT_CONTEXT_WINDOW,
    EXECUTE_TEXT,
    FullAccessDenied,
    HOST_ENABLE_MAX_DENIALS,
    MODEL_ERROR_CODES,
    ModeError,
    NO_ADVISOR_MODEL,
    NO_ANSWER_WHY,
    OUTCOME_CODES,
    PI_RESERVE_TOKENS,
    PLAN_PREFIX,
    PLAN_TASKS_SHOWN,
    TERMINAL_CHARS,
    TEXT_CHARS,
    _clip,
    advisor_of,
    compact_error_code,
    log,
    model_error,
    no_answer_reason,
    no_answer_text,
    rel_work,
    summarize_args,
)
from .engine_config import (  # noqa: F401  (re-exported: the public surface of this module)
    SAMPLING_KEYS,
    _ENGINE_FILES,
    _extra_files,
    _mcp_config,
    model_routes,
    registry_config,
)
from .session_model import (  # noqa: F401  (re-exported: the public surface of this module)
    ACTIVE_STATES,
    ACTIVITY_SEQ_GAP,
    LLM_KEYS,
    MergeRefused,
    STICKY_PHASES,
    Session,
    SessionBusy,
    Slot,
    activity_public,
)
from .session_text import (  # noqa: F401  (re-exported: the public surface of this module)
    ARTIFACT_ID_RX,
    _when,
    artifact_text,
    artifacts_text,
    host_access_public,
    host_grant,
    host_grant_applies,
    pr_text,
)
from .session_store import StoreMixin
from .session_lifecycle import LifecycleMixin
from .session_uploads import UploadsMixin
from .session_run import RunMixin
from .session_plan import PlanMixin
from .session_board import BoardMixin
from .session_kids import KidsMixin
from .session_pump import PumpMixin
from .session_context import ContextMixin
from .session_limits import LimitsMixin
from .session_forge import ForgeMixin
from .session_decide import DecideMixin
from .session_commit import CommitMixin
from .session_approvals import ApprovalsMixin
from .session_host import HostMixin
from .session_secrets import SecretsMixin
from .session_finish import FinishMixin
from .session_maintenance import MaintenanceMixin


class Manager(
    StoreMixin,
    LifecycleMixin,
    UploadsMixin,
    RunMixin,
    PlanMixin,
    BoardMixin,
    KidsMixin,
    PumpMixin,
    ContextMixin,
    LimitsMixin,
    ForgeMixin,
    DecideMixin,
    CommitMixin,
    ApprovalsMixin,
    HostMixin,
    SecretsMixin,
    FinishMixin,
    MaintenanceMixin,
):
    """The code-session manager: composed of one mixin per responsibility (see the session_* modules)."""
