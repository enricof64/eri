# SPDX-License-Identifier: MPL-2.0
"""Approvals from the phone for WRITE actions on the host (P9 ops, 2026-10-07).

The owner's request: ERI may restart a container (and little else) ONLY after
they pressed "Approve" on the app notification, like Claude's permissions. The flow:

1. the model calls `azione_server(verb, argument)` (tools/ops_azione.py); the tool
   executes NOTHING: it creates here an *approval request* (id, random 128-bit
   nonce, verb, argument, who asks, channel, 15-minute expiry, status `pending`)
   and sends an `approval` notification to the owner's phone. The model gets
   "waiting for approval".
2. the app shows "Approve" / "Deny". "Approve" asks for the phone unlock
   (biometrics or PIN) and then `POST /v1/app/approvals/{id}`
   `{decision: approve, nonce}` with the APP's token.
3. only then the server mints a broker token (HMAC with a key shared with the
   broker, bound to id+verb+argument+expiry, 60 s life, single use on the broker
   side too) and calls over SSH `approvato <id> <expiry> <signature> <verb> <argument>`.
4. the outcome comes back as a notification (and in the conversation, if it is still open).

Why a hostile prompt cannot approve itself:
- no tool decides: the only point that moves a request from `pending` to
  `approved` is the HTTP endpoint below, which the model cannot call (it has no
  HTTP client to this service and no token);
- the endpoint accepts only the tokens listed in `OPS_APPROVER_TOKENS` or chosen
  by the person in the dashboard (`ops_devices.py`: the app token on the phone),
  of the SAME owner, never `all`;
- the nonce travels only in the push notification (encrypted) and in the
  endpoint's replies to the app: it never enters the text for the model, the
  prompt, the notification archive or the logs;
- the HMAC key never leaves this process and the broker rejects `restart` & co.
  for `brain-assist` without a valid signature;
- answering "yes" in the chat approves NOTHING (the `confirm` field is not used).

Where the request arrives (2026-10-08):
- **in line**, if whoever originated it is looking at that conversation (ERI
  Chat, web chat, the Assist pill: a live WebSocket connection, `turns.viewers`).
  The client receives `approval_request` (a card with what/why/parameters and,
  only if its token can approve, the nonce). If at least one of those clients
  can approve, the push does NOT go out; if it leaves before deciding (socket
  closed, app in background, another conversation) the push goes out then;
- otherwise a **push to the originating app**: ERI Chat for requests born in a
  chat (`client` `chat`) and for ERI Code, Second Brain for the rest and always
  for server actions (`ops`). An app without a phone registered with the
  approver token falls back to Second Brain.

Store: sqlite in `/data/ops_approvals.sqlite` (`OPS_APPROVALS_STORE`).

Implementation: the package `approvals_pkg`, split by responsibility:
  rules       limits, verbs and their validation, the broker key, who may approve, signing
  store       sqlite schema and access, row ownership (spaces), the public row shape
  texts       outcome summary, request origin, secret-key redaction, duplicate fingerprint
  registry    per-kind handler registries, `cancel`, the card image store, card extras
  creation    `create` / `create_custom` / `record_auto`, window limits, batch grouping
  delivery    the push, the in-chat card, reminders, viewer hand-over
  outcome     settling an outcome, held batch outcomes, the expiry sweeper, restart recovery
  execution   running an approved request and the decision itself
  routes      the HTTP API (decisions, batch, image, per-conversation list)
This module stays the single import point (`from . import approvals`): every public and
private name other modules and the tests use is re-exported below. Tests patch seams such as
`_rows`, `get`, `available`, `_push_request` or `show_inline` on this module, so the moved
code reads those (and every cross-module name) through `approvals.<name>` at call time.
"""
from __future__ import annotations


from . import notify, workers  # noqa: F401 — kept importable from here
from .auth import Principal, require_principal  # noqa: F401
from .errors import ApiError  # noqa: F401

# Re-exports (public and private): the implementation is in `approvals_pkg`, see the docstring.
from .approvals_pkg.rules import (  # noqa: E402,F401
    log,
    DEFAULT_KEY_FILE,
    TTL_S,
    TTL_MAX_S,
    TOKEN_MARGIN_S,
    BROKER_TTL_S,
    MAX_PENDING,
    MAX_PER_WINDOW,
    WINDOW_S,
    FAST_APPROVAL_S,
    HARD_MAX_PER_WINDOW,
    MAX_BAD_NONCE,
    STATUSES,
    ID_RX,
    NONCE_RX,
    RAG_CONTAINER,
    RESTARTABLE,
    MODELS,
    PROJECT_RX,
    Approvable,
    VERBS,
    ApprovalArgError,
    validate,
    describe,
    _csv,
    ttl_s,
    key_file,
    load_key,
    approver_tokens,
    configured,
    web_approver,
    can_approve,
    sign,
    broker_command,
    available,
    is_approver_token,
    PHONE_ONLY_PREFIX,
    phone_only_kind,
    phone_approver,
)
from .approvals_pkg.store import (  # noqa: E402,F401
    _SCHEMA,
    _AUDIT_SCHEMA,
    _store,
    _db,
    _rows,
    _write,
    get,
    expire_old,
    _text,
    _as_person,
    target,
    _sp_kw,
    mine,
    _mine_sql,
    public,
    _fp,
    _payload_dict,
    _meta,
)
from .approvals_pkg.texts import (  # noqa: E402,F401
    _NAME_KEYS,
    _SUMMARY_KEYS,
    _HEADER_RX,
    _names,
    _label,
    summarize,
    assistant_name,
    origin,
    origin_app,
    SECRET_KEY_RX,
    is_secret_key,
    _fingerprint,
    RECENT_REFUSED_S,
    redact_params,
    params_text,
    _requester,
)
from .approvals_pkg.registry import (  # noqa: E402,F401
    EXECUTORS,
    register_executor,
    cancel,
    DENY_HANDLERS,
    register_deny_handler,
    OUTCOME_HANDLERS,
    register_outcome_handler,
    REMEMBER_HANDLERS,
    register_remember_handler,
    IMAGE_TTL_S,
    IMAGE_MAX_BYTES,
    image_dir,
    image_path,
    _save_image,
    _prune_images,
    _extras,
    store_outcome_check,
)
from .approvals_pkg.creation import (  # noqa: E402,F401
    create,
    create_custom,
    _fast_approved,
    window_limit,
    batchable_row,
    _grouping,
    _create,
    record_auto,
)
from .approvals_pkg.delivery import (  # noqa: E402,F401
    REMIND_AFTER_S,
    REMIND_MIN_LEFT_S,
    remind,
    _approver_app,
    _push_request,
    viewer_can_approve,
    conn_can_approve,
    conn_is_car,
    CAR_VOICE_KINDS,
    card,
    _viewers,
    _code_session,
    _code_viewers,
    show_inline,
    replay_pending,
    viewer_changed,
    code_viewer_gone,
    code_hold_seconds,
    code_web_fallback_seconds,
    hold_for_viewer,
    release_code_holds,
)
from .approvals_pkg.outcome import (  # noqa: E402,F401
    _TASKS,
    drain,
    _session_note,
    NO_RESUME_KINDS,
    _BATCH_HELD,
    _BATCH_OPEN,
    HOLD_MAX_S,
    SETTLE_WINDOW_S,
    _claim,
    _outcome,
    _resume_all,
    release_held,
    sweep,
    recover,
    _SWEEPER,
    SWEEP_S,
    _sweeper,
    start_sweeper,
    stop_sweeper,
)
from .approvals_pkg.execution import (  # noqa: E402,F401
    _explain,
    execute,
    _execute_custom,
    decide,
)
from .approvals_pkg.routes import (  # noqa: E402,F401
    router,
    DecisionIn,
    _guard,
    list_approvals,
    _public_row,
    BatchItemIn,
    BatchIn,
    _BATCH_CALLS,
    _ERR_RESULT,
    _batch_rate,
    _audit,
    decide_batch,
    _apply_batch,
    post_batch,
    get_approval,
    approval_outcome_check,
    approval_image,
    post_decision,
    conversation_router,
    conversation_approvals,
)
