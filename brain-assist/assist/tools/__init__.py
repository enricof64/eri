# SPDX-License-Identifier: MPL-2.0
"""Server-side tools (SPEC 1.5) and registry.

Each tool is a `ServerTool`: OpenAI schema for the model + async handler
that receives the turn context (principal, session) and returns compact
TEXT for the model. No raw JSON to the model: every extra token in the result
is prefill paid at the next step.
"""
from __future__ import annotations

import os
import time

from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ..auth import Principal
from .. import instance as _inst

MAX_RESULT_CHARS = 4000

# SPEC §114: the usage hint shared by the tools that find the caller's position
# by themselves (weather, nearby_places, location): deduplicated in the prompt.
HERE_HINT = ("«qui», «vicino a me», «dove sono», weather without a city: weather, nearby_places and "
             "location find the current position themselves (phone, then last GPS, then home). Do "
             "not ask where the user is; if the result says the position is old, imprecise or home, "
             "say so.")


@dataclass
class ToolContext:
    principal: Principal
    session: Any = None          # orchestrator.Session
    user_text: str = ""
    turn_id: str = ""            # only for the tool log
    trace_id: str = ""           # our own W3C-shaped trace id of the turn (assist/trace); ids only, never content
    # /v1/ask search started early at the beginning of the turn (see
    # orchestrator): if the model asks for ask_brain it is reused.
    speculative: Dict[str, Any] = field(default_factory=dict)
    background: List[Any] = field(default_factory=list)
    # Channel data (P9): sender, chat, role... They are for the channel's tools
    # (e.g. leave_message), they never enter the prompt.
    channel: Dict[str, Any] = field(default_factory=dict)
    # Images produced by a tool (camera_look) to show the model in the SAME
    # turn: (label, vision.TurnImage). The orchestrator adds them
    # as multimodal content and then empties the list. Memory only.
    images: List[Any] = field(default_factory=list)
    # Optional text reminder accompanying the message with the images
    # above (incident 2026-11-12 bis, camera_look): the text with the question
    # lives in a SEPARATE, earlier `tool` message — llama.cpp does not accept
    # images in `tool` messages — while the message that actually carries
    # the pixels had only a list of labels, no question: the question was
    # textually far from the pixels. A tool
    # sets it when it wants the reminder to be in the
    # SAME message as the images; the orchestrator empties it together with `images`.
    # Unlike `images` (which extends: nothing is lost), this is a single field —
    # whoever sets it must APPEND to the value already present, not overwrite,
    # otherwise two concurrent calls in the same step lose one of them.
    image_hint: Optional[str] = None
    # Live `progress_list` updates of the running tool call: `async fn(call_id, display)`, set by
    # the orchestrator per step (SPEC «turn timeline»); tools call `tools.progress(display)`.
    progress_cb: Any = None
    # The image the PERSON sent with this turn (vision.TurnImage), for tools
    # that work on it later (the Deep Research brief, 2026-10-25). Memory only.
    user_image: Any = None
    # Confirmation request prepared by a tool that writes outside the
    # Brain (Share with ERI: paperless_upload/nextcloud_upload; mail_send):
    # `{id, tool, text}`. It goes out in the response as `confirm`, so the app can
    # show a Yes/No card instead of making the user type «sì».
    confirm: Optional[Dict[str, Any]] = None
    # The email composer card prepared in this turn (SPEC §263, `mail_send` from a
    # person's mailbox): `{id, nonce, state, to, subject, body, ...}`. It goes out in
    # `done.mail_card` and the message metadata, for the CLIENT only: the model never
    # sees the nonce and nothing here sends.
    mail_card: Optional[Dict[str, Any]] = None
    # The secure setup card prepared in this turn (`request_connector_setup`, docs/design/2026-11-17-conversational-setup.md):
    # `{id, nonce, kind, connector}`. For the CLIENT only (`done.secret_card`, message meta): the model never sees the
    # nonce, and the person's values never come near this process's agent loop.
    secret_card: Optional[Dict[str, Any]] = None
    # Artifacts (SPEC §18): the conversation the turn is recorded in
    # (`{id, owner}`, None = not recorded), the artifact versions written in
    # this turn (refs for `done` and the message metadata) and an optional
    # event sink (the WebSocket) to announce them as soon as they exist.
    conversation: Optional[Dict[str, str]] = None
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    emit: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None
    # Tools of this turn that are not in REGISTRY (MCP servers, SPEC §19):
    # exposed name -> ServerTool. Per user, so they cannot live in REGISTRY.
    extra_tools: Dict[str, Any] = field(default_factory=dict)
    # The turn's messages so far (the run loop's list, read-only for tools):
    # the approval text names things the earlier tool results named.
    messages: Optional[List[Dict[str, Any]]] = None
    # Project folders of the turn's conversation (SPEC §21):
    # `project_folders.TurnFolders`, None outside a project with folders.
    project: Any = None
    # Name of the turn's custom agent (SPEC §17), "" = plain ERI: approvals
    # say who is asking («ERI media vuole…»).
    agent_name: str = ""
    # ... and its id ("" = plain ERI or an unsaved Studio draft): a follow-up
    # (SPEC §48) runs again as the same agent.
    agent_id: str = ""
    # Interactive question card (SPEC §22, `ask_user`): set by the tool, it
    # ends the turn and goes out in `done.ask` and the message metadata.
    ask: Optional[Dict[str, Any]] = None
    # `ask_caller` (SPEC §154.12): a consulted specialist's question back to ERI; set by the tool, it ends
    # the sub-turn (`{question, why}`). Memory only.
    needs_input: Optional[Dict[str, Any]] = None
    # In-chat timers (SPEC §33, `timer`): the timers started/changed in this
    # turn (`done.timers`, message metadata), and the phone actions a server
    # tool asks for (`{name, args, timer_id}`): the orchestrator sends them
    # to the phone like the model's own device calls.
    timers: List[Dict[str, Any]] = field(default_factory=list)
    device_requests: List[Dict[str, Any]] = field(default_factory=list)
    # Numbered sources of the turn (SPEC §37.1, `sources.TurnSources`), None
    # when the client shows no citations: tools then number nothing.
    sources: Any = None
    # SPEC §40: where the caller is, for THIS turn only (here.py): the phone's
    # live fix or why it is missing, and the turn's OpenStreetMap lookups.
    # Never copied to the session, the history or the logs.
    here: Dict[str, Any] = field(default_factory=dict)
    # SPEC §76.2: Deep Search options set by the orchestrator for `deep_research`
    # (`memory_ok`, `pending`) and the tool's outcome (`started`, web.Started).
    research: Dict[str, Any] = field(default_factory=dict)
    # SPEC §712: the composer's «Generate image» mode of THIS turn, set by the server from the
    # request (never by the language model): `image_mode` = the turn draws; `image_model` = the
    # alias the person chose ("" = the default), validated again by `generate_image`.
    image_mode: bool = False
    image_model: str = ""
    image_called: bool = False       # the server's own call was made: the model gets no second one
    # Fence-removal plan: a tool of this turn read the person's own data (see spaces.runs_as_person): from now
    # on nothing that persists into the project may run (spaces.TAINT_DENIED) and the chat is private.
    tainted: bool = False
    # Security audit N2: a tool of this turn (or of its step) put the person's mail/calendar/... into the
    # context: egress tools (egress.EGRESS_AFTER_PRIVATE) are refused from then on, in every space.
    private_read: bool = False
    # #354: could THIS turn call a tool (offered, allowed by the agent and the
    # space)? Set by the orchestrator; an OpenUI card may only carry actions
    # for such tools. None outside a turn = no.
    may_call: Optional[Callable[[str], bool]] = None
    # SPEC §117: the turn's step timeline (a consult shows its agent's calls on
    # its own step) and how many agents the turn consulted.
    steps: Any = None
    consults: int = 0
    # SPEC §154: answers of consulted agents that ARE the reply (`relay`):
    # `{agent, text}`; when every call of a step relayed, the turn ends with them
    relays: List[Dict[str, Any]] = field(default_factory=list)
    # SPEC §151: background_task_status calls of this turn, per job id
    bg_polls: Dict[str, int] = field(default_factory=dict)
    # SPEC §180: the turn's tool packs (`packs.TurnPacks`), None = no packs
    # (TOOL_PACKS off, or a surface without them): every tool is declared.
    packs: Any = None
    # SPEC §218: what a re-sent turn shares with its first run (the client's turn
    # id). "" = the channel has none (REST, WhatsApp...): a text hash + time bucket.
    idem_scope: str = ""
    # Audit V4-C1: the turn's own data blocks (Brain memories, prefetched reads, agent
    # knowledge/notes, project files, attached files) go into the user message with no
    # tool call, so a scan of `messages` cannot see them. The turn builder sets this
    # whenever such private data was loaded; it only ever goes False -> True. The browser's
    # exfiltration guard reads it (assist/browser/tools.py `_private_read`).
    has_private_context: bool = False
    # The model the turn runs on (SPEC 73.9 / audit P-11): finance and health tools are refused on a non-local one.
    model: str = ""
    # The turn came in by voice (SPEC §843.3): no tool retry, a retry costs latency the person hears.
    voice: bool = False
    # A LIVE voice conversation (SPEC §892): the answer is spoken aloud in a chat client. A consult is told so.
    live_voice: bool = False


MAX_RETRIES = 2


def check_retry_declaration(tool: "ServerTool") -> None:
    """A tool with effects must never retry by itself (SPEC §843.3): only `natural` (read-only, idempotent)."""
    if tool.retries and (tool.retries < 0 or tool.retries > MAX_RETRIES or tool.idempotency != "natural"):
        raise ValueError(f"{tool.name}: retries={tool.retries} is allowed only for a read-only tool declared "
                         f"idempotency=\"natural\" (max {MAX_RETRIES}); this one is {tool.idempotency!r}")


Handler = Callable[[ToolContext, Dict[str, Any]], Awaitable[str]]


@dataclass
class ServerTool:
    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Handler
    timeout_s: Optional[float] = None
    # Source queried, for the tool log; the handler can
    # refine it at runtime with report(source=...).
    source: str = ""
    # Only for the owner's profiles (P9 mail): the tool is not even
    # offered to the others (see `visible`).
    owner_only: bool = False
    # Finer visibility filter than `owner_only` (P9 ops: only the
    # owner AND only certain tokens). None = no additional filter.
    allow: Optional[Callable[[Principal], bool]] = None
    # SPEC §39 (harness review #3): the result is EXTERNAL content (mail,
    # calendar invites, a research report...). Non-empty = the label of the
    # source; the orchestrator wraps the whole successful result with
    # `untrusted.wrap_untrusted(label, out)`. A tool that wraps its own
    # content (part of its result is ours: web_search, read_url, ask_brain,
    # MCP) leaves this empty.
    untrusted: str = ""
    # Max characters of the result fed back to the model; None = the
    # central default (`TOOL_OUTPUT_MAX_CHARS`, see untrusted.limit_for).
    max_chars: Optional[int] = None
    # The install/user feature the tool needs ("" = always available): "web",
    # "research", "home", "weather". Feature off = the tool is not offered (`enabled`).
    feature: str = ""
    # SPEC §114: what this tool lets ERI do, as a short English phrase for the
    # «What you can do here» line of the system prompt ("" = covered by another
    # tool of the same area). Only tools actually offered contribute, so the
    # line follows the configuration and cannot drift from the tool list.
    ability: str = ""
    # SPEC §114: one optional usage sentence for the system prompt, in it only
    # while the tool is offered (several tools may share one: deduplicated).
    hint: str = ""
    # SPEC §162: an MCP/OpenAPI tool its server marks read-only (`readOnlyHint`):
    # it may run in a read-only eval turn. Built-in tools are listed in eval.policy.
    read_only: bool = False
    # SPEC §218 — REQUIRED for every tool (a test fails on an empty one):
    #   "key"     effect OUTSIDE ERI that is harmful twice (mail, SMS, calendar, tasks, jobs,
    #             approvals...). The dispatcher claims an idempotency key before the handler
    #             and never runs the same effect twice for the same request.
    #   "natural" read-only, or doing it again leaves the same state.
    #   "none"    deliberately not guarded here: another mechanism owns it (say which in a comment).
    # Empty = undeclared: the dispatcher guards it like "key" (the safe default).
    idempotency: str = ""
    # With "key": the arguments that IDENTIFY the effect (to + subject, not the body the model
    # rewords). Empty = all arguments.
    idem_fields: Tuple[str, ...] = ()
    # With "key": only the calls for which this returns True are guarded (e.g. the
    # two-step tools guard the call that is not a `confirm_id` follow-up).
    idem_when: Optional[Callable[[Dict[str, Any]], bool]] = None
    # With "key": true when the handler's RESULT TEXT says the effect happened. Needed by a
    # tool that answers a refusal as plain text («Not sent: ...») without raising: that call
    # is released for a retry instead of being remembered as done. None = any normal return.
    idem_ok: Optional[Callable[[str], bool]] = None
    # SPEC §843.3 — declarative retry, ONLY for a read-only tool (idempotency "natural" and listed in
    # eval.policy.READ_ONLY: `register` and a test refuse anything else). `retries` = extra attempts
    # (0 = none, the default; capped at MAX_RETRIES); `retry_on` = which failures qualify:
    # "5xx" (a server error), "network" (connection dropped), "timeout"; `retry_backoff_s` = pause between
    # attempts (keep it <= 0.3). Not used on a voice turn or a channel whose latency was not measured.
    # Worst case a call lasts `timeout_s * (retries + 1)` plus the pauses.
    retries: int = 0
    retry_on: Tuple[str, ...] = ("5xx", "network")
    retry_backoff_s: float = 0.2

    def schema(self) -> Dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": self.parameters}}


REGISTRY: Dict[str, ServerTool] = {}

# Canonical order: it is the order in which tools enter the prompt. Qwen's
# template puts the `# Tools` block BEFORE the system prompt, so
# with the same initial tools the prefix stays in cache. Most used
# first.
CANONICAL = ["ask_brain", "remember", "journal_note", "task_list", "task_add",
             "calendar_list", "contact_info", "home_state", "home_control",
             "weather", "web_search", "read_url", "deep_research", "research_status",
             # P9 (at the tail: adding them changes the prefix only ONCE)
             "delegate_task",
             # SPEC §114: delegate_task's result says to use it, so it is offered
             # with it (it used to be outside CANONICAL and never offered)
             "background_task_status", "mail_search",
             # P9 mail (himalaya): at the tail, owner only
             "mail_read", "mail_triage", "mail_show", "mail_send", "mail_accounts",
             # telecamere (07/10): in coda, mai al segretario
             "camera_look",
             # posizione (2026-10-07): in coda, stessa ragione
             "location",
             # ops in sola lettura (P9, 2026-10-07): in coda, solo il proprietario
             "stato_server",
             # Condividi con ERI (2026-10-07): file allegati -> Paperless/Nextcloud
             "paperless_upload", "nextcloud_upload",
             # Nextcloud files and mail attachments (SPEC §859): in coda, person profiles only
             "nextcloud_list", "nextcloud_read", "nextcloud_mkdir", "nextcloud_write_text", "nextcloud_move",
             "nextcloud_delete", "mail_save_attachments", "mail_read_attachment",
             # Google Drive, read only (SPEC §862): in coda, person profiles only
             "drive_search", "drive_read",
             # the conversation's attachments, opened again (SPEC §868): in coda, person profiles only
             "attachment_view",
             # external share links (SPEC §861): in coda, owner people only and only if Pingvin is configured
             "share_stage", "share_create", "share_list", "share_revoke",
             # server actions with approval from the phone (2026-10-07):
             # at the tail, owner only and only if configured
             "azione_server",
             # ERI Agenda (SPEC §35): free slots, calendar writes with
             # confirmation, tasks, overview of the day. At the tail (prefix in cache).
             "calendar_free", "calendar_add", "calendar_move", "task_update", "agenda_brief",
             # live location (SPEC §40): places around the caller, in coda
             "nearby_places",
             # ERI Skills (SPEC §42): read an on-request skill, in coda
             "load_skill",
             # trusted contacts of the WhatsApp secretary (2026-10-22): at the tail,
             # owner only and only with WhatsApp on
             "whatsapp_trust",
             # offline knowledge (Kiwix): in coda
             "cerca_wiki", "leggi_wiki",
             # offline routing (Valhalla, SPEC §102): in coda
             "percorso", "isocrona",
             # long jobs (SPEC §109): in coda
             "piano_lavoro",
             # whole-repository reads (GitHub, connected Forgejo, SPEC §110): in coda
             "github_repo",
             # exact listing/count of Brain documents, no semantic search: in coda
             "elenca_documenti", "conta_documenti",
             # structured extraction over many documents (SPEC §120): in coda
             "estrai_da_documenti",
             # procedural memory (SPEC §159): ERI saves a procedure, in coda
             "save_skill",
             # exact calculations in a network-less sandbox (SPEC §158): in coda
             "python",
             # read inside one known document, with neighbouring chunks (SPEC §163): in coda
             "leggi_documento",
             # camera privacy on/off with confirmation (SPEC §187): in coda
             "camera_privacy",
             # picture generation (SPEC §711): in coda; offered only when configured and to the people enabled
             "generate_image",
             # the public Hub (SPEC §852): search, describe, offer an install card; in coda
             "hub_search", "hub_describe", "hub_propose_install"]
# `artifact` (SPEC §18) is NOT here: `artifacts.tool.offer` appends it after
# everything else, and only for chat clients.


# ── Report for the tool log ───────────────────────────────────────────────────
# The orchestrator opens a dict for each execution (ContextVar: parallel calls
# in the same turn do not step on each other) and the handler writes into it which
# source it really queried and how many items it found. The handler
# keeps returning only TEXT for the model.
_REPORT: ContextVar[Optional[Dict[str, Any]]] = ContextVar("tool_report", default=None)


def report(source: Optional[str] = None, results: Optional[int] = None,
           err: Optional[str] = None, detail: Optional[str] = None,
           display: Optional[Dict[str, Any]] = None, no_undo: bool = False) -> None:
    """Record source, number of results and any "soft" error (the
    tool answered the model, but the source failed). `detail`
    (SPEC §153.2): a few words for the person on the step, e.g. «parte 2/3»."""
    d = _REPORT.get()
    if d is None:
        return
    if detail:
        d["detail"] = " ".join(str(detail).split())[:60]
    if no_undo:
        d["no_undo"] = True           # the call only ASKED for an approval: the effect is not this call
    if display is not None:
        d["display"] = display        # a `progress_list` (SPEC «turn timeline»): the final state
    if source is not None:
        d["source"] = source
    if results is not None:
        d["results"] = int(results)
    if err is not None:
        d["err"] = err


async def progress(display: Dict[str, Any]) -> None:
    """A running tool updates its live `progress_list` (items by id, closed status vocabulary).
    Coalesced by the step log; the last one is kept for the history. No-op outside a turn."""
    d = _REPORT.get()
    cb = (d or {}).get("_progress")
    if d is not None:
        d["display"] = display
    if cb is not None:
        try:
            await cb(display)
        except Exception:  # noqa: BLE001 — a progress line never fails a tool
            pass


def open_report(call_id: str = "") -> tuple:
    d: Dict[str, Any] = {"_call_id": call_id} if call_id else {}
    return d, _REPORT.set(d)


def current_call_id() -> str:
    """The model's id of the tool call being executed ("" outside one)."""
    d = _REPORT.get()
    return str((d or {}).get("_call_id") or "")


def close_report(token) -> None:
    _REPORT.reset(token)


def register(tool: ServerTool) -> ServerTool:
    check_retry_declaration(tool)
    REGISTRY[tool.name] = tool
    return tool


def owner_users() -> List[str]:
    """Principal users who see the `owner_only` tools (today, mail)."""
    from .. import owner
    return owner.users_from_env("MAIL_OWNERS")


def visible(names: List[str], principal: Optional[Principal]) -> List[str]:
    """Removes the `owner_only` tools from profiles that are not the owner's.
    The set stays fixed per profile, so the prompt prefix stays in cache."""
    uid = principal.user_id if principal is not None else ""
    ok = uid in owner_users()

    def _ok(n: str) -> bool:
        t = REGISTRY.get(n)
        if t is None:
            return True
        if t.owner_only and not ok:
            return False
        if t.allow is not None and (principal is None or not t.allow(principal)):
            return False
        return True
    return [n for n in names if _ok(n)]


# N17: the last good answer of a live availability check, so a hiccup of eri-brain-api / Home Assistant does not rewrite the
# tool block of the prompt (a full cache miss, 5-14k tokens) for the one turn it lasts
LAST_GOOD_TTL_S = float(os.getenv("TOOLS_LAST_GOOD_TTL_S", "900") or 900)
_LAST_GOOD: Dict[Tuple[str, str], Tuple[float, Any]] = {}


async def enabled(names: List[str], principal: Optional[Principal]) -> List[str]:
    """Removes the tools of a feature not linked in this installation
    or for this profile (no SearXNG, no Home Assistant): they are not offered.
    Each feature is checked once per call; the set stays
    fixed per profile, so the prompt prefix stays in cache."""
    from ..config import settings
    from .. import websearch
    s = settings()
    checks: Dict[str, bool] = {}

    async def _on(feature: str) -> bool:
        if feature not in checks:
            if feature == "web":
                checks[feature] = websearch.configured(s)
            elif feature == "research":
                checks[feature] = bool(websearch.configured(s) or s.firecrawl_active())
            elif feature == "weather":
                checks[feature] = bool(s.weather_enabled)
            elif feature == "kiwix":
                checks[feature] = bool(s.kiwix_url)
            elif feature == "wiki":
                checks[feature] = str(_inst.getenv("WIKI_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on")
            elif feature == "valhalla":
                checks[feature] = bool(s.valhalla_url)
            elif feature == "python":
                from .python_tool import available
                checks[feature] = available()
            elif feature == "image_gen":
                from .image_gen import available
                checks[feature] = available()
            elif feature == "home":
                from .home import available_checked
                got = await available_checked(principal)
                key = principal.user_id if principal is not None else ""
                now = time.monotonic()
                if got is None:
                    # N17: the registry did not answer: keep the last answer that did (for LAST_GOOD_TTL_S) instead of
                    # dropping every `home_*` tool, which changes the prompt prefix and costs a full prefill
                    old = _LAST_GOOD.get(("home", key))
                    got = old[1] if old and now - old[0] < LAST_GOOD_TTL_S else False
                else:
                    _LAST_GOOD[("home", key)] = (now, got)
                checks[feature] = got
            else:
                checks[feature] = True
        return checks[feature]

    out: List[str] = []
    for n in names:
        t = REGISTRY.get(n)
        if t is None or not t.feature or await _on(t.feature):
            out.append(n)
    return out


def schemas(names: List[str]) -> List[Dict[str, Any]]:
    return [REGISTRY[n].schema() for n in names if n in REGISTRY]


def clip(text: str, n: int = MAX_RESULT_CHARS) -> str:
    text = text or ""
    return text if len(text) <= n else text[: n - 1] + "…"


# Import for side effect: each module registers its own tools.
from . import brain_tools, web, home, camera, weather, background, mail, location, ops, files  # noqa: E402,F401
from . import ops_azione  # noqa: E402,F401  (dopo ops: ne usa i controlli)
from . import agenda  # noqa: E402,F401  (ERI Agenda, SPEC §35)
from . import places  # noqa: E402,F401  (nearby_places, SPEC §40)
from . import terapia  # noqa: E402,F401  (ERI Health: therapy reminders, outside CANONICAL)
from ..channels import secretary_tools  # noqa: E402,F401  (secretary tools, outside CANONICAL)
from ..artifacts import tool as _artifact_tool  # noqa: E402,F401  (SPEC §18, chat clients only)
from .. import ask_user as _ask_user  # noqa: E402,F401  (SPEC §22, chat clients only)
from .. import timers as _timers  # noqa: E402,F401  (SPEC §33, chat clients and WhatsApp)
from ..skills import tool as _skills_tool  # noqa: E402,F401  (load_skill, SPEC §42)
from ..skills import learn_tool as _learn_tool  # noqa: E402,F401  (save_skill, SPEC §159)
from .. import openui as _openui  # noqa: E402,F401  (mostra_ui, #354, OPENUI_ENABLED)
from ..tickets import tools as _ticket_tools  # noqa: E402,F401  (work spaces only, SPEC §59)
from . import github as _github_tools  # noqa: E402,F401  (who connected GitHub, SPEC §89.6)
from . import code_arch  # noqa: E402,F401  (ticket #10: architettura del codice)
from . import code_diagram  # noqa: E402,F401  (SPEC §181.17: diagrammi Archify su richiesta)
from . import kiwix  # noqa: E402,F401  (offline knowledge, Kiwix)
from . import valhalla  # noqa: E402,F401  (offline routing, Valhalla)
from . import github_repo  # noqa: E402,F401  (repository reads, SPEC §110)
from . import extract_tool  # noqa: E402,F401  (estrai_da_documenti, SPEC §120)
from ..agents import consult as _consult  # noqa: E402,F401  (consult_agent, SPEC §117)
from . import code_task  # noqa: E402,F401  (ERI Code from the chat, SPEC §144)
from ..browser import tools as _browser_tools  # noqa: E402,F401  (ERI's browser, agents only, SPEC §157)
from ..browser import credentials as _browser_credentials  # noqa: E402,F401  (SPEC §228, behind CREDENTIAL_HANDOFF)
from . import python_tool  # noqa: E402,F401  (python, SPEC §158)
from . import ephemeral_confirm  # noqa: E402,F401  (confirm_action, temporary chat, SPEC §713.7)
from . import image_gen  # noqa: E402,F401  (generate_image, SPEC §711)
from . import doc_read  # noqa: E402,F401  (leggi_documento, SPEC §163)
from . import wiki as _wiki_tools  # noqa: E402,F401  (the native wiki, SPEC §806; the `wiki` pack, outside CANONICAL)
from . import packs as _packs  # noqa: E402,F401  (load_tools/use_tool, SPEC §180; outside CANONICAL)

# SPEC §114: `artifact`'s ability line, set here rather than in artifacts/tool.py
# (kept unchanged by this change); it belongs there on its next edit.
if "artifact" in REGISTRY and not REGISTRY["artifact"].ability:
    REGISTRY["artifact"].ability = "documents in the side panel"
from . import architect as _architect_tools  # noqa: E402,F401  (ERI Architect, SPEC §811; owner only, outside CANONICAL)
from . import agent_notes  # noqa: E402,F401  (agent_notes_rewrite, SPEC §422: offered only by `offer()`)
from . import secret_card_tool as _secret_card_tool  # noqa: E402,F401  (flag SECRET_CARD)
from . import finance_setup_tools as _finance_setup_tools  # noqa: E402  (a leaf module, Settings chat only, SPEC §937)
register(ServerTool(name=_finance_setup_tools.STATUS_NAME, description=_finance_setup_tools.STATUS_DESCRIPTION,
                    parameters=_finance_setup_tools.STATUS_PARAMETERS, handler=_finance_setup_tools._status,
                    source="finance_setup", timeout_s=30, idempotency="natural"))
register(ServerTool(name=_finance_setup_tools.GUIDE_NAME, description=_finance_setup_tools.GUIDE_DESCRIPTION,
                    parameters=_finance_setup_tools.GUIDE_PARAMETERS, handler=_finance_setup_tools._guide,
                    source="finance_setup", timeout_s=5, idempotency="natural"))
from . import history_tools as _history_tools  # noqa: E402  (a leaf module, SPEC §851)
for _name, _desc, _params, _fn in _history_tools.SPECS:
    register(ServerTool(_name, _desc, _params, getattr(_history_tools, _fn), source="history", idempotency="natural",
                        timeout_s=10, read_only=True))
