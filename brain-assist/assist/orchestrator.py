"""Orchestratore dell'Assist (SPEC 1.4): sessioni, router, loop agentico.

Un turno:
  1. router per parole chiave -> strumenti offerti (server + telefono);
  2. se la domanda e' personale, prefetch delle memorie (~50 ms) iniettato nel
     turno, e /v1/ask completo lanciato in anticipo nel caso il modello lo
     chieda (il suo layer documenti costa ~1,5 s di CPU);
  3. loop: LLM -> strumenti server in parallelo (con timeout) -> LLM ...,
     al massimo `max_steps` passi;
  4. se il modello chiama uno strumento del TELEFONO il turno si sospende: le
     chiamate tornano all'app come `device_actions`, e il turno riprende quando
     arrivano tutti gli `action_result`.

Le sessioni stanno in memoria del processo (TTL 30 min): con piu' worker
uvicorn una sessione vivrebbe in un solo processo, quindi il servizio va
avviato con UN worker (vedi Dockerfile).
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
from . import livebus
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

log = logging.getLogger("brain-assist.orchestrator")
_BACKGROUND: set = set()

DeltaCb = Optional[Callable[[str], Awaitable[None]]]
StatusCb = Optional[Callable[[str], Awaitable[None]]]

STATUS_TEXT = {"web_search": "Cerco sul web…", "read_url": "Leggo la pagina…",
               "ask_brain": "Guardo nel Brain…", "weather": "Controllo il meteo…",
               "home_state": "Guardo la casa…", "home_control": "Eseguo…",
               "calendar_list": "Guardo l'agenda…", "task_list": "Guardo i task…",
               "contact_info": "Cerco in rubrica…", "camera_look": "Guardo le telecamere…",
               "camera_privacy": "Telecamere…",
               "stato_server": "Controllo il server…",
               "azione_server": "Chiedo l'approvazione "
                                + _owner.with_prep("a", _owner.static_name()) + "…",
               "artifact": "Preparo l'artifact…", "ask_user": "…", "timer": "Avvio il timer…",
               "convert_file": "Converto il file…", "create_office_file": "Creo il file…",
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
    # Raised after a step cut by `max_tokens` (finish_reason=length): the
    # next step gets at least this many tokens (review 2026-10-13, B1).
    max_tokens_floor: int = 0
    # A step that only reasoned until max_tokens is retried once (B1 bis).
    length_retried: bool = False
    context_retried: bool = False   # SPEC §142: one shrink-and-retry per turn
    length_retry_done: bool = False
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


CARD_KINDS = ("mail",)      # SPEC §263: the cards a client may declare in its `hello`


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
    pending: Optional[TurnState] = None
    last_timings: Dict[str, Any] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # TTL proprio della sessione (es. WhatsApp: 6 h, e' asincrono). None =
    # quello di default (SESSION_TTL_S).
    ttl: Optional[float] = None
    # Condividi con ERI: file dell'ultimo turno che ne aveva (solo memoria,
    # TTL ATTACH_TTL_S), per paperless_upload/nextcloud_upload anche al turno dopo.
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


@dataclass
class TurnResult:
    session_id: str
    text: str
    device_actions: List[dict]
    timings: Dict[str, Any]
    awaiting: List[str] = field(default_factory=list)
    # Richiesta di conferma di uno strumento del server (`{id, tool, text}`):
    # l'app mostra Si'/No e manda «sì»/«no» come turno successivo.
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
    # Email composer card prepared in the turn (SPEC §263), for the client only.
    mail_card: Optional[Dict[str, Any]] = None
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


def _purge() -> None:
    ttl = settings().session_ttl_s
    now = time.time()
    for sid in [k for k, s in SESSIONS.items() if now - s.last > (s.ttl or ttl)]:
        SESSIONS.pop(sid, None)


def get_session(p: Principal, session_id: Optional[str], create: bool = True,
                ttl: Optional[float] = None) -> Session:
    _purge()
    if session_id and session_id in SESSIONS:
        s = SESSIONS[session_id]
        # Una sessione appartiene al token che l'ha aperta: un altro profilo
        # che ne indovinasse l'id non deve poterne leggere la cronologia.
        if s.user_id != p.user_id or s.token_name != p.token_name:
            raise ApiError(404, "session.not_found", "session not found")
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
        if not name or name in REGISTRY:   # mai ombreggiare uno strumento server
            continue
        out[name] = {"name": name, "description": t.get("description") or name,
                     "parameters": t.get("parameters") or {"type": "object", "properties": {}},
                     "risk": (t.get("risk") or "low").lower()}
    sess.device_tools = out


def _device_schema(d: dict) -> dict:
    return {"type": "function", "function": {
        "name": d["name"], "description": d["description"] + " (eseguito sul telefono)",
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


# ── Turno ────────────────────────────────────────────────────────────────────
def _explicit_model_ok(req_model: Optional[str], who: Any = None) -> bool:
    """A model the client may ask for: `models_allowed`, or a chat model of
    the registry visible to this caller (SPEC §25.15: paid API models only
    when picked explicitly; §73: a bring-your-own-key model only for the
    scope that owns it — the person, or the work space of the turn).
    `who`: a principal (or, for older callers, a user id)."""
    if not req_model:
        return False
    if req_model in settings().models_allowed:
        return True
    from . import model_registry
    if not who:
        return False
    person, scope = (who, who) if isinstance(who, str) else model_registry.caller(who)
    return bool(person) and model_registry.chat_model_ok(person, req_model, scope)


def _ironic(p: Principal, sess: Session, channel: Optional[dict], input_kind: str, prompt_variant: str) -> bool:
    """«Tono ironico» (SPEC §37.3): typed ERI Chat turns only — never voice,
    channels (WhatsApp, mail, notifications), jobs, briefings or ERI Code."""
    if input_kind != "text" or prompt_variant != "assistant" or channel:
        return False
    if history.channel_of(sess, channel) != "chat":
        return False
    from . import chat_prefs
    try:
        return bool(chat_prefs.get(p.user_id).get("ironic_tone"))
    except Exception:
        return False


def _pick_template_kwargs(req_model: Optional[str], who: Any = None,
                          thinking: Optional[bool] = None,
                          level: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Resolve thinking flag and level to chat_template_kwargs. Returns None if not supported
    or thinking is not requested."""
    if thinking is None:
        return None
    from . import model_registry
    th = model_registry.thinking_of(req_model if _explicit_model_ok(req_model, who) else None)
    return model_registry.resolve_thinking_kwargs(th, thinking, level)


def _who_person(who: Any) -> str:
    """The person a paid turn is billed to (the id `paid_models.record` writes): never the group."""
    if isinstance(who, str):
        return who
    return (getattr(who, "speaker", "") or getattr(who, "user_id", "")) if who is not None else ""


def _pick_model(req_model: Optional[str], r: Route, who: Any = None, thinking: Optional[bool] = None,
                level: Optional[str] = None) -> str:
    """The turn's model. `thinking` (SPEC §37.3.1) maps the explicit model, or
    «Automatico», to its configured alias (`off`, `on`, `levels[level]`); an
    explicit False beats the router's «ragiona» heuristic. None = the legacy
    rule (old clients): the explicit model, else deep/default."""
    s = settings()
    if thinking is not None:
        from . import model_registry, paid_models
        th = model_registry.thinking_of(req_model if _explicit_model_ok(req_model, who) else None)
        v = model_registry.resolve_thinking(th, thinking, level)
        if v:
            if model_registry.is_paid(v):
                paid_models.ensure_budget(v, _who_person(who))
            return v
    explicit = _explicit_model_ok(req_model, who)
    if explicit:
        from . import model_registry, paid_models
        if model_registry.is_paid(req_model):
            paid_models.ensure_budget(req_model, _who_person(who))     # 402 models.budget_exceeded
        return req_model
    return s.model_deep if r.deep else s.model_default


async def start_turn(p: Principal, sess: Session, text: str, context: Optional[dict] = None,
                     model: Optional[str] = None, on_delta: DeltaCb = None,
                     on_status: StatusCb = None, turn_id: str = "",
                     t0: Optional[float] = None, extra_timings: Optional[dict] = None,
                     image: Optional["vision.TurnImage"] = None,
                     allowed_tools: Optional[Sequence[str]] = None,
                     device_allowed: Optional[Sequence[str]] = None,
                     prompt_variant: str = "assistant",
                     channel: Optional[dict] = None,
                     files: Optional[List["attachments.Attachment"]] = None,
                     conversation_id: Optional[str] = None,
                     parent_id: Optional[str] = None,
                     regenerate_of: Optional[str] = None,
                     input_kind: str = "text",
                     client: str = "",
                     agent_id: Optional[str] = None,
                     on_event: Optional[Callable[[dict], Awaitable[None]]] = None,
                     ask_answer: Optional[Dict[str, Any]] = None,
                     mode: Optional[str] = None,
                     agent_draft: Optional[Dict[str, Any]] = None,
                     agent_servers: bool = False,
                     deep: bool = False,
                     thinking: Optional[bool] = None,
                     reasoning_level: Optional[str] = None,
                     consult: bool = False,
                     reply_to: Optional[str] = None) -> TurnResult:
    """Un turno. `reply_to` (SPEC §350): id of the earlier message of this
    conversation the user answers (reply_quote.py). I parametri P9 (canali):

    - `allowed_tools`: insieme CHIUSO di strumenti server per il profilo del
      canale (None = tutti, come l'app). Gli strumenti canonici restano
      nell'ordine `CANONICAL`, quelli propri del canale (es. `leave_message`)
      vanno in coda: a parita' di profilo il prefisso e' identico byte per
      byte e resta in cache.
    - `device_allowed` (SPEC §189.30): the phone tools a pill profile keeps
      (None = all the hello announced).
    - `prompt_variant`: variante del prompt di sistema (prompt.VARIANTS).
    - `channel`: dati del canale per gli strumenti (mittente, chat...): NON
      entrano nel prompt.
    Senza `ask_brain` fra gli strumenti non si fa nemmeno il prefetch dal
    Brain: un profilo senza accesso ai dati non deve riceverli di straforo.

    `files` (Condividi con ERI): file allegati al turno. Restano nella
    sessione per `ATTACH_TTL_S`; il loro testo (se leggibile) entra SOLO nel
    messaggio utente di questo turno; un'immagine fra i file va anche al
    modello come immagine, se il turno non ne ha gia' una.

    Conversation history (SPEC §16): `conversation_id` continues a stored
    conversation (404/409 if the caller cannot see it or read-only), `parent_id`
    attaches the new user message under an earlier message (edit and
    resend), `regenerate_of` answers an existing user message again (no new
    user message). Without them the session's conversation is used.

    `agent_id` (SPEC §17): the turn's agent, overriding the conversation's
    (`"none"` = plain ERI for this turn).

    `ask_answer` (SPEC §22): the user's answer to a question card. The user
    message is rebuilt from it (same text whatever the client) and keeps it
    in its metadata.

    `agent_draft` (SPEC §17.7): the Agent Studio's test chat — an UNSAVED
    agent (the builder's form) acts for this turn instead of `agent_id`. It is
    validated for the caller like a saved agent, never binds the conversation
    and its turns never feed the end-of-conversation memory.

    `agent_servers` (SPEC §26.5): with a closed `allowed_tools`, still offer
    the MCP/OpenAPI tools the turn's agent names (the approval continuation:
    an agent must be able to check and report with its own tools).

    `mode` (SPEC §29.1): `"deep_research"` = the composer's «Deep Search»
    toggle. The server queues the research itself (the model does not decide)
    and the model only acknowledges it; any other value is ignored.

    `deep`: use the reasoning model for this turn (a channel that already
    stripped a «/pensa» command). A leading «/pensa», «/rifletti»,
    «/ragiona» or «/think» in `text` does the same and is removed here.

    `thinking` (Optional[bool]; SPEC §37.3.1): explicit thinking on/off flag for
    the model. None = legacy behaviour (use `deep` or explicit model). False wins
    over the router's «ragiona» heuristic.

    `reasoning_level` (Optional[str]): reasoning level name (e.g. "low",
    "medium", "high") when `thinking` is True. Ignored if `thinking` is None
    or False.

    `consult` (SPEC §117): a sub-turn of ERI's `consult_agent`, in a fresh
    session: `agent_id` must resolve to an agent the caller may use (else
    404), nothing is recorded in the history (no binding) and the tools that
    talk to the person are refused (`AgentTurn.consult`).
    """
    s = settings()
    t0 = t0 or time.perf_counter()
    answer = ask_user.parse_answer(ask_answer)
    if answer is not None:
        text = ask_user.answer_text(answer)
    text = (text or "").strip()
    text, think = think_command(text)
    # SPEC §109: «/lavoro …» asks for a long job (the model writes the plan)
    text, long_cmd = longjob.command(text)
    deep = deep or think
    asked_think = deep  # Track whether the user asked for thinking (before deep is reassigned)
    files = list(files or [])
    if image is None:
        image = next((f.image for f in files if f.image is not None), None)
    # SPEC §165: a share from another app is handled, not described
    shared = share_mod.of_context(context)
    if not text and shared is not None and (files or image is not None):
        text = share_mod.DEFAULT_QUESTION
    if not text and files and not (image is not None and len(files) == 1):
        text = DEFAULT_FILE_QUESTION
    if not text and image is not None:
        text = DEFAULT_IMAGE_QUESTION
    if not text:
        raise ApiError(422, "assist.empty", "empty text")
    if sess.pending is not None:
        # Un nuovo turno abbandona le device_action non risolte del precedente.
        suspended.discard(suspended.scope_of(sess.pending.ctx.principal), sess.pending.turn_id)
        sess.pending = None
    # Before anything reads sess.history: binding may reload it from the store.
    # Shared accounts the caller belongs to (registry, cached): a member may
    # continue a conversation of the shared account (SPEC §16.6).
    acc = await history.access(p)
    before = sess.history
    # SPEC §162: an eval turn is never recorded (no conversation, so no memory
    # episode either) and runs read-only tools only (`eval_policy`).
    binding = None if consult or eval_policy.active(channel) else history.prepare_turn(
        p, sess, channel, conversation_id, parent_id, regenerate_of, acc=acc)
    # SPEC §16.8.2: a cancel can land ANYWHERE in the turn, from the
    # first prefetch to the last LLM step: the request is recorded no
    # matter which await it hits (st is None until the state exists).
    quote, quote_ext = None, None
    if binding is not None:
        rid = reply_to
        if binding.reuse_user_id:       # regeneration: the original message's quote again
            um0 = history.store().get_message(binding.reuse_user_id) or {}
            rid = ((um0.get("meta") or {}).get("reply_to") or {}).get("id")
        if rid:
            try:
                quote = reply_quote.resolve(history.store(), binding.conversation_id, binding.new, rid)
            except ApiError:
                if reply_to:            # the client asked for it: tell it
                    raise
        ext = (channel or {}).get("reply_quote")
        if isinstance(ext, dict) and ext.get("excerpt"):
            quote_ext = {"role": "user", "name": "", "external": True,
                         "excerpt": reply_quote._clip(str(ext["excerpt"]), reply_quote.EXCERPT_CHARS),
                         "_prefix": str(ext.get("prefix") or "")}
    st: Optional[TurnState] = None
    try:
        # Updates that arrived since the last turn (§26.5). After a reload from the
        # store they are already in it as conversation entries: dropped then.
        if sess.history is not before:
            sess.inbox = []
        _drain_inbox(sess)
        _sync_summary(sess, binding)
        # busy_offer.py: the answer to the «local model busy» card re-asks the
        # ORIGINAL question, on the API model or waiting for the local one.
        busy_model, busy_wait = None, False
        if busy_offer.is_answer(answer):
            from . import model_registry
            who0, scope0 = model_registry.caller(p)
            # a card we issued, to this person, spent once: a made-up answer is plain text on the local model
            if busy_offer.claim(answer["ask_id"], who0):
                orig, use_api = busy_offer.resolve(answer, sess.history)
                if orig:
                    text = orig
                    use_api = use_api and busy_offer.permitted(who0, scope0)   # re-checked, never trusted
                    busy_model, busy_wait = (busy_offer.fallback_model() if use_api else None), not use_api
        if agent_draft is not None:
            from .agents import studio as agent_studio
            agent = agent_studio.draft_turn(agent_draft, p)
        else:
            mentioned = (None if (consult or agent_id is not None or allowed_tools is not None)
                         else agents.service.mention_route(text, history.channel_of(sess, channel), acc, binding))
            if mentioned is not None:
                agent, text = mentioned           # «@alias question»: this turn only (SPEC §264)
            else:
                agent = agents.for_turn(binding, agent_id, acc)
        if p.space is not None and agent is not None and ((not agent.draft and agent.owner != p.user_id)
                                                          or p.space.selected):
            # SPEC §53: in a work space only the space's own agents (a Studio test draft is the
            # member's own text, SPEC §245: its tools stay behind SPACE_TOOLS); a person's
            # agents (and the installed presets) may carry personal instructions
            # or reach personal tool servers. Plain ERI instead.
            agent = None
        if consult:
            if agent is None:
                raise ApiError(404, "agents.not_found", "agent not found")
            agent.consult = True
        # Project folders (SPEC §21): only for a recorded, writable conversation.
        proj = (await project_folders.for_turn(binding.project_id, p.user_id,
                                               None if binding.new else binding.conversation_id,
                                               person=spaces_mod.person(p),
                                               space_scope=(p.user_id if getattr(p, "space", None) is not None else None))
                if binding is not None and not binding.read_only else None)
        # A SHARED account's conversation (e.g. `family`, read by every member)
        # runs with the shared scope ONLY (multi-user audit 2026-10-11, finding
        # 14): the speaker's personal memories, persona, documents, mail and MCP
        # servers must not be pulled into a transcript the other members read.
        # The speaker is kept for the model choice, billing and the prompt.
        speaker = p
        reach = list(acc.owners)
        if binding is not None and acc.shared(binding.owner):
            reg = await brain.registry()
            if is_shared_account(binding.owner, reg) or binding.owner in acc.groups:
                p = shared_principal(speaker, binding.owner, reg)
                reach = [binding.owner]
        if proj is not None:
            proj.scopes = sorted(reach)
        if binding is not None:
            # SPEC §219: a new turn abandons what the person left unanswered on the
            # phone in this conversation, in the store as it does in memory
            for who in {suspended.scope_of(speaker), suspended.scope_of(p)}:
                suspended.discard_conversation(who, binding.conversation_id)
        if on_event is not None and binding is not None:
            # The conversation is known from here on (SPEC §16.8): a client that
            # disconnects can re-attach to the turn by its conversation_id.
            await on_event({"type": "turn_started", "turn_id": turn_id,
                            "conversation_id": binding.conversation_id})
        if budget.is_manual(text):
            # SPEC §34.2: «/compatta» condenses now; no model turn, nothing recorded
            return await _manual_condense(speaker, sess, binding, model, on_status, on_event,
                                          turn_id, t0)
        tr = time.perf_counter()
        from datetime import datetime
        from zoneinfo import ZoneInfo
        r = route(text, list(sess.device_tools),
                  today=datetime.now(ZoneInfo(s.timezone)).date())
        if deep:
            r.deep = True
        if allowed_tools is not None:
            allowed = list(dict.fromkeys(allowed_tools))
            # SPEC §117: never consult_agent in a closed profile (the agent's
            # sub-turn would not be bound by it)
            r.server_tools = ([n for n in r.server_tools if n in allowed]
                              + [n for n in allowed if n not in CANONICAL and n in REGISTRY
                                 and n != consult_mod.NAME])
            r.prefetch = [(n, a) for n, a in r.prefetch if n in r.server_tools]
            r.brain_intent = r.brain_intent and "ask_brain" in r.server_tools
        if agent is not None and agent.tools:
            # Built-in tools outside CANONICAL that an agent names explicitly
            # (e.g. ERI Health's terapia_*): before, only a channel's
            # `allowed_tools` could offer them, so the agent never got them.
            # Appended after the role's block: the cached prefix up to it holds.
            r.server_tools += [n for n in dict.fromkeys(agent.tools)
                               if n in REGISTRY and n not in CANONICAL and n not in r.server_tools
                               and n != project_folders.TOOL_NAME
                               and (allowed_tools is None or n in allowed_tools
                                    # SPEC §157.3: the continuation after an approved
                                    # browser step may read the resulting page
                                    or (agent_servers and n in egress.AUTORESUME_AGENT_TOOLS))]
        # File allegati (ora o al turno prima)
        if files:
            attachments.store(sess, files)
        held = attachments.current(sess)
        # Strumenti del solo proprietario (posta): fuori per gli altri profili.
        # Strumenti di una funzione non collegata (SearXNG, casa...): fuori.
        r.server_tools = await enabled(visible(r.server_tools, p), p)
        # Artifacts (SPEC §18): only chat clients have a panel to show them in.
        if allowed_tools is None:
            # SPEC §117: consult_agent right after the built-in tools, only for
            # who has agents (an open tool profile only: a channel's closed
            # profile never reaches an agent's tools through it)
            r.server_tools = consult_mod.offer(r.server_tools, p)
            r.server_tools = artifact_tool.offer(r.server_tools, history.channel_of(sess, channel))
            # Question cards (SPEC §22): after `artifact`, same clients.
            r.server_tools = ask_user.offer(r.server_tools, history.channel_of(sess, channel))
            # In-chat timers (SPEC §33): after `ask_user`; the card sets the phone timer.
            r.server_tools = timers.offer(r.server_tools, history.channel_of(sess, channel))
            # Follow-ups (SPEC §48): after `timer`, same rule (by client, never by agent).
            r.server_tools = followups.offer(r.server_tools, history.channel_of(sess, channel))
            # OpenUI cards (#354): LAST, chat clients, only with OPENUI_ENABLED.
            r.server_tools = openui.offer(r.server_tools, history.channel_of(sess, channel))
            # SPEC §422: an agent with its scratchpad notes on gets agent_notes_rewrite, last (a real turn of
            # that agent only; AgentTurn.allows refuses it again at execution)
            if agent_notes.turn_has_notes(agent):
                r.server_tools = agent_notes_tool.offer(r.server_tools, agent)
        r.device_tools = timers.hide_device_timer(r.server_tools, r.device_tools, agent)
        if device_allowed is not None:
            r.device_tools = [n for n in r.device_tools if n in device_allowed]
        r.prefetch = [(n, a) for n, a in r.prefetch if n in r.server_tools
                      and spaces_mod.tool_allowed(p, n)]
        # SPEC §54.4: no space-wide memory for a project-scoped member (the fast
        # lane and the speculative ask read it too)
        r.brain_intent = r.brain_intent and spaces_mod.tool_allowed(p, "ask_brain")
        # SPEC §76.2: the answer to a Deep Search's clarifying question resumes it.
        resumed = (mode != DEEP_RESEARCH_MODE and answer is None
                   and research_brief.pending_fresh(sess))
        deep = mode == DEEP_RESEARCH_MODE or resumed
        if deep:
            # SPEC §29.1: the research is started below, never a second time by the model.
            r.server_tools = [n for n in r.server_tools if n != "deep_research"]
            r.prefetch = [(n, a) for n, a in r.prefetch if n != "deep_research"]
        if agent is not None:
            # The offered block stays the role's (prefix cache, SPEC §17.3); what
            # the agent may not use is neither prefetched nor executed.
            r.prefetch = [(n, a) for n, a in r.prefetch if agent.allows(n)]
            r.brain_intent = r.brain_intent and agent.allows("ask_brain")
            if agent.model and not _explicit_model_ok(model, speaker):
                model = agent.model
        tkw = _pick_template_kwargs(model, speaker, thinking=True if asked_think else thinking,
                                    level=reasoning_level)
        model = _pick_model(model, r, speaker, thinking=True if asked_think else thinking, level=reasoning_level)
        if busy_model:
            # the person's click on the card is the consent (the registry's `may_use` is bypassed
            # only for BUSY_FALLBACK_USERS); the provider's monthly budget still applies
            from . import paid_models
            paid_models.ensure_budget(busy_model, speaker.speaker or speaker.user_id)
            model, tkw = busy_model, None
        # 2026-10-25 (C): automatic continuation (approval and follow-ups) uses the
        # default model to avoid reasoning overruns (eri-high reasoned 250 s until
        # max_tokens on 2026-10-24 with a deep response pending approval)
        if (channel or {}).get("auto_resume"):
            model = settings().model_default
            tkw = None
        # MCP tools (SPEC §19): LAST, in a stable order, so the prefix up to them
        # (built-in + device tools) stays cached whatever the user connects.
        mcp_allowed = allowed_tools
        if agent_servers and allowed_tools is not None and agent is not None and agent.tools:
            mcp_allowed = list(allowed_tools) + [n for n in agent.tools if is_mcp_selector(n)]
        mcp = mcp_tools_for(p, mcp_allowed, agent.tools if agent is not None else None)
        # SPEC §21.4: `project_files` only in a project with folders, AFTER every
        # other tool, so the cached prefix of the tool block is unchanged up to it.
        if proj is not None and not project_folders.tool_allowed(
                ToolContext(principal=p, channel=dict(channel or {}))):
            proj = None                       # a person's profile only, like the upload tools
        proj_tools = [project_folders.TOOL] if (
            proj is not None and project_folders.TOOL_NAME not in r.server_tools
            and (allowed_tools is None or project_folders.TOOL_NAME in allowed_tools)
            and (agent is None or agent.allows(project_folders.TOOL_NAME))) else []
        # SPEC §59: the ticket tools, in a work space only, AFTER the role's built-in
        # and device tools: the prefix shared with the personal block stays cached,
        # and the personal block itself is unchanged.
        ticket_names = [n for n in ticket_tools.offer(p, allowed_tools) if n not in r.server_tools]
        # SPEC §89.6: GitHub reads, only for who connected it (or a space with an
        # installation), after the ticket tools: everyone else's prefix is unchanged
        ticket_names += [n for n in github_tools.offer(p, allowed_tools)
                         if n not in r.server_tools and (agent is None or agent.allows(n))]
        # ticket #10: the code architecture diagram, in a work space with ERI Code
        # only, last: every other prefix is unchanged
        ticket_names += [n for n in code_arch.offer(p, allowed_tools)
                         if n not in r.server_tools and (agent is None or agent.allows(n))]
        # SPEC §181.17: Archify diagrams of a project, same offer, right after
        ticket_names += [n for n in code_diagram.offer(p, allowed_tools)
                         if n not in r.server_tools and (agent is None or agent.allows(n))]
        # SPEC §144: ERI Code sessions from the chat, for who may use ERI Code
        # here, last: every other prefix is unchanged
        ticket_names += [n for n in code_task_tool.offer(p, allowed_tools, history.channel_of(sess, channel))
                         if n not in r.server_tools and (agent is None or agent.allows(n))]
        # SPEC §180: tool packs, plain ERI in the chat only. The pack tools (built-in,
        # per-client offers such as timer/follow_up/code_task, and every MCP/OpenAPI
        # server) leave the declared block, load_tools/use_tool take their place.
        # Applied last, so routing, prefetch and offers saw the same list as with
        # packs off. TOOL_PACKS off, another surface or no pack the profile may
        # see: the block is unchanged.
        # SPEC §180.7 (P3): the pill (client `assist`) and car mode use the pill's
        # profile (its own core and packs), behind TOOL_PACKS_SURFACES.
        pk: Optional[packs_mod.TurnPacks] = None
        car = (context or {}).get("mode") == "car"
        pmode = packs_mod.mode_for(speaker.user_id, history.channel_of(sess, channel),
                                   input_kind=input_kind, closed=allowed_tools is not None,
                                   agent=agent, space=p.space, consult=consult, car=car)
        declared_mcp = mcp
        if pmode != "off":
            prof = packs_mod.surface(history.channel_of(sess, channel), input_kind=input_kind, car=car)
            avail = packs_mod.available(r.server_tools + ticket_names, mcp, prof)
            if avail:
                r.server_tools = packs_mod.core(r.server_tools, avail, pmode)
                packed = {t for ts in avail.values() for t in ts}
                ticket_names = [n for n in ticket_names if n not in packed]
                declared_mcp = [t for t in mcp if t.name not in packed]
                pk = packs_mod.TurnPacks(pmode, avail, session=sess, profile=prof)
                r.packs = _turn_preloads(r, text, avail, bool(files or held), long_cmd, prof)
                if (prof == "pill" and "agents" in avail and not deep
                        and consult_mod.NAME in avail["agents"] and consult_mod.hint_block(p, text)):
                    # the agents this request may belong to (SPEC §154): their pack too
                    r.packs.append("agents")
        tools = (schemas(r.server_tools) + [_device_schema(sess.device_tools[n]) for n in r.device_tools]
                 + schemas(ticket_names)
                 + [t.schema() for t in declared_mcp] + [t.schema() for t in proj_tools])
        pinned = ""
        pin_at = settings().tool_packs_placement if pk is not None and pk.mode == "dispatch" else "head"
        if pk is not None:
            pinned = _packs_for_turn(pk, sess, r, binding, tail=pin_at == "tail")
            if pk.mode == "native":
                # SPEC §180.3 (C, eval arm): the loaded packs' schemas, last
                tools += packs_mod.schemas_for(pk.take_native(), pk.avail,
                                               [(t.get("function") or {}).get("name") for t in tools])
        timings: Dict[str, Any] = {"route": round((time.perf_counter() - tr) * 1000, 1),
                                   "model": model,
                                   "tools_offered": r.server_tools + r.device_tools + ticket_names
                                   + [t.name for t in declared_mcp]
                                   + [t.name for t in proj_tools],
                                   "llm": [], "tools": []}
        if extra_timings:
            timings.update(extra_timings)
        if image is not None:
            timings["image_ms"] = image.ms
            timings["image"] = image.info()
        if files:
            timings["files"] = [f.info() for f in files]
        if agent is not None:
            timings["agent"] = agent.id
        if deep:
            timings["mode"] = DEEP_RESEARCH_MODE
        # I turni REST non hanno turn_id: per il log se ne inventa uno breve.
        ctx = ToolContext(principal=p, session=sess, user_text=text,
                          turn_id=turn_id or "r" + uuid.uuid4().hex[:8], channel=dict(channel or {}),
                          extra_tools={t.name: t for t in mcp},
                          # SPEC §218: the client's turn id is the same on a re-send; REST has none
                          idem_scope=_idem_scope(turn_id, text, channel, consult))
        ctx.user_image = image
        if binding is not None and not binding.read_only:
            ctx.conversation = {"id": binding.conversation_id, "owner": binding.owner}
        ctx.emit = on_event
        ctx.project = proj
        if sources.enabled_for(history.channel_of(sess, channel)):
            # SPEC §37.1: tools number what they return, the answer cites [n]
            ctx.sources = sources.TurnSources()
        ctx.agent_name = agent.name if agent is not None else ""
        ctx.agent_id = agent.id if agent is not None and not agent.draft else ""
        step_log = steps.StepLog(turn_id=turn_id or ctx.turn_id, emit=on_event)
        ctx.steps = step_log

        # Prefetch dal Brain solo per domande personali; il /v1/ask completo parte
        # in anticipo solo se non c'e' un altro intento piu' specifico (casa,
        # meteo, web...), perche' costa CPU vera (rerank) anche se non serve.
        # In parallelo, gli strumenti di sola lettura che il router ha previsto.
        tp = time.perf_counter()
        # SPEC §111: the clarify rule where ask_user is offered (constant per client).
        # SPEC §114: style by client, abilities from what this turn offers, the
        # sources and tone rules inside (persona last), all constant per profile.
        sys_task = asyncio.create_task(prompt.system_prompt(
            p, prompt_variant, clarify=ask_user.NAME in r.server_tools,
            client=history.channel_of(sess, channel),
            offered=r.server_tools + ticket_names + [t.name for t in proj_tools],
            device=r.device_tools, mcp=declared_mcp, cite=ctx.sources is not None,
            irony=_ironic(speaker, sess, channel, input_kind, prompt_variant),
            packs_index=packs_mod.index_block(pk.avail, pk.mode, pk.profile) if pk is not None else "",
            packed=sorted(pk.tools()) if pk is not None else ()))
        know_task = (asyncio.create_task(agents.knowledge_block(agent, p.user_id, text))
                     if agent is not None and agent.knowledge else None)
        notes_task = (asyncio.create_task(agent_notes.load_block(agent, ctx))
                      if agent_notes.turn_has_notes(agent) else None)
        proj_task = (asyncio.create_task(project_folders.context_block(proj, reach, text))
                     if proj is not None else None)
        brain_task = None
        if r.brain_intent and s.prefetch:
            specific = [g for g in r.groups if g not in ("brain", "contacts", "remember")]
            if not specific and "ask_brain" in r.server_tools:
                start_speculative_ask(ctx, text)
            if not specific:
                brain_task = asyncio.create_task(
                    asyncio.wait_for(fast_lane(ctx, text, per_user=4), timeout=0.8))
        pre_tasks = [asyncio.create_task(warmcache.exec_cached(ctx, {"id": f"pre{i}", "function": {
            "name": n, "arguments": json.dumps(a)}}, _exec_tool)) for i, (n, a) in enumerate(r.prefetch)
            if n in REGISTRY] if s.prefetch else []
        blocks: List[str] = []
        if brain_task is not None:
            try:
                mems = await brain_task
                if mems:
                    livebus.mem_hit(ctx, mems)          # SPEC §221: ids and scores only
                    # SPEC §163: remembered, not read — a document wins
                    blocks.append("[From the Brain, most relevant memories (may be incomplete "
                                  "or outdated; a document wins on numbers, dates and clauses):\n"
                                  + fmt_memories(mems, 6) + "]")
            except (asyncio.TimeoutError, ApiError):
                pass
        for _cid, name, out, ok, ms, entry in await asyncio.gather(*pre_tasks):
            timings["tools"].append({**entry, "prefetch": True})
            if ok:
                blocks.append(f"[Already read ({name}):\n{out}]")
        if know_task is not None:
            kb = await know_task
            if kb:
                blocks.append(kb)
        if notes_task is not None:
            nb = await notes_task
            if nb:
                blocks.append(nb)
        if proj_task is not None:
            pb = await proj_task
            if pb:
                blocks.append(pb)
        if long_cmd:
            blocks.append(longjob.COMMAND_BLOCK)
        elif (longjob.TOOL in r.server_tools and not deep
              and not (channel or {}).get("long_job")):
            # SPEC §111: a nudge for a big deliverable, in the user message (never forces)
            hint = quality.hint_block(text)
            if hint:
                blocks.append(hint)
        if agent is None and not deep and (consult_mod.NAME in r.server_tools or (
                pk is not None and pk.pack_of(consult_mod.NAME) in pk.loaded)):
            # SPEC §154: the agents this request may belong to (their keywords),
            # in the user message: the system prompt stays constant
            hb = consult_mod.hint_block(p, text)
            if hb:
                blocks.append(hb)
                timings["consult_hint"] = True
        if shared is not None:
            # SPEC §165: what a share is for, in the user message (system prompt constant)
            docs = any(f.kind != "image" for f in files)
            blocks.append(share_mod.block(
                shared, image=image is not None, document=docs,
                text=share_mod.has_text(text),
                consult=agent is None and consult_mod.NAME in r.server_tools and not deep))
            timings["share"] = {"from": shared.get("from") or None, "image": image is not None,
                                "documents": docs}
        if deep:
            blocks.append(await _deep_research_block(ctx, step_log, timings, text, agent, resumed))
        brain_block = "\n".join(blocks)
        system = await sys_task
        timings["prefetch"] = round((time.perf_counter() - tp) * 1000, 1)

        # Tutto cio' che cambia a ogni turno (ora, testo dello schermo, immagine)
        # sta nel messaggio utente, MAI nel prompt di sistema: strumenti + sistema
        # restano identici byte per byte e llama.cpp li riusa dalla cache.
        ctx_block = prompt.context_block(context)
        if p.space is not None:
            # SPEC §53: the space's instructions, in the user message (never the
            # system prompt: it stays constant per space).
            ctx_block += "\n" + prompt.space_block(p.space)
        if input_kind == "voice":
            # what Whisper heard, maybe wrong: IDENTITY says to ask, not to guess
            ctx_block += "\n" + prompt.VOICE_NOTE
        img_line = vision.label(image, (context or {}).get("foreground_app")) if image else ""
        # File: in cronologia resta solo la riga coi nomi; elenco e contenuto
        # stanno nel messaggio di QUESTO turno. Al turno dopo (entro il TTL) una
        # riga ricorda al modello che i file ci sono ancora.
        file_line = attachments.short_line(files)
        window, wsrc = await budget.window_for(model)
        if files:
            # SPEC §81: the text budget follows the model's window, and a cut
            # says which lines the model saw.
            file_block = attachments.turn_block(files, attachments.turn_chars(window))
        else:
            file_block = attachments.held_line(held)
        asked = "\n".join(x for x in (file_line, img_line, text) if x)
        hist_block = binding.context_block if binding else ""
        quote_block = reply_quote.model_block(quote)
        if ctx.conversation and artifact_tool.NAME in r.server_tools:
            hist_block = "\n".join(x for x in (hist_block, artifact_tool.context_line(
                ctx.conversation["id"])) if x)
        # The connected MCP/OpenAPI tools (SPEC §19) belong in the agent's «tools
        # enabled» line too: without them the model is told not to call them.
        agent_block = (agents.turn_block(agent, r.server_tools + r.device_tools + [t.name for t in mcp],
                                         r.device_tools, continues=bool(sess.history or sess.summary))
                       if agent is not None else "")
        if agent is not None and (channel or {}).get("auto_resume"):
            agent_block = "\n".join((agent_block, agents.RESUME_TOOLS_NOTE))
        # SPEC §39: a message from someone who is not the user (a stranger on the
        # WhatsApp secretary) reaches the model as data; the history keeps it plain.
        said = text
        if (context or {}).get("untrusted_source") and text:
            said = untrusted.wrap_untrusted(str(context["untrusted_source"]), text,
                                            (context or {}).get("untrusted_note")) or text
        # SPEC §180.5: the preloaded packs' text FIRST, so the compacted history
        # (which keeps it) and this message share their bytes up to its end;
        # §180.15: LAST with TOOL_PACKS_PLACEMENT=tail (experiment)
        body = "\n".join(x for x in (ctx_block, agent_block, hist_block, brain_block, file_block, quote_block,
                                     "\n".join(x for x in (img_line, said) if x)) if x)
        user_msg = packs_mod.place(body, pinned, pin_at)
        # Una sola immagine nel prompt: se ne arriva una nuova (videochiamata a
        # turni, nuovo screenshot) la precedente diventa subito un segnaposto.
        # Due immagini costavano ~900 token in piu' (3,8 s al primo audio contro 1,4).
        _prune_images(sess.history, keep_last=image is None)
        user_message = {"role": "user", "content": _user_content(user_msg, image)}
        # SPEC §34: over the threshold, the oldest turns become the summary
        fixed = budget.estimate([{"role": "system", "content": system}, user_message], tools)
        sess.ctx_fixed, sess.ctx_model = fixed, model
        cid = binding.conversation_id if binding is not None else None
        condensed = await budget.fit(sess, model, fixed, window,
                                      reserve=min(_reserve(model, tools, tkw), window // 4),
                                      cid=cid, on_status=on_status)
        if condensed.get("condensed"):
            sess.summary_cid = cid
            await _condensed_event(on_event, turn_id, cid, condensed)
            if pk is not None and pk.mode == "dispatch":
                # SPEC §180.5: a pack whose text went into the summary is pinned again
                still = packs_mod.in_window(sess.history, tail=pin_at == "tail")
                lost = [k for k, v in pk.loaded.items() if v == "history" and k not in still]
                if lost:
                    for k in lost:
                        pk.loaded[k] = "replay"
                    fresh = packs_mod.text([k for k, v in pk.loaded.items() if v != "history"], pk.avail)
                    user_msg = packs_mod.place(body, fresh, pin_at)
                    pinned = fresh
                    user_message = {"role": "user", "content": _user_content(user_msg, image)}
        if condensed.get("reason"):
            timings["context"] = {k: condensed.get(k) for k in
                                  ("reason", "condensed", "dropped", "before", "after", "error")
                                  if condensed.get(k) is not None}
        messages = ([{"role": "system", "content": system}] + budget.summary_messages(sess.summary)
                    + list(sess.history) + [user_message])
        st = TurnState(messages=messages, tools=tools, model=model, route=r, ctx=ctx, t0=t0,
                       turn_id=turn_id, user_compact=asked, user_image=image,
                       user_index=len(messages) - 1, timings=timings, binding=binding,
                       attachments_meta=(await asyncio.to_thread(_attachments_meta, files, image)
                                         if (files or image is not None) else []), input_kind=input_kind,
                       client=client,
                       agent=agent, ask_answer=answer, mode=DEEP_RESEARCH_MODE if deep else None,
                       template_kwargs=tkw, steps=step_log, ctx_window=window,
                       ctx_est=budget.estimate(messages, tools), ctx_condensed=condensed,
                       user_pinned=pinned, user_pinned_at=pin_at, reply_quote=quote, reply_ext=quote_ext)
        ctx.may_call = lambda n: _callable(st, n) and _agent_ok(st, n, sess)
        from . import chat_prefs, model_registry, sampling
        st.sampling = sampling.profile_for(chat_prefs.get(model_registry.caller(speaker)[0]), "chat")
        if not (busy_wait or consult or (channel or {}).get("auto_resume")):
            who_, scope_ = model_registry.caller(speaker)
            cards = any((t.get("function") or {}).get("name") == ask_user.NAME for t in tools)
            st.busy_offer_ok = busy_offer.eligible(who_, scope_, cards, model)
            st.busy_person = who_
            st.second_opinion_ok = busy_offer.can_second_opinion(who_, scope_)
        timings["context_window"] = {"tokens": window, "source": wsrc}
        # SPEC §180.8 (P0): the declared tool block, sized, and the surface,
        # for the per-step telemetry kept in `meta.trace` (numbers only)
        timings["tools_offered"] = len(tools or [])
        timings["tools_tokens"] = budget.text_tokens(json.dumps(list(tools or []), ensure_ascii=False))
        timings["surface"] = client + ("/voice" if input_kind == "voice" else "")
        _packs = tool_packs_mode(ctx.principal.user_id if ctx.principal else "")
        if _packs != "off":
            timings["tool_packs"] = _packs
        if pk is not None:
            ctx.packs = pk
            timings["pack_profile"] = pk.profile
            timings["packs"] = pk.loaded        # the same dict: model loads land in it
            livebus.route(ctx, pk.loaded, pk.profile, ctx.agent_name, model,
                          timings.get("tools_tokens"))      # SPEC §221
            timings["use_tool_errors"] = 0
            if pin_at == "tail":
                timings["pack_placement"] = "tail"
        ctx.messages = st.messages
        return await _run_guarded(sess, st, on_delta, on_status)
    except asyncio.CancelledError:
        note_interrupted(st, client=client, sess=sess, binding=binding,
                         text=text, input_kind=input_kind)
        raise


def _turn_preloads(r: Route, text: str, avail: Dict[str, List[str]], attached: bool,
                   long_cmd: bool, profile: str = "chat") -> List[str]:
    """SPEC §180.5: the packs this turn preloads. The router's (rules, words),
    the pack of every prefetched read-only tool (`task_list` → agenda: its
    result is in the turn, its pack must be too), the server packs named in
    the text, files attached (`filing`, `documents`) and «/lavoro» (`research`).
    The pill's profile (P3) has its own table: its triggers are computed here
    (the router's `packs` are the chat's)."""
    if profile == "chat":
        out = list(r.packs)
        out += [pid for pid in packs_mod.preload(text, (), avail) if pid not in packs_mod.PACKS]
    else:
        out = packs_mod.preload(text, r.groups, avail, profile)
    out += [packs_mod.pack_id_of(n, profile) for n, _a in r.prefetch if packs_mod.pack_id_of(n, profile)]
    if attached:
        out += ["filing", "documents"]
    if long_cmd:
        out.append("research")
    return [pid for pid in dict.fromkeys(out) if pid in avail]


def _packs_for_turn(pk: "packs_mod.TurnPacks", sess: Session, r: Route,
                    binding: Optional["history.Binding"], tail: bool = False) -> str:
    """SPEC §180.5: which packs this turn starts with, and the pinned block
    (dispatch) for those whose text is not in the window yet. Sources: the
    text is in the history (`history`), the router asked for it (`router`),
    or the conversation loaded it earlier but its turn left the window or the
    context was rebuilt from the store (`replay`, with the CURRENT text)."""
    cid = binding.conversation_id if binding is not None else None
    if sess.packs_cid != cid:
        sess.packs, sess.packs_cid = {}, cid
    have = packs_mod.in_window(sess.history, tail=tail) if pk.mode == "dispatch" else set()
    for pid in dict.fromkeys(list(r.packs) + list(sess.packs) + sorted(have)):
        if pid not in pk.avail:
            continue
        if pid in have or (pk.mode == "native" and pid in sess.packs):
            src = "history"
        else:
            src = "router" if pid in r.packs else "replay"
        pk.load(pid, src)
    if pk.mode != "dispatch":
        return ""
    return packs_mod.text([pid for pid, src in pk.loaded.items() if src != "history"], pk.avail)


def _callable(st: TurnState, name: str) -> bool:
    """The turn may call `name`: declared now, or (SPEC §180) a tool of a
    pack this profile may load — use_tool resolves to it."""
    if any((t.get("function") or {}).get("name") == name for t in st.tools or []):
        return True
    pk = st.ctx.packs
    return pk is not None and pk.pack_of(name) is not None


def _sync_summary(sess: Session, binding: Optional["history.Binding"]) -> None:
    """The condensed summary that goes with `sess.history` this turn (SPEC
    §34): the stored one when the context was reloaded, or when the session
    still holds turns another device has condensed meanwhile (dropped here);
    the session's own one otherwise; none in a new conversation."""
    if binding is None:
        return                      # not recorded: the session's own summary
    cid = binding.conversation_id
    state = binding.condensed
    if binding.new or binding.as_root:
        sess.summary = ""
    elif binding.reloaded:
        sess.summary = (state or {}).get("summary") or ""
    elif state and any(m.get("_mid") == state.get("upto_id") for m in sess.history):
        sess.history = budget.drop_covered(sess.history, state.get("upto_id"))
        sess.summary = state.get("summary") or ""
    elif sess.summary_cid != cid:
        sess.summary = ""
    sess.summary_cid = cid


def _thought_echo(model: Optional[str], msg: Dict[str, Any]) -> Dict[str, Any]:
    """SPEC §286: an API model that thought and then called a tool wants its thought back WITH the tool result
    (Anthropic: the signed `thinking_blocks`, else a 400 on the next step; DeepSeek: `reasoning_content`).
    Kept on the in-turn assistant message only: never stored in the history (`_compact_turn`), never logged."""
    if not msg.get("tool_calls"):
        return {}
    try:
        from . import model_registry
        m = model_registry.load().models.get(model or "")
    except Exception:  # noqa: BLE001
        return {}
    if m is None or not m.paid:
        return {}
    out: Dict[str, Any] = {}
    if m.vendor == "anthropic" and msg.get("thinking_blocks"):
        out["thinking_blocks"] = msg["thinking_blocks"]
    elif "deepseek" in (m.upstream or m.id).lower() and msg.get("reasoning_content"):
        out["reasoning_content"] = msg["reasoning_content"]
    return out


def _thinks(template_kwargs: Optional[Dict[str, Any]]) -> bool:
    """Reasoning switched on by per-request parameters (SPEC §37.3.2): the
    same model as the plain answer, so `model_deep` no longer tells."""
    if not template_kwargs:
        return False
    if template_kwargs.get("enable_thinking") is False:
        return False
    return "reasoning_effort" in template_kwargs or template_kwargs.get("enable_thinking") is True


def _max_tokens(model: str, tools: Optional[List[dict]], floor: int = 0,
                template_kwargs: Optional[Dict[str, Any]] = None) -> int:
    """`max_tokens` of one LLM step. With tools offered the floor is
    LLM_MAX_TOKENS_TOOLS: tool-call arguments are output too, and a cut
    mid-JSON makes the call unusable (B1). A reasoning step gets the deep
    model's room whichever way reasoning is on: the thinking counts against
    `max_tokens`, and 1024 cut answers mid-sentence (2026-10-28, WhatsApp)."""
    s = settings()
    n = 4000 if (model == s.model_deep or _thinks(template_kwargs)) else s.llm_max_tokens
    # SPEC §286: an API model's thought counts against max_tokens; the reserve and the request agree
    n = max(n, llm.think_room(model, (template_kwargs or {}).get("reasoning_effort")))
    if tools:
        n = max(n, s.llm_max_tokens_tools)
        if any((t.get("function") or {}).get("name") == artifact_tool.NAME for t in tools):
            # an artifact is written as a tool argument: room for a whole page
            n = max(n, artifact_tool.max_tokens())
    return max(int(n), int(floor or 0))


def _reserve(model: str, tools: Optional[List[dict]],
             template_kwargs: Optional[Dict[str, Any]] = None) -> int:
    """Room for the answer (the turn's `max_tokens`, as in `_llm_step`)."""
    return max(1024, _max_tokens(model, tools, template_kwargs=template_kwargs))


async def _condensed_event(on_event, turn_id: str, cid: Optional[str],
                           info: Dict[str, Any]) -> None:
    """The client's divider «Conversazione condensata» (SPEC §34.3)."""
    if on_event is None:
        return
    await on_event({"type": "context_condensed", "turn_id": turn_id, "conversation_id": cid,
                    "dropped_turns": info.get("dropped") or 0, "reason": info.get("reason"),
                    "summary_chars": info.get("summary_chars") or 0})


def _usage_after(sess: Session, system: str, tools: Optional[List[dict]], model: str,
                 window: int, condensed: bool, last_prompt: Any = None) -> Dict[str, Any]:
    """What the NEXT turn starts from: system + tools + summary + history."""
    base = ([{"role": "system", "content": system}] + budget.summary_messages(sess.summary)
            + list(sess.history))
    used = round(budget.estimate(base, tools) * budget.factor(model))
    extra = {"turns": len(budget.turn_groups(sess.history))}
    if last_prompt:
        extra["last_prompt_tokens"] = int(last_prompt)
    return budget.usage(used, window, model, condensed,
                         "provider" if budget.calibrated(model) else "estimate", extra)


async def _manual_condense(p: Principal, sess: Session, binding: Optional["history.Binding"],
                           model: Optional[str], on_status: StatusCb, on_event,
                           turn_id: str, t0: float) -> TurnResult:
    s = settings()
    model = model if _explicit_model_ok(model, p) else (sess.ctx_model or s.model_default)
    window, _src = await budget.window_for(model)
    cid = binding.conversation_id if binding is not None and not binding.new else None
    fixed = sess.ctx_fixed or budget.FIXED_GUESS
    info = await budget.fit(sess, model, fixed, window, force=True, cid=cid, on_status=on_status)
    if info.get("condensed"):
        sess.summary_cid = cid if binding is not None else sess.summary_cid
        await _condensed_event(on_event, turn_id, cid, info)
        n = info.get("dropped") or 0
        text = (f"Conversazione condensata: {n} turn{'o' if n == 1 else 'i'} riassunt"
                f"{'o' if n == 1 else 'i'}, gli ultimi restano com'erano.")
    elif info.get("error"):
        text = "Non sono riuscito a condensare la conversazione adesso: riprova fra poco."
    else:
        text = "Non c'è ancora niente da condensare in questa conversazione."
    base = budget.summary_messages(sess.summary) + list(sess.history)
    used = round((fixed + budget.estimate(base)) * budget.factor(model))
    use = budget.usage(used, window, model, bool(info.get("condensed")),
                        "provider" if budget.calibrated(model) else "estimate",
                        {"turns": len(budget.turn_groups(sess.history))})
    history.save_usage(cid, use)
    timings = {"total": round((time.perf_counter() - t0) * 1000), "model": model,
               "context": {k: info.get(k) for k in ("reason", "condensed", "dropped", "error")
                           if info.get(k) is not None}, "llm": [], "tools": []}
    return TurnResult(sess.id, text, [], timings, conversation_id=cid, context=use)


def _attachments_meta(files: List["attachments.Attachment"],
                      image: Optional["vision.TurnImage"]) -> List[Dict[str, Any]]:
    """What the history keeps of a turn's files: name, type, size, and (attachment
    viewer) a stored copy of the bytes under `att_id` with its sniffed type,
    kind and image size. The meta itself never carries bytes (it is also
    serialised by `suspended.py`)."""
    import base64
    out = []
    for f in files:
        out.append(_stored_meta(f.name, f.data or b"", f.mime))
    if image is not None and not any(f.image is image for f in files):
        try:
            raw = base64.b64decode(image.b64)
        except Exception:  # noqa: BLE001
            raw = b""
        m = _stored_meta(image.source, raw, image.mime)
        if not raw:
            m = {"name": image.source, "mime": image.mime, "size": image.nbytes, "kind": "image"}
        out.append(m)
    return out


def _stored_meta(name: str, raw: bytes, label: str) -> Dict[str, Any]:
    from . import attachment_files as af
    mime = af.sniff(raw, name, label) if raw else (label or "application/octet-stream")
    m: Dict[str, Any] = {"name": name, "mime": mime, "size": len(raw), "kind": af.kind_of_mime(mime)}
    aid = af.new_id()
    if raw and af.put(aid, raw):
        w, h, th = af.dims(raw, mime)
        m.update(att_id=aid, stored=True, width=w, height=h, thumb=th)
    return m


async def resume_turn(sess: Session, action_id: str, ok: bool, result: Any = None,
                      error: Optional[str] = None, on_delta: DeltaCb = None,
                      on_status: StatusCb = None) -> TurnResult:
    st = sess.pending
    if st is None or action_id not in st.awaiting:
        raise ApiError(409, "action.unexpected", "no pending device action with this id")
    st.results[action_id] = {"ok": bool(ok), "result": result, "error": error,
                             "ms": round((time.perf_counter() - st.paused_at) * 1000)}
    missing = [i for i in st.awaiting if i not in st.results]
    if missing:
        suspended.update_results(st)           # SPEC §219: the answers so far survive a restart
        return TurnResult(sess.id, "", [], st.timings, awaiting=missing)
    for cid in st.awaiting:
        res = st.results[cid]
        call = st.awaiting[cid]
        if res["ok"]:
            st.executed[call["name"]] = True
        if call.get("idem_key"):
            _settle_device(call["idem_key"], res)
        if call.get("timer_id"):
            _timer_outcome(st, call, res)
            continue
        if call.get("reruns") is not None:
            await _phone_location_outcome(st, call, res)
            continue
        await st.steps.tool_end(f"s{st.step}-{cid}", call["name"], call.get("args"), res["ok"],
                                res["ms"], toollog.count_results(res["result"]) if res["ok"] else None,
                                res["error"] or "failed")
        st.timings["tools"].append({**toollog.emit(
            st.ctx.turn_id, st.ctx.principal.user_id, call["name"], f"device:{call['name']}",
            call.get("args"), toollog.count_results(res["result"]) if res["ok"] else None,
            res["ms"], res["ok"], res["error"] or "failed"), "device": True})
        # SPEC §39: what the phone returns (notifications, messages, contacts...)
        # is external data, and goes through the same central cap.
        content = (untrusted.wrap_untrusted(f"telefono · {call['name']}",
                                            json.dumps({"ok": True, "result": res["result"]},
                                                       ensure_ascii=False))
                   if res["ok"] else json.dumps({"ok": False, "error": str(res["error"] or "failed")[:500]},
                                                ensure_ascii=False))
        content = untrusted.cap(f"device:{call['name']}", content, DEVICE_RESULT_CHARS)
        st.messages.append({"role": "tool", "tool_call_id": cid, "content": content})
    st.awaiting, st.results = {}, {}
    sess.pending = None
    suspended.discard(suspended.scope_of(st.ctx.principal), st.turn_id,
                      st.binding.conversation_id if st.binding is not None else None)
    # I tempi si accumulano sull'intero turno; il giro sul telefono (esecuzione
    # dell'azione + rete) e' misurato a parte, ed e' l'unica cosa nel totale
    # che non dipende dal server.
    st.timings["device_roundtrip"] = round((time.perf_counter() - st.paused_at) * 1000)
    st.timings["resumed"] = True
    return await _run_guarded(sess, st, on_delta, on_status)


PHONE_WAIT_TEXT = "In attesa della posizione dal telefono…"


async def _phone_location_outcome(st: TurnState, call: Dict[str, Any], res: Dict[str, Any]) -> None:
    """The phone's `current_location` answer (SPEC §40): kept on the TURN
    (`ctx.here`, never the session or the history), then every tool that
    waited for it runs again and its result replaces the placeholder. The
    tool log records that the device tool ran, never the coordinates."""
    here_mod.accept_phone_answer(st.ctx, res["ok"], res.get("result"), res.get("error"))
    st.timings["tools"].append({**toollog.emit(
        st.ctx.turn_id, st.ctx.principal.user_id, call["name"], f"device:{call['name']}",
        {}, None, res["ms"], res["ok"], None if res["ok"] else _error_code(res.get("error"))),
        "device": True})
    for rr in call.get("reruns") or []:
        _cid, name, out, ok, ms, entry = await _exec_tool(st.ctx, {"id": rr["id"], "function": {
            "name": rr["name"], "arguments": json.dumps(rr.get("args") or {})}})
        st.timings["tools"].append(entry)
        for m in st.messages:
            if m.get("role") == "tool" and m.get("tool_call_id") == rr["id"]:
                m["content"] = out
                break


def _error_code(error: Any) -> str:
    """`permission_required[location]: …` -> `permission_required` (no free text in the log)."""
    e = str(error or "failed")
    return (e.split(":", 1)[0].split("[", 1)[0].strip() or "failed")[:40]


def _timer_outcome(st: TurnState, call: Dict[str, Any], res: Dict[str, Any]) -> None:
    """The phone's answer to the `set_timer` a `timer` call asked for (SPEC
    §33): recorded on the timer, and appended to THAT tool result (the model
    never called set_timer itself, so there is no tool message of its own)."""
    timers.device_outcome(call["timer_id"], res["ok"], res.get("result"))
    st.timings["tools"].append({**toollog.emit(
        st.ctx.turn_id, st.ctx.principal.user_id, call["name"], f"device:{call['name']}",
        call.get("args"), None, res["ms"], res["ok"], res["error"] or "failed"), "device": True})
    for m in st.messages:
        if m.get("role") == "tool" and m.get("tool_call_id") == call.get("tool_call_id"):
            m["content"] = (m.get("content") or "") + timers.outcome_text(res["ok"], res["error"],
                                                                         res.get("result"))
            break


# A transient last line for one step (never stored in the history).
LAST_STEP_NOTE = ("[Step limit of this turn reached: call no more tools. Answer now with what "
                  "you have; if something is left to do, say so and ask whether to go on.]")
# SPEC §155: one tool step left before LAST_STEP_NOTE.
NEAR_LAST_STEP_NOTE = ("[One step with tools is left in this turn: use it only for what is "
                       "essential, then you will have to answer with what you have.]")
# SPEC §155: the loop guard stopped a tool; one last step without tools.
LOOP_WRAPUP_NOTE = ("[{tool} was stopped: the last calls repeated earlier ones without anything "
                    "new. Call no more tools. Answer now with what you found so far, say what "
                    "you could not check, and offer to go on if something is left.]")
# Appended only when the person has an API model: «Secondo parere» is a button that exists for them.
LOOP_HELP_HINT = (" [If you could not work out how to do it, say so plainly and suggest the person asks "
                  "«Secondo parere» from an API model.]")
LOOP_SKIPPED = "Not executed: this call repeats earlier ones; the tool is stopped for this turn."
LENGTH_RETRY_NOTE = ("[The previous step ran out of room reasoning without answering: reason "
                     "briefly and answer.]")
# The last step's answer still held a tool call (not executable any more).
STOPPED_TEXT = ("Mi sono fermato prima di usare {tools}: ho raggiunto il limite di passaggi di "
                "questo turno. Scrivimi «continua» e proseguo.")


async def _llm_step(st: TurnState, tools: Optional[List[dict]], on_delta: DeltaCb) -> Dict[str, Any]:
    max_tokens = _max_tokens(st.model, tools, st.max_tokens_floor, st.template_kwargs)
    rid = f"r{st.step}"
    note = st.step_note
    sent = _for_llm(st.messages) + ([{"role": "user", "content": note}] if note else [])
    if on_delta is None:
        res = await llm.chat(sent, tools, st.model, max_tokens, template_kwargs=st.template_kwargs)
        thought = res["message"].get("reasoning_content") or res["message"].get("reasoning")
        if isinstance(thought, str) and thought.strip():
            await st.steps.reasoning(rid, res["ms"], thought)
        return {"message": res["message"], "ms": res["ms"], "usage": res["usage"],
                "first_token_ms": None, "llama_timings": res.get("timings"),
                "finish_reason": res.get("finish_reason"), "max_tokens": max_tokens}
    final: Dict[str, Any] = {}
    thought: List[str] = []
    t_think: Optional[float] = None
    thinking = False

    async def _thought_done() -> None:
        nonlocal thinking
        if thinking:
            thinking = False
            await st.steps.reasoning_flush(rid)
            await st.steps.reasoning(rid, (time.perf_counter() - t_think) * 1000, "".join(thought))

    async for ev in llm.chat_stream(sent, tools, st.model, max_tokens,
                                    template_kwargs=st.template_kwargs):
        if "reasoning" in ev:
            if t_think is None:
                t_think, thinking = time.perf_counter(), True
                await st.steps.reasoning(rid, None, running=True)
            thought.append(ev["reasoning"])
            # SPEC §37.2: the thought streams into the «Ragionamento» block
            await st.steps.reasoning_delta(rid, ev["reasoning"])
        elif "delta" in ev:
            await _thought_done()
            await on_delta(ev["delta"])
        else:
            await _thought_done()
            final = ev
    return {"message": final.get("final") or {}, "ms": final.get("ms"),
            "usage": final.get("usage") or {}, "first_token_ms": final.get("first_token_ms"),
            "llama_timings": None, "finish_reason": final.get("finish_reason"),
            "max_tokens": max_tokens}


def _parse_args(call: dict) -> tuple:
    """(args, error) of a tool call. `error` is set when the arguments are not
    a JSON object (typically cut by max_tokens): the tool must NOT run with
    `{}` in their place (B1), the model gets the error and retries."""
    raw = (call.get("function") or {}).get("arguments")
    if isinstance(raw, dict):
        return raw, None
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}, None
    try:
        a = json.loads(raw)
    except (ValueError, TypeError):
        return {}, "not_json"
    if a is None:
        return {}, None
    if not isinstance(a, dict):
        return {}, "not_object"
    return a, None


def _args_error_text(name: str, why: str, truncated: bool) -> str:
    """Tool result for a call whose arguments are unusable: structured, so the
    model can tell it apart from a tool failure and call again."""
    hint = ("The reply was cut by the token limit: call again with complete, shorter "
            "arguments." if truncated else
            "Call again with a valid JSON object as arguments.")
    return json.dumps({"ok": False, "error": "invalid_arguments", "tool": name,
                       "detail": ("arguments are not valid JSON" if why == "not_json"
                                  else "arguments must be a JSON object"),
                       "truncated": bool(truncated), "executed": False,
                       "message": f"{name}: invalid arguments, tool NOT run. {hint}"},
                      ensure_ascii=False)


async def _reject_args(ctx: ToolContext, call: dict, why: str, truncated: bool = False) -> tuple:
    name = (call.get("function") or {}).get("name", "")
    log.warning("strumento %s non eseguito: argomenti non validi (%s%s)", name, why,
                ", risposta troncata" if truncated else "")
    entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "invalid_args", None, None, 0,
                         False, "args.truncated" if truncated else "args.invalid")
    return call.get("id") or "", name, _args_error_text(name, why, truncated), False, 0, entry


def _tool_output(tool: Any, name: str, out: Any, ok: bool) -> str:
    """SPEC §39: what of a tool result goes back to the model. A tool that
    declares `untrusted` gets its successful result wrapped as external data;
    every result (errors included) is capped centrally (`TOOL_OUTPUT_MAX_CHARS`,
    per-tool override), with a truncation notice outside the data block."""
    out = out if isinstance(out, str) else ("" if out is None else str(out))
    label = getattr(tool, "untrusted", "") if tool is not None else ""
    if ok and label and out.strip():
        out = untrusted.wrap_untrusted(label, out)
    return untrusted.cap(name, out, getattr(tool, "max_chars", None) if tool is not None else None)


async def _use_tool(ctx: ToolContext, call: dict, args: Dict[str, Any]) -> tuple:
    """SPEC §180.5: `use_tool(name, args)` → the inner pack tool, validated
    against its schema, then run through `_exec_tool` as if native (same
    handler, policy, log line and step, under the INNER name, `via`). A tool
    of a pack not loaded yet loads it: its text follows the result."""
    pk: packs_mod.TurnPacks = ctx.packs
    inner, iargs, err = pk.resolve(args)
    if err:
        pk.errors += 1
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, inner or packs_mod.USE, "use_tool",
                             args, None, 0, False, "use_tool.invalid")
        entry["via"] = packs_mod.USE
        return call.get("id") or "", inner or packs_mod.USE, err, False, 0, entry
    if not spaces_mod.tool_allowed(ctx.principal, inner):
        return await _refuse(ctx, {"id": call.get("id"), "function": {"name": inner}})
    pid = pk.pack_of(inner)
    loaded_now = pid is not None and pk.load(pid, "model")
    cid, name, out, ok, ms, entry = await _exec_tool(ctx, {"id": call.get("id") or "", "function": {
        "name": inner, "arguments": json.dumps(iargs, ensure_ascii=False)}})
    entry["via"] = packs_mod.USE
    if loaded_now and pk.mode == "dispatch":
        out = f"{out}\n\n{packs_mod.text([pid], pk.avail)}"
    return cid, name, out, ok, ms, entry


def _idem_scope(turn_id: str, text: str, channel: Optional[dict], consult: bool) -> str:
    """The scope of a turn's idempotency keys (SPEC §218.2): what its re-send shares with it.
    A caller that knows (`channel["idem_scope"]`: a long job's step, a consult under a stable
    parent) says so; a client's turn id is joined to a hash of its text (client ids are not all
    globally unique, e.g. the voice session's counter), so an edited message is a new one;
    REST / WhatsApp have none: "" = a bucketed text hash, built by the key."""
    given = str((channel or {}).get("idem_scope") or "")
    if given:
        return given
    if consult or not turn_id:
        return ""
    return f"{turn_id}:{idempotency.text_hash(text)}"


def _settle_device(key: str, res: Dict[str, Any]) -> None:
    """The phone answered an action sent under `key` (SPEC §218.5): done, or
    failed (the phone said it did not do it) so the call may be retried."""
    try:
        idempotency.settle(key, idempotency.DONE if res["ok"] else idempotency.FAILED,
                           "" if res["ok"] else _error_code(res.get("error")))
    except Exception:  # noqa: BLE001
        log.exception("idempotency: device claim not settled")


async def _device_guard(st: TurnState, sess: Session, device: List[dict]) -> List[dict]:
    """SPEC §218.5: claim the key of every guarded phone action before it is
    sent. One already done, unknown (the server restarted while it was out) or
    running is answered to the model instead of being sent to the phone again."""
    send: List[dict] = []
    for c in device:
        name = c["function"]["name"]
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except ValueError:
            args = {}
        plan = idempotency.device_plan(st.ctx, name, args if isinstance(args, dict) else {},
                                       (sess.device_tools.get(name) or {}).get("risk", "low"))
        if not plan.key:
            send.append(c)
            continue
        got = await idempotency.acquire(plan.key, name, plan.lease_s, plan.alt)
        if got.action == "run":
            st.device_keys[c["id"]] = plan.key
            send.append(c)
            continue
        text = idempotency.text_for(got, name, device=True)
        sid = f"s{st.step}-{c['id']}"
        await st.steps.tool_start(sid, name, args)
        await st.steps.tool_end(sid, name, args, got.action == "replay", 0, None,
                                None if got.action == "replay" else "idempotency." + got.action)
        st.timings["tools"].append({**toollog.emit(
            st.ctx.turn_id, st.ctx.principal.user_id, name, "idempotency", args, None, 0,
            got.action == "replay", None if got.action == "replay" else "idempotency." + got.action),
            "device": True, "idempotency": got.action})
        st.messages.append({"role": "tool", "tool_call_id": c["id"], "content": text})
        if got.action == "replay":
            st.executed[name] = True
    return send


def _prepared_card(ctx: ToolContext, card_before: Any) -> bool:
    """THIS call prepared an email composer card (SPEC §263): not an effect."""
    return ctx.mail_card is not card_before and ctx.mail_card is not None


def _settle_idempotency(key: str, ctx: ToolContext, confirm_before: Any, outcome: str,
                        err: Optional[str], tool_name: str = "", card_before: Any = None) -> None:
    """Close the claim of `_exec_tool` (SPEC §218). A call that only prepared a
    confirmation card (`ctx.confirm` set by it) or is waiting for the phone is
    not an effect: its claim is dropped. Never raises into the turn."""
    try:
        # a draft: THIS call set the confirmation card (`ctx.confirm` is shared by the parallel
        # calls of a step, so only the card that names this tool counts)
        drafted = (ctx.confirm is not confirm_before and ctx.confirm is not None
                   and ctx.confirm.get("tool") in ("", None, tool_name)) or _prepared_card(ctx, card_before)
        if not outcome or drafted:
            idempotency.release(key)
        else:
            idempotency.settle(key, outcome, err or "")
    except Exception:  # noqa: BLE001 — the store must not make a tool fail
        log.exception("idempotency: claim not settled")


async def _exec_tool(ctx: ToolContext, call: dict) -> tuple:
    fn = call.get("function") or {}
    name = fn.get("name", "")
    t0 = time.perf_counter()
    tool = ctx.extra_tools.get(name) or REGISTRY.get(name)
    args, why = _parse_args(call)
    if why:
        return await _reject_args(ctx, call, why)
    if ctx.packs is not None:
        if name == packs_mod.USE:
            return await _use_tool(ctx, call, args)
        pid = ctx.packs.pack_of(name)
        if pid is not None:
            ctx.packs.load(pid, "model")    # a pack tool called by name (native arm)
    if eval_policy.active(ctx.channel) and not eval_policy.allowed(name, ctx.channel, tool):
        # SPEC §162: refused before the handler, so no write, send, approval or job starts
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "eval-denied", args,
                             None, 0, False, "eval.denied")
        return call.get("id") or "", name, eval_policy.DENIED.format(name=name), False, 0, entry
    # SPEC §218: the key of an effectful call is claimed BEFORE the handler runs (and before
    # any await, so parallel calls of a step are ordered deterministically). A repeat of a
    # call that already happened is answered, never executed.
    plan = idempotency.Plan() if tool is None else idempotency.plan_for(ctx, tool, name, args)
    if plan.key:
        got = await idempotency.acquire(plan.key, name, plan.lease_s, plan.alt)
        if got.action != "run":
            entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "idempotency", args,
                                 None, 0, got.action == "replay", None if got.action == "replay" else
                                 "idempotency." + got.action)
            entry["idempotency"] = got.action
            return (call.get("id") or "", name, idempotency.text_for(got, name), got.action == "replay",
                    0, entry)
    confirm_before = ctx.confirm
    card_before = ctx.mail_card
    rep, token = open_report(call.get("id") or "")
    if getattr(ctx, "progress_cb", None) is not None and call.get("id"):
        _cb, _cid = ctx.progress_cb, call["id"]

        async def _progress(display, _cb=_cb, _cid=_cid):
            await _cb(_cid, display)
        rep["_progress"] = _progress
    err = None
    outcome = idempotency.DONE
    if tool is None:
        out, ok, err = f"Strumento sconosciuto: {name}", False, "tool.unknown"
    else:
        timeout = (ctx.channel or {}).get("tool_timeout_s") or tool.timeout_s or settings().tool_timeout_s
        sp_ = ctx.principal.space
        sp_token = broker_mod.SPACE.set({"id": sp_.id, "role": sp_.role} if sp_ is not None else None)
        try:
            out, ok = await asyncio.wait_for(tool.handler(ctx, args), timeout=timeout), True
        except here_mod.WaitingForPhone:
            # SPEC §40: the tool needs the phone's position. The orchestrator
            # asks the phone (`_device_requests`) and runs this call again
            # when the answer arrives (`_phone_location_outcome`).
            ctx.here.setdefault("reruns", []).append(
                {"id": call.get("id") or "", "name": name, "args": args})
            out, ok = PHONE_WAIT_TEXT, True
            rep["source"] = "device:" + here_mod.DEVICE_TOOL
            outcome = ""                  # not an effect yet: the call runs again with the phone's answer
        except asyncio.TimeoutError:
            out, ok, err = f"{name}: tempo scaduto ({timeout:.0f} s).", False, "timeout"
            outcome = idempotency.UNKNOWN     # the request may have landed
        except ApiError as e:
            out, ok, err = f"{name}: errore ({e.code}: {e.message}).", False, e.code
            outcome = idempotency.FAILED if e.status_code < 500 else idempotency.UNKNOWN
        except Exception as e:  # noqa: BLE001 — lo strumento non deve far cadere il turno
            log.exception("strumento %s fallito", name)
            out, ok, err = f"{name}: errore ({type(e).__name__}).", False, type(e).__name__
            outcome = idempotency.UNKNOWN
        finally:
            close_report(token)
            broker_mod.SPACE.reset(sp_token)
    raw_out = out
    plain_refusal = ok and idempotency.refused(raw_out)       # SPEC §235: for the undo log only
    out = _tool_output(tool, name, out, ok)
    ms = round((time.perf_counter() - t0) * 1000)
    # Errore "morbido": lo strumento ha risposto al modello, ma la fonte ha
    # fallito (HA in 500, URL bloccato...). Nel log conta come fallimento.
    did = bool(plan.key) and tool is not None and (
        tool.idem_ok(raw_out) if tool.idem_ok is not None else not idempotency.refused(raw_out))
    if ok and rep.get("err"):
        ok, err = False, rep["err"]
        # a soft error that reads as a refusal («not linked») did nothing; one that does not
        # (a mail sent but not copied to «Sent») does not say whether the effect happened:
        # never twice, so unknown, not failed
        outcome = idempotency.UNKNOWN if did else idempotency.FAILED
    elif ok and plan.key and not did:
        outcome = idempotency.FAILED          # a plain-text refusal: it was NOT done, may be retried
    elif not ok and rep.get("err"):
        err = f"{err}/{rep['err']}"
    if plan.key:
        _settle_idempotency(plan.key, ctx, confirm_before, outcome, err, name, card_before)
    if tool is not None and outcome and undo_log.enabled() and not rep.get("no_undo"):
        # SPEC §235 (undo log P0): one counts-only row per effectful call; a draft is not an effect
        if not ((ctx.confirm is not confirm_before and ctx.confirm is not None
                 and ctx.confirm.get("tool") in ("", None, name)) or _prepared_card(ctx, card_before)):
            undo_log.record(ctx, name, args, undo_log.status_for(outcome, plain_refusal and not rep.get("err")),
                            tool, plan.key)
    entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name,
                         rep.get("source") or (tool.source if tool else "") or name,
                         args, rep.get("results"), ms, ok, err)
    if rep.get("detail"):
        entry["detail"] = rep["detail"]         # SPEC §153.2: «parte 2/3» on the step
    if rep.get("display"):
        entry["display"] = rep["display"]       # SPEC «turn timeline»: a progress_list
    return call.get("id") or "", name, out, ok, ms, entry


async def _run_guarded(sess: Session, st: TurnState, on_delta: DeltaCb, on_status: StatusCb) -> TurnResult:
    """SPEC §16.8: an interrupted turn (barge-in, app closed, socket dropped)
    still records the request — the user message plus a short note — so the
    next turn knows it was never executed. The cancel goes back up unchanged.
    Other exceptions (e.g. llm.timeout, llm.unreachable) also record the user
    message so the turn is not lost (2026-10-25, A1)."""
    try:
        return await _run(sess, st, on_delta, on_status)
    except asyncio.CancelledError:
        note_interrupted(st)
        raise
    except Exception as exc:
        note_failed(st, exc)
        raise


# SPEC §217: what the person reads when a deploy cut a chat/API turn
RESTART_NOTE = "Interrotto dal riavvio del server: la richiesta non è stata completata, riprova."


def note_interrupted(st: Optional[TurnState], client: str = "",
                     sess: Optional[Session] = None,
                     binding: Optional["history.Binding"] = None,
                     text: str = "", input_kind: str = "text") -> None:
    """SPEC §16.8.2: record a cancelled turn of a NON-background client
    (barge-in, app closed, explicit cancel) in the history AND in the
    session's own context: the request with the tool results it already got,
    closed by a note — a daily conversation does not inherit earlier turns,
    so without the in-memory copy the next turn of the same session (a
    barge-in repeat) would not know the request was left undone.
    `st` is None when the cancel landed before the turn state existed
    (prefetch, condensation): nothing was executed then, and the note is
    built from the raw request. Background clients (chat, api) intentionally
    discard their cancelled turns (outbox, §16.8.1): no note.
    SPEC §217: while the process is shutting down (`lifecycle.draining`) a
    background client's turn IS recorded, with a restart note: the person sees
    «interrotto dal riavvio, riprova» instead of silence, and the re-sent
    message finds its user message again (same `turn_id`, no second bubble).
    Idempotent, never raises into the turn."""
    try:
        restart = lifecycle.draining()
        if st is not None:
            if st.recorded or st.binding is None:
                return
            restarted = restart and st.client in BACKGROUND_CLIENTS
            if st.client in BACKGROUND_CLIENTS and not restarted:
                return
            st.recorded = True          # tried: never twice
            done = sorted(st.executed)
            if restarted:
                lifecycle.bump("interrupted_turns")
                note = (f"{RESTART_NOTE} Eseguite prima dell'interruzione: {', '.join(done)}."
                        if done else RESTART_NOTE)
            else:
                note = (f"Turno interrotto: eseguite {', '.join(done)}; la risposta non è arrivata."
                        if done else
                        "Turno interrotto prima di rispondere: la richiesta non è stata eseguita.")
            binding, text, input_kind = st.binding, st.user_compact, st.input_kind
            sess = st.ctx.session
            turn = _close_dangling(_compact_turn(st, note))
            turn_id = st.turn_id if restarted else ""
        else:
            restarted = restart and client in BACKGROUND_CLIENTS
            if (client in BACKGROUND_CLIENTS and not restarted) or binding is None or sess is None:
                return
            if not (text or "").strip():
                return
            if restarted:
                lifecycle.bump("interrupted_turns")
            note = RESTART_NOTE if restarted else \
                "Turno interrotto prima di rispondere: la richiesta non è stata eseguita."
            turn_id = ""
            turn = [{"role": "user", "content": _user_content(text, None)},
                    {"role": "assistant", "content": note}]
        rec = history.record_interrupted(binding, sess, reply_quote.stored_text(text, st.reply_ext if st else None),
                                         input_kind, note, turn_id=turn_id,
                                         attachments=(st.attachments_meta if st is not None and turn_id else None),
                                         reply_to=(reply_quote.snapshot(st.reply_quote) or reply_quote.snapshot(st.reply_ext)) if st else None)
        if rec:
            # stored ids (SPEC §34): where a later condensation's summary ends
            turn[0]["_mid"], turn[-1]["_mid"] = rec["user_id"], rec["note_id"]
        sess.history += turn
    except Exception:  # noqa: BLE001
        log.exception("turno %s: nota di interruzione fallita", getattr(st, "turn_id", ""))


def note_failed(st: TurnState, exc: Exception) -> None:
    """2026-10-25 (A1): an LLM error or other exception during a turn records
    the user message (with turn_id) in the history, plus a note with the error.
    Unlike note_interrupted, this records for ALL clients (chat, api, etc.),
    because the user's message must never be lost. Idempotent, never raises."""
    try:
        if st.recorded or st.binding is None:
            return
        st.recorded = True
        if isinstance(exc, ApiError):
            error_code = exc.code
            if error_code in ("llm.model_unavailable", "models.no_private_endpoint"):
                note_text = exc.message                      # already short, localized, no provider text
            elif error_code in ("llm.timeout", "llm.busy", "llm.busy_offer", "llm.unreachable"):
                note_text = "Il modello è occupato e non ha risposto in tempo: la richiesta non è stata eseguita. Riprova tra poco."
            else:
                note_text = "Errore durante la risposta: la richiesta non è stata completata. Riprova."
        else:
            note_text = "Errore durante la risposta: la richiesta non è stata completata. Riprova."
        done = sorted(st.executed)
        if done:
            note_text = f"Turno fallito: eseguite {', '.join(done)}; {note_text}"
        binding, text, input_kind = st.binding, st.user_compact, st.input_kind
        sess = st.ctx.session
        turn = _close_dangling(_compact_turn(st, note_text))
        error_str = f"{getattr(exc, 'code', '')}: {str(exc)[:100]}" if isinstance(exc, ApiError) else str(type(exc).__name__)
        rec = history.record_interrupted(binding, sess, reply_quote.stored_text(text, st.reply_ext), input_kind,
                                        note_text, attachments=st.attachments_meta, turn_id=st.turn_id,
                                        error=error_str,
                                        reply_to=reply_quote.snapshot(st.reply_quote) or reply_quote.snapshot(st.reply_ext))
        if rec:
            turn[0]["_mid"], turn[-1]["_mid"] = rec["user_id"], rec["note_id"]
        sess.history += turn
    except Exception:  # noqa: BLE001
        log.exception("turno %s: nota di errore fallita", st.turn_id)


def _close_dangling(turn: List[dict]) -> List[dict]:
    """SPEC §16.8.2: an interrupted turn may hold tool calls whose result
    never arrived (the phone action was still pending). The provider wants a
    tool message for every tool_call, so each unanswered call is closed with
    an explicit «not executed» result — the next turn sees the call and its
    fate, not a broken sequence."""
    out: List[dict] = []
    for i, m in enumerate(turn):
        out.append(m)
        if m.get("role") == "assistant" and m.get("tool_calls"):
            answered = set()
            j = i + 1
            while j < len(turn) and turn[j].get("role") == "tool":
                answered.add(str(turn[j].get("tool_call_id")))
                j += 1
            for tc in m["tool_calls"]:
                if str(tc.get("id")) not in answered:
                    out.append({"role": "tool", "tool_call_id": tc.get("id"),
                                "content": "Not run: the turn was interrupted."})
    return out


TRUNCATED_NOTE = ("Answer now, briefly and without tools, with what you already have: "
                  "summarise the tool results above and say what is missing.")


def _truncated_text(st: TurnState) -> str:
    """What the person reads when even the summary step gave nothing: the
    real reason and the tools that ran (2026-10-25), never a bare «Scusa»."""
    lines = [f"- {t.get('name') or t.get('tool') or '?'}: {'ok' if t.get('ok') else 'errore'}"
             for t in st.timings.get("tools") or []]
    tail = ("\n\nRisultati raccolti:\n" + "\n".join(lines)) if lines else ""
    return ("Non sono riuscito a formulare una risposta: il modello ha esaurito lo spazio a "
            "disposizione mentre ragionava." + tail)


async def _summary_step(st: TurnState, on_delta: DeltaCb) -> str:
    """2026-10-25: a step cut by max_tokens with no text and no call, when the
    one extra step of B1 is used up (or it was the last step): one more call
    on the default model, WITHOUT tools and with a small budget, that sums up
    the tool results. On 2026-10-24 eri-high reasoned until max_tokens twice
    and the turn ended with «non sono riuscito a formulare una risposta»."""
    s = settings()
    try:
        budget_tokens = max(200, int(os.getenv("TRUNCATED_SUMMARY_TOKENS", "1500")))
    except ValueError:
        budget_tokens = 1500
    messages = _for_llm(st.messages) + [{"role": "user", "content": TRUNCATED_NOTE}]
    try:
        res = await llm.chat(messages, None, s.model_default, budget_tokens, timeout=60)
        content = thinking.strip_think(str((res.get("message") or {}).get("content") or "")).strip()
    except ApiError as e:
        log.warning("llm: passo di riepilogo dopo il troncamento non riuscito (%s)", e.code)
        content = ""
    st.timings["summary_step"] = "ok" if content else "failed"
    if not content:
        return _truncated_text(st)
    if on_delta:
        await on_delta(content)
    return content


async def _context_retry(st: TurnState, e: ApiError) -> bool:
    """SPEC §142: the server refused a step as larger than its context. Once
    per turn: learn the real size from the error (calibration for the next
    turns' budget), then make the prompt smaller — this turn's tool results
    and images cut, else the earlier turns condensed now — and say whether
    the step may run again. A full shared KV cache (another slot) with
    nothing to cut gets one retry after a pause. Never the same request twice."""
    if st.context_retried:
        return False
    st.context_retried = True
    real = budget.exceeded_tokens(e.message)
    if real:
        budget.calibrate(st.model, budget.estimate(st.messages, st.tools), real)
    shrunk = budget.shrink_turn(st.messages, st.user_index)
    condensed = False if shrunk else await _condense_now(st)
    st.timings["context_retry"] = {"real_tokens": real or None, "shrunk": shrunk, "condensed": condensed}
    if not (shrunk or condensed):
        if not budget.is_kv_full(e.message):
            log.warning("llm: contesto superato al passo %d (modello %s), niente da ridurre", st.step, st.model)
            return False
        await asyncio.sleep(CONTEXT_KV_WAIT_S)
    log.warning("llm: contesto superato al passo %d (modello %s, %s token reali): riprovo %s", st.step,
                st.model, real or "?", "ridotto" if shrunk or condensed else "dopo una pausa")
    return True


async def _condense_now(st: TurnState) -> bool:
    """The earlier turns of this session condensed in the turn (forced), the
    prompt rebuilt around this turn's messages. False when there is nothing
    to condense or the condensation failed."""
    sess = st.ctx.session
    if sess is None or not sess.history or not st.ctx_window:
        return False
    cid = st.binding.conversation_id if st.binding is not None else None
    try:
        info = await budget.fit(sess, st.model, sess.ctx_fixed or budget.FIXED_GUESS, st.ctx_window,
                                force=True, cid=cid)
    except Exception:  # noqa: BLE001 - the turn reports the context error instead
        log.exception("llm: condensazione dopo il contesto superato")
        return False
    if not info.get("condensed"):
        return False
    tail = st.messages[st.user_index:]
    st.messages[:] = ([st.messages[0]] + budget.summary_messages(sess.summary) + list(sess.history) + tail)
    st.user_index = len(st.messages) - len(tail)
    st.ctx_condensed = info
    return True


CONTEXT_KV_WAIT_S = 3.0


async def _run(sess: Session, st: TurnState, on_delta: DeltaCb, on_status: StatusCb) -> TurnResult:
    s = settings()
    text = ""
    try:
        while True:
            # SPEC §109: a long job's subtask brings its own step budget
            max_steps = int((st.ctx.channel or {}).get("max_steps") or s.max_steps)
            last = st.step >= max_steps or st.loop_wrapup is not None
            st.step += 1
            # The last step offers no tools: say so, or the model still writes
            # a call — as text, since nothing can parse it (2026-10-14).
            # SPEC §155: one step before, a warning to keep what is essential.
            st.step_note = (LOOP_WRAPUP_NOTE.format(tool=st.loop_wrapup.rsplit("__", 1)[-1])
                            + (LOOP_HELP_HINT if st.second_opinion_ok else "")
                            if st.loop_wrapup else
                            LAST_STEP_NOTE if last and st.step > 1 else
                            LENGTH_RETRY_NOTE if st.length_retried and not st.length_retry_done
                            else NEAR_LAST_STEP_NOTE if max_steps >= 3 and st.step == max_steps
                            else None)
            if st.step_note == LENGTH_RETRY_NOTE:
                st.length_retry_done = True
            streamed = [0]

            async def step_delta(d: str, _n: List[int] = streamed) -> None:
                _n[0] += 1
                await on_delta(d)

            offer_tok = llm.BUSY_OFFER.set(st.busy_offer_ok and st.step == 1)
            samp_tok = llm.SAMPLING.set(st.sampling or None)
            try:
                info = await _llm_step(st, None if last else st.tools,
                                       step_delta if on_delta is not None else None)
            except ApiError as e:
                if e.code == "llm.busy_offer" and not streamed[0]:
                    # local lane full for LLM_BUSY_OFFER_S: the card is the answer
                    text, st.ctx.ask = busy_offer.text(), busy_offer.card(st.busy_person)
                    st.timings["busy_offer"] = True
                    if on_delta is not None:
                        await on_delta(text)
                    break
                if e.code != "llm.context":
                    raise
                # text already shown cannot be taken back: no retry then
                if streamed[0] or not await _context_retry(st, e):
                    raise ApiError(502, "llm.context", budget.CONTEXT_FULL_TEXT) from e
                st.step -= 1        # the same step again, smaller: not one more of the budget
                continue
            finally:
                llm.BUSY_OFFER.reset(offer_tok)
                llm.SAMPLING.reset(samp_tok)
            msg = info["message"]
            u = info.get("usage") or {}
            entry = {"step": st.step, "ms": info["ms"],
                     # impronte del prefisso: se cambiano fra turni, la cache
                     # del prompt non puo' funzionare (diagnosi di cached_tokens)
                     "prefix_fp": _fingerprint(st),
                     "prompt_tokens": u.get("prompt_tokens"),
                     "completion_tokens": u.get("completion_tokens")}
            if info.get("first_token_ms") is not None:
                entry["first_token_ms"] = info["first_token_ms"]
            if info.get("finish_reason"):
                entry["finish_reason"] = info["finish_reason"]
            cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
            if cached is not None:
                entry["cached_tokens"] = cached
            from . import paid_models as _pm            # SPEC §373: what a paid call wrote to the cache
            cw = _pm.split_usage(u)["cache_write"]
            if cw:
                entry["cache_write_tokens"] = cw
            st.timings["llm"].append(entry)
            livebus.cache(st.ctx, entry, (st.model, st.template_kwargs))   # SPEC §221
            if st.step == 1 and st.ctx_est:
                budget.calibrate(st.model, st.ctx_est, u.get("prompt_tokens"))
            calls = [c for c in (msg.get("tool_calls") or []) if (c.get("function") or {}).get("name")]
            content = (msg.get("content") or "").strip()
            truncated = info.get("finish_reason") == "length"
            if truncated:
                # B1: cut by max_tokens. The next step gets more room; a call
                # whose arguments were cut is answered with an error below.
                entry["finish_reason"] = "length"
                st.timings["truncated"] = st.timings.get("truncated", 0) + 1
                cur = int(info.get("max_tokens") or s.llm_max_tokens)
                st.max_tokens_floor = min(max(cur * 2, st.max_tokens_floor),
                                          max(cur, s.llm_max_tokens_retry_cap))
                log.warning("llm: passo %d troncato da max_tokens=%s (modello %s, %d chiamate)",
                            st.step, cur, st.model, len(calls))
            if not calls and toolcall_text.has_markup(content):
                # A call written as text: run it like a parsed one when the
                # step offered that tool, never show the markup (2026-10-14).
                content, recovered, leaked = toolcall_text.extract(
                    content, [] if last else (st.tools or []))
                st.timings.setdefault("text_tool_calls", []).extend(leaked)
                log.warning("llm: passo %d, chiamata scritta come testo (%s): %s", st.step,
                            ",".join(leaked) or "?", "eseguita" if recovered else "scartata")
                if recovered and not truncated:
                    calls = recovered
                    msg = {**msg, "tool_calls": calls}
                elif last and leaked:
                    names = ", ".join(n.rsplit("__", 1)[-1] for n in leaked)
                    content = "\n\n".join(x for x in (content, STOPPED_TEXT.format(tools=names)) if x)
            if calls:       # SPEC §180.8: which tools this step asked for (names only)
                entry["tools"] = [str((c.get("function") or {}).get("name") or "")[:80] for c in calls][:8]
            if truncated and not calls and not content and not last and not st.length_retried:
                # B1 bis: the whole budget went into reasoning and nothing was
                # said. Before, the turn ended with «non sono riuscito a
                # formulare una risposta»; one more step, with room, instead.
                st.length_retried = True
                st.max_tokens_floor = max(st.max_tokens_floor, cur * 2, s.llm_max_tokens_retry_cap)
                st.timings["length_retry"] = st.max_tokens_floor
                continue
            if truncated and not calls and not content:
                # 2026-10-25: the extra step of B1 is not available (last step,
                # or already used): a summary without tools, else the reason.
                text = await _summary_step(st, on_delta)
                break
            if not calls or last:
                text = content
                break
            for c in calls:
                if not c.get("id"):
                    c["id"] = "call_" + uuid.uuid4().hex[:12]
            bad: Dict[str, str] = {}
            for c in calls:
                _a, why = _parse_args(c)
                if why:
                    bad[c["id"]] = why
                    # the provider re-parses the history's arguments: never
                    # send the broken string back (llama.cpp answers 500)
                    c["function"]["arguments"] = "{}"
            st.messages.append({"role": "assistant", "content": content, "tool_calls": calls,
                                **_thought_echo(st.model, msg)})
            await st.steps.text(f"t{st.step}", content)
            # A phone action outside the agent's allowlist goes with the server
            # calls, where it is refused (SPEC §17.3).
            # A phone action with unusable arguments is answered with the
            # error here, never sent to the phone with `{}` (B1).
            # A server-only phone tool (SPEC §40: current_location) is never
            # offered: a call the model invents anyway is refused, never sent.
            server = [c for c in calls if c["function"]["name"] not in sess.device_tools
                      or c["function"]["name"] in here_mod.SERVER_ONLY_DEVICE_TOOLS
                      or not _agent_ok(st, c["function"]["name"], sess) or c["id"] in bad]
            device = [c for c in calls if c["function"]["name"] in sess.device_tools
                      and c["function"]["name"] not in here_mod.SERVER_ONLY_DEVICE_TOOLS
                      and _agent_ok(st, c["function"]["name"], sess) and c["id"] not in bad]
            if server and on_status:
                await on_status(STATUS_TEXT.get(_shown(server[0])[0], "Un attimo…"))
            # Si eseguono SOLO gli strumenti offerti in questo turno: un modello
            # che "inventa" una chiamata a uno strumento fuori dal profilo
            # (es. home_control per il segretario) riceve un rifiuto, non
            # un'esecuzione. REGISTRY contiene tutto, il profilo no.
            offered = {(t.get("function") or {}).get("name") for t in st.tools}
            # SPEC §23: a tool flagged as looping is not run again. SPEC §155:
            # one last step without tools answers with what was found; the
            # guard's message only when that step says nothing (after the loop).
            looping = next((c["function"]["name"] for c in calls
                            if st.guard.blocked(c["function"]["name"])), None)
            if looping:
                for c in calls:
                    st.messages.append({"role": "tool", "tool_call_id": c["id"],
                                        "content": LOOP_SKIPPED})
                st.timings["loop_stopped"] = looping
                st.loop_wrapup = looping
                continue
            # SPEC §180.5: a use_tool call is shown and logged as its inner tool
            shown = {c["id"]: _shown(c) for c in calls}
            args_of = {cid_: a for cid_, (_n, a) in shown.items()}
            relays_before = len(st.ctx.relays)
            st.ctx.progress_cb = lambda cid_, d_, _st=st: _st.steps.tool_progress(f"s{_st.step}-{cid_}", d_)
            for c in server:
                await st.steps.tool_start(f"s{st.step}-{c['id']}", shown[c["id"]][0], args_of[c["id"]])
            for cid, name, out, ok, ms, entry in await asyncio.gather(*(
                    _reject_args(st.ctx, c, bad[c["id"]], truncated) if c["id"] in bad
                    else _exec_tool(st.ctx, c) if ((c["function"]["name"] in offered
                                                    or _pack_call(st, c["function"]["name"]))
                                                   and c["function"]["name"] not in sess.device_tools
                                                   and _agent_ok(st, c["function"]["name"], sess))
                    else _refuse(st.ctx, c) for c in server)):
                disp = entry.pop("display", None)      # item labels go on the step only, never in timings/logs
                st.timings["tools"].append(entry)
                await st.steps.tool_end(f"s{st.step}-{cid}", name, args_of.get(cid), ok, ms,
                                        entry.get("results"), entry.get("err"),
                                        detail=entry.get("detail"), display=disp)
                if ok or entry.get("source") != "refused":
                    n = st.guard.observe(name, args_of.get(cid), out,
                                         failed=not ok or bool(entry.get("err")))
                    if n:
                        out = f"{out}\n\n" + steps.LOOP_NOTE.format(tool=name)
                        st.timings.setdefault("loops", []).append({"tool": name, "count": n})
                        await st.steps.loop(name, n)
                st.messages.append({"role": "tool", "tool_call_id": cid, "content": out})
                if ok:
                    st.executed[name] = True
            if st.ctx.packs is not None and st.ctx.packs.new_native:
                # SPEC §180.3 (C): a pack loaded in this step is declared from the next one
                st.tools = st.tools + packs_mod.schemas_for(
                    st.ctx.packs.take_native(), st.ctx.packs.avail,
                    [(t.get("function") or {}).get("name") for t in st.tools])
            if st.ctx.ask is not None:
                # SPEC §22: the card ends the turn; the answer is the next turn.
                text = content
                break
            new_relays = st.ctx.relays[relays_before:]
            if new_relays:
                # SPEC §154: every call of the step was a consult that relays →
                # the agents' answers ARE the reply, no rewrite by ERI
                if (not device and len(new_relays) == len(server)
                        and all(c["function"]["name"] == consult_mod.NAME for c in server)):
                    text = consult_mod.relayed(new_relays, history.channel_of(sess, st.ctx.channel))
                    st.timings["relayed"] = [r["agent"] for r in new_relays]
                    if on_delta is not None:
                        await on_delta(text)
                    break
                consult_mod.unrelay(st.messages, len(server))
            if st.ctx.images:
                st.messages.append(_tool_images_message(st.ctx.images, st.ctx.image_hint))
                st.timings["tool_images"] = [img.info() for _, img in st.ctx.images]
                st.ctx.images = []
                st.ctx.image_hint = None
            # SPEC §218: a phone action that already happened (or may have) is not sent again.
            device = await _device_guard(st, sess, device)
            # SPEC §33: a `timer` started on a phone also sets the phone's Clock timer.
            requested = _device_requests(st, sess, calls)
            if device or requested:
                actions = []
                for rq in requested:
                    st.awaiting[rq["id"]] = rq["awaiting"]
                    actions.append(rq["action"])
                for c in device:
                    name = c["function"]["name"]
                    try:
                        args = json.loads(c["function"].get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    st.awaiting[c["id"]] = {"name": name, "args": args}
                    action = {"id": c["id"], "turn_id": st.turn_id, "name": name,
                              "args": args, "risk": sess.device_tools[name]["risk"],
                              "confirm_text": _confirm_text(name, args)}
                    if c["id"] in st.device_keys:
                        # additive field (SPEC §218.5): a phone may dedupe on it
                        st.awaiting[c["id"]]["idem_key"] = action["idempotency_key"] = st.device_keys[c["id"]]
                    await st.steps.tool_start(f"s{st.step}-{c['id']}", name, args)
                    actions.append(action)
                sess.pending = st
                suspended.save(st, sess)       # SPEC §219: flag off = no-op
                st.paused_at = time.perf_counter()
                _finish_timings(st)
                st.timings["to_device_action"] = st.timings["total"]
                sess.last_timings = st.timings
                return TurnResult(sess.id, content, actions, st.timings,
                                  awaiting=list(st.awaiting), confirm=st.ctx.confirm,
                                  conversation_id=sess.conversation_id)
    finally:
        _keep_background(st.ctx)
    if st.loop_wrapup:
        st.timings["loop_wrapup"] = "ok" if text else "empty"
        if not text:
            text = st.guard.end_text(st.loop_wrapup)
    if not text and st.ctx.ask is None:
        text = (_truncated_text(st) if st.timings.get("truncated")
                else "Scusa, non sono riuscito a formulare una risposta.")
    # SPEC §37.1: [n] markers renumbered, only sources a tool returned
    text, cited = sources.finalize(text, st.ctx.sources)
    text = await _verify(st, text, on_delta)
    turn = _compact_turn(st, text)
    sess.history += turn
    _finish_timings(st)
    # Conversation history (SPEC §16): the one transcript store, read later
    # by the end-of-conversation memory (§14). Neither call ever raises.
    citations = project_folders.final_citations(st.ctx.project, text)
    rec = history.record_turn(st.binding, sess, reply_quote.stored_text(st.user_compact, st.reply_ext), text,
                              st.messages[st.user_index + 1:], model=st.model,
                              timings=st.timings, attachments=st.attachments_meta,
                              input_kind=st.input_kind, artifacts=st.ctx.artifacts,
                              citations=citations, ask=st.ctx.ask, ask_answer=st.ask_answer,
                              steps=st.steps.stored(), mode=st.mode, timers=st.ctx.timers,
                              sources=cited, turn_id=st.turn_id, mail_card=st.ctx.mail_card,
                              reply_to=reply_quote.snapshot(st.reply_quote) or reply_quote.snapshot(st.reply_ext))
    st.recorded = rec is not None
    if rec and turn:
        # stored ids (SPEC §34): where a later condensation's summary ends
        turn[0]["_mid"], turn[-1]["_mid"] = rec.user_message_id, rec.assistant_message_id
    use = None
    if st.ctx_window:
        last = (st.timings.get("llm") or [{}])[-1].get("prompt_tokens")
        use = _usage_after(sess, st.messages[0].get("content") or "", st.tools, st.model,
                           st.ctx_window, bool(st.ctx_condensed.get("condensed")), last)
        history.save_usage(rec.conversation_id if rec else None, use)
        # harness review #7: over CONTEXT_PRECONDENSE_AT the next turn's
        # summary is prepared now, in the background, off the first token
        if budget.schedule(sess, st.model, sess.ctx_fixed, st.ctx_window,
                           cid=rec.conversation_id if rec else None):
            use = dict(use, condensing=True)
            st.timings["context_condensing"] = True
    if rec and st.ctx.artifacts:
        artifact_tool.link(st.ctx.artifacts, rec.assistant_message_id)
    turn_timers = timers.refresh(st.ctx.timers) if st.ctx.timers else []
    if rec and turn_timers:
        timers.link(turn_timers, rec.assistant_message_id)
        turn_timers = timers.refresh(turn_timers)
    if not (st.agent is not None and st.agent.draft) and agents.feeds_memory(st.agent, st.ctx.principal):
        # the Studio's test chat never feeds the memory (SPEC §17.7); an agent outside a work space feeds
        # the person's memory only when it is allowed `remember` (SPEC §264)
        memory_end.note_turn(st.ctx.principal, sess, rec, st.ctx.channel)
    sess.last_timings = st.timings
    return TurnResult(sess.id, text, [], st.timings, confirm=st.ctx.confirm,
                      conversation_id=rec.conversation_id if rec else None,
                      message_id=rec.assistant_message_id if rec else None,
                      artifacts=list(st.ctx.artifacts), citations=citations, ask=st.ctx.ask,
                      steps=st.steps.stored(), timers=turn_timers, context=use,
                      sources=cited, mail_card=st.ctx.mail_card)


async def _verify(st: TurnState, text: str, on_delta: DeltaCb) -> str:
    """SPEC §162.4: a short check of the numbers and quotes of a typed answer
    built on tool results; issues become a note after the answer (already
    streamed). `shadow` only records the outcome in the timings."""
    m = verify.mode(st.ctx.channel)
    if m == "off" or st.input_kind != "text" or st.ctx.ask is not None:
        return text
    srcs = verify.turn_sources(st.messages, st.user_index)
    if not st.executed or not verify.triggered(text, srcs):
        return text
    res = await verify.check(text, srcs, st.ctx.user_text)
    res["mode"] = m
    st.timings["verify"] = res
    if m == "on" and res.get("issues"):
        extra = verify.note(res["issues"])
        if on_delta is not None:
            await on_delta(extra)
        return text + extra
    return text


def _device_requests(st: TurnState, sess: Session, calls: List[dict]) -> List[Dict[str, Any]]:
    """Phone actions asked for by server tools in this step (today only the
    `timer` tool's `set_timer`), as `{id, awaiting, action}`. Ids are the
    server's, not the model's: the answer is folded into the asking tool's
    result (`_timer_outcome`)."""
    reqs, st.ctx.device_requests = st.ctx.device_requests, []
    out = []
    reruns = st.ctx.here.pop("reruns", None)
    if reruns:
        # SPEC §40: ONE position request for every tool of the step that needs it
        aid = "srv_" + uuid.uuid4().hex[:12]
        name = here_mod.DEVICE_TOOL
        out.append({"id": aid,
                    "awaiting": {"name": name, "args": {}, "reruns": reruns},
                    "action": {"id": aid, "turn_id": st.turn_id, "name": name, "args": {},
                               "risk": (sess.device_tools.get(name) or {}).get("risk", "low"),
                               "confirm_text": "Posizione attuale"}})
    timer_call = next((c["id"] for c in calls if c["function"]["name"] == timers.NAME), "")
    for rq in reqs:
        name = rq.get("name")
        if name not in sess.device_tools:
            continue
        aid = "srv_" + uuid.uuid4().hex[:12]
        args = dict(rq.get("args") or {})
        out.append({"id": aid,
                    "awaiting": {"name": name, "args": args, "timer_id": rq.get("timer_id"),
                                 "tool_call_id": rq.get("tool_call_id") or timer_call},
                    "action": {"id": aid, "turn_id": st.turn_id, "name": name, "args": args,
                               "risk": sess.device_tools[name]["risk"],
                               "confirm_text": _confirm_text(name, args)}})
    return out


def _shown(call: dict) -> tuple:
    """(name, args) of a call as the steps, the status and the loop guard
    see it: a `use_tool` call is its inner tool (SPEC §180.5)."""
    name = (call.get("function") or {}).get("name") or ""
    args = _call_args(call)
    if name == packs_mod.USE and isinstance(args.get("name"), str) and args["name"].strip():
        inner = args.get("args")
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                inner = {}
        return args["name"].strip(), inner if isinstance(inner, dict) else {}
    return name, args


def _pack_call(st: TurnState, name: str) -> bool:
    """SPEC §180: a pack tool called by its own name although not declared
    (a provider without the tool-call grammar): run it, loading its pack."""
    pk = st.ctx.packs
    return pk is not None and pk.pack_of(name) is not None


def _call_args(call: dict) -> Dict[str, Any]:
    try:
        a = json.loads((call.get("function") or {}).get("arguments") or "{}")
    except ValueError:
        return {}
    return a if isinstance(a, dict) else {}


def _agent_ok(st: TurnState, name: str, sess: Session) -> bool:
    """The turn's agent allows this tool (no agent = no extra limit), and —
    in a work space — the space does (SPEC §53, spaces.SPACE_TOOLS)."""
    device = name in sess.device_tools
    if not spaces_mod.tool_allowed(st.ctx.principal, name, device=device,
                                   extra=name in st.ctx.extra_tools):
        return False
    return st.agent is None or st.agent.allows(name, device=device)


async def _refuse(ctx: ToolContext, call: dict) -> tuple:
    name = (call.get("function") or {}).get("name", "")
    entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "refused", None, None, 0,
                         False, "tool.not_offered")
    return (call.get("id") or "", name,
            f"{name}: tool not available in this conversation.", False, 0, entry)


def _fingerprint(st: TurnState) -> str:
    import hashlib
    h = lambda o: hashlib.sha1(json.dumps(o, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:6]
    return f"tools:{h(st.tools)} sys:{h(st.messages[0])} hist:{h(st.messages[1:st.user_index])}"


DEFAULT_IMAGE_QUESTION = "Che cosa vedi qui? Rispondi in breve."
DEEP_RESEARCH_MODE = "deep_research"
async def _deep_research_block(ctx: ToolContext, step_log: "steps.StepLog", timings: Dict[str, Any],
                               text: str, agent: Optional["agents.AgentTurn"],
                               resumed: bool = False) -> str:
    """Runs `deep_research` for the «Deep Search» toggle (SPEC §29.1) and
    returns the block that tells the model what happened. The brief is
    resolved first (SPEC §76.2): it may ask one question instead."""
    if ("deep_research" not in REGISTRY or (agent is not None and not agent.allows("deep_research"))
            or not spaces_mod.tool_allowed(ctx.principal, "deep_research")):
        timings["tools"].append({"tool": "deep_research", "name": "deep_research", "source": None,
                                 "results": None, "ms": 0, "ok": False, "err": "agent.not_allowed",
                                 "mode": DEEP_RESEARCH_MODE})
        return ("[Deep Search mode turned on by the user, but in-depth research is NOT available "
                "to this chat's agent: say so in one sentence and answer as usual.]")
    from .tools import web as web_tools
    ctx.research = {"memory_ok": web_tools.memory_allowed(ctx, agent), "pending": resumed}
    call = {"id": "deep0", "function": {"name": "deep_research",
                                        "arguments": json.dumps({"topic": text[:2000]})}}
    args = json.loads(call["function"]["arguments"])
    await step_log.tool_start("deep0", "deep_research", args)
    _cid, _name, out, ok, ms, entry = await _exec_tool(ctx, call)
    await step_log.tool_end("deep0", "deep_research", args, ok, ms,
                            error=None if ok else out)
    timings["tools"].append({**entry, "mode": DEEP_RESEARCH_MODE})
    started = ctx.research.get("started")
    kind = getattr(started, "kind", "error" if not ok else "queued")
    if kind == "cancel":
        return ""
    if kind == "ask":
        return ("[Deep Search mode: the research has NOT started yet because its subject is "
                f"unclear. {out}\nStart no other research and do not answer the question yourself.]")
    if ok and kind == "queued":
        return ("[Deep Search mode turned on by the user: the in-depth research was ALREADY "
                f"started by the server. Outcome: {out}\n"
                "Answer in one or two sentences: write the line «Cerco: …» exactly as above, "
                "confirm that the progress shows below and that the report with its sources will "
                "arrive in this chat and with a notification, "
                "and that the user can correct the subject if it is not the right one. "
                "Start no other research and do not anticipate results.]")
    return (f"[Deep Search mode turned on by the user, but the research did NOT start: {out}\n"
            "Explain the problem in one sentence.]")


DEFAULT_FILE_QUESTION = ("Ti ho condiviso questo file: dimmi in breve che cos'è e chiedimi "
                         "che cosa farne.")


def _user_content(text: str, image: Optional["vision.TurnImage"]):
    """Messaggio utente: stringa, oppure contenuto multimodale OpenAI."""
    if image is None:
        return text
    return [{"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": image.data_url()}}]


def _tool_images_message(images: List[tuple], hint: Optional[str] = None) -> dict:
    """Le immagini prodotte da uno strumento (camera_look) come messaggio
    utente multimodale subito dopo i risultati: llama.cpp accetta immagini
    solo nei messaggi `user`, non nei `tool`. Marcato `_tool_images`, e
    `_compact_turn` lo toglie: in cronologia resta solo il testo dello
    strumento, l'immagine non sopravvive al turno.

    `hint` (incident 2026-11-12 bis): la domanda ("dove sono i cani?") stava
    SOLO nel messaggio `tool` precedente, testuale e separato da queste
    stesse immagini — qui c'era solo l'elenco delle etichette, senza la
    domanda. Un richiamo più insistente nello stesso turno finiva invece
    adiacente ai pixel e guardava meglio; `hint` ripete qui, accanto alle
    immagini vere, cosa cercarci, cosi' non serve più insistere."""
    names = ", ".join(f"{i}) {lab}" for i, (lab, _) in enumerate(images, 1))
    lead = f"(Immagini dalle telecamere di casa, adesso: {names})"
    if hint:
        lead += " " + hint
    content: List[dict] = [{"type": "text", "text": lead}]
    content += [{"type": "image_url", "image_url": {"url": img.data_url()}} for _, img in images]
    return {"role": "user", "content": content, "_tool_images": True}


def _prune_images(hist: List[dict], keep_last: bool = True) -> None:
    """L'immagine resta in cronologia solo per il turno successivo (domande
    di seguito: "e quello a destra?"); nei turni piu' vecchi diventa un
    segnaposto testuale. Cambiare un messaggio vecchio invalida la cache del
    prompt solo da quel punto in poi: accettabile, e succede una volta."""
    users = [i for i, m in enumerate(hist) if m.get("role") == "user"]
    for i in (users[:-1] if keep_last else users):
        c = hist[i].get("content")
        if not isinstance(c, list):
            continue
        text = " ".join(p.get("text", "") for p in c if p.get("type") == "text")
        src = hist[i].get("_image_source") or "screen"
        hist[i] = {"role": "user", "content": f"{vision.placeholder(src)} {text}".strip(),
                   **({"_mid": hist[i]["_mid"]} if hist[i].get("_mid") else {})}


def _for_llm(messages: List[dict]) -> List[dict]:
    """Toglie le chiavi private (`_image_source`) prima di mandare al modello."""
    return [{k: v for k, v in m.items() if not k.startswith("_")} if any(
        k.startswith("_") for k in m) else m for m in messages]


# Characters of a tool result kept in the history (after the turn); a data
# block keeps its source and stays closed (untrusted.compact).
HISTORY_TOOL_CHARS = 300
# Phone results (SPEC §39): before, a plain [:2000] that could cut the JSON.
DEVICE_RESULT_CHARS = 2000


def _compact_turn(st: TurnState, final: str) -> List[dict]:
    """Il turno come resta in cronologia: domanda senza i blocchi di
    contesto, chiamate di strumenti CON i loro risultati (accorciati), risposta.

    Le chiamate restano apposta. Misurato il 2026-10-06: con in cronologia solo
    "timer di 3 minuti" -> "Fatto, timer avviato", alla seconda richiesta
    identica il modello rispondeva "Fatto" SENZA chiamare set_timer — imitava
    la cronologia, e il timer non partiva."""
    # SPEC §180.5: the pinned pack block stays at the head (the stored message has none);
    # §180.15: at the tail with TOOL_PACKS_PLACEMENT=tail
    asked = packs_mod.place(reply_quote.history_prefix(st.reply_quote) + st.user_compact,
                            st.user_pinned, st.user_pinned_at)
    first: Dict[str, Any] = {"role": "user", "content": _user_content(asked, st.user_image)}
    if st.user_image is not None:
        first["_image_source"] = st.user_image.source
    out: List[dict] = [first]
    # SPEC §42.8: a skill ERI loaded stays whole for the rest of the
    # conversation (at the same place: the cached prefix does not move), and
    # so does a `load_tools` result (SPEC §180.5);
    # so does an on-demand prompt block (#354, prompt_blocks: the OpenUI spec)
    whole = {str(c.get("id")) for m in st.messages[st.user_index + 1:] if m.get("role") == "assistant"
             for c in m.get("tool_calls") or []
             if (c.get("function") or {}).get("name") in (skills.TOOL_NAME, packs_mod.LOAD)}
    for m in st.messages[st.user_index + 1:]:
        if m.get("_tool_images"):
            continue
        if m.get("role") == "tool" and (str(m.get("tool_call_id")) in whole
                                        or prompt_blocks.is_block(m.get("content"))):
            out.append(m)
        elif m.get("role") == "tool":
            c = m.get("content") or ""
            # a data block stays closed when shortened (SPEC §39)
            out.append({**m, "content": untrusted.compact(c, HISTORY_TOOL_CHARS)})
        elif m.get("role") == "assistant" and ("thinking_blocks" in m or "reasoning_content" in m):
            out.append({k: v for k, v in m.items() if k not in ("thinking_blocks", "reasoning_content")})
        else:
            out.append(m)
    out.append({"role": "assistant", "content": final})
    return artifact_tool.compact_history(out)


def _trim_history(hist: List[dict], turns: int) -> List[dict]:
    """Tiene gli ultimi `turns` turni interi (un turno comincia con 'user'):
    tagliare a meta' lascerebbe messaggi 'tool' orfani della loro chiamata."""
    starts = [i for i, m in enumerate(hist) if m.get("role") == "user"]
    if len(starts) <= turns:
        return hist
    return hist[starts[-turns]:]


async def prewarm(p: Principal, sess: Session, car: bool = False) -> Optional[int]:
    """Porta in cache il prefisso (strumenti + prompt di sistema) mentre
    l'utente sta ancora parlando: si chiama all'apertura della sessione WS.
    Con il prefisso freddo il primo passo costa ~3 s, caldo ~1 s."""
    s = settings()
    r = route("", list(sess.device_tools))
    names = await enabled(visible(r.server_tools, p), p)
    names = consult_mod.offer(names, p)
    names = artifact_tool.offer(names, sess.client or "assist")
    names = ask_user.offer(names, sess.client or "assist")
    names = timers.offer(names, sess.client or "assist")
    names = followups.offer(names, sess.client or "assist")
    names = openui.offer(names, sess.client or "assist")
    dev = timers.hide_device_timer(names, r.device_tools)
    mcp = mcp_tools_for(p, None)
    # SPEC §180: the same declared block and index as a typed turn of this session
    index, packed = "", []
    pmode = packs_mod.mode_for(p.user_id, history.channel_of(sess, None), space=p.space, car=car)
    prof = packs_mod.surface(history.channel_of(sess, None), car=car)
    avail = packs_mod.available(names, mcp, prof) if pmode != "off" else {}
    if avail:
        names = packs_mod.core(names, avail, pmode)
        index = packs_mod.index_block(avail, pmode, prof)
        packed = sorted({t for ts in avail.values() for t in ts})
        mcp = [t for t in mcp if t.name not in packed]
    tools = (schemas(names) + [_device_schema(sess.device_tools[n]) for n in dev]
             + [t.schema() for t in mcp])
    client = history.channel_of(sess, None)
    # the same prefix as a typed turn of this session (SPEC §37, §114)
    system = await prompt.system_prompt(
        p, clarify=ask_user.NAME in names, client=client, offered=names, device=dev, mcp=mcp,
        cite=sources.enabled_for(client), irony=_ironic(p, sess, None, "text", "assistant"),
        packs_index=index, packed=packed)
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": "ciao"}]
    t0 = time.perf_counter()
    try:
        await llm.chat(msgs, tools, s.model_default, max_tokens=1)
    except ApiError:
        return None
    return round((time.perf_counter() - t0) * 1000)


def _finish_timings(st: TurnState) -> None:
    llm_ms = [x["ms"] or 0 for x in st.timings.get("llm", [])]
    st.timings["llm_total"] = sum(llm_ms)
    firsts = [x.get("first_token_ms") for x in st.timings.get("llm", []) if x.get("first_token_ms")]
    if firsts:
        st.timings["llm_first_token"] = firsts[0]
    st.timings["steps"] = st.step
    if st.ctx.packs is not None:
        st.timings["use_tool_errors"] = st.ctx.packs.errors
    st.timings["total"] = round((time.perf_counter() - st.t0) * 1000)
    _record_paid(st)


def _record_paid(st: TurnState) -> None:
    """Paid API model (SPEC §25.15): store the tokens of the LLM calls not
    counted yet (a turn paused for a device action is finished twice) and
    show the estimated cost in `timings.paid`. Never raises."""
    from . import model_registry, paid_models
    try:
        if not model_registry.is_paid(st.model):
            return
        llm = st.timings.get("llm") or []
        prev = st.timings.get("paid") or {}
        new = llm[int(prev.get("calls") or 0):]
        if not new:
            return
        tin = sum(int(x.get("prompt_tokens") or 0) for x in new)
        tout = sum(int(x.get("completion_tokens") or 0) for x in new)
        crd = sum(int(x.get("cached_tokens") or 0) for x in new)           # SPEC §373: prompt-cache read / write
        cwr = sum(int(x.get("cache_write_tokens") or 0) for x in new)
        conv = (st.ctx.conversation or {}).get("id") if st.ctx.conversation else None
        who = st.ctx.principal.speaker or st.ctx.principal.user_id   # the person, not the group
        rec = paid_models.record(who, st.model, "chat", conv, tin, tout, crd, cwr)
        if rec is None:
            return
        st.timings["paid"] = {"model": st.model, "calls": len(llm),
                              "input": int(prev.get("input") or 0) + tin,
                              "output": int(prev.get("output") or 0) + tout,
                              "cache_read": int(prev.get("cache_read") or 0) + rec["cache_read"],
                              "cache_write": int(prev.get("cache_write") or 0) + rec["cache_write"],
                              "cost": round(float(prev.get("cost") or 0) + rec["cost"], 6),
                              "currency": rec["currency"], "estimated": True}
    except Exception:  # noqa: BLE001 - accounting never breaks a turn
        log.exception("paid usage not recorded")


def _keep_background(ctx: ToolContext) -> None:
    spec = (ctx.speculative or {}).get("task")
    if spec is not None and not spec.done():
        spec.cancel()
    ctx.speculative = {}
    for t in ctx.background:
        _BACKGROUND.add(t)
        t.add_done_callback(_BACKGROUND.discard)
    ctx.background = []
