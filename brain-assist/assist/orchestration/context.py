# SPDX-License-Identifier: MPL-2.0
"""Context and prompt construction helpers: model and template-kwargs selection, token budget,
history compaction, attachment/image content and the pre-turn warm-up."""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from .. import reply_quote, attachments, llm, prompt, vision
from ..history import service as history
from ..auth import Principal
from ..tools import packs as packs_mod
from ..config import settings
from ..errors import ApiError
from ..router import Route
from ..tools import enabled, schemas, visible
from ..artifacts import tool as artifact_tool
from .. import ask_user, followups, openui, prompt_blocks, secret_card, skills, sources, timers, untrusted
from .. import context as budget
from ..agents import consult as consult_mod

from ..lazy_facade import lazy_module

_orch = lazy_module("assist.orchestrator")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from .state import Session, StatusCb, TurnResult, TurnState, _device_schema, _ironic


# ── Turn ────────────────────────────────────────────────────────────────────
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
    from .. import model_registry
    if not who:
        return False
    person, scope = (who, who) if isinstance(who, str) else model_registry.caller(who)
    return bool(person) and model_registry.chat_model_ok(person, req_model, scope)


def _pick_template_kwargs(req_model: Optional[str], who: Any = None,
                          thinking: Optional[bool] = None,
                          level: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Resolve thinking flag and level to chat_template_kwargs. Returns None if not supported
    or thinking is not requested."""
    if thinking is None:
        return None
    from .. import model_registry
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
        from .. import model_registry, paid_models
        th = model_registry.thinking_of(req_model if _explicit_model_ok(req_model, who) else None)
        v = model_registry.resolve_thinking(th, thinking, level)
        if v:
            if model_registry.is_paid(v):
                paid_models.ensure_budget(v, _who_person(who))
            return v
    explicit = _explicit_model_ok(req_model, who)
    if explicit:
        from .. import model_registry, paid_models
        if model_registry.is_paid(req_model):
            paid_models.ensure_budget(req_model, _who_person(who))     # 402 models.budget_exceeded
        return req_model
    return s.model_deep if r.deep else s.model_default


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
    if packs_mod.generous_on():
        # SPEC §751: tier 2 of the router, better one pack too many than one too few
        out += packs_mod.preload_generous(text, r.groups, avail, profile)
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
        from .. import model_registry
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
        out.append(_stored_meta(f.name, f.data or b"", f.mime, f.ocr_text))
    if image is not None and not image.bundle and not any(f.image is image for f in files):
        try:
            raw = base64.b64decode(image.b64)
        except Exception:  # noqa: BLE001
            raw = b""
        m = _stored_meta(image.source, raw, image.mime)
        if not raw:
            m = {"name": image.source, "mime": image.mime, "size": image.nbytes, "kind": "image"}
        out.append(m)
    return out


def _stored_meta(name: str, raw: bytes, label: str, ocr_text: Optional[str] = None) -> Dict[str, Any]:
    from .. import attachment_files as af
    mime = af.sniff(raw, name, label) if raw else (label or "application/octet-stream")
    m: Dict[str, Any] = {"name": name, "mime": mime, "size": len(raw), "kind": af.kind_of_mime(mime)}
    aid = af.new_id()
    if raw and af.put(aid, raw):
        w, h, th = af.dims(raw, mime)
        m.update(att_id=aid, stored=True, width=w, height=h, thumb=th)
        if ocr_text:
            af.put_text(aid, ocr_text)
    return m


DEFAULT_IMAGE_QUESTION = "Che cosa vedi qui? Rispondi in breve."


DEFAULT_FILE_QUESTION = ("Ti ho condiviso questo file: dimmi in breve che cos'è e chiedimi "
                         "che cosa farne.")


def _user_content(text: str, image: Optional["vision.TurnImage"]):
    """Messaggio utente: stringa, oppure contenuto multimodale OpenAI."""
    if image is None:
        return text
    content: List[dict] = [{"type": "text", "text": text}]
    for img in [image] + list(getattr(image, "parts", None) or []):
        if getattr(img, "caption", ""):
            content.append({"type": "text", "text": img.caption})
        content.append({"type": "image_url", "image_url": {"url": img.data_url()}})
    return content


def _tool_images_message(images: List[tuple], hint: Optional[str] = None) -> dict:
    """Images produced by a tool (camera_look) as a multimodal user message
    right after the results: llama.cpp accepts images only in `user`
    messages, not in `tool` ones. Marked `_tool_images`, and `_compact_turn`
    drops it: only the tool's text stays in the history, the image does not
    survive the turn.

    `hint` (incident 2026-11-12 bis): the question ("where are the dogs?")
    lived ONLY in the previous `tool` message, textual and separate from
    these very images — here there was just the list of labels, without the
    question. A more insistent follow-up in the same turn ended up adjacent
    to the pixels and looked better; `hint` repeats here, next to the real
    images, what to look for, so no insisting is needed."""
    names = ", ".join(f"{i}) {lab}" for i, (lab, _) in enumerate(images, 1))
    lead = f"(Immagini dalle telecamere di casa, adesso: {names})"
    if hint:
        lead += " " + hint
    content: List[dict] = [{"type": "text", "text": lead}]
    content += [{"type": "image_url", "image_url": {"url": img.data_url()}} for _, img in images]
    return {"role": "user", "content": content, "_tool_images": True}


def _prune_images(hist: List[dict], keep_last: bool = True) -> None:
    """The image stays in the history only for the next turn (follow-up
    questions: "and the one on the right?"); in older turns it becomes a
    textual placeholder. Changing an old message invalidates the prompt
    cache only from that point on: acceptable, and it happens once."""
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
    """Strips the private keys (`_image_source`) before sending to the model."""
    return [{k: v for k, v in m.items() if not k.startswith("_")} if any(
        k.startswith("_") for k in m) else m for m in messages]


# Characters of a tool result kept in the history (after the turn); a data
# block keeps its source and stays closed (untrusted.compact).
HISTORY_TOOL_CHARS = 300
# N14: a follow-up («and the second one?») reads the search result again: results of the search tools keep more, up
# to a total per turn so the history (and the cached prefix after it) cannot balloon. 0 = off (300 for all).
HISTORY_SEARCH_CHARS = int(os.getenv("HISTORY_SEARCH_TOOL_CHARS", "800") or 0)
HISTORY_SEARCH_TURN_CHARS = int(os.getenv("HISTORY_SEARCH_TURN_CHARS", "2400") or 0)
SEARCH_TOOLS = frozenset({"ask_brain", "web_search", "search_documents", "search_memories", "elenca_documenti",
                          "search_knowledge"})


# Phone results (SPEC §39): before, a plain [:2000] that could cut the JSON.
DEVICE_RESULT_CHARS = 2000


def _compact_turn(st: TurnState, final: str) -> List[dict]:
    """The turn as it stays in the history: the question without the context
    blocks, tool calls WITH their (shortened) results, the answer.

    The calls are kept on purpose. Measured on 2026-10-06: with only
    "3 minute timer" -> "Done, timer started" in the history, on the second
    identical request the model answered "Done" WITHOUT calling set_timer —
    it imitated the history, and the timer did not start."""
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
    names = {str(c.get("id")): (c.get("function") or {}).get("name") for m in st.messages[st.user_index + 1:]
             if m.get("role") == "assistant" for c in m.get("tool_calls") or []}
    search_left = HISTORY_SEARCH_TURN_CHARS
    for m in st.messages[st.user_index + 1:]:
        if m.get("_tool_images"):
            continue
        if m.get("role") == "tool" and (str(m.get("tool_call_id")) in whole
                                        or prompt_blocks.is_block(m.get("content"))):
            out.append(m)
        elif m.get("role") == "tool":
            c = m.get("content") or ""
            keep = HISTORY_TOOL_CHARS
            if HISTORY_SEARCH_CHARS > keep and names.get(str(m.get("tool_call_id"))) in SEARCH_TOOLS and search_left > keep:
                keep = min(HISTORY_SEARCH_CHARS, search_left)
                search_left -= keep
            # a data block stays closed when shortened (SPEC §39)
            out.append({**m, "content": untrusted.compact(c, keep)})
        elif m.get("role") == "assistant" and ("thinking_blocks" in m or "reasoning_content" in m):
            out.append({k: v for k, v in m.items() if k not in ("thinking_blocks", "reasoning_content")})
        else:
            out.append(m)
    out.append({"role": "assistant", "content": final})
    return artifact_tool.compact_history(out)


def _trim_history(hist: List[dict], turns: int) -> List[dict]:
    """Keeps the last `turns` whole turns (a turn starts with 'user'):
    cutting in the middle would leave 'tool' messages orphaned from their call."""
    starts = [i for i, m in enumerate(hist) if m.get("role") == "user"]
    if len(starts) <= turns:
        return hist
    return hist[starts[-turns]:]


async def prewarm(p: Principal, sess: Session, car: bool = False) -> Optional[int]:
    """Warms the prefix cache (tools + system prompt) while the user is
    still speaking: called when the WS session opens. With a cold prefix the
    first step costs ~3 s, warm ~1 s."""
    s = settings()
    r = _orch.route("", list(sess.device_tools))
    names = await enabled(visible(r.server_tools, p), p)
    names = consult_mod.offer(names, p)
    names = artifact_tool.offer(names, sess.client or "assist")
    names = ask_user.offer(names, sess.client or "assist")
    names = secret_card.offer(names, sess)
    names = timers.offer(names, sess.client or "assist")
    names = followups.offer(names, sess.client or "assist")
    names = openui.offer(names, sess.client or "assist")
    dev = timers.hide_device_timer(names, r.device_tools)
    mcp = _orch.mcp_tools_for(p, None)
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
