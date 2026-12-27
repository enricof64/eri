# SPDX-License-Identifier: MPL-2.0
"""Session state and turn bookkeeping: `TurnState`, `Session`, `TurnResult`, the in-memory
session table and the small helpers that act on it."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .. import agents, steps, vision
from ..history import service as history
from ..auth import Principal
from ..config import settings
from ..errors import ApiError
from ..router import Route
from ..tool_core import REGISTRY, ToolContext
from .. import owner as _owner



log = logging.getLogger("brain-assist.orchestrator")


DeltaCb = Optional[Callable[[str], Awaitable[None]]]


StatusCb = Optional[Callable[[str], Awaitable[None]]]


STATUS_TEXT = {"web_search": "Cerco sul web…", "public_web_search": "Cerco sul web…", "read_url": "Leggo la pagina…",
               "ask_brain": "Guardo nel Brain…", "weather": "Controllo il meteo…",
               "home_state": "Guardo la casa…", "home_control": "Eseguo…",
               "calendar_list": "Guardo l'agenda…", "task_list": "Guardo i task…",
               "contact_info": "Cerco in rubrica…", "camera_look": "Guardo le telecamere…",
               "camera_privacy": "Telecamere…",
               "stato_server": "Controllo il server…",
               "azione_server": "Chiedo l'approvazione "
                                + _owner.with_prep("a", _owner.static_name()) + "…",
               "artifact": "Preparo l'artifact…", "ask_user": "…", "timer": "Avvio il timer…",
               "convert_file": "Converto il file…", "create_office_file": "Creo il file…", "send_file": "Preparo il file…",
               "cerca_wiki": "Cerco nella biblioteca offline…", "leggi_wiki": "Leggo l'articolo…",
               "percorso": "Calcolo il percorso…", "isocrona": "Calcolo fin dove si arriva…",
               "github_repo": "Leggo il repository…",
               "consult_agent": "Chiedo a un agente…",
               "code_task": "Preparo la sessione di codice…",
               "python": "Calcolo…"}


@dataclass
class TurnState:
    messages: List[dict]
    tools: List[dict]
    model: str
    route: Route
    ctx: ToolContext
    t0: float
    turn_id: str = ""
    step: int = 0
    awaiting: Dict[str, dict] = field(default_factory=dict)
    results: Dict[str, dict] = field(default_factory=dict)
    # Tool calls that ran to a successful outcome, across resumes (SPEC
    # §16.8.2): an interrupted turn says what was actually executed.
    executed: Dict[str, bool] = field(default_factory=dict)
    # The client that started the turn: its cancelled turns are recorded
    # (SPEC §16.8.2) unless it is a background client (outbox, §16.8.1).
    client: str = ""
    user_compact: str = ""
    # SPEC §751: the packs safety net fires at most once per turn
    packs_fallback: bool = False
    reply_quote: Optional[Dict[str, Any]] = None   # SPEC §350: the message this turn answers
    reply_ext: Optional[Dict[str, Any]] = None     # SPEC §350.4: a quote WhatsApp sent us (display only)
    user_image: Optional["vision.TurnImage"] = None
    user_index: int = 0
    paused_at: float = 0.0
    timings: Dict[str, Any] = field(default_factory=dict)
    # Conversation history (SPEC §16): where the turn is recorded.
    binding: Optional["history.Binding"] = None
    # True once the exchange reached the history store: an interrupted turn
    # then records only its note, never twice (SPEC §16.8).
    recorded: bool = False
    # Custom agent of the turn (SPEC §17): its allowlist is enforced at
    # execution time, the offered tool block stays the role's.
    agent: Optional["agents.AgentTurn"] = None
    attachments_meta: List[Dict[str, Any]] = field(default_factory=list)
    input_kind: str = "text"
    # Answer to a question card (SPEC §22): kept on the user message.
    ask_answer: Optional[Dict[str, Any]] = None
    # Composer mode of the turn (SPEC §29.1, `deep_research`): kept on the user message.
    mode: Optional[str] = None
    # Chat template kwargs for the LLM (reasoning params).
    template_kwargs: Optional[Dict[str, Any]] = None
    # busy_offer.py: the first LLM step may end the turn with an «API model?» card
    # when the local lane stays full for LLM_BUSY_OFFER_S.
    busy_offer_ok: bool = False
    busy_person: str = ""
    # SPEC §199: the person's sampling profile for the local model (empty = the legacy fixed values)
    sampling: str = ""
    # SPEC §842: the «Style» stop (-2..+2) of the turn (this request's, else the chat's, else the project's); None = 0
    style: Optional[int] = None
    # the person has an API model for «Secondo parere»: the loop wrap-up may suggest it
    second_opinion_ok: bool = False
    # SPEC §218: idempotency key of each guarded phone action sent this turn, by action id.
    device_keys: Dict[str, str] = field(default_factory=dict)
    # Step timeline and loop guard (SPEC §23).
    steps: "steps.StepLog" = field(default_factory=lambda: steps.StepLog())
    guard: "steps.LoopGuard" = field(default_factory=lambda: steps.LoopGuard())
    # Context budget (SPEC §34): window of the model, estimate of the first
    # prompt (calibrated on the provider's usage), condensation of this turn.
    ctx_window: int = 0
    ctx_est: int = 0
    ctx_condensed: Dict[str, Any] = field(default_factory=dict)
    # SPEC §927.7 phase 1: per-turn counters of the tool results (None unless TOOL_ARCHIVE=shadow); never read by the loop
    tool_shadow: Any = None
    # Raised after a step cut by `max_tokens` (finish_reason=length): the
    # next step gets at least this many tokens (review 2026-10-13, B1).
    max_tokens_floor: int = 0
    # A step that only reasoned until max_tokens is retried once (B1 bis).
    length_retried: bool = False
    context_retried: bool = False   # SPEC §142: one shrink-and-retry per turn
    length_retry_done: bool = False
    # N3: an answer cut by max_tokens is continued (loop.py): the text so far, and how many continuations ran.
    # N8: the per-turn spend ceiling was reached: the next step is the last one, without tools.
    spend_stop: bool = False
    cont_text: str = ""
    continued: int = 0
    # Transient last line of the next LLM step (LAST_STEP_NOTE...), never stored.
    step_note: Optional[str] = None
    # SPEC §155: the tool the loop guard stopped; the next step is the last,
    # without tools, to answer with what was found.
    loop_wrapup: Optional[str] = None
    # SPEC §180.5: the pinned pack block at the head of this turn's user
    # message; the compacted history keeps it (the stored message does not).
    user_pinned: str = ""
    # SPEC §180.15: `tail` puts that block at the END of the user message
    user_pinned_at: str = "head"


CARD_KINDS = ("mail", "secret", "share")      # SPEC §263: the cards a client may declare in its `hello`


@dataclass
class Session:
    id: str
    user_id: str
    token_name: str
    created: float = field(default_factory=time.time)
    last: float = field(default_factory=time.time)
    history: List[dict] = field(default_factory=list)
    device_tools: Dict[str, dict] = field(default_factory=dict)
    # Cards this client can DRAW (the `hello`'s `cards`, SPEC §263): `mail` = the email composer card.
    cards: Tuple[str, ...] = ()
    # The Settings chat (a temporary chat opened with `setup: true`): a closed toolset, see secret_card.setup_tools().
    setup: bool = False
    pending: Optional[TurnState] = None
    last_timings: Dict[str, Any] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # The session's own TTL (e.g. WhatsApp: 6 h, it is asynchronous). None =
    # quello di default (SESSION_TTL_S).
    ttl: Optional[float] = None
    # Share with ERI: files of the last turn that had any (memory only,
    # TTL ATTACH_TTL_S), so paperless_upload/nextcloud_upload also work on the next turn.
    attachments: List[Any] = field(default_factory=list)
    attachments_at: float = 0.0
    # Conversation history (SPEC §16): the conversation this session writes
    # to (`conversation_new` = id reserved, row created at the first record)
    # and the declared client (`assist`, `chat`...), which becomes the channel.
    conversation_id: Optional[str] = None
    conversation_new: bool = False
    client: str = ""
    # Updates that arrived outside a turn (an approval's outcome, a background
    # task's report, §26.5): added to the history at the start of the next turn,
    # so a turn running when they arrive is not disturbed.
    inbox: List[str] = field(default_factory=list)
    # SPEC §34: the condensed summary of the turns no longer in `history`, the
    # conversation it belongs to, and the last fixed part measured (system +
    # tools + user message, tokens) and model, for a manual «/compatta».
    summary: str = ""
    summary_cid: Optional[str] = None
    ctx_fixed: int = 0
    ctx_model: str = ""
    # A summary condensed in the background after the last turn (harness
    # review #7), applied at the start of the next one (`context.take_ready`).
    condense_ready: Optional[Dict[str, Any]] = None
    # SPEC §76.2: when a Deep Search asked a clarifying question (time.time()),
    # so the answer starts the research; 0 = none waiting.
    deep_pending: float = 0.0
    # SPEC §180.5: the tool packs loaded in this conversation (`{id: source}`),
    # kept when the turn that loaded one leaves the window, and the
    # conversation they belong to (another conversation starts with none).
    packs: Dict[str, str] = field(default_factory=dict)
    packs_cid: Optional[str] = None
    # SPEC §713: a temporary chat. The session is born with the connection, never found again by an id, and dies with
    # the socket; its turns have no binding and the tools are read-only (`assist/ephemeral.py`).
    ephemeral: bool = False
    # SPEC §713.15: the message tree of a temporary chat, in memory only. `tree[id] = (parent, [the turn's messages])`; `leaf` is the
    # last answer on the shown branch, `eph_parent` the parent of the turn now running.
    tree: Dict[str, tuple] = field(default_factory=dict)
    leaf: str = "root"
    eph_parent: str = "root"


@dataclass
class TurnResult:
    session_id: str
    text: str
    device_actions: List[dict]
    timings: Dict[str, Any]
    awaiting: List[str] = field(default_factory=list)
    # Confirmation request for a server tool (`{id, tool, text}`):
    # the app shows Yes/No and sends «sì»/«no» as the next turn.
    confirm: Optional[Dict[str, Any]] = None
    # Conversation history (SPEC §16): where the turn was recorded.
    conversation_id: Optional[str] = None
    message_id: Optional[str] = None
    # Artifacts written in the turn (SPEC §18): `{id, version, type, title, …}`.
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    # Project files the answer used (SPEC §21.4): `{title, path, link?, provider}`.
    citations: List[Dict[str, Any]] = field(default_factory=list)
    # Question card that ended the turn (SPEC §22): `{id, questions}`.
    ask: Optional[Dict[str, Any]] = None
    # A consulted specialist asked a question back (`ask_caller`, SPEC §154.12): `{question, why}`.
    needs_input: Optional[Dict[str, Any]] = None
    # Email composer card prepared in the turn (SPEC §263), for the client only.
    mail_card: Optional[Dict[str, Any]] = None
    # Secure setup card prepared in the turn (`request_connector_setup`), for the client only.
    secret_card: Optional[Dict[str, Any]] = None
    # Step timeline of the turn (SPEC §23).
    steps: List[Dict[str, Any]] = field(default_factory=list)
    # Sources the answer cites as [n] (SPEC §37.1): `{n, kind, title, url|doc_id, …}`.
    sources: List[Dict[str, Any]] = field(default_factory=list)
    # In-chat timers started or changed in the turn (SPEC §33).
    timers: List[Dict[str, Any]] = field(default_factory=list)
    # Context usage after the turn (SPEC §34): `{used_tokens, window_tokens,
    # percent, condensed, model, ...}`.
    context: Optional[Dict[str, Any]] = None

    def as_dict(self) -> Dict[str, Any]:
        d = {"session_id": self.session_id, "text": self.text,
             "device_actions": self.device_actions, "timings": self.timings}
        if self.conversation_id:
            d["conversation_id"] = self.conversation_id
        if self.message_id:
            d["message_id"] = self.message_id
        if self.awaiting:
            d["awaiting"] = self.awaiting
        if self.confirm:
            d["confirm"] = self.confirm
        if self.artifacts:
            d["artifacts"] = self.artifacts
        if self.citations:
            d["citations"] = self.citations
        if self.ask:
            d["ask"] = self.ask
        if self.mail_card:
            d["mail_card"] = self.mail_card
        if self.secret_card:
            d["secret_card"] = self.secret_card
        if self.steps:
            d["steps"] = self.steps
        if self.sources:
            d["sources"] = self.sources
        if self.timers:
            d["timers"] = self.timers
        if self.context:
            d["context"] = self.context
        return d


# ── Sessioni ─────────────────────────────────────────────────────────────────
SESSIONS: Dict[str, Session] = {}


def drop_session(sid: str) -> None:
    """Forget a session. A temporary chat's text and artifacts go with it (SPEC §713)."""
    s = SESSIONS.pop(sid, None)
    if s is not None and s.ephemeral:
        s.history, s.attachments, s.summary = [], [], ""
        from ..artifacts import store as art_store
        art_store.drop_ephemeral(sid)
        from ..tools import ephemeral_confirm
        ephemeral_confirm.drop_session(sid)


def _purge() -> None:
    ttl = settings().session_ttl_s
    now = time.time()
    for sid in [k for k, s in SESSIONS.items() if now - s.last > (s.ttl or ttl)]:
        drop_session(sid)


def new_ephemeral_session(p: Principal, ttl: Optional[float] = None) -> Session:
    """SPEC §713: a session for a temporary chat. A fresh random id: a client cannot pick one, so it can never be
    joined to a normal session (nor the other way round, `get_session`)."""
    from .. import ephemeral
    _purge()
    sid = uuid.uuid4().hex
    s = Session(id=sid, user_id=p.user_id, token_name=p.token_name, ttl=ttl or ephemeral.ttl_s(), ephemeral=True)
    SESSIONS[sid] = s
    return s




def get_session(p: Principal, session_id: Optional[str], create: bool = True,
                ttl: Optional[float] = None, ephemeral: bool = False) -> Session:
    _purge()
    if session_id and session_id in SESSIONS:
        s = SESSIONS[session_id]
        # A session belongs to the token that opened it: another profile that guessed its id gets the SAME
        # answer as for an id that does not exist (no 409-vs-404 oracle, audit 2026-12-04).
        if s.user_id != p.user_id or s.token_name != p.token_name:
            raise ApiError(404, "session.not_found", "session not found")
        if s.ephemeral != ephemeral:
            # SPEC §713: a temporary session is never continued as a normal one, nor the reverse
            raise ApiError(409, "ephemeral.session_mismatch",
                           "this session is temporary" if s.ephemeral else "this session is not temporary")
        s.last = time.time()
        return s
    if not create:
        raise ApiError(404, "session.not_found", "session not found or expired")
    sid = session_id if (session_id and len(session_id) <= 64) else uuid.uuid4().hex
    s = Session(id=sid, user_id=p.user_id, token_name=p.token_name, ttl=ttl)
    SESSIONS[sid] = s
    return s


def note_to_sessions(user_id: str, conversation_id: Optional[str], session_id: Optional[str],
                     text: str) -> int:
    """Queue `text` (an update for the model) in the sessions of `user_id`
    bound to `conversation_id`, and in `session_id` (the session that asked).
    Read at the start of their next turn. Returns how many sessions got it."""
    n = 0
    for s in list(SESSIONS.values()):
        if s.user_id != user_id:
            continue
        if (conversation_id and s.conversation_id == conversation_id) or (session_id and s.id == session_id):
            if text not in s.inbox:
                s.inbox.append(text[:4000])
                n += 1
    return n


def _drain_inbox(sess: Session) -> None:
    if not sess.inbox:
        return
    for text in sess.inbox:
        sess.history.append({"role": "assistant", "content": text})
    sess.inbox = []


def set_device_tools(sess: Session, tools: Optional[List[dict]]) -> None:
    if tools is None:
        return
    out = {}
    for t in tools:
        name = (t or {}).get("name", "")
        if not name or name in REGISTRY:   # never shadow a server tool
            continue
        if name.startswith("computer."):   # only the desktop channel registers these (desktops.py)
            continue
        out[name] = {"name": name, "description": t.get("description") or name,
                     "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                     "risk": (t.get("risk") or "low").lower()}
    sess.device_tools = out


def _where(name: str) -> str:
    from .. import desktops
    return desktops.model_suffix(name)


def _device_schema(d: dict) -> dict:
    return {"type": "function", "function": {
        "name": d["name"], "description": d["description"] + _where(d["name"]),
        "parameters": d["parameters"]}}


def _confirm_text(name: str, args: Dict[str, Any]) -> str:
    a = args or {}
    to = a.get("contact") or a.get("to") or a.get("name") or a.get("number") or ""
    if name == "send_sms":
        return f"Mando a {to}: «{a.get('text') or a.get('message') or ''}»?"
    if name == "call":
        return f"Chiamo {to}?"
    if name == "reply_notification":
        return f"Rispondo: «{a.get('text') or ''}»?"
    short = ", ".join(f"{k}={v}" for k, v in list(a.items())[:4])
    return f"{name}({short})"


def _ironic(p: Principal, sess: Session, channel: Optional[dict], input_kind: str, prompt_variant: str) -> bool:
    """«Tono ironico» (SPEC §37.3): typed ERI Chat turns only — never voice,
    channels (WhatsApp, mail, notifications), jobs, briefings or ERI Code."""
    if input_kind != "text" or prompt_variant != "assistant" or channel:
        return False
    if history.channel_of(sess, channel) != "chat":
        return False
    from .. import chat_prefs
    try:
        return bool(chat_prefs.get(p.user_id).get("ironic_tone"))
    except Exception:
        return False
