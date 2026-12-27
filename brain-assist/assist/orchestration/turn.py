# SPDX-License-Identifier: MPL-2.0
"""Turn entry point: `start_turn` builds the context, picks model/tools/packs and drives the loop."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import replace
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional, Sequence

from .. import reply_quote, agents, attachments, brain, egress, longjob, public_search, project_folders, prompt, research_brief, steps, vision, warmcache
from ..history import service as history
from ..auth import Principal, is_shared_account, shared_principal
from .. import spaces as spaces_mod
from ..tickets import tools as ticket_tools
from ..tools import code_task as code_task_tool
from ..tools import code_arch, code_diagram
from ..tools import packs as packs_mod
from ..tools import code_mode as code_mode_tools
from ..tools import agent_notes as agent_notes_tool
from ..tools import history_tools
from ..agents import notes as agent_notes
from ..tools import github as github_tools
from ..config import settings, tool_packs_mode
from ..errors import ApiError
from ..router import think_command
from ..egress import PUBLIC_TOOLS
from ..tools import CANONICAL, REGISTRY, ToolContext, enabled, schemas, visible
from ..artifacts import tool as artifact_tool
from .. import voice as _voice
from .. import ask_user, busy_offer, chatboard, followups, openui, quality, secret_card, sources, suspended, timers, untrusted
from .. import context as budget
from .. import tool_archive
from ..tools.brain_tools import fast_lane, fmt_memories, person_words, prefetch_safe, start_speculative_ask
from ..mcp_client import is_mcp_selector
from ..mcp_client import registry as _mcp_registry
from ..agents import consult as consult_mod
from ..agents.service import CHANNEL_ONLY
from .. import desktops
from .. import share as share_mod
from ..eval import policy as eval_policy
from .. import ephemeral, trace
from ..builder import turnguard

from ..lazy_facade import lazy_module

_orch = lazy_module("assist.orchestrator")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
log = logging.getLogger("brain-assist.turn")
from ..agents import baseline as baseline_mod
from .context import DEFAULT_FILE_QUESTION, DEFAULT_IMAGE_QUESTION, _attachments_meta, _callable, _condensed_event, _explicit_model_ok, _manual_condense, _packs_for_turn, _pick_model, _pick_template_kwargs, _prune_images, _reserve, _sync_summary, _turn_preloads, _user_content
from .continuation import _run_guarded, note_interrupted
from .state import DeltaCb, Session, StatusCb, TurnResult, TurnState, _device_schema, _drain_inbox, _ironic
from .tooling import (DEEP_RESEARCH_MODE, IMAGE_MODE, _agent_ok, _deep_research_block, _idem_scope,
                      _image_block)


class _ToolPlan(NamedTuple):
    """The tools a turn declares (phase 8 of `start_turn`)."""
    mcp: List[Any]
    proj: Any
    proj_tools: List[Any]
    ticket_names: List[str]
    pk: Any
    declared_mcp: List[Any]
    tools: List[Any]
    pinned: str
    pin_at: str


# N12: «and tomorrow?», «how much is it?» say nothing alone: a short message is searched together with the
# person's previous message of the conversation.
PREFETCH_SHORT_WORDS = 5


def prefetch_query(text: str, sess: Any) -> str:
    if len((text or "").split()) >= PREFETCH_SHORT_WORDS:
        return text
    for m in reversed(list(getattr(sess, "history", None) or [])):
        if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str):
            prev = person_words(m["content"])[:300]
            return f"{prev} {text}".strip() if prev else text
    return text


def _prepare_input(text: str, ask_answer: Optional[Dict[str, Any]], deep: bool, files: Optional[List["attachments.Attachment"]],
                   image: Optional["vision.TurnImage"], context: Optional[dict]) -> tuple:
    """Phase 1: normalise the user text (answer card, /think, /lavoro, default questions); raises 422 on empty text."""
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
        # every attached picture goes to the model (tall ones as tiles, SPEC §868), not only the first
        image = attachments.bundle(attachments.image_parts(files))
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
    return text, answer, long_cmd, deep, asked_think, files, image, shared


def _resolve_quote(binding: Any, reply_to: Optional[str], channel: Optional[dict]) -> tuple:
    """Phase 2: the quoted message of the reply (stored or external), `(None, None)` without a binding."""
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
    return quote, quote_ext


def _busy_override(p: Principal, sess: Session, text: str, answer: Optional[Dict[str, Any]]) -> tuple:
    """Phase 3: the answer to the «local model busy» card re-asks the original question."""
    busy_model, busy_wait = None, False
    if busy_offer.is_answer(answer):
        from .. import model_registry
        who0, scope0 = model_registry.caller(p)
        # a card we issued, to this person, spent once: a made-up answer is plain text on the local model
        if busy_offer.claim(answer["ask_id"], who0):
            orig, use_api = busy_offer.resolve(answer, sess.history)
            if orig:
                text = orig
                use_api = use_api and busy_offer.permitted(who0, scope0)   # re-checked, never trusted
                busy_model, busy_wait = (busy_offer.fallback_model() if use_api else None), not use_api
    return text, busy_model, busy_wait


def _resolve_agent(p: Principal, sess: Session, text: str, channel: Optional[dict], acc: Any, binding: Any,
                   agent_draft: Optional[Dict[str, Any]], agent_id: Optional[str],
                   allowed_tools: Optional[Sequence[str]], consult: bool) -> tuple:
    """Phase 4: the turn's agent (Studio draft, «@alias» mention or the conversation's), `(agent, text)`."""
    if agent_draft is not None:
        from ..agents import studio as agent_studio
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
    if binding is not None and getattr(binding, "shared_folder", None):
        agent = None        # SPEC §805.5: plain ERI in a shared folder, never a personal agent
    if consult:
        if agent is None:
            raise ApiError(404, "agents.not_found", "agent not found")
        agent.consult = True
    return agent, text


async def _bind_scope(p: Principal, acc: Any, binding: Any) -> tuple:
    """Phase 5: project folders and the scope the turn runs with (a shared account's conversation narrows `p`)."""
    # Project folders (SPEC §21): only for a recorded, writable conversation.
    shared_sf = getattr(binding, "shared_folder", None) if binding is not None else None
    proj = (await project_folders.for_turn(binding.project_id, p.user_id,
                                           None if binding.new else binding.conversation_id,
                                           person=spaces_mod.person(p),
                                           space_scope=(p.user_id if getattr(p, "space", None) is not None else None))
            if binding is not None and not binding.read_only and not shared_sf else None)
    # A SHARED account's conversation (e.g. `family`, read by every member)
    # runs with the shared scope ONLY (multi-user audit 2026-10-11, finding
    # 14): the speaker's personal memories, persona, documents, mail and MCP
    # servers must not be pulled into a transcript the other members read.
    # The speaker is kept for the model choice, billing and the prompt.
    speaker = p
    reach = list(acc.owners)
    if shared_sf:
        # SPEC §805.5: a shared folder's turn, the owner's too: the folder's shared group only
        from .. import shared_folders as sf_mod
        reg = await brain.registry()
        scope = sf_mod.folder_scope(shared_sf)
        users = (reg or {}).get("users") or {}
        if not scope or scope not in sf_mod._groups(users.get(speaker.user_id) or {}, users):
            raise ApiError(403, "shared.scope_gone", "the folder's shared group no longer includes you")
        p = replace(shared_principal(speaker, scope, reg), shared_folder=shared_sf)
        reach = [scope]
    elif binding is not None and acc.shared(binding.owner):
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
    return proj, speaker, p, reach


def _image_turn(mode: Optional[str], deep: bool, consult: bool, text: str) -> bool:
    """Is this turn the composer's image mode (SPEC §712)?"""
    return mode == IMAGE_MODE and not deep and not consult and bool((text or "").strip())


async def _route_turn(s: Any, p: Principal, sess: Session, text: str, files: List["attachments.Attachment"], channel: Optional[dict],
                 allowed_tools: Optional[Sequence[str]], device_allowed: Optional[Sequence[str]], agent: Any,
                 agent_servers: bool, mode: Optional[str], answer: Optional[Dict[str, Any]], deep: bool,
                       client: str, on_event: Optional[Callable[[dict], Awaitable[None]]], consult: bool) -> tuple:
    """Phase 6: route the text and settle the server/device tools and the prefetch the turn may use."""
    tr = time.perf_counter()
    from datetime import datetime
    from zoneinfo import ZoneInfo
    r = _orch.route(text, list(sess.device_tools),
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
                           and n not in CHANNEL_ONLY        # V2-M4: never offered to an agent, whatever was saved
                           and (allowed_tools is None or n in allowed_tools
                                # SPEC §157.3: the continuation after an approved
                                # browser step may read the resulting page
                                or (agent_servers and n in egress.AUTORESUME_AGENT_TOOLS))]
    if agent is not None:
        # SPEC §868: baseline tools every agent of an open chat gets (lifts the allowlist, nothing else)
        agent.baseline = baseline_mod.resolve(agent, REGISTRY, allowed_tools=allowed_tools, channel=channel,
                                              principal=p, consult=consult)
        r.server_tools += [n for n in agent.baseline if n not in CANONICAL and n not in r.server_tools
                           and n != project_folders.TOOL_NAME and n != consult_mod.ASK_CALLER and n not in CHANNEL_ONLY
                           and n != "ticket_report"]       # offered at the tail below, for plain ERI too
    # Attached files (now or in the previous turn)
    if files:
        attachments.store(sess, files)
    held = attachments.current(sess)
    # Owner-only tools (mail): out for the other profiles.
    # Tools of a feature that is not connected (SearXNG, home...): out.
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
        r.server_tools = secret_card.offer(r.server_tools, sess)       # secure setup card (flag SECRET_CARD)
        # In-chat timers (SPEC §33): after `ask_user`; the card sets the phone timer.
        r.server_tools = timers.offer(r.server_tools, history.channel_of(sess, channel))
        # Follow-ups (SPEC §48): after `timer`, same rule (by client, never by agent).
        r.server_tools = followups.offer(r.server_tools, history.channel_of(sess, channel))
        # OpenUI cards (#354): LAST, chat clients, only with OPENUI_ENABLED.
        r.server_tools = openui.offer(r.server_tools, history.channel_of(sess, channel))
        # SPEC §851: with CONTEXT_HISTORY on and a block summary in the context, the two history tools, last
        r.server_tools = history_tools.offer(r.server_tools, sess)
        # SPEC §915: the chat board's `board_plan`, last, only with CHAT_BOARD_ENABLED and the person's own switch
        r.server_tools = chatboard.offer(r.server_tools, p, history.channel_of(sess, channel), agent=agent,
                                         channel=channel)
        # SPEC §872: every agent can report a gap to the coding side; plain ERI too, so the block stays the same
        from ..tickets import report as ticket_report      # local: the module registers a tool and imports `tools`
        r.server_tools = ticket_report.offer(r.server_tools, p)
        r.server_tools = public_search.offer(r.server_tools)        # PUBLIC_SEARCH_SUBAGENT, last
        # SPEC §422: an agent with its scratchpad notes on gets agent_notes_rewrite, last (a real turn of
        # that agent only; AgentTurn.allows refuses it again at execution)
        if agent_notes.turn_has_notes(agent):
            r.server_tools = agent_notes_tool.offer(r.server_tools, agent)
        if agent is not None and agent.scoped():
            # SPEC §692 (AGENT_TOOLS_MODE=scoped): declare only what the agent may call (its list, ALWAYS, the
            # general set). Same order as the role's block, so the bytes are stable per agent.
            r.server_tools = [n for n in r.server_tools if agent.allows(n)]
    if getattr(p, "shared_folder", None):
        # SPEC §805.5: only the closed list is declared to the model in a shared folder
        r.server_tools = [n for n in r.server_tools if spaces_mod.tool_allowed(p, n)]
        r.prefetch = [(n, a) for n, a in r.prefetch if n in r.server_tools]
        r.device_tools = []
    if consult and (channel or {}).get(consult_mod.ASK_KEY) and agent is not None \
            and agent.allows(consult_mod.ASK_CALLER) and consult_mod.ASK_CALLER in REGISTRY:
        # SPEC §154.12: the specialist may ask back, only in a consult sub-turn whose session can continue
        r.server_tools = [n for n in r.server_tools if n != consult_mod.ASK_CALLER] + [consult_mod.ASK_CALLER]
    r.device_tools = timers.hide_device_timer(r.server_tools, r.device_tools, agent)
    if device_allowed is not None:
        r.device_tools = [n for n in r.device_tools if n in device_allowed]
    # The person's computer (desktops.py): only an agent that lists the tool explicitly, on the owner's own typed chat.
    r.device_tools = [n for n in r.device_tools if not n.startswith("computer.")]
    if allowed_tools is None and agent is not None and agent.scoped():
        r.device_tools = [n for n in r.device_tools if agent.allows(n, device=True)]
    r.device_tools += desktops.offer(p, sess, agent, client=client, channel=channel, consult=consult,
                                     evaluating=eval_policy.active(channel), interactive_ws=on_event is not None
                                     and device_allowed is None and allowed_tools is None)
    r.prefetch = [(n, a) for n, a in r.prefetch if n in r.server_tools
                  and spaces_mod.tool_allowed(p, n)]
    # SPEC §54.4: no space-wide memory for a project-scoped member (the fast
    # lane and the speculative ask read it too)
    r.brain_intent = r.brain_intent and spaces_mod.tool_allowed(p, "ask_brain")
    # SPEC §76.2: the answer to a Deep Search's clarifying question resumes it.
    resumed = (mode != DEEP_RESEARCH_MODE and answer is None
               and research_brief.pending_fresh(sess))
    deep = mode == DEEP_RESEARCH_MODE or resumed
    # SPEC §712: the tool stays OFFERED in an image-mode turn on purpose: with tool packs on, taking it out
    # would keep the `images` pack out of the session, and the person's «sì» to a paid draft (a later turn
    # with no trigger word) could never reach it. A second call by the model is refused in the handler.
    if deep:
        # SPEC §29.1: the research is started below, never a second time by the model.
        r.server_tools = [n for n in r.server_tools if n != "deep_research"]
        r.prefetch = [(n, a) for n, a in r.prefetch if n != "deep_research"]
    return tr, r, held, resumed, deep


def _select_model(model: Optional[str], agent: Any, r: Any, speaker: Principal, asked_think: bool,
                  thinking: Optional[bool], reasoning_level: Optional[str], busy_model: Optional[str],
                  channel: Optional[dict]) -> tuple:
    """Phase 7: the agent's prefetch limits and the model plus template kwargs of the turn."""
    if agent is not None:
        # Legacy: the offered block stays the role's (prefix cache, SPEC §17.3); with
        # AGENT_TOOLS_MODE=scoped only the agent's tools are declared (SPEC §692). Either way what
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
        from .. import paid_models
        paid_models.ensure_budget(busy_model, speaker.speaker or speaker.user_id)
        model, tkw = busy_model, None
    # 2026-10-25 (C): automatic continuation (approval and follow-ups) uses the
    # default model to avoid reasoning overruns (eri-high reasoned 250 s until
    # max_tokens on 2026-10-24 with a deep response pending approval)
    if (channel or {}).get("auto_resume"):
        model = settings().model_default
        tkw = None
    return model, tkw


def _plan_tools(p: Principal, speaker: Principal, sess: Session, channel: Optional[dict], context: Optional[dict],
                input_kind: str, allowed_tools: Optional[Sequence[str]], agent_servers: bool, agent: Any, proj: Any,
                r: Any, consult: bool, deep: bool, text: str, files: List["attachments.Attachment"], held: Any,
                binding: Any, long_cmd: bool) -> "_ToolPlan":
    """Phase 8: MCP, project, ticket and pack tools after the built-in ones, and the declared tool block."""
    # MCP tools (SPEC §19): LAST, in a stable order, so the prefix up to them
    # (built-in + device tools) stays cached whatever the user connects.
    mcp_allowed = allowed_tools
    if agent_servers and allowed_tools is not None and agent is not None and agent.tools:
        mcp_allowed = list(allowed_tools) + [n for n in agent.tools if is_mcp_selector(n)]
    scoped = allowed_tools is None and agent is not None and agent.scoped()
    if scoped:
        # SPEC §692: only the connectors' tools the agent's list names (an agent-only server it names, or any
        # server's tool by selector); the role's offered MCP tools it does not list stay out of the block
        mcp = [t for t in _orch.mcp_tools_for(p, list(agent.tools)) if agent.allows(t.name)]
    else:
        mcp = _orch.mcp_tools_for(p, mcp_allowed, agent.tools if agent is not None else None)
    if agent is not None and not agent.draft and agent.id:
        mcp = _mcp_registry.drop_denied(mcp, agent.id, p)      # SPEC §891: a tool set to `deny` is not offered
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
    if scoped:
        ticket_names = [n for n in ticket_names if agent.allows(n)]      # SPEC §692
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
    # SPEC §745 (AGENT_TOOL_PACKS=on): a scoped agent's big connectors (e.g. `oapi__media__*`, ~100 tools) become
    # packs too; its built-in tools stay declared. Off by default: the §692 block, byte for byte.
    agent_pk = pmode == "off" and packs_mod.agent_mode_for(
        speaker.user_id, history.channel_of(sess, channel), input_kind=input_kind, closed=allowed_tools is not None,
        agent=agent, space=p.space, consult=consult, car=car) != "off"
    if agent_pk:
        pmode = "dispatch"
    declared_mcp = mcp
    if pmode != "off":
        prof = packs_mod.surface(history.channel_of(sess, channel), input_kind=input_kind, car=car)
        if agent_pk:
            # SPEC §745.8: the threshold counts a connector's tools; the themed split (flag) happens after it
            avail = packs_mod.split(packs_mod.server_only(packs_mod.available([], mcp, prof),
                                                         packs_mod.agent_packs_min()), True)
            if prof == "chat":
                # SPEC §997: a scoped agent listed in CODE_MODE_AGENTS gets `run_code` over ITS connectors (the
                # agent's own list already filtered `mcp`; each bridged call is checked again by `may_call`)
                avail.update(packs_mod.available(code_mode_tools.offer(p, agent), [], prof))
        else:
            # SPEC §997: `run_code` exists only with CODE_MODE on for this person (chat profile, plain ERI), and
            # only as a pack tool: it is never declared, so with the flag off the block is byte for byte as before
            # (dispatch only: the stub module is the text of the pack, native mode has none)
            cm_names = code_mode_tools.offer(p) if prof == "chat" and pmode == "dispatch" else []
            avail = packs_mod.split(packs_mod.available(r.server_tools + ticket_names + cm_names, mcp, prof))
        if avail:
            r.server_tools = packs_mod.core(r.server_tools, avail, pmode)
            packed = {t for ts in avail.values() for t in ts}
            ticket_names = [n for n in ticket_names if n not in packed]
            declared_mcp = [t for t in mcp if t.name not in packed]
            pk = packs_mod.TurnPacks(pmode, avail, session=sess, profile=prof, agent=agent_pk)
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
    return _ToolPlan(mcp, proj, proj_tools, ticket_names, pk, declared_mcp, tools, pinned, pin_at)


def _start_timings(tr: float, model: Optional[str], r: Any, ticket_names: List[str], declared_mcp: List[Any],
                  proj_tools: List[Any], extra_timings: Optional[dict], image: Optional["vision.TurnImage"],
                  files: List["attachments.Attachment"], agent: Any, deep: bool) -> Dict[str, Any]:
    """Phase 9: the turn's timings dict, seeded with route, model and offered tools."""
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
    return timings


def _tool_context(p: Principal, sess: Session, text: str, turn_id: str, channel: Optional[dict], mcp: List[Any], consult: bool,
                  image: Optional["vision.TurnImage"], binding: Any,
                  on_event: Optional[Callable[[dict], Awaitable[None]]], proj: Any, agent: Any) -> tuple:
    """Phase 10: the ToolContext of the turn and its step log."""
    # REST turns have no turn_id: a short one is made up for the log.
    ctx = ToolContext(principal=p, session=sess, user_text=text,
                      turn_id=turn_id or "r" + uuid.uuid4().hex[:8], channel=dict(channel or {}),
                      extra_tools={t.name: t for t in mcp},
                      # SPEC §218: the client's turn id is the same on a re-send; REST has none
                      idem_scope=_idem_scope(turn_id, text, channel, consult))
    ctx.user_image = image
    ctx.trace_id = trace.trace_id()
    if binding is not None and not binding.read_only:
        ctx.conversation = {"id": binding.conversation_id, "owner": binding.owner}
    elif ephemeral.active(channel) and not channel.get("consult"):
        # SPEC §713.5: artifacts need a conversation to belong to: a made-up id the in-memory artifact store alone knows
        ctx.conversation = {"id": "eph-" + sess.id, "owner": p.user_id}
    if binding is not None and getattr(p, "space", None) is not None:
        # fence-removal plan: a conversation that already used the person's data stays tainted
        ctx.tainted = bool(((history.conversation_row(binding.conversation_id) or {}).get("meta") or {})
                           .get("personal_data"))
    ctx.emit = on_event
    ctx.project = proj
    if sources.enabled_for(history.channel_of(sess, channel)):
        # SPEC §37.1: tools number what they return, the answer cites [n]
        ctx.sources = sources.TurnSources()
    ctx.agent_name = agent.name if agent is not None else ""
    ctx.agent_id = agent.id if agent is not None and not agent.draft else ""
    step_log = steps.StepLog(turn_id=turn_id or ctx.turn_id, emit=on_event)
    ctx.steps = step_log
    return ctx, step_log


def prefetch_budget_s() -> float:
    """Longest the whole prefetch (tools, history, knowledge, notes, project folders) may hold a turn,
    `PREFETCH_BUDGET_S`, default 5 s. The Brain memory lane keeps its own, shorter 0.8 s."""
    try:
        return max(0.1, float(os.getenv("PREFETCH_BUDGET_S", "5")))
    except ValueError:
        return 5.0


async def _bounded(aw: Any, label: str, deadline: float, timings: Dict[str, Any]) -> Any:
    """Await one prefetch block until the shared `deadline` (monotonic). Fail-open: a block that is late or
    raises is dropped (None), a single log line says which, and the turn goes on without it."""
    left = max(0.05, deadline - time.perf_counter())
    try:
        return await asyncio.wait_for(aw, timeout=left)
    except asyncio.CancelledError:
        raise
    except asyncio.TimeoutError:
        log.warning("prefetch %s timed out (budget %.1fs): the turn goes on without it", label, prefetch_budget_s())
        timings.setdefault("prefetch_timeouts", []).append(label)
    except Exception as e:  # noqa: BLE001 - fail-open: a prefetch helper must never fail the turn
        log.warning("prefetch %s failed (%s): the turn goes on without it", label, type(e).__name__)
        timings.setdefault("prefetch_errors", []).append(label)
    return None


async def _prefetch_blocks(s: Any, p: Principal, speaker: Principal, sess: Session, text: str, channel: Optional[dict],
                          prompt_variant: str, input_kind: str, r: Any, ticket_names: List[str], proj_tools: List[Any],
                          declared_mcp: List[Any], ctx: ToolContext, pk: Any, agent: Any, proj: Any, reach: List[str],
                          long_cmd: bool, deep: bool, resumed: bool, shared: Any, files: List["attachments.Attachment"],
                          image: Optional["vision.TurnImage"], timings: Dict[str, Any], step_log: Any) -> tuple:
    """Phase 11: the system prompt and the data blocks (Brain, prefetched tools, agent knowledge, hints) for the user message."""
    # Brain prefetch only for personal questions; the full /v1/ask starts
    # early only if there is no other, more specific intent (home,
    # weather, web...), because it costs real CPU (rerank) even when unused.
    # In parallel, the read-only tools the router foresaw.
    tp = time.perf_counter()
    deadline = tp + prefetch_budget_s()
    # SPEC §111: the clarify rule where ask_user is offered (constant per client).
    # SPEC §114: style by client, abilities from what this turn offers, the
    # sources and tone rules inside (persona last), all constant per profile.
    sys_task = asyncio.create_task(prompt.system_prompt(
        p, prompt_variant, clarify=ask_user.NAME in r.server_tools,
        client=history.channel_of(sess, channel),
        offered=r.server_tools + ticket_names + [t.name for t in proj_tools],
        device=r.device_tools, mcp=declared_mcp, cite=ctx.sources is not None,
        irony=_ironic(speaker, sess, channel, input_kind, prompt_variant),
        packs_index=packs_mod.index_block(pk.avail, pk.mode, pk.profile, pk.agent) if pk is not None else "",
        packed=sorted(pk.tools()) if pk is not None else ()))
    know_task = (asyncio.create_task(agents.knowledge_block(agent, p.user_id, text))
                 if agent is not None and agent.knowledge else None)
    notes_task = (asyncio.create_task(agent_notes.load_block(agent, ctx))
                  if agent_notes.turn_has_notes(agent) else None)
    proj_task = (asyncio.create_task(project_folders.context_block(proj, reach, text))
                 if proj is not None else None)
    # SPEC §851: with the history tools offered (flag on, block summary in the context) the harness looks the
    # message up in the folded part first, instead of waiting for the model to decide to call search_history.
    hist_task = (asyncio.create_task(history_tools.prefetch_block(ctx, text))
                 if s.prefetch and history_tools.SEARCH in r.server_tools else None)
    brain_task = None
    if r.brain_intent and s.prefetch:
        specific = [g for g in r.groups if g not in ("brain", "contacts", "remember")]
        if not specific and "ask_brain" in r.server_tools:
            start_speculative_ask(ctx, text)
        if not specific:
            t_pre = time.perf_counter()
            brain_task = asyncio.create_task(
                asyncio.wait_for(fast_lane(ctx, prefetch_query(text, sess), per_user=4), timeout=0.8))
    pre_tasks = [asyncio.create_task(warmcache.exec_cached(ctx, {"id": f"pre{i}", "function": {
        "name": n, "arguments": json.dumps(a)}}, _orch._exec_tool)) for i, (n, a) in enumerate(r.prefetch)
        if n in REGISTRY] if s.prefetch else []
    blocks: List[str] = []
    if brain_task is not None:
        try:
            mems = prefetch_safe(await brain_task)       # SPEC §727
            if mems:
                ctx.has_private_context = True       # audit V4-C1
                _voice.live_mem_hit(ctx, mems)          # SPEC §221: ids and scores only
                # SPEC §163: remembered, not read — a document wins
                blocks.append("[From the Brain, most relevant memories (may be incomplete "
                              "or outdated). A document wins only on the numbers, dates and clauses of "
                              "that document, never on facts or preferences of the person; «from document» "
                              "does not make a fact about the person true. «not confirmed» means nobody said "
                              "it: do not state it as known, name the source and ask:\n"
                              # SPEC §693: a memory written under a hostile content is data
                              + (untrusted.wrap_untrusted("ERI Brain (memories)", fmt_memories(mems, 6))
                                 or fmt_memories(mems, 6)) + "]")
            timings["prefetch_mem"] = {"ok": True, "ms": round((time.perf_counter() - t_pre) * 1000), "n": len(mems or [])}
        except (asyncio.TimeoutError, ApiError) as e:
            # N12: a timeout used to be invisible; now the trace says the prefetch ran and failed
            if isinstance(e, asyncio.TimeoutError):
                log.warning("prefetch brain memories timed out (budget 0.8s): the turn goes on without them")
            timings["prefetch_mem"] = {"ok": False, "ms": round((time.perf_counter() - t_pre) * 1000),
                                       "timeout": isinstance(e, asyncio.TimeoutError),
                                       "err": None if isinstance(e, asyncio.TimeoutError) else e.code}
    if pre_tasks:
        done, pending = await asyncio.wait(pre_tasks, timeout=max(0.05, deadline - time.perf_counter()))
        for t in pending:
            t.cancel()
        if pending:
            log.warning("prefetch tools timed out (budget %.1fs): %d of %d dropped, the turn goes on",
                        prefetch_budget_s(), len(pending), len(pre_tasks))
            timings.setdefault("prefetch_timeouts", []).append("tools")
        results = []
        for t in pre_tasks:
            if t in done and not t.cancelled() and t.exception() is None:
                results.append(t.result())
    else:
        results = []
    for _cid, name, out, ok, ms, entry in results:
        timings["tools"].append({**entry, "prefetch": True})
        if ok:
            blocks.append(f"[Already read ({name}):\n{out}]")
            if name not in PUBLIC_TOOLS:
                ctx.has_private_context = True       # audit V4-C1
    if hist_task is not None:
        hb = await _bounded(hist_task, "history", deadline, timings)
        if hb:
            blocks.append(hb)
            ctx.has_private_context = True           # audit V4-C1
    if know_task is not None:
        kb = await _bounded(know_task, "knowledge", deadline, timings)
        if kb:
            blocks.append(kb)
            ctx.has_private_context = True           # audit V4-C1
    if notes_task is not None:
        nb = await _bounded(notes_task, "notes", deadline, timings)
        if nb:
            blocks.append(nb)
            ctx.has_private_context = True
    if proj_task is not None:
        pb = await _bounded(proj_task, "project", deadline, timings)
        if pb:
            blocks.append(pb)
            ctx.has_private_context = True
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
        hb = consult_mod.hint_block(p, text, session=sess, mark=True,
                                    can_ask=ask_user.NAME in r.server_tools)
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
    elif ctx.image_mode:
        blocks.append(await _image_block(ctx, step_log, timings, text, agent))
    if ephemeral.active(channel):
        blocks.append(secret_card.SETUP_BLOCK if getattr(sess, "setup", False) else ephemeral.BLOCK)   # SPEC §713 / §838
    brain_block = "\n".join(blocks)
    system = await sys_task
    timings["prefetch"] = round((time.perf_counter() - tp) * 1000, 1)
    return brain_block, system


async def _compose_message(p: Principal, sess: Session, context: Optional[dict], channel: Optional[dict], input_kind: str,
                           image: Optional["vision.TurnImage"], files: List["attachments.Attachment"], held: Any, text: str,
                           model: Optional[str], r: Any, mcp: List[Any], agent: Any, binding: Any, quote: Any,
                           ctx: ToolContext, brain_block: str, pinned: str, pin_at: str, pk: Any = None) -> tuple:
    """Phase 12: the user message body (context, agent, history, Brain, files, quote, text)."""
    # Everything that changes on every turn (time, screen text, image)
    # goes in the user message, NEVER in the system prompt: tools + system
    # stay byte-for-byte identical and llama.cpp reuses them from the cache.
    ctx_block = prompt.context_block(context)
    if p.space is not None:
        # SPEC §53: the space's instructions, in the user message (never the
        # system prompt: it stays constant per space).
        ctx_block += "\n" + prompt.space_block(p.space)
    if input_kind == "voice":
        # what Whisper heard, maybe wrong: IDENTITY says to ask, not to guess
        ctx_block += "\n" + prompt.VOICE_NOTE
        if ctx.live_voice:
            # SPEC §892: a live spoken conversation of a chat client: speech, not Markdown. In the user
            # message (never the system prompt: the cache), and the history keeps only `asked`.
            ctx_block += "\n" + _voice.style_note(consult=consult_mod.NAME in r.server_tools,
                                                 artifact=artifact_tool.NAME in r.server_tools)
    img_line = vision.label(image, (context or {}).get("foreground_app")) if image else ""
    # Files: only the line with the names stays in the history; the list and
    # the content live in THIS turn's message. On the next turn (within the
    # TTL) a line reminds the model that the files are still there.
    file_line = attachments.short_line(files, reopen="attachment_view" in (r.server_tools or []))
    if files or held:
        ctx.has_private_context = True               # audit V4-C1: the person's own files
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
    _themed = pk.avail if pk is not None and pk.agent and any("." in k for k in pk.avail) else None
    agent_block = (agents.turn_block(agent, r.server_tools + r.device_tools + [t.name for t in mcp],
                                     r.device_tools, continues=bool(sess.history or sess.summary),
                                     packed=_themed)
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
    return asked, body, user_msg, window, wsrc


async def _fit_context(sess: Session, model: Optional[str], tools: List[Any], tkw: Any, system: str, user_msg: str, body: str,
                       image: Optional["vision.TurnImage"], binding: Any, pinned: str, pin_at: str, pk: Any,
                       window: int, on_status: StatusCb, on_event: Optional[Callable[[dict], Awaitable[None]]],
                       turn_id: str, timings: Dict[str, Any]) -> tuple:
    """Phase 13: fit the history in the model's window (condensing if needed) and build the messages."""
    # A single image in the prompt: if a new one arrives (turn-based video
    # call, new screenshot) the previous one becomes a placeholder at once.
    # Two images cost ~900 extra tokens (3.8 s to first audio against 1.4).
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
    return messages, pinned, condensed


async def _build_state(tools: List[Any], model: Optional[str], r: Any, ctx: ToolContext, t0: float, turn_id: str,
                      asked: str, image: Optional["vision.TurnImage"], files: List["attachments.Attachment"],
                      timings: Dict[str, Any], binding: Any, input_kind: str, client: str, agent: Any,
                      answer: Optional[Dict[str, Any]], deep: bool, tkw: Any, step_log: Any, window: int,
                      condensed: Dict[str, Any], pinned: str, pin_at: str, quote: Any, quote_ext: Any,
                      messages: List[Dict[str, Any]]) -> TurnState:
    """Phase 14: the TurnState the loop runs on."""
    st = TurnState(messages=messages, tools=tools, model=model, route=r, ctx=ctx, t0=t0,
                   turn_id=turn_id, user_compact=asked, user_image=image,
                   user_index=len(messages) - 1, timings=timings, binding=binding,
                   attachments_meta=(await asyncio.to_thread(_attachments_meta, files, image)
                                     if (files or image is not None) else []), input_kind=input_kind,
                   client=client,
                   agent=agent, ask_answer=answer, mode=DEEP_RESEARCH_MODE if deep else (IMAGE_MODE if ctx.image_mode else None),
                   template_kwargs=tkw, steps=step_log, ctx_window=window,
                   ctx_est=budget.estimate(messages, tools), ctx_condensed=condensed,
                   tool_shadow=tool_archive.new_shadow(),
                   user_pinned=pinned, user_pinned_at=pin_at, reply_quote=quote, reply_ext=quote_ext)
    return st


def _resolve_style(binding: Any, requested: Any) -> Optional[int]:
    """SPEC §842: the Style stop of the turn. The one the client sent (it is then kept on the chat, so another device
    and a regeneration see it), else the chat's own, else its project's default; None = none = stop 0. Junk is 0."""
    from .. import model_sampling
    if binding is None:
        return model_sampling.stop(requested) if requested is not None else None
    meta = binding.meta if isinstance(binding.meta, dict) else {}
    if requested is not None:
        n = model_sampling.stop(requested)
        try:
            binding.meta = {**meta, "style": n}              # a NEW chat is created with it
            if not binding.new:
                store = history.store()
                conv = store.get_conversation(binding.conversation_id)
                if conv is not None and (conv.get("meta") or {}).get("style") != n:
                    store.update_conversation(conv["id"], {"meta": {**(conv.get("meta") or {}), "style": n}})
        except Exception:  # noqa: BLE001 - not kept: this turn still uses it
            log.warning("style not stored on the conversation", exc_info=True)
        return n
    try:
        if not binding.new:
            conv = history.store().get_conversation(binding.conversation_id) or {}
            if isinstance((conv.get("meta") or {}).get("style"), int):
                return model_sampling.stop(conv["meta"]["style"])
        if binding.project_id:
            ds = (history.store().get_project(binding.project_id) or {}).get("default_style")
            if isinstance(ds, int):
                return model_sampling.stop(ds)
    except Exception:  # noqa: BLE001 - an unreadable store: the model's default
        log.warning("style not read", exc_info=True)
    return None


def _finish_state(st: TurnState, sess: Session, speaker: Principal, ctx: ToolContext, tools: List[Any], window: int,
                  wsrc: Any, timings: Dict[str, Any], client: str, input_kind: str, pk: Any, pin_at: str,
                  model: Optional[str], busy_wait: bool, consult: bool, channel: Optional[dict]) -> None:
    """Phase 15: sampling, busy-offer flags and the telemetry the per-step trace reads."""
    ctx.may_call = lambda n: _callable(st, n) and _agent_ok(st, n, sess)
    from .. import chat_prefs, model_registry, sampling
    st.sampling = sampling.explicit(chat_prefs.get(model_registry.caller(speaker)[0]), "chat")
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
        _voice.live_route(ctx, pk.loaded, pk.profile, ctx.agent_name, model,
                      timings.get("tools_tokens"))      # SPEC §221
        timings["use_tool_errors"] = 0
        if pin_at == "tail":
            timings["pack_placement"] = "tail"
    ctx.messages = st.messages



async def _filing_stop(p: Principal, sess: Session, text: str, channel: Optional[dict]):
    """SPEC §999.7: the chat/voice kill switch of the filing assistant (code at the start of the turn). None for every other message."""
    if not os.getenv("FILING_MODE", "").strip() or os.getenv("FILING_MODE", "").strip().lower() == "off":
        return None                                  # the common case costs one env read: the filer's modules are not even imported
    from ..filing import chat as filing_chat
    from ..lang import person_language
    return await filing_chat.handle(p, sess, text, lang=person_language(p.user_id)[:2], channel=channel)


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
                     image_model: Optional[str] = None,
                     agent_draft: Optional[Dict[str, Any]] = None,
                     agent_servers: bool = False,
                     deep: bool = False,
                     thinking: Optional[bool] = None,
                     reasoning_level: Optional[str] = None,
                     consult: bool = False,
                     reply_to: Optional[str] = None,
                     style: Any = None) -> TurnResult:
    """One turn. `reply_to` (SPEC §350): id of the earlier message of this
    conversation the user answers (reply_quote.py). The P9 (channels) parameters:

    - `allowed_tools`: CLOSED set of server tools for the channel's profile
      (None = all, like the app). The canonical tools keep the `CANONICAL`
      order, the channel's own ones (e.g. `leave_message`) go last: for the
      same profile the prefix is byte-for-byte identical and stays cached.
    - `device_allowed` (SPEC §189.30): the phone tools a pill profile keeps
      (None = all the hello announced).
    - `prompt_variant`: system prompt variant (prompt.VARIANTS).
    - `channel`: channel data for the tools (sender, chat...): it does NOT
      enter the prompt.
    Without `ask_brain` among the tools the Brain prefetch is not done
    either: a profile without data access must not receive data through the
    back door.

    `files` (Share with ERI): files attached to the turn. They stay in the
    session for `ATTACH_TTL_S`; their text (if readable) enters ONLY this
    turn's user message; an image among the files also goes to the model as
    an image, if the turn does not already have one.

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
    # SPEC §713: a temporary chat. What it does not take is refused BEFORE anything runs; the flag then travels in the
    # channel (a sub-turn inherits it), the phone tools and Deep Search are off, and the log never carries an argument.
    eph = bool(getattr(sess, "ephemeral", False)) or ephemeral.active(channel)
    quiet = None
    if eph:
        ephemeral.check_turn(mode=mode, agent_id=agent_id, agent_draft=agent_draft,
                             regenerate_of=regenerate_of, conversation_id=conversation_id,
                             ask_answer=ask_answer, reply_to=reply_to)
        ephemeral.begin(sess, parent_id)
        parent_id = None                  # the tree is the session's own: nothing below may read it as a stored conversation
        channel = {**(channel or {}), ephemeral.KEY: True}
        deep = False
        quiet = ephemeral.QUIET.set(True)
    tr_tok = trace.begin(inherit=consult)        # a consult sub-turn continues its caller's trace
    try:
        return await _start_turn(
            p, sess, text, context, model, on_delta, on_status, turn_id, t0, extra_timings, image, allowed_tools,
            device_allowed, prompt_variant, channel, files, conversation_id, parent_id, regenerate_of, input_kind,
            client, agent_id, on_event, ask_answer, mode, image_model, agent_draft, agent_servers, deep, thinking,
            reasoning_level, consult, reply_to, eph, style)
    finally:
        trace.end(tr_tok)
        if quiet is not None:
            ephemeral.QUIET.reset(quiet)


async def _start_turn(p, sess, text, context, model, on_delta, on_status, turn_id, t0, extra_timings, image,
                      allowed_tools, device_allowed, prompt_variant, channel, files, conversation_id, parent_id,
                      regenerate_of, input_kind, client, agent_id, on_event, ask_answer, mode, image_model,
                      agent_draft, agent_servers, deep, thinking, reasoning_level, consult, reply_to,
                      eph, style=None) -> TurnResult:
    """The body of `start_turn` (the wrapper above only applies the temporary-chat rules, SPEC §713)."""
    s = settings()
    text, answer, long_cmd, deep, asked_think, files, image, shared = _prepare_input(
        text, ask_answer, deep, files, image, context)
    if sess.pending is not None:
        # A new turn abandons the previous turn's unresolved device_actions.
        suspended.discard(suspended.scope_of(sess.pending.ctx.principal), sess.pending.turn_id)
        await desktops.cancel_session(sess)     # what the person's computer still holds for the abandoned turn
        sess.pending = None
    # Before anything reads sess.history: binding may reload it from the store.
    # Shared accounts the caller belongs to (registry, cached): a member may
    # continue a conversation of the shared account (SPEC §16.6).
    acc = await history.access(p)
    before = sess.history
    # SPEC §162: an eval turn is never recorded (no conversation, so no memory
    # episode either) and runs read-only tools only (`eval_policy`).
    # SPEC §915: a chat-board card is a clean sub-turn, like an eval or a consult: nothing is recorded
    binding = None if consult or eph or eval_policy.active(channel) or (channel or {}).get("board_card") else history.prepare_turn(
        p, sess, channel, conversation_id, parent_id, regenerate_of, acc=acc)
    # SPEC §16.8.2: a cancel can land ANYWHERE in the turn, from the
    # first prefetch to the last LLM step: the request is recorded no
    # matter which await it hits (st is None until the state exists).
    quote, quote_ext = _resolve_quote(binding, reply_to, channel)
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
        text, busy_model, busy_wait = _busy_override(p, sess, text, answer)
        agent, text = _resolve_agent(p, sess, text, channel, acc, binding, agent_draft, agent_id,
                                     allowed_tools, consult)
        # SPEC §814: a builder agent (ERI Architect) only for the owner on the web or desktop login, and a secret
        # pasted in its chat becomes a vault reference here, before the history, the title, the memory or the model
        text, shown = turnguard.check(p, agent, text)
        if shown is not None and on_event is not None:
            await on_event({"type": "user_text_redacted", "turn_id": turn_id, "text": shown})
        proj, speaker, p, reach = await _bind_scope(p, acc, binding)
        if on_event is not None and binding is not None:
            # The conversation is known from here on (SPEC §16.8): a client that
            # disconnects can re-attach to the turn by its conversation_id.
            await on_event({"type": "turn_started", "turn_id": turn_id,
                            "conversation_id": binding.conversation_id})
        if budget.is_manual(text):
            # SPEC §34.2: «/compatta» condenses now; no model turn, nothing recorded
            return await _manual_condense(speaker, sess, binding, model, on_status, on_event,
                                          turn_id, t0)
        fl = None if (consult or eph) else await _filing_stop(p, sess, text, channel)
        if fl is not None:
            # SPEC §999.7: «smetti di archiviare» is a kill switch, so it is code, not a model choice: one line, a Yes/No, nothing recorded
            return TurnResult(sess.id, fl.text, [], {}, confirm=fl.confirm)
        tr, r, held, resumed, deep = await _route_turn(
            s, p, sess, text, files, channel, allowed_tools, device_allowed, agent, agent_servers,
            mode, answer, deep, client, on_event, consult)
        if eph and getattr(sess, "setup", False):
            # The Settings chat: a CLOSED toolset (SPEC §838), nothing else of ERI is reachable from it
            r.server_tools = secret_card.setup_tools(sess)
            r.prefetch = []
        elif eph:
            # SPEC §713: only the read-only tools are even declared (the refusal in `_exec_tool` is the guarantee)
            r.server_tools = [n for n in r.server_tools if ephemeral.allowed(n) and n != ephemeral.CONFIRM]
            if any(n in ephemeral.DRAFTED for n in r.server_tools):
                r.server_tools.append(ephemeral.CONFIRM)       # the one way a draft runs (SPEC §713.7)
            r.prefetch = [(n, a) for n, a in r.prefetch if ephemeral.allowed(n)]
        model, tkw = _select_model(model, agent, r, speaker, asked_think, thinking, reasoning_level,
                                   busy_model, channel)
        plan = _plan_tools(p, speaker, sess, channel, context, input_kind, allowed_tools,
                           agent_servers, agent, proj, r, consult, deep, text, files, held, binding, long_cmd)
        proj, pk, pinned, pin_at = plan.proj, plan.pk, plan.pinned, plan.pin_at
        timings = _start_timings(tr, model, r, plan.ticket_names, plan.declared_mcp, plan.proj_tools,
                                 extra_timings, image, files, agent, deep)
        ctx, step_log = _tool_context(p, sess, text, turn_id, channel, plan.mcp, consult, image,
                                      binding, on_event, proj, agent)
        ctx.model = model or ""
        ctx.voice = input_kind == "voice"          # SPEC §843.3: no tool retries on a voice turn
        ctx.live_voice = _voice.style_is_live(context, input_kind)          # SPEC §892
        if _image_turn(mode, deep, consult, text):
            # SPEC §712: the composer's image mode — the server draws, the model only acknowledges
            ctx.image_mode, ctx.image_model = True, (image_model or "")[:120]
            timings["mode"] = IMAGE_MODE
        brain_block, system = await _prefetch_blocks(
            s, p, speaker, sess, text, channel, prompt_variant, input_kind, r, plan.ticket_names,
            plan.proj_tools, plan.declared_mcp, ctx, pk, agent, proj, reach, long_cmd, deep, resumed,
            shared, files, image, timings, step_log)
        asked, body, user_msg, window, wsrc = await _compose_message(
            p, sess, context, channel, input_kind, image, files, held, text, model, r, plan.mcp, agent,
            binding, quote, ctx, brain_block, pinned, pin_at, pk)
        messages, pinned, condensed = await _fit_context(
            sess, model, plan.tools, tkw, system, user_msg, body, image, binding, pinned, pin_at, pk,
            window, on_status, on_event, turn_id, timings)
        st = await _build_state(plan.tools, model, r, ctx, t0, turn_id, asked, image, files,
                                timings, binding, input_kind, client, agent, answer, deep, tkw,
                                step_log, window, condensed, pinned, pin_at, quote, quote_ext, messages)
        _finish_state(st, sess, speaker, ctx, plan.tools, window, wsrc, timings, client, input_kind,
                      pk, pin_at, model, busy_wait, consult, channel)
        st.style = _resolve_style(binding, style)
        return await _run_guarded(sess, st, on_delta, on_status)
    except asyncio.CancelledError:
        note_interrupted(st, client=client, sess=sess, binding=binding,
                         text=text, input_kind=input_kind)
        raise
