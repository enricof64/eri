# SPDX-License-Identifier: MPL-2.0
"""Client LiteLLM (API OpenAI-compatibile): chat, chat in streaming, STT, TTS."""
from __future__ import annotations

import contextlib
import os
import contextvars
import json
import re
import time
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional

import httpx
from brain_core import llm_guard

import logging

from . import http, model_sampling, trace, sampling, thinking, thinking_presets, toolcall_text
from . import voice as _voice
from . import config as _config
from .config import settings
from .errors import ApiError
from .lang import SERVER_DEFAULT, resolve
from . import instance as _inst


_DATA_URL = re.compile(r"data:image/[a-z]+;base64,[A-Za-z0-9+/=]*")


def _scrub(text: str) -> str:
    """A LiteLLM error can report pieces of the request: images
    (P3) must not end up in logs or error messages."""
    return _DATA_URL.sub("data:image/…", text)


def _h() -> dict:
    k = settings().litellm_key
    h = {"Authorization": f"Bearer {k}"} if k else {}
    h.update(trace.headers())          # `traceparent` of the current turn (empty outside one)
    return h


def _is_cloud(model: Optional[str]) -> bool:
    """An API (paid) model: it does not use the local GPUs, so it does not wait for their slots."""
    try:
        from . import model_registry
        return model_registry.is_paid(model)
    except Exception:  # noqa: BLE001 - an unreadable registry means "local": the safe lane
        return False


# ── the privacy gate (audit 2026-12-04 P-10; SPEC 826.7) ─────────────────────────────────────────────────────────
# `private_data_models=local_only` (the default) promises that what a person wrote, said or received never reaches
# a non-local model through a BACKGROUND job. It used to be enforced in eri-brain-api and eri-brain-ingest only; here every
# `chat()` goes through ONE check, so a new call site cannot forget it and `BATCH_MODEL`/`CALLS_MODEL` pointed at a
# cloud model is refused with a clear error instead of shipping call transcripts and mail to the provider.
#
# Three kinds of call, none of them chosen at the call site (so no signature changed and no double broke):
#   * the person's own turn on the model THEY picked (SPEC 73: key, cost and consent are theirs): `turn_model(m)`
#     lets exactly that model through. Any OTHER model used inside the same turn is checked like a job.
#   * a job over public data (`news_digest`): `public_data()`.
#   * everything else is private. A model is cloud when the registry marks it paid / bring-your-own-key / on a paid
#     provider, or the owner lists it in `CLOUD_MODELS` (CSV: aliases that LiteLLM routes off the machine). Names the
#     code cannot classify are treated as local, so an install whose aliases are not in the registry keeps working.
_TURN_MODELS: contextvars.ContextVar = contextvars.ContextVar("llm_turn_models", default=frozenset())
_PUBLIC: contextvars.ContextVar = contextvars.ContextVar("llm_public_data", default=False)


@contextlib.contextmanager
def turn_model(*models: Optional[str]) -> Iterator[None]:
    """The model(s) a person chose for the turn that is running: allowed with private data (SPEC 73)."""
    tok = _TURN_MODELS.set(_TURN_MODELS.get() | {m for m in models if m})
    try:
        yield
    finally:
        _TURN_MODELS.reset(tok)


def allow_chosen_model(model: Optional[str]) -> None:
    """Like `turn_model`, for the rest of the current task (a tool that runs on a model the person or the agent's
    owner picked explicitly: the advisor, an unattended run, a research brief). Each request is its own context."""
    if model:
        _TURN_MODELS.set(_TURN_MODELS.get() | {model})


@contextlib.contextmanager
def public_data() -> Iterator[None]:
    """A job over public material (feeds, news): the policy does not apply."""
    tok = _PUBLIC.set(True)
    try:
        yield
    finally:
        _PUBLIC.reset(tok)


def _csv(name: str) -> set:
    return {x.strip() for x in (_inst.getenv(name, "") or "").split(",") if x.strip()}


def is_local_model(model: Optional[str]) -> bool:
    """May `model` receive material that must not leave the machine?

    No when it is empty, listed in `CLOUD_MODELS`, or the registry knows it as a paid / bring-your-own-key / API-provider
    model. Yes for everything else: the install's own aliases (`eri-nothink`, the thinking variants, whatever the owner
    set as default, deep, batch or fast) and any LiteLLM name the registry does not list. An alias that LiteLLM routes off the
    machine although it looks local must be named in `CLOUD_MODELS` (docs/operate/privacy.md): the code cannot see LiteLLM's
    routing, and refusing every unlisted name would stop the background jobs of an install whose aliases are not in the registry.
    `LOCAL_MODELS` wins over the registry (the owner's word)."""
    mid = (model or "").split("@", 1)[0]
    if not mid or mid in _csv("CLOUD_MODELS"):
        return False
    if mid in _csv("LOCAL_MODELS"):
        return True
    try:
        from . import model_registry
        if model_registry.is_paid(mid):
            return False
        reg = model_registry.load()
        m = reg.models.get(mid)
        if m is not None:
            prov = reg.providers.get(m.provider)
            return not (m.paid or m.vendor or (prov is not None and prov.paid))
    except Exception:  # noqa: BLE001 - an unreadable registry cannot say it is cloud: the explicit lists above still apply
        pass
    return True


def cloud_allowed() -> bool:
    from . import instance as inst
    try:
        v = str((inst.resolved_full().get("private_data_models") or {}).get("value") or "local_only")
    except Exception:  # noqa: BLE001
        v = "local_only"
    return v == "allow_cloud" or os.getenv("CAPTURE_LLM_ALLOW_CLOUD", "") in ("1", "true", "yes")


# SPEC 73.9: «finance and health stay local, upstream of model choice». The person's own cloud model (their key, their
# consent to the provider) is NOT enough for these: what a finance or health tool returns enters the model's context, so
# on a non-local model the tool is refused unless the install allowed cloud models for private data.
_SENSITIVE_TOOL = re.compile(r"^(?:oapi|mcp)__(?:finance|health|wealth|eri-finance|eri-health)__"
                             r"|^(?:terapia_pianifica|aderenza_terapia|terapia_annulla)$"
                             r"|^finance_(?:link_start|link_complete|adopt_session|add_account|import_statement|sync_now|split_write|activity_create|activity_supersede|quote_set|instrument_map|cost_basis_set|transfer_write|plan_write|rule_write|asset_write|entity_write|cashflow_write)$"
                             r"|^cashflow_(?:spendable|forecast|upcoming|reserves|year|regularity|allocation|alerts)$")


def sensitive_tool(name: Optional[str]) -> bool:
    return bool(_SENSITIVE_TOOL.search(name or ""))


def tool_blocked_for_model(name: Optional[str], model: Optional[str]) -> bool:
    """True when `name` is a finance/health tool and the turn's model is not local and the install did not allow cloud."""
    return bool(model) and sensitive_tool(name) and not is_local_model(model) and not cloud_allowed()


def assert_private_ok(model: Optional[str]) -> None:
    """Raise `ApiError(403, privacy.cloud_model_blocked)` when private data would go to a non-local model that the
    person did not choose for this turn and the install did not allow. The first allowed use is logged once."""
    if _PUBLIC.get() or is_local_model(model):
        return
    mid = (model or "").split("@", 1)[0]
    if model in _TURN_MODELS.get() or mid in _TURN_MODELS.get():
        return
    if cloud_allowed():
        try:
            from brain_core import model_roles
            from . import instance as inst
            model_roles.assert_model_allowed("batch", "private", inst.resolved_full(), os.environ, model=mid,
                                             is_paid=lambda _m: True)        # only to write the one-time audit line
        except Exception:  # noqa: BLE001 - the audit line is best effort; the policy itself was checked above
            pass
        return
    _elog.warning("privacy gate: a call to a non-local model was refused (private_data_models=local_only)")
    raise ApiError(403, "privacy.cloud_model_blocked",
                   "This job handles personal data and its model is not local. Pick a local model for it in "
                   "Settings > Models, or allow cloud models for private data (PRIVATE_DATA_MODELS=allow_cloud).")


def _alias_thinks(model: Optional[str]) -> bool:
    """The model is one of the default model's «thinking on» aliases (`eri-high` …): production picks
    thinking by ALIAS (LiteLLM sets the reasoning), so `template_kwargs` is usually empty."""
    try:
        from . import model_registry
        th = model_registry.thinking_of(None)
        return bool(model) and model in ({th.get("on")} | set((th.get("levels") or {}).values())) - {None, ""}
    except Exception:  # noqa: BLE001 - unreadable registry: no change of temperature
        return False


def _local_thinking(model: Optional[str], template_kwargs: Optional[Dict[str, Any]]) -> bool:
    if _is_cloud(model):
        return False
    kw = template_kwargs or {}
    if kw.get("enable_thinking") is False:
        return False
    if "reasoning_effort" in kw or kw.get("enable_thinking") is True:
        return True
    return _alias_thinks(model)


# The sampling profile of the chat turn in progress (SPEC §199), set by the orchestrator around its
# LLM calls: structured calls (extraction, condensation) never see it and keep their own temperature.
SAMPLING: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("llm_sampling", default=None)
#: the surface whose per-surface sampling setting applies to the chat turn in progress (`local_models`)
SURFACE: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("llm_surface", default=None)
#: SPEC §842: the «Style» stop (-2..+2) of the chat turn in progress, set with SURFACE; None = no stop = 0
STYLE: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar("llm_style", default=None)
#: SPEC §737: a sampling seed for the local model's requests (the eval's repetitions); None = none sent
SEED: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar("llm_seed", default=None)


# Room for the thought of an API model (SPEC §286): thinking tokens are OUTPUT tokens and count against
# `max_tokens` (Anthropic also needs max_tokens above its thinking budget). Capped by the model's own limit.
_THINK_FLOOR = {"low": 4096, "medium": 8192, "high": 16384, "xhigh": 32768}


def think_room(model: Optional[str], effort: Any) -> int:
    """`max_tokens` an API model needs for `effort` (0 = none): used by the request AND the context reserve."""
    if effort not in _THINK_FLOOR:
        return 0
    try:
        from . import model_registry
        cap = int(model_registry.load().models[model].max_tokens or 16384)
    except Exception:  # noqa: BLE001
        cap = 16384
    return min(_THINK_FLOOR[effort], cap)


def _cloud_reasoning(model: Optional[str], template_kwargs: Optional[Dict[str, Any]], max_tokens: int,
                     p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """An API model (SPEC §286): the level the person chose goes as the top-level `reasoning_effort` (LiteLLM
    maps it per provider), never inside `chat_template_kwargs`. Temperature/top_p are dropped only when thinking
    is on (Anthropic wants 1 with thinking; o-series/gpt-5 accept the default only) or the model always thinks:
    a plain turn keeps the request it always had. Returns the kwargs left for the generic path."""
    try:
        from . import model_registry
        th = model_registry.thinking_of(model)
    except Exception:  # noqa: BLE001 - an unreadable registry: no reasoning, the plain request
        th = {}
    kw = dict(template_kwargs or {})
    effort = kw.pop("reasoning_effort", None)
    kw.pop("enable_thinking", None)
    if th and effort in _THINK_FLOOR:
        p["reasoning_effort"] = effort
        p["max_tokens"] = max(max_tokens, think_room(model, effort))
    elif th and effort:
        # a level this table does not know used to vanish here (no reasoning, nothing in the log): say so
        _elog.warning("reasoning level %r of %r is not one of %s: the request goes without reasoning",
                      effort, model, "/".join(_THINK_FLOOR))
    if th and ("reasoning_effort" in p or th.get("always_on")):
        p.pop("temperature", None)
        p.pop("top_p", None)
    return {k: v for k, v in kw.items() if k == thinking_presets.SYSTEM_KEY} or None


# Room kept for the answer (or a tool call) after a thinking budget: the budget must sit below `max_tokens`
# or it never fires (a thinking step gets 4000 tokens, and the answer comes out of the same room).
THINK_ANSWER_RESERVE = 1024
THINK_BUDGET_MIN = 256


def think_budget_for(model: Optional[str], template_kwargs: Optional[Dict[str, Any]], max_tokens: int,
                     budget: int) -> int:
    """SPEC §696: the thinking budget (tokens) of a streamed LOCAL step, 0 = none. Only a local model whose
    thinking is on gets one, and never more than `max_tokens` minus the room for the answer."""
    if budget <= 0 or _is_cloud(model) or not _local_thinking(model, template_kwargs):
        return 0
    n = min(int(budget), int(max_tokens) - THINK_ANSWER_RESERVE)
    return n if n >= THINK_BUDGET_MIN else 0


def is_batch_only_model(model: Optional[str]) -> bool:
    """The batch role has a model of its own (not the chat/deep one) and it is local: BATCH_THINKING applies to it."""
    s = settings()
    return bool(model) and model == s.batch_model and model not in (s.model_default, s.model_deep) and not _is_cloud(model)


def batch_thinking_kwargs(model: Optional[str], level: str) -> Dict[str, Any]:
    """chat_template_kwargs of the batch role at `level`, driven by THE MODEL's own server-driven levels (the registry
    record: Qwen4 offers low/high/xhigh, `medium` is an HTTP 500 there). A model with no levels record keeps the plain
    enable_thinking + reasoning_effort shape. `level` is clamped to what the model offers."""
    from brain_core import model_roles
    offered: tuple = ()
    try:
        th = model_registry_thinking(model)
        offered = tuple(((th.get("kwargs") or {}).get("levels") or {}))
    except Exception:  # noqa: BLE001 - an unreadable registry: the generic shape
        offered = ()
        th = {}
    if not offered:
        # a batch model with no registry record: the installer may name the levels its template accepts
        offered = tuple(x.strip() for x in os.getenv("BATCH_THINKING_LEVELS", "").split(",") if x.strip())
    if offered and level in model_roles.LEVEL_ORDER[1:]:
        lv = model_roles.clamp_level(level, offered)
        kw = (((th or {}).get("kwargs") or {}).get("levels") or {}).get(lv)
        if kw:
            return dict(kw)
    return model_roles.thinking_kwargs(level, offered or None)


def model_registry_thinking(model: Optional[str]) -> Dict[str, Any]:
    from . import model_registry
    return model_registry.thinking_of(model)


def _payload(messages, tools, model, max_tokens, stream=False, template_kwargs=None,
             response_format=None, temperature=None, think_budget=0) -> Dict[str, Any]:
    p: Dict[str, Any] = {"model": model, "messages": messages,
                         "max_tokens": max_tokens, "temperature": 0.4}
    if template_kwargs is None and not tools and is_batch_only_model(model):
        # the BATCH role's thinking level is a parameter of the role (BATCH_THINKING), not of its alias; only when the
        # batch model is its own model (when it falls back to the chat model, a chat turn must not be forced off)
        template_kwargs = batch_thinking_kwargs(model, settings().batch_thinking)
    if _local_thinking(model, template_kwargs):
        # Qwen in thinking mode loops inside <think> at low temperature (vendor
        # guidance: 0.6 / top_p 0.95). Local only: Anthropic wants temperature 1
        # with extended thinking, other APIs have their own defaults.
        p["temperature"], p["top_p"] = 0.6, 0.95
    prof, surf = SAMPLING.get(), SURFACE.get()
    if (prof or surf) and not _is_cloud(model):
        thinking = _local_thinking(model, template_kwargs)
        if prof:                       # the person's own style profile: an explicit request
            p.update(sampling.params(prof, thinking))
        else:                          # the owner's setting for this surface (local_models), 0.8 thinking in Chat
            from . import local_models
            p.update(local_models.sampling_for(surf, model, thinking))
        if tools:
            # a step that may call a tool: its JSON repeats quotes, keys and ids on purpose
            p["presence_penalty"] = 0.0
    cloud = _is_cloud(model)
    if temperature is None and SURFACE.get() == "chat":
        # SPEC §842: the temperature is the MODEL's setting (Settings > Models > Sampling) moved by the person's
        # Style stop, sent explicitly on every chat request; the backend's `--temp` is only a fallback. A structured
        # call (`temperature` given) and the other surfaces keep what they had. None = an API model that ignores it.
        think = (template_kwargs or {}).get("reasoning_effort") in _THINK_FLOOR if cloud \
            else _local_thinking(model, template_kwargs)
        t = model_sampling.temperature(model, bool(think), STYLE.get(), base=p.get("temperature") if prof and not cloud else None)
        if t is None:
            p.pop("temperature", None)
        else:
            p["temperature"] = t
    if temperature is not None:
        # a structured call that must be reproducible (SPEC §223: the visual pointer), not the chat's sampling
        p["temperature"] = float(temperature)
        for k in ("top_p", "presence_penalty", "top_k", "repetition_penalty", "min_p", "repeat_penalty"):
            p.pop(k, None)
    if cloud:
        template_kwargs = _cloud_reasoning(model, template_kwargs, max_tokens, p)
    if tools:
        p["tools"] = tools
        p["tool_choice"] = "auto"
        if not cloud and os.getenv("LLM_PARALLEL_TOOL_CALLS", "1").strip().lower() not in ("0", "off", "false", "no"):
            # N16: llama.cpp / ik-llama answer ONE tool call per step unless the request (or --parallel-tool-calls) says
            # otherwise (common/common.h: default false), so each extra read cost a whole LLM round. The loop already
            # runs the calls of a step together. A paid API takes its own default.
            p["parallel_tool_calls"] = True
    if not cloud:
        p["metadata"] = llm_guard.service_tag("brain-assist")       # per-service cost and log attribution (no new alias)
    if response_format:
        p["response_format"] = response_format
    if stream:
        p["stream"] = True
        p["stream_options"] = {"include_usage": True}
    if SEED.get() is not None and not cloud:
        p["seed"] = int(SEED.get())
    if think_budget > 0:
        # SPEC §696: llama.cpp closes the reasoning by itself at this many tokens and goes on to the
        # answer, in the SAME request (same slot, same KV, prompt untouched). LiteLLM forwards it as is.
        p["thinking_budget_tokens"] = int(think_budget)
    if template_kwargs:
        kw = thinking_presets.legal_kwargs(template_kwargs)
        line = kw.pop(thinking_presets.SYSTEM_KEY, None)
        if line:
            p["messages"] = _with_system_line(messages, str(line))
        if kw:
            p["chat_template_kwargs"] = kw
    if cloud:
        from . import prompt_cache
        p = prompt_cache.apply(p, model)          # SPEC §373: markers for the providers that cache on one
        try:
            from . import paid_models
            prefs = paid_models.provider_prefs_for(model)
            if prefs:
                p["provider"] = prefs                 # SPEC §374: OpenRouter privacy/routing (top level = extra_body)
        except Exception:  # noqa: BLE001 - never breaks a turn; the plain request goes out
            _elog.exception("provider preferences not applied")
    return p


def _with_system_line(messages: List[dict], line: str) -> List[dict]:
    """A thinking preset's system-prompt switch (SPEC §37.3.3, e.g. Nemotron's
    «detailed thinking on»): first line of the system message (a new one if
    there is none). The caller's list is not modified."""
    msgs = list(messages or [])
    if msgs and msgs[0].get("role") == "system" and isinstance(msgs[0].get("content"), str):
        msgs[0] = dict(msgs[0], content=f"{line}\n\n{msgs[0]['content']}")
    else:
        msgs.insert(0, {"role": "system", "content": line})
    return msgs


# LiteLLM's wording when the key may not use a model, or the model is unknown (SPEC §73)
_UNAVAILABLE = re.compile(r"not available for this API key|invalid model name|model_not_found|"
                          r"key not allowed to access model|not allowed to access model|"
                          r"model.{0,40}does not exist", re.I)
_elog = logging.getLogger("assist.llm")


def _http_error(status: int, body: str, model: Optional[str]) -> ApiError:
    """The error of a refused LLM call. The provider's own text (JSON, request echoes) is logged here
    and NEVER sent to a person; a context overflow keeps its body (the budget calibrates from it)."""
    from . import user_texts
    code = _error_code(body)
    try:
        from . import paid_models
        if status >= 400 and paid_models.note_policy_block(model, body):   # SPEC §374
            _elog.warning("OpenRouter: no endpoint matches the data policy for %r", model)
            zdr = bool(paid_models.provider_prefs_for(model).get("zdr"))
            return ApiError(502, "models.no_private_endpoint",
                            user_texts.t("no_private_endpoint" if zdr else "no_private_endpoint_deny"))
    except Exception:  # noqa: BLE001
        pass
    if code == "llm.context":
        return ApiError(502, code, f"LiteLLM HTTP {status}: {body[:200]}")
    if status in (401, 403, 404) or (status == 400 and _UNAVAILABLE.search(body)):
        _elog.warning("LiteLLM refused model %r: HTTP %s", model, status)
        try:
            from . import paid_models
            paid_models.note_call_error(model, status)
        except Exception:  # noqa: BLE001 - diagnostics never break a turn
            pass
        return ApiError(502, "llm.model_unavailable", user_texts.t("model_unavailable"))
    _elog.warning("LiteLLM HTTP %s for %r (body not logged: it can repeat the prompt)", status, model)
    return ApiError(502, "llm.error", user_texts.t("model_error", status=status))


def _error_code(body: str) -> str:
    """`llm.context` when the server says the request does not fit (SPEC §142), else `llm.error`."""
    from .context import is_context_exceeded
    return "llm.context" if is_context_exceeded(body) else "llm.error"


async def chat(messages: List[dict], tools: Optional[List[dict]], model: str,
               max_tokens: Optional[int] = None, timeout: Optional[float] = None,
               template_kwargs: Optional[Dict[str, Any]] = None,
               response_format: Optional[Dict[str, Any]] = None,
               temperature: Optional[float] = None, think_budget: int = 0) -> Dict[str, Any]:
    """Una chiamata non in streaming. `think_budget` (SPEC §696): as in `chat_stream`, caps a local model's reasoning. Ritorna {message, usage, ms, finish_reason, timings}.
    `timeout` (s) sostituisce quello di default (es. la condensazione, SPEC §34).
    `response_format` (SPEC §120): forwarded to the request body only when given
    (e.g. a JSON-schema structured output for `estrai_da_documenti`)."""
    assert_private_ok(model)
    priority = PRIORITY.get()
    admitted = False if _is_cloud(model) else await _admit(priority)
    try:
        s = settings()
        t0 = time.perf_counter()
        try:
            r = await http.client().post(
                f"{s.litellm_base}/chat/completions", headers=_h(),
                json=_payload(messages, tools, model, max_tokens or s.llm_max_tokens,
                             template_kwargs=template_kwargs, response_format=response_format,
                             temperature=temperature,
                             think_budget=think_budget_for(model, template_kwargs,
                                                           max_tokens or s.llm_max_tokens, think_budget)),
                timeout=timeout or (s.llm_timeout_s if model == s.model_default
                                    else max(s.llm_timeout_s, s.batch_timeout_s if model == s.batch_model else 120)))
        except httpx.TimeoutException:
            raise ApiError(504, "llm.timeout", "the model did not answer in time")
        except httpx.HTTPError as e:
            raise ApiError(502, "llm.unreachable", type(e).__name__)
        ms = round((time.perf_counter() - t0) * 1000)
        if r.status_code >= 400:
            body = _scrub(r.text)
            raise _http_error(r.status_code, body, model)
        d = r.json()
        if _is_cloud(model) and d.get("provider"):
            from . import paid_models
            paid_models.note_served_by(model, d.get("provider"))
        choice = (d.get("choices") or [{}])[0] or {}
        msg = choice.get("message") or {}
        if isinstance(msg.get("content"), str) and thinking.has_marker(msg["content"]):
            # SPEC §37.2: an inline <think> block is the thought, never the answer
            answer, thought = thinking.split_think(msg["content"])
            msg = dict(msg, content=answer)
            if thought and not (msg.get("reasoning_content") or msg.get("reasoning")):
                msg["reasoning_content"] = thought
        return {"message": msg, "usage": d.get("usage") or {}, "ms": ms,
                # "length" = cut by max_tokens: tool-call arguments may be truncated
                "finish_reason": choice.get("finish_reason"),
                # llama.cpp adds `timings` (prompt_n, cache_n...): LiteLLM
                # sometimes lets it through. If present we keep it for debugging.
                "timings": d.get("timings")}
    finally:
        if admitted:
            _release(priority)


def _merge_blocks(acc: List[Dict[str, Any]], chunk: Any) -> None:
    """Streamed `thinking_blocks` deltas into whole blocks: a thinking block's text arrives in pieces and its
    signature (needed to send it back) at the end; a redacted block arrives whole."""
    for b in chunk if isinstance(chunk, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "thinking":
            cur = acc[-1] if acc and acc[-1].get("type") == "thinking" and not acc[-1].get("signature") else None
            if cur is None:
                cur = {"type": "thinking", "thinking": "", "signature": ""}
                acc.append(cur)
            cur["thinking"] += str(b.get("thinking") or "")
            if b.get("signature"):
                cur["signature"] = str(b["signature"])
        else:
            acc.append(dict(b))


async def chat_stream(messages: List[dict], tools: Optional[List[dict]], model: str,
                      max_tokens: Optional[int] = None,
                      template_kwargs: Optional[Dict[str, Any]] = None,
                      think_budget: int = 0) -> AsyncIterator[Dict[str, Any]]:
    """SSE streaming. Emits {"delta": str} for text, {"reasoning": str}
    for reasoning (if the model sends it) and, at the end, a
    {"final": message, "usage": ..., "first_token_ms": ..., "ms": ...} with the
    reassembled tool_calls. `think_budget` (SPEC §696, 0 = none) caps the reasoning of a local
    model; the final event then carries `thinking_budget` (tokens) when the reasoning reached it."""
    assert_private_ok(model)
    priority = PRIORITY.get()
    admitted = False if _is_cloud(model) else await _admit(priority)
    try:
        s = settings()
        t0 = time.perf_counter()
        first = None
        content: List[str] = []
        calls: Dict[int, Dict[str, Any]] = {}
        usage: Dict[str, Any] = {}
        finish: Optional[str] = None
        think = thinking.ThinkSplitter()      # SPEC §37.2: inline <think> in `content`
        # a tool call written as text never streams to the person (toolcall_text)
        markup = toolcall_text.MarkupFilter()
        raw: List[str] = []
        cloud = _is_cloud(model)
        served = False
        blocks: List[Dict[str, Any]] = []          # Anthropic's signed thinking, to echo with a tool call
        thought: List[str] = []                    # DeepSeek's reasoning_content, same
        think_n = 0                                # reasoning chunks received (about one token each)
        budget = think_budget_for(model, template_kwargs, max_tokens or s.llm_max_tokens, think_budget)
        try:
            async with http.client().stream(
                    "POST", f"{s.litellm_base}/chat/completions", headers=_h(),
                    json=_payload(messages, tools, model, max_tokens or s.llm_max_tokens, stream=True,
                                 template_kwargs=template_kwargs, think_budget=budget),
                    timeout=max(s.llm_timeout_s, 120)) as r:
                if r.status_code >= 400:
                    body = _scrub((await r.aread()).decode(errors="replace"))
                    raise _http_error(r.status_code, body, model)
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        ev = json.loads(data)
                    except ValueError:
                        continue
                    if ev.get("error"):
                        # SPEC §142: an error after the stream started (llama.cpp's
                        # «Context size has been exceeded.» arrives this way): never
                        # an empty answer that looks like a model that said nothing
                        err = ev["error"]
                        text = _scrub(str(err.get("message") if isinstance(err, dict) else err))
                        code = str(err.get("code") or "") if isinstance(err, dict) else ""
                        raise _http_error(int(code) if code.isdigit() else 502, text, model)
                    if cloud and ev.get("provider") and not served:
                        from . import paid_models
                        served = True
                        paid_models.note_served_by(model, ev["provider"])
                    if ev.get("usage"):
                        usage = ev["usage"]
                    for ch in ev.get("choices") or []:
                        if ch.get("finish_reason"):
                            finish = ch["finish_reason"]
                        d = ch.get("delta") or {}
                        # Reasoning models (eri-high): the thought arrives before
                        # the answer; it feeds the step timeline only (SPEC §23).
                        rc = d.get("reasoning_content") or d.get("reasoning")
                        if rc and isinstance(rc, str):
                            think_n += 1
                            if cloud:
                                thought.append(rc)
                            yield {"reasoning": rc}
                        if cloud and d.get("thinking_blocks"):
                            _merge_blocks(blocks, d["thinking_blocks"])
                        if d.get("content"):
                            raw.append(d["content"])
                            answer, inline_thought = think.feed(d["content"])
                            if inline_thought:
                                yield {"reasoning": inline_thought}
                            if answer:
                                if first is None:
                                    first = round((time.perf_counter() - t0) * 1000)
                                content.append(answer)
                                shown = markup.feed(answer)
                                if shown:
                                    yield {"delta": shown}
                        for tc in d.get("tool_calls") or []:
                            if first is None:
                                first = round((time.perf_counter() - t0) * 1000)
                            i = tc.get("index", 0)
                            slot = calls.setdefault(i, {"id": "", "type": "function",
                                                        "function": {"name": "", "arguments": ""}})
                            if tc.get("id"):
                                slot["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                slot["function"]["name"] += fn["name"]
                            if fn.get("arguments"):
                                slot["function"]["arguments"] += fn["arguments"]
        except httpx.TimeoutException:
            raise ApiError(504, "llm.timeout", "the model did not answer in time")
        except httpx.HTTPError as e:
            raise ApiError(502, "llm.unreachable", type(e).__name__)
        answer, inline_thought = think.flush()      # NOT `thought`: that list is the provider's reasoning_content
        if inline_thought:
            yield {"reasoning": inline_thought}
        if answer:
            content.append(answer)
        shown = markup.feed(answer) + markup.flush()
        if shown:
            yield {"delta": shown}
        text = "".join(content)
        joined = "".join(raw)
        if any(c in joined for c in thinking.CLOSES) and not think.seen_tag:
            # the template opened <think>: what streamed as answer was the thought.
            # The final text (text_done) is authoritative and replaces it.
            text, late = thinking.split_think(joined)
            if late:
                yield {"reasoning": late}
        msg: Dict[str, Any] = {"role": "assistant", "content": text or None}
        if calls:
            msg["tool_calls"] = [calls[i] for i in sorted(calls)]
            if blocks:
                msg["thinking_blocks"] = blocks
            if thought:
                msg["reasoning_content"] = "".join(thought)
        out = {"final": msg, "usage": usage, "first_token_ms": first, "finish_reason": finish,
               "ms": round((time.perf_counter() - t0) * 1000)}
        if budget and think_n >= budget - 2:       # the server closed the reasoning at the budget
            out["thinking_budget"] = think_n
        yield out
    finally:
        if admitted:
            _release(priority)


def stt_language(lang: Optional[str]) -> Optional[str]:
    """The language hint sent to Whisper. `STT_LANGUAGE=auto` (or `detect`) drops the hint for every
    transcription, so a speaker mixing languages (Italian with French or English names and terms) is
    not forced into one phonetic system; a language code pins it; unset keeps what the caller asked."""
    v = (_inst.getenv("STT_LANGUAGE") or "").strip().lower()
    if v in ("auto", "detect"):
        return None
    return v[:2] if v[:2] in ("it", "en", "fr") else lang


async def transcribe(audio: bytes, filename: str = "audio.wav", lang: Optional[str] = SERVER_DEFAULT,
                     mime: str = "audio/wav", timeout: float = 60, prompt: Optional[str] = None) -> str:
    """`lang=None` leaves language recognition to Whisper (P7: calls
    are in Italian OR French).

    The audio is personal (a call, a voice note, a dictation): it goes through the same private-data gate as the text
    models, so a cloud STT alias is refused unless the install allowed cloud models for private data."""
    s = settings()
    assert_private_ok(s.stt_model)
    lang = resolve(lang)
    data = {"model": s.stt_model}
    lang = stt_language(lang)
    if lang:
        data["language"] = lang
    if prompt:
        data["prompt"] = prompt
    try:
        r = await http.client().post(
            f"{s.litellm_base}/audio/transcriptions", headers=_h(),
            data=data, files={"file": (filename, audio, mime)}, timeout=timeout)
    except httpx.HTTPError as e:
        raise ApiError(502, "stt.unreachable", type(e).__name__)
    if r.status_code >= 400:
        raise ApiError(502, "stt.error", f"STT HTTP {r.status_code}: {r.text[:200]}")
    return (r.json().get("text") or "").strip()


_log = logging.getLogger("assist.stt")


async def _transcribe_direct(audio: bytes, filename: str, lang: Optional[str], mime: str,
                             prompt: Optional[str], timeout: float) -> Dict[str, Any]:
    """Direct STT on speaches: `verbose_json` (segments with probabilities)."""
    s = settings()
    assert_private_ok(s.stt_direct_model)
    data = {"model": s.stt_direct_model, "response_format": "verbose_json", "temperature": "0"}
    lang = stt_language(lang)
    if lang:
        data["language"] = lang
    if prompt:
        data["prompt"] = prompt
    if s.stt_vad_filter:
        data["vad_filter"] = "true"
    try:
        r = await http.client().post(f"{s.stt_base}/audio/transcriptions", data=data,
                                     files={"file": (filename, audio, mime)}, timeout=timeout)
    except httpx.HTTPError as e:
        raise ApiError(502, "stt.unreachable", type(e).__name__)
    if r.status_code >= 400:
        raise ApiError(502, "stt.error", f"STT HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


# speaches' Silero for the voice check: standard threshold, no margins
# (we measure the voice, we do not trim the audio), short pauses already "silence".
_VAD_PARAMS = {"threshold": "0.5", "min_silence_duration_ms": "100", "speech_pad_ms": "0"}


async def speech_ms(audio: bytes, filename: str = "turn.wav", mime: str = "audio/wav",
                    timeout: float = 10) -> Optional[int]:
    """Milliseconds of voice in the audio according to Silero (speaches,
    `/audio/speech/timestamps`). None = unknown (direct STT off,
    service down): then only the text filter decides."""
    s = settings()
    if not s.stt_base or s.stt_min_speech_ms <= 0:
        return None
    try:
        r = await http.client().post(f"{s.stt_base}/audio/speech/timestamps", data=dict(_VAD_PARAMS),
                                     files={"file": (filename, audio, mime)}, timeout=timeout)
        if r.status_code >= 400:
            return None
        return int(sum(max(0.0, float(t["end"]) - float(t["start"])) for t in r.json()))
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return None


async def _transcribe_speech_direct(audio: bytes, filename: str, lang: Optional[str], mime: str,
                                    prompt: Optional[str], timeout: float) -> Optional[str]:
    """Direct STT; for short transcriptions also the voice check. None =
    direct STT failed (falls back to LiteLLM).

    The voice check is requested only if the text is short (<= 3 words): that is
    where Whisper invents ("Grazie.", "Ah.") and the cost (~100 ms: speaches
    serializes VAD and transcription) does not touch normal requests."""
    s = settings()
    try:
        j = await _transcribe_direct(audio, filename, lang, mime, prompt, timeout)
    except ApiError as e:
        _log.warning("STT diretto non riuscito (%s): ripiego su LiteLLM", e.code)
        return None
    raw = str(j.get("text") or "").strip()
    segs = j.get("segments") if isinstance(j.get("segments"), list) else None
    sp: Optional[int] = None
    if raw and _voice.stt_is_short(raw):
        sp = await speech_ms(audio, filename, mime)
        if _voice.stt_no_speech(sp, s.stt_min_speech_ms):
            _log.info("STT: scartato, turno senza voce (%s ms): %s", sp, _said(raw[:60]))
            return ""
    if segs is not None:
        out = _voice.stt_clean_segments(segs, prompt=prompt or "", speech_ms=sp)
    else:
        out = _voice.stt_clean_text(raw, prompt=prompt or "")
    if raw and not out:
        # only the text DISCARDED entirely (nobody said it): it is used to
        # keep the hallucination corpus up to date (scripts/stt-eval)
        _log.info("STT: scartato (voce %s): %s", _voice_ms(sp), _said(raw[:60]))
    elif out != raw:
        _log.info("STT: tolta una coda inventata (voce %s, %d -> %d caratteri)", _voice_ms(sp), len(raw), len(out))
    return out


def _said(text: str) -> str:
    """What a person said, for a log line: never in a temporary chat (SPEC §713.8), where the log carries no text."""
    from . import ephemeral
    # Off by default (audit P-8): what a person said is personal text, and a log that rotates late or is shipped
    # elsewhere keeps it. `LOG_STT_TEXT=1` turns it on for the owner who tunes the hallucination filter (scripts/stt-eval).
    if ephemeral.QUIET.get():
        return "-"
    if os.getenv("LOG_STT_TEXT", "").strip().lower() in ("1", "true", "yes", "on"):
        return repr(text)
    return f"<{len(text)} chars>"


def _voice_ms(sp: Optional[int]) -> str:
    # the speech evidence is measured only for short texts (<= 3 words)
    return f"{sp} ms" if sp is not None else "non misurata, testo lungo"


async def transcribe_speech(audio: bytes, filename: str = "turn.wav", lang: Optional[str] = SERVER_DEFAULT,
                            mime: str = "audio/wav", timeout: float = 60, person: Optional[str] = None) -> str:
    """Transcription of a sentence said to ERI (voice turn, dictation).

    Compared with [transcribe]: Italian context for Whisper (`STT_PROMPT`, only
    with `lang=it`: with automatic language it would push toward Italian), direct
    STT with VAD and probabilities if `STT_BASE` is set, voice check
    (Silero, only for short texts) and no invented sentences on
    noise ("Grazie.", "Grazie a tutti.", see stt_filter).

    `person`: whose turn it is, so the context sentence carries THEIR name for the assistant
    (`config.stt_prompt_for`); without it, the instance's."""
    s = settings()
    lang = resolve(lang)
    prompt = s.stt_prompt if (lang or "").lower().startswith("it") and s.stt_prompt else None
    if prompt and person:
        prompt = _config.stt_prompt_for(person) or prompt
    if s.stt_base:
        out = await _transcribe_speech_direct(audio, filename, lang, mime, prompt, timeout)
        if out is not None:
            return out
    text = await transcribe(audio, filename, lang, mime, timeout, prompt=prompt)
    cleaned = _voice.stt_clean_text(text, prompt=prompt or "")
    if cleaned != text:
        _log.info("STT: tolta allucinazione %s -> %s", _said(text[:80]), _said(cleaned[:80]))
    return cleaned


async def transcribe_partial(audio: bytes, filename: str = "partial.wav", lang: Optional[str] = SERVER_DEFAULT,
                             timeout: float = 8, person: Optional[str] = None) -> str:
    """A TENTATIVE transcription while the person is still speaking (SPEC
    §91): the same model and Italian context as [transcribe_speech], but one
    request only (no speech evidence, no LiteLLM retry) and the text filter
    only. The final text always comes from [transcribe_speech]."""
    s = settings()
    lang = resolve(lang)
    prompt = s.stt_prompt if (lang or "").lower().startswith("it") and s.stt_prompt else None
    if prompt and person:
        prompt = _config.stt_prompt_for(person) or prompt
    if s.stt_base:
        assert_private_ok(s.stt_direct_model)
        data = {"model": s.stt_direct_model, "response_format": "json", "temperature": "0"}
        lang = stt_language(lang)
        if lang:
            data["language"] = lang
        if prompt:
            data["prompt"] = prompt
        if s.stt_vad_filter:
            data["vad_filter"] = "true"
        try:
            r = await http.client().post(f"{s.stt_base}/audio/transcriptions", data=data,
                                         files={"file": (filename, audio, "audio/wav")}, timeout=timeout)
        except httpx.HTTPError as e:
            raise ApiError(502, "stt.unreachable", type(e).__name__)
        if r.status_code >= 400:
            raise ApiError(502, "stt.error", f"STT HTTP {r.status_code}")
        text = str(r.json().get("text") or "")
    else:
        text = await transcribe(audio, filename, lang, "audio/wav", timeout, prompt=prompt)
    return _voice.stt_clean_text(text.strip(), prompt=prompt or "")


_tts_log = logging.getLogger("assist.tts")


async def speech_stream(text: str, fmt: str = "pcm", lang: Optional[str] = None) -> AsyncIterator[bytes]:
    """Streaming TTS: returns bytes as they arrive.
    `pcm` = PCM16 mono (24 kHz for pocket-tts).
    `lang` (SPEC §853.6): it|en|fr is sent as `language` to the voice proxy, which forwards it to
    Chatterbox so EVERY piece is said in that language (without it the engine guesses per sentence
    and a short or symbol-heavy sentence can come out in another language). Sent only on the
    direct TTS path: LiteLLM's OpenAI schema has no such field."""
    s = settings()
    base = s.tts_base or s.litellm_base
    hdr = _h() if base == s.litellm_base else {}
    extra = {}
    code = (lang or "").lower()[:2]
    if base != s.litellm_base and code in ("it", "en", "fr"):
        extra["language"] = code
    try:
        async with http.client().stream(
                "POST", f"{base}/audio/speech", headers=hdr,
                json={"model": s.tts_model, "voice": s.tts_voice, "input": text,
                      "response_format": fmt, "stream": True, **extra}, timeout=60) as r:
            if r.status_code >= 400:
                body = (await r.aread()).decode(errors="replace")[:200]
                raise ApiError(502, "tts.error", f"TTS HTTP {r.status_code}: {body}")
            # SPEC §897: a stalled voice is a gap between two pieces of audio. Numbers only (no text): the
            # wait for the first byte and any later pause longer than TTS_GAP_LOG_S are logged, so a «the
            # voice froze for 20 s» report can be matched with the load of the machine at that moment.
            gap_s = _env_num("TTS_GAP_LOG_S", 2.0)
            last = time.monotonic()
            first = True
            async for chunk in r.aiter_bytes():
                if chunk:
                    now = time.monotonic()
                    if gap_s > 0 and now - last > gap_s:
                        _tts_log.warning("tts gap %.1fs (%s, %d chars of text)", now - last,
                                         "wait for the first audio" if first else "mid-stream", len(text))
                    last = now
                    first = False
                    yield chunk
    except httpx.HTTPError as e:
        raise ApiError(502, "tts.unreachable", type(e).__name__)


# ── priority lanes (2026-10-25) ─────────────────────────────────────────────
# Which lane a call belongs to: `interactive` (a person waiting for a turn) or
# `background` (automatic continuations, research, approval texts, titles,
# scheduled jobs). Set with `background()` around the work; contextvars follow
# the tasks created inside it.
#
# Admission control: the backend serves `--parallel N` concurrent calls
# (default N=2). Lanes are separate: at most LLM_BACKGROUND_SLOTS (default 1)
# background calls can run in flight. Interactive calls are admitted before
# waiting background calls (priority queueing). If a call times out waiting
# in the queue, it is removed and returns ApiError(503, "llm.busy").
import asyncio as _asyncio
import contextlib as _contextlib
import contextvars as _contextvars
from typing import Awaitable, Callable

PRIORITY: "_contextvars.ContextVar[str]" = _contextvars.ContextVar("llm_priority", default="interactive")
ON_QUEUED: "_contextvars.ContextVar[Optional[Callable[[], Awaitable[None]]]]" = _contextvars.ContextVar(
    "llm_on_queued", default=None)
# True around a person's main LLM step when it may be offered an API model after
# `LLM_BUSY_OFFER_S` in the queue (busy_offer.py): then `_admit` raises `llm.busy_offer`.
BUSY_OFFER: "_contextvars.ContextVar[bool]" = _contextvars.ContextVar("llm_busy_offer", default=False)


@_contextlib.contextmanager
def background():
    """Every LLM call inside the block goes through the background lane."""
    tok = PRIORITY.set("background")
    try:
        yield
    finally:
        PRIORITY.reset(tok)


# Admission state: plain counters and a FIFO of waiters, reset when the event
# loop changes (tests run asyncio.run() many times, each with a fresh loop).
# A slot is counted when it is GRANTED (by `_admit` or by `_release` waking a
# waiter), so a newcomer can never slip into a slot promised to a waiter.
_STATE: Dict[str, int] = {"interactive": 0, "background": 0}
_WAITERS: List[tuple] = []      # (priority, future)
_LOOP = None


def reset_admission() -> None:
    """Tests only."""
    global _LOOP
    _STATE.update(interactive=0, background=0)
    _WAITERS.clear()
    _LOOP = None


def _env_num(name: str, default: float) -> float:
    import os
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def max_parallel() -> int:
    """`LLM_MAX_PARALLEL` (SPEC §915.5): how many generations the backend really runs at once (llama-swap
    `parallel`, default 3; 1 for a single model that takes one call at a time). The consult and chat-board
    ceilings (`CONSULT_MAX_PARALLEL`, `CHAT_BOARD_PARALLEL`) are clamped under it."""
    return max(1, int(_env_num("LLM_MAX_PARALLEL", 3)))


def interactive_busy() -> bool:
    """A person's call is running or waiting (SPEC §164: proactive work waits)."""
    return _STATE["interactive"] > 0 or any(pr == "interactive" and not f.done() for pr, f in _WAITERS)


def _can_run(priority: str) -> bool:
    if _STATE["interactive"] + _STATE["background"] >= _env_num("LLM_MAX_CONCURRENT", 2):
        return False
    return priority == "interactive" or _STATE["background"] < _env_num("LLM_BACKGROUND_SLOTS", 1)


def _grant_waiters() -> None:
    """Wake the waiters that fit now: interactive first, FIFO within a lane."""
    for lane in ("interactive", "background"):
        for item in list(_WAITERS):
            prio, fut = item
            if prio != lane or fut.done():
                continue
            if not _can_run(prio):
                break
            _WAITERS.remove(item)
            _STATE[prio] += 1
            fut.set_result(None)


async def _admit(priority: str) -> bool:
    """Wait for a slot of `priority`'s lane. False = admission off (nothing to
    release). Waiting in the queue has its own limit (`LLM_QUEUE_TIMEOUT_S`,
    `LLM_BACKGROUND_MAX_WAIT_S`), separate from the generation timeout:
    `503 llm.busy`."""
    global _LOOP
    if _env_num("LLM_MAX_CONCURRENT", 2) <= 0:
        return False
    loop = _asyncio.get_running_loop()
    if _LOOP is not loop:
        reset_admission()
        _LOOP = loop
    waiting_ahead = any(p == "interactive" for p, f in _WAITERS if not f.done()) or (
        priority == "background" and any(not f.done() for _p, f in _WAITERS))
    if not waiting_ahead and _can_run(priority):
        _STATE[priority] += 1
        return True
    fut = loop.create_future()
    item = (priority, fut)
    _WAITERS.append(item)
    cb = ON_QUEUED.get()
    if cb is not None:
        try:
            await cb()
        except Exception:  # noqa: BLE001 - a notice never fails the call
            pass
    limit = (_env_num("LLM_QUEUE_TIMEOUT_S", 90) if priority == "interactive"
             else _env_num("LLM_BACKGROUND_MAX_WAIT_S", 300))
    offer_s = _env_num("LLM_BUSY_OFFER_S", 30) if (priority == "interactive" and BUSY_OFFER.get()) else 0.0
    offering = 0 < offer_s < limit
    try:
        await _asyncio.wait_for(_asyncio.shield(fut), timeout=max(0.0, offer_s if offering else limit))
    except BaseException as e:
        if item in _WAITERS:
            _WAITERS.remove(item)
        if fut.done() and not fut.cancelled():
            _release(priority)          # granted right as it gave up: give it back
        else:
            fut.cancel()
        if isinstance(e, _asyncio.TimeoutError):
            if offering:
                raise ApiError(503, "llm.busy_offer", "the local model is busy: offer an API model")
            raise ApiError(503, "llm.busy", "the model is busy, try again shortly")
        raise
    return True


def _release(priority: str) -> None:
    _STATE[priority] = max(0, _STATE[priority] - 1)
    _grant_waiters()
