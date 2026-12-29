# SPDX-License-Identifier: MPL-2.0
"""The agentic loop: one LLM step, the `_run` driver (tool rounds, step limits, loop
guards, verification, summaries) and end-of-turn bookkeeping."""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from .. import ephemeral, llm_telemetry, reply_quote, agents, llm, memory_end, project_folders, steps, thinking
from .. import secret_card, tool_aliases, user_texts
from ..history import service as history
from ..tools import packs as packs_mod
from ..tools import code_mode as code_mode_tools
from ..config import settings
from ..errors import ApiError
from ..tool_core import ToolContext
from ..artifacts import tool as artifact_tool
from .. import tool_archive, toollog
from .. import voice as _voice
from brain_core import llm_guard
from .. import ask_user, busy_offer, sources, suspended, timers, toolcall_text, verify
from .. import here as here_mod
from .. import context as budget
from ..agents import consult as consult_mod

from ..lazy_facade import lazy_module

_orch = lazy_module("assist.orchestrator")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from .context import _compact_turn, _for_llm, _max_tokens, _thought_echo, _tool_images_message, _usage_after
from .state import DeltaCb, STATUS_TEXT, Session, StatusCb, TurnResult, TurnState, _confirm_text, log
from . import tooling as _orch_tooling
from .tooling import short_name, _agent_ok, _device_guard, _device_requests, _pack_call, _parse_args, _refuse, _reject_args, _shown


_BACKGROUND: set = set()


# A transient last line for one step (never stored in the history).
LAST_STEP_NOTE = ("[Step limit of this turn reached: call no more tools. Answer now with what "
                  "you have; if something is left to do, say so and ask whether to go on.]")
# A consulted specialist (SPEC §117) answers ERI, not the person: «ask whether to go on» reached the person as
# «Dimmi se vuoi che proceda» after every few reads of one file. It hands back what it has and what is left.
CONSULT_LAST_STEP_NOTE = ("[Step limit of this consultation reached: call no more tools. Answer ERI now with "
                          "everything you found (quote what matters) and say exactly what is left and where to "
                          "resume (e.g. the file and offset). Do not ask whether to go on: ERI decides.]")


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


async def _guard_skip(ctx: Any, call: dict, msg: str) -> tuple:
    """A call the loop guard does not run (same page again, too many failed reads)."""
    name = (call.get("function") or {}).get("name", "")
    entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "refused", None, None, 0,
                         False, "tool.looping")
    return (call.get("id") or "", name, msg, False, 0, entry)


LOOP_SKIPPED = "Not executed: this call repeats earlier ones; the tool is stopped for this turn."


# N8: a paid model's turn that reached PAID_TURN_MAX_COST answers with what it has.
SPEND_NOTE = ("[The cost limit of this turn is reached. Answer now, without tools, with what you already have, "
              "and say what is left undone.]")


def _paid_turn_cap() -> float:
    try:
        return max(0.0, float(os.getenv("PAID_TURN_MAX_COST", "3")))
    except ValueError:
        return 3.0


def _spend_check(st: TurnState) -> None:
    """N8, after each step of a PAID model: write the usage so far (a turn that is cancelled or fails later has already
    been billed by the provider), stop the loop at the per-turn ceiling, and refuse to go on when the monthly budget
    is used up (the check used to run only once, at the start of the turn). Local models: nothing."""
    from .. import model_registry, paid_models
    try:
        if not model_registry.is_paid(st.model):
            return
    except Exception:  # noqa: BLE001 - an unreadable registry means local
        return
    _record_paid(st)
    cost = float((st.timings.get("paid") or {}).get("cost") or 0)
    cap = _paid_turn_cap()
    if cap and cost >= cap and not st.spend_stop:
        st.spend_stop = True
        st.timings["spend_stop"] = round(cost, 6)
        log.warning("paid turn %s reached its cost ceiling (%.4f >= %.4f): wrap-up step", st.turn_id, cost, cap)
    who = st.ctx.principal.speaker or st.ctx.principal.user_id
    paid_models.ensure_budget(st.model, who)           # 402 models.budget_exceeded: the turn ends, usage is kept


# N3: an answer cut by max_tokens (finish_reason=length) with text and no call is CONTINUED, up to LLM_CONTINUE_MAX
# times, instead of ending mid-sentence in silence.
CONTINUE_NOTE = ("[Your previous message was cut off by the length limit. Continue exactly where it stopped: "
                 "no preface, no repetition, no apology.]")


def _continue_max() -> int:
    try:
        return max(0, int(os.getenv("LLM_CONTINUE_MAX", "2")))
    except ValueError:
        return 2


LENGTH_RETRY_NOTE = ("[The previous step ran out of room reasoning without answering: reason "
                     "briefly and answer.]")


# The last step's answer still held a tool call (not executable any more).
STOPPED_TEXT = None      # N13: `user_texts.t("stopped_before", tools=...)`, in the person's language


# ── SPEC §751: the packs safety net ──────────────────────────────────────────────────────────────────────
FALLBACK_HOLD_CHARS = 120


def _fallback_on() -> bool:
    return os.environ.get("PACKS_FALLBACK", "").strip().lower() not in ("0", "off", "false", "no")


def _fallback_possible(st: TurnState, last: bool) -> bool:
    return (not last and not st.packs_fallback and st.ctx.packs is not None and _fallback_on())


def _packs_fallback(st: TurnState, content: str) -> bool:
    """The step ended with no tool call and says a tool is missing (or says nothing): load the pack(s) the
    request needs, as if the model had called `load_tools`, and let it go on — once per turn. True = continue
    the loop (the refusal is dropped, never shown)."""
    pk = st.ctx.packs
    if not _fallback_possible(st, False) or pk is None:
        return False
    refusal = packs_mod.says_no_tool(content)
    if not (refusal or not content.strip()):
        return False
    st.packs_fallback = True
    unloaded = [pid for pid in pk.avail if pid not in pk.loaded]
    asked = f"{st.user_compact}\n{content}"
    ids = [pid for pid in packs_mod.preload_generous(asked, getattr(st.route, "groups", ()), pk.avail, pk.profile)
           if pid in unloaded]
    if not ids:
        ids = [pid for pid in unloaded if not pid.startswith(tuple(packs_mod.SERVER_PREFIX.values()))] or unloaded
    for pid in ids:
        pk.load(pid, "fallback")
        _voice.live_pack(st.ctx, pid, True, "fallback")
    if ids:
        body = (packs_mod.text(ids, pk.avail) if pk.mode == "dispatch" else packs_mod.native_text(ids))
    else:
        body = f"All packs are loaded already. {pk._listing()}"
    if pk.mode != "dispatch" and pk.new_native:
        st.tools = st.tools + packs_mod.schemas_for(pk.take_native(), pk.avail,
                                                    [(t.get("function") or {}).get("name") for t in st.tools])
    cid = "call_" + uuid.uuid4().hex[:12]
    st.messages.append({"role": "assistant", "content": "", "tool_calls": [{
        "id": cid, "type": "function",
        "function": {"name": packs_mod.LOAD, "arguments": json.dumps({"packs": ids or list(pk.loaded)})}}]})
    st.messages.append({"role": "tool", "tool_call_id": cid, "content": (
        body + "\nThe tools you need ARE available: they are above. Do the person's request now with them "
        "(use_tool(name, args)); do not say a tool is missing.")})
    st.timings["packs_fallback"] = {"loaded": ids, "why": "refusal" if refusal else "empty"}
    log.warning("packs: fallback after %s, loaded %s", "refusal" if refusal else "empty step", ids or "-")
    return True


async def _llm_step(st: TurnState, tools: Optional[List[dict]], on_delta: DeltaCb) -> Dict[str, Any]:
    max_tokens = _max_tokens(st.model, tools, st.max_tokens_floor, st.template_kwargs)
    rid = f"r{st.step}"
    note = st.step_note
    sent = (_for_llm(st.messages) + ([{"role": "assistant", "content": st.cont_text.rstrip()}] if st.cont_text else [])
            + ([{"role": "user", "content": note}] if note else []))
    # The person's own choice of model for this turn (SPEC 73): the privacy gate lets exactly it through.
    with llm.turn_model(st.model):
        return await _llm_step_inner(st, tools, on_delta, max_tokens, rid, sent)


async def _llm_step_inner(st: TurnState, tools: Optional[List[dict]], on_delta: DeltaCb, max_tokens: int,
                          rid: str, sent: List[dict]) -> Dict[str, Any]:
    if on_delta is None:
        res = await llm.chat(sent, tools, st.model, max_tokens, template_kwargs=st.template_kwargs,
                             think_budget=settings().thinking_budget_tokens)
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
                                    template_kwargs=st.template_kwargs,
                                    think_budget=settings().thinking_budget_tokens):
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
            "max_tokens": max_tokens, "thinking_budget": final.get("thinking_budget")}


TRUNCATED_NOTE = ("Answer now, briefly and without tools, with what you already have: "
                  "summarise the tool results above and say what is missing.")


def _truncated_text(st: TurnState) -> str:
    """What the person reads when even the summary step gave nothing: the
    real reason and the tools that ran (2026-10-25), never a bare «Scusa»."""
    lines = [f"- {t.get('name') or t.get('tool') or '?'}: {user_texts.t('tool_ok') if t.get('ok') else user_texts.t('tool_err')}"
             for t in st.timings.get("tools") or []]
    tail = ("\n\n" + user_texts.t("gathered") + "\n" + "\n".join(lines)) if lines else ""
    return user_texts.t("no_answer_budget") + tail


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
        res = await llm.chat(messages, None, s.model_default, budget_tokens, timeout=60,
                             template_kwargs=llm_guard.no_thinking())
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
        await asyncio.sleep(_orch.CONTEXT_KV_WAIT_S)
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
            last = st.step >= max_steps or st.loop_wrapup is not None or st.spend_stop
            st.step += 1
            # The last step offers no tools: say so, or the model still writes
            # a call — as text, since nothing can parse it (2026-10-14).
            # SPEC §155: one step before, a warning to keep what is essential.
            st.step_note = (LOOP_WRAPUP_NOTE.format(tool=st.loop_wrapup.rsplit("__", 1)[-1])
                            + (LOOP_HELP_HINT if st.second_opinion_ok else "")
                            if st.loop_wrapup else
                            SPEND_NOTE if st.spend_stop else
                            (CONSULT_LAST_STEP_NOTE if (st.ctx.channel or {}).get("consult") else LAST_STEP_NOTE)
                            if last and st.step > 1 else
                            LENGTH_RETRY_NOTE if st.length_retried and not st.length_retry_done
                            else CONTINUE_NOTE if st.cont_text and not last
                            else NEAR_LAST_STEP_NOTE if max_steps >= 3 and st.step == max_steps
                            else None)
            if st.step_note == LENGTH_RETRY_NOTE:
                st.length_retry_done = True
            streamed = [0]
            # SPEC §751: while the safety net may still fire, the first characters of an answer are held back
            # (a «I have no tool» is dropped, never shown); the rest streams as before
            gate = {"hold": _fallback_possible(st, last) and on_delta is not None, "buf": []}

            async def step_delta(d: str, _n: List[int] = streamed, _g: Dict[str, Any] = gate) -> None:
                if _g["hold"]:
                    _g["buf"].append(d)
                    joined = "".join(_g["buf"])
                    if len(joined) < FALLBACK_HOLD_CHARS or packs_mod.says_no_tool(joined):
                        return
                    _g["hold"], _g["buf"] = False, []
                    d = joined
                _n[0] += 1
                await on_delta(d)

            offer_tok = llm.BUSY_OFFER.set(st.busy_offer_ok and st.step == 1)
            samp_tok = llm.SAMPLING.set(st.sampling or None)
            surf_tok = llm.SURFACE.set("chat")
            style_tok = llm.STYLE.set(st.style)
            try:
                info = await _orch._llm_step(st, None if last else st.tools,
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
                llm.SURFACE.reset(surf_tok)
                llm.STYLE.reset(style_tok)
            msg = info["message"]
            held = "".join(gate["buf"]) if gate["hold"] else ""
            u = info.get("usage") or {}
            entry = {"step": st.step, "ms": info["ms"],
                     # prefix fingerprints: if they change between turns, the prompt
                     # cache cannot work (cached_tokens diagnosis)
                     "prefix_fp": _fingerprint(st),
                     "reasoning": _reasoning_label(st),
                     "prompt_tokens": u.get("prompt_tokens"),
                     "completion_tokens": u.get("completion_tokens")}
            if info.get("first_token_ms") is not None:
                entry["first_token_ms"] = info["first_token_ms"]
            if info.get("finish_reason"):
                entry["finish_reason"] = info["finish_reason"]
            if info.get("thinking_budget"):
                # SPEC §696: the reasoning was closed by the budget (tokens at the cut)
                entry["thinking_budget"] = info["thinking_budget"]
                st.timings.setdefault("thinking_budget", info["thinking_budget"])
            cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
            if cached is not None:
                entry["cached_tokens"] = cached
            from .. import paid_models as _pm            # SPEC §373: what a paid call wrote to the cache
            cw = _pm.split_usage(u)["cache_write"]
            if cw:
                entry["cache_write_tokens"] = cw
            st.timings["llm"].append(entry)
            if llm_telemetry.enabled():      # sizes and counts only; off by default; record() never raises
                llm_telemetry.record(
                    st.messages, None if last else st.tools, model=st.model,
                    lane=llm_telemetry.lane_of(st.turn_id, st.ctx.channel), agent=getattr(st.agent, "id", ""),
                    project=getattr(st.ctx.project, "project_id", ""), step=st.step, usage=u, ms=info.get("ms"))
            _spend_check(st)
            _voice.live_cache(st.ctx, entry, (st.model, st.template_kwargs))   # SPEC §221
            if st.step == 1 and st.ctx_est:
                budget.calibrate(st.model, st.ctx_est, u.get("prompt_tokens"))
            tool_archive.observe(st.tool_shadow, st.timings, st.step, st.messages, None if last else st.tools,
                                 u.get("prompt_tokens"))     # SPEC §927 phase 1: counters only, off by default
            calls = [c for c in (msg.get("tool_calls") or []) if (c.get("function") or {}).get("name")]
            # N3: what an earlier cut step already said is part of this step's text (it was streamed as it came)
            prefix, st.cont_text = st.cont_text, ""
            content = (prefix + (msg.get("content") or "")).strip()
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
                # V2-H2: only for the models the policy names, and never when this turn's tool results carry
                # the same markup (then it is dropped like on the last step)
                from .. import model_registry
                try:
                    paid = bool(model_registry.is_paid(st.model))
                except Exception:  # noqa: BLE001 - an unreadable registry means local
                    paid = False
                allow = toolcall_text.recovery_allowed(st.model, st.messages[st.user_index + 1:], paid)
                content, recovered, leaked = toolcall_text.extract(
                    content, [] if last or not allow else (st.tools or []))
                st.timings.setdefault("text_tool_calls", []).extend(leaked)
                log.warning("llm: passo %d, chiamata scritta come testo (%s): %s", st.step,
                            ",".join(leaked) or "?", "eseguita" if recovered else "scartata")
                if recovered and not truncated:
                    calls = recovered
                    msg = {**msg, "tool_calls": calls}
                elif last and leaked:
                    names = ", ".join(n.rsplit("__", 1)[-1] for n in leaked)
                    content = "\n\n".join(x for x in (content, user_texts.t("stopped_before", tools=names)) if x)
            if calls:       # SPEC §180.8: which tools this step asked for (names only)
                entry["tools"] = [str((c.get("function") or {}).get("name") or "")[:80] for c in calls][:8]
            if not calls and not truncated and _packs_fallback(st, content):
                st.step -= 1                # the same step again, with the pack: not one more of the budget
                continue
            if held and on_delta is not None:
                await on_delta(held)        # nothing to hide: what was held back goes out now
            if truncated and not calls and not content and not last and not st.length_retried:
                # B1 bis: the whole budget went into reasoning and nothing was
                # said. Before, the turn ended with «non sono riuscito a
                # formulare una risposta» ("I could not formulate an answer");
                # one more step, with room, instead.
                st.length_retried = True
                st.max_tokens_floor = max(st.max_tokens_floor, cur * 2, s.llm_max_tokens_retry_cap)
                st.timings["length_retry"] = st.max_tokens_floor
                continue
            if truncated and not calls and not content:
                # 2026-10-25: the extra step of B1 is not available (last step,
                # or already used): a summary without tools, else the reason.
                text = await _summary_step(st, on_delta)
                break
            if truncated and not calls and content and not last and st.continued < _continue_max():
                st.continued += 1
                st.cont_text = prefix + (msg.get("content") or "")
                st.timings["continued"] = st.continued
                continue
            if not calls or last:
                text = content
                if truncated and content and not calls:
                    # not continuable (limit reached or last step): never an answer that just stops
                    cut = "\n\n" + user_texts.t("answer_cut")
                    text += cut
                    st.timings["cut_notice"] = 1
                    if on_delta is not None:
                        await on_delta(cut)
                break
            for c in calls:
                if not c.get("id"):
                    c["id"] = "call_" + uuid.uuid4().hex[:12]
                c["function"]["name"] = tool_aliases.canonical(c["function"]["name"])   # file_* -> nextcloud_* (SPEC §784)
            bad: Dict[str, str] = {}
            _offered = {(t.get("function") or {}).get("name") for t in st.tools}
            for c in calls:
                # a server tool the model called without its `mcp__<server>__` prefix (SPEC §154.13): the one
                # OFFERED tool it ends with, instead of a refusal the model repeats until the loop guard stops it
                _n = (c.get("function") or {}).get("name") or ""
                if _n and _n not in _offered and _n not in sess.device_tools:
                    _full = short_name({k: 1 for k in _offered if k}, _n)
                    if _full:
                        c["function"]["name"] = _full
            for c in calls:
                _a, why = _parse_args(c)
                if why:
                    bad[c["id"]] = why
                    # the provider re-parses the history's arguments: never
                    # send the broken string back (llama.cpp answers 500)
                    c["function"]["arguments"] = "{}"
            st.messages.append({"role": "assistant", "content": content, "tool_calls": calls,
                                **_thought_echo(st.model, msg)})
            # SPEC §312.5 (fix 2026-12-10): a step that asks the person a question ends the turn and its text IS the
            # final answer; recorded as an interim step too, the clients showed the paragraph twice
            if not any(((c.get("function") or {}).get("name") or "").rsplit("__", 1)[-1] == ask_user.NAME
                       for c in calls):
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
            # Only the tools offered in this turn are executed: a model that
            # "invents" a call to a tool outside the profile (e.g. home_control
            # for the secretary) gets a refusal, not an execution. REGISTRY
            # holds everything, the profile does not.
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
            _orch_tooling.note_private(st.ctx, server)
            st.ctx.progress_cb = lambda cid_, d_, _st=st: _st.steps.tool_progress(f"s{_st.step}-{cid_}", d_)
            for c in server:
                await st.steps.tool_start(f"s{st.step}-{c['id']}", shown[c["id"]][0], args_of[c["id"]])
            skipped = {c["id"]: st.guard.refuse(c["function"]["name"], args_of.get(c["id"]))
                       for c in server}
            for c in server:
                r = skipped[c["id"]]
                if r and st.guard.first_warning(c["function"]["name"], args_of.get(c["id"]), r[1]):
                    st.timings.setdefault("loops", []).append({"tool": c["function"]["name"],
                                                               "count": r[2], "reason": r[1]})
                    await st.steps.loop(c["function"]["name"], r[2], r[1])
            for cid, name, out, ok, ms, entry in await asyncio.gather(*(
                    _guard_skip(st.ctx, c, skipped[c["id"]][0]) if skipped[c["id"]] else
                    _reject_args(st.ctx, c, bad[c["id"]], truncated) if c["id"] in bad
                    else _orch._exec_tool(st.ctx, c) if ((c["function"]["name"] in offered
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
                        out = f"{out}\n\n" + steps.loop_note(name)
                        st.timings.setdefault("loops", []).append({"tool": name, "count": n})
                        await st.steps.loop(name, n)
                    elif (nudge := st.guard.take_nudge()):
                        out = f"{out}\n\n{nudge}"
                out = code_mode_tools.nudge(st.ctx, shown[cid][0] if cid in shown else name, out, ok, entry)   # SPEC §997
                st.messages.append({"role": "tool", "tool_call_id": cid, "content": out})
                if ok:
                    st.executed[name] = True
            if st.ctx.packs is not None and st.ctx.packs.new_native:
                # SPEC §180.3 (C): a pack loaded in this step is declared from the next one
                st.tools = st.tools + packs_mod.schemas_for(
                    st.ctx.packs.take_native(), st.ctx.packs.avail,
                    [(t.get("function") or {}).get("name") for t in st.tools])
            if st.ctx.ask is not None or (st.ctx.secret_card is not None and secret_card.ends_turn(st.ctx.secret_card)):
                # SPEC §22: the card ends the turn; the answer is the next turn. The secure setup card
                # (`request_connector_setup`) ends it the same way: the outcome is the next message.
                text = content
                break
            if st.ctx.needs_input is not None:
                # SPEC §154.12: a consulted specialist asked ERI a question: its sub-turn ends here and its
                # session stays open; what it said (or the question) is the turn's text in ITS history
                text = content or str(st.ctx.needs_input.get("question") or "")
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
                        # the labels «{agent}: » stay on screen but are not read aloud
                        hide = getattr(on_delta, "relayed", None)
                        if hide is not None:
                            hide([r["agent"] for r in new_relays])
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
        _record_paid(st)       # N8: cancelled (barge-in, app closed) or failed: the provider has billed those tokens
    if st.loop_wrapup:
        st.timings["loop_wrapup"] = "ok" if text else "empty"
        if not text:
            text = st.guard.end_text(st.loop_wrapup)
    if not text and st.ctx.ask is None and st.ctx.secret_card is None:
        text = (_truncated_text(st) if st.timings.get("truncated")
                else user_texts.t("no_answer"))
    # SPEC §37.1: [n] markers renumbered, only sources a tool returned
    text, cited = sources.finalize(text, st.ctx.sources)
    text = await _verify(st, text, on_delta)
    turn = _compact_turn(st, text)
    sess.history += turn
    eph_id = ephemeral.commit(sess, st.turn_id, turn) if ephemeral.active(st.ctx.channel) else None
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
                              sources=cited, turn_id=st.turn_id, mail_card=st.ctx.mail_card, secret_card=st.ctx.secret_card,
                              reply_to=reply_quote.snapshot(st.reply_quote) or reply_quote.snapshot(st.reply_ext))
    st.recorded = rec is not None
    if rec and turn:
        # stored ids (SPEC §34): where a later condensation's summary ends
        turn[0]["_mid"], turn[-1]["_mid"] = rec.user_message_id, rec.assistant_message_id
    tool_archive.finish(st.tool_shadow)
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
    return TurnResult(sess.id, text, [], st.timings, confirm=st.ctx.confirm, needs_input=st.ctx.needs_input,
                      conversation_id=rec.conversation_id if rec else None,
                      message_id=rec.assistant_message_id if rec else eph_id,
                      artifacts=list(st.ctx.artifacts), citations=citations, ask=st.ctx.ask,
                      steps=st.steps.stored(), timers=turn_timers, context=use,
                      sources=cited, mail_card=st.ctx.mail_card, secret_card=st.ctx.secret_card)


async def _verify(st: TurnState, text: str, on_delta: DeltaCb) -> str:
    """SPEC §162.4: a short check of the numbers and quotes of a typed answer
    built on tool results; issues become a note after the answer (already
    streamed). `shadow` only records the outcome in the timings."""
    m = verify.mode(st.ctx.channel)
    if m == "off" or st.input_kind != "text" or st.ctx.ask is not None or st.ctx.needs_input is not None:
        return text
    srcs = verify.turn_sources(st.messages, st.user_index)
    if not st.executed or not verify.triggered(text, srcs):
        return text
    res = await verify.check(text, srcs, st.ctx.user_text)
    res["mode"] = m
    st.timings["verify"] = res
    # SPEC §698: one line per check, counts only (no issue text is kept anywhere)
    log.info("verify: mode=%s ok=%s issues=%d ms=%s error=%s", m, res.get("ok"),
             len(res.get("issues") or []), res.get("ms"), res.get("error") or "-")
    if m == "on" and res.get("issues"):
        extra = verify.note(res["issues"])
        if on_delta is not None:
            await on_delta(extra)
        return text + extra
    return text


def _fingerprint(st: TurnState) -> str:
    import hashlib
    h = lambda o: hashlib.sha1(json.dumps(o, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:6]
    return f"tools:{h(st.tools)} sys:{h(st.messages[0])} hist:{h(st.messages[1:st.user_index])}"


def _reasoning_label(st: TurnState) -> str:
    """SPEC §690: the reasoning level of this step, for the trace: the effort sent
    (`low`, `high`, `xhigh`...), `on` (thinking by alias or toggle), or `off`. A word, never content."""
    kw = st.template_kwargs or {}
    effort = kw.get("reasoning_effort")
    if effort and kw.get("enable_thinking") is not False:
        return str(effort)[:20]
    return "on" if llm._local_thinking(st.model, st.template_kwargs) else "off"


def _finish_timings(st: TurnState) -> None:
    llm_ms = [x["ms"] or 0 for x in st.timings.get("llm", [])]
    st.timings["llm_total"] = sum(llm_ms)
    firsts = [x.get("first_token_ms") for x in st.timings.get("llm", []) if x.get("first_token_ms")]
    if firsts:
        st.timings["llm_first_token"] = firsts[0]
    st.timings["steps"] = st.step
    if st.ctx.packs is not None:
        st.timings["use_tool_errors"] = st.ctx.packs.errors
        if st.ctx.packs.autoloads:
            st.timings["use_tool_autoloads"] = st.ctx.packs.autoloads      # SPEC §745.8
    st.timings["total"] = round((time.perf_counter() - st.t0) * 1000)
    _record_paid(st)


def _record_paid(st: TurnState) -> None:
    """Paid API model (SPEC §25.15): store the tokens of the LLM calls not
    counted yet (a turn paused for a device action is finished twice) and
    show the estimated cost in `timings.paid`. Never raises."""
    from .. import model_registry, paid_models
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
