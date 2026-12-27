# SPDX-License-Identifier: MPL-2.0
"""Tool execution: argument parsing, the guarded `_exec_tool` entry point, device-tool
round trips, idempotency settlement and the per-turn tool visibility checks."""
from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import time
import uuid
from typing import Any, Dict, List, Optional

import httpx

from .. import agents, history, idempotency, llm, public_search, steps, toollog, undo_log
from .. import voice as _voice
from .. import spaces as spaces_mod
from ..tools import packs as packs_mod
from ..mcp_client import broker as broker_mod
from ..config import settings
from ..errors import ApiError
from ..tool_core import MAX_RETRIES, REGISTRY, ToolContext, close_report, open_report
from ..turns import BACKGROUND_CLIENTS
from .. import egress, timers, untrusted
from .. import here as here_mod
from ..eval import fixtures as eval_fixtures
from ..eval import policy as eval_policy
from .. import ephemeral, trace
from . import hooks

from ..lazy_facade import lazy_module

_orch = lazy_module("assist.orchestrator")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from .state import Session, TurnState, _confirm_text, log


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
        _cid, name, out, ok, ms, entry = await _orch._exec_tool(st.ctx, {"id": rr["id"], "function": {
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
    declared = getattr(tool, "max_chars", None) if tool is not None else None
    if toollog.VIA.get():
        # SPEC §997: a bridged call's result is read by a PROGRAM, never by the model: the model's-context cap would
        # silently cut a list the program is summing. The program's own output is what the model reads (4000 chars).
        from ..tools import code_mode
        declared = max(declared or 0, code_mode.RESULT_CHARS)
    return untrusted.cap(name, out, declared)


async def _use_tool(ctx: ToolContext, call: dict, args: Dict[str, Any]) -> tuple:
    """SPEC §180.5: `use_tool(name, args)` → the inner pack tool, validated
    against its schema, then run through `_exec_tool` as if native (same
    handler, policy, log line and step, under the INNER name, `via`). A tool
    of a pack not loaded yet loads it: its text follows the result."""
    pk: packs_mod.TurnPacks = ctx.packs
    if isinstance(args.get("name"), str) and args["name"].strip() == packs_mod.LOAD:
        # the model wrote load_tools INSIDE use_tool (a loop seen in the phase-0b benchmark: an error alone did not end
        # it, the pack never got loaded): do what it meant, and say how to call it next time
        la = args.get("args")
        if isinstance(la, str):
            try:
                la = json.loads(la)
            except ValueError:
                la = {}
        out = await packs_mod._load(ctx, la if isinstance(la, dict) else {})
        out = ("load_tools is a tool, call it directly; use_tool is only for tools already listed in a loaded pack. "
               "Loaded for you:\n" + out)
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, packs_mod.LOAD, "packs", la if isinstance(la, dict) else {},
                             None, 0, True)
        entry["via"] = packs_mod.USE
        return call.get("id") or "", packs_mod.LOAD, out, True, 0, entry
    inner, iargs, err = pk.resolve(args)
    if err:
        pk.errors += 1
        pid = pk.pack_of(inner) if inner else None
        if (pid is not None and pk.themed and pk.mode == "dispatch" and spaces_mod.tool_allowed(ctx.principal, inner)
                and (ctx.may_call is None or ctx.may_call(inner))):
            # SPEC §745.8: the tool exists but the call was made without its schema (guessed arguments, a pack not
            # loaded yet): load its pack now and hand over the schema with the precise hint, instead of a bare refusal
            if pk.load(pid, "model"):
                pk.autoloads += 1
                _voice.live_pack(ctx, pid, True, "model")
            err = f"{err}\n\n{packs_mod.text([pid], pk.avail)}"
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, inner or packs_mod.USE, "use_tool",
                             args, None, 0, False, "use_tool.invalid")
        entry["via"] = packs_mod.USE
        return call.get("id") or "", inner or packs_mod.USE, err, False, 0, entry
    if not spaces_mod.tool_allowed(ctx.principal, inner):
        return await _refuse(ctx, {"id": call.get("id"), "function": {"name": inner}})
    if ctx.may_call is not None and not ctx.may_call(inner):
        # SPEC §745: a scoped agent's pack tool is checked against its list under the INNER name
        return await _refuse(ctx, {"id": call.get("id"), "function": {"name": inner}})
    pid = pk.pack_of(inner)
    loaded_now = pid is not None and pk.load(pid, "model")
    cid, name, out, ok, ms, entry = await _orch._exec_tool(ctx, {"id": call.get("id") or "", "function": {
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


def short_name(extra: Dict[str, Any], name: str) -> Optional[str]:
    """A server tool called without its `mcp__<server>__` / `oapi__<server>__` prefix (a model that shortened
    it): the ONE tool of this turn whose name ends with `__<name>`; None when none or several fit (SPEC §154.13)."""
    if not name or "__" in name:
        return None
    hit = [k for k in extra if k.endswith("__" + name)]
    return hit[0] if len(hit) == 1 else None


async def _person_ctx(ctx: ToolContext, name: str) -> tuple:
    """`(ctx to run the handler with, snapshot)`. A personal read-only tool of an unshared project runs with the
    PERSON's principal (a copy of the context: parallel calls of the step keep the space's), and the turn becomes
    tainted: its conversation turns private from now on. Everything else runs with `ctx` itself."""
    if not spaces_mod.runs_as_person(ctx.principal, name):
        return ctx, None
    pid = _brain_project_of(ctx)
    if not spaces_mod.runs_as_person(ctx.principal, name, pid):
        return ctx, None
    ctx.tainted = True
    await _make_private(ctx)
    snap = {f.name: getattr(ctx, f.name) for f in dataclasses.fields(ctx)}
    return dataclasses.replace(ctx, principal=spaces_mod.person_view(ctx.principal)), snap


def _brain_project_of(ctx: ToolContext) -> Optional[str]:
    """The brain project id of the turn's conversation (None = no project: the whole space decides)."""
    try:
        conv = history.conversation_row((ctx.conversation or {}).get("id") or "") or {}
        return (history.store().get_project(conv["project_id"]) or {}).get("brain_project_id") if conv.get("project_id") else None
    except Exception:  # noqa: BLE001
        return None


def _write_back(ctx: ToolContext, run_ctx: ToolContext, snap: Optional[dict]) -> None:
    """What the handler assigned to its copy of the context (confirm card, ask, hint...) goes back to the turn's."""
    for f in dataclasses.fields(ctx):
        if f.name != "principal" and snap is not None and getattr(run_ctx, f.name) is not snap[f.name]:
            setattr(ctx, f.name, getattr(run_ctx, f.name))


async def _make_private(ctx: ToolContext) -> None:
    """The conversation holds personal data from now on: private to its author, and marked, so a later turn starts
    tainted (`turn._tool_context`). Best effort on the store; the flag on the context already protects this turn."""
    cid = (ctx.conversation or {}).get("id")
    if not cid:
        return
    try:
        conv = history.conversation_row(cid) or {}
        meta = dict(conv.get("meta") or {})
        meta["personal_data"] = True
        history.store().update_conversation(cid, {"visibility": "private", "meta": meta})
    except Exception:  # noqa: BLE001
        log.exception("could not mark the conversation private")


def _missing_required(tool: Any, args: Any) -> List[str]:
    """The required parameters of a native tool's schema that `args` leaves out (empty / null count as left out).
    Only «missing»: unknown keys and loose types were always tolerated, and a stricter check would refuse calls
    that work today."""
    schema = getattr(tool, "parameters", None) if tool is not None else None
    if not isinstance(schema, dict) or not isinstance(args, dict):
        return []
    if args.get("confirm_id"):
        return []          # the second step of a two-step tool: the draft already holds the other parameters
    return [k for k in schema.get("required") or [] if k not in args or args[k] is None or args[k] == ""]


def note_private(ctx: ToolContext, calls) -> None:
    """The step is about to run these calls in parallel: if one of them reads private data, the egress calls of
    the SAME step are refused too (their order inside the step must not decide)."""
    if any(egress.is_private_read((c.get("function") or {}).get("name", "")) for c in calls):
        ctx.private_read = True


_SOFT_NETWORK = frozenset({"ConnectError", "ReadError", "WriteError", "RemoteProtocolError", "NetworkError",
                           "CloseError", "ProxyError"})


def _soft_kind(err: Any) -> str:
    """Class of a «soft» error a tool reported (`report(err=...)`): "5xx", "timeout", "network" or ""."""
    e = str(err or "")
    if re.fullmatch(r"http_5\d\d", e):
        return "5xx"
    if e.endswith("Timeout") or e == "timeout":
        return "timeout"
    return "network" if e in _SOFT_NETWORK else ""


def _retries_for(tool: Any, ctx: ToolContext) -> int:
    """Extra attempts this call may use (SPEC §843.3): 0 unless the tool is read-only AND declared retryable, the
    turn is not a voice turn, and the surface is one whose latency was accepted (chat, api, background work)."""
    n = int(getattr(tool, "retries", 0) or 0)
    if n <= 0 or getattr(tool, "idempotency", "") != idempotency.NATURAL or ctx.voice:
        return 0
    if ctx.session is not None and getattr(ctx.session, "client", "") not in BACKGROUND_CLIENTS:
        return 0
    return min(n, MAX_RETRIES)


async def _run_handler(tool: Any, run_ctx: ToolContext, args: Dict[str, Any], timeout: float, ctx: ToolContext,
                       rep: Dict[str, Any]) -> Any:
    """`tool.handler` under its timeout, retried per the tool's declaration. No retry declared = exactly one
    `wait_for`, as before. The attempt count goes to the tool log (`rep["attempts"]`)."""
    extra = _retries_for(tool, ctx)
    attempt = 0
    while True:
        attempt += 1
        rep["attempts"] = attempt
        left = attempt <= extra
        try:
            out = await asyncio.wait_for(tool.handler(run_ctx, args), timeout=timeout)
        except asyncio.TimeoutError:
            if not (left and "timeout" in tool.retry_on):
                raise
        except ApiError as e:
            if not (left and e.status_code >= 500 and "5xx" in tool.retry_on):
                raise
        except httpx.TimeoutException:
            if not (left and "timeout" in tool.retry_on):
                raise
        except httpx.TransportError:
            if not (left and "network" in tool.retry_on):
                raise
        else:
            kind = _soft_kind(rep.get("err")) if left else ""
            if not kind or kind not in tool.retry_on:
                return out
            rep.pop("err", None)            # the first attempt's soft error is superseded by the next attempt
        await asyncio.sleep(max(0.0, min(float(tool.retry_backoff_s), 0.5)))


async def _exec_tool(ctx: ToolContext, call: dict) -> tuple:
    """One tool call. Wraps `_exec_tool_inner` with a trace span and the observer hooks (hooks.py); both
    are no-ops for the call itself."""
    tok = trace.begin(inherit=True) if trace.current() is not None else None
    try:
        if not hooks.active():
            return await _exec_tool_inner(ctx, call)
        name = (call.get("function") or {}).get("name", "")
        args = _call_args(call)
        await hooks.run_before(ctx, name, args)
        res = await _exec_tool_inner(ctx, call)
        await hooks.run_after(ctx, name, args, res)
        return res
    finally:
        if tok is not None:
            trace.end(tok)


async def _exec_tool_inner(ctx: ToolContext, call: dict) -> tuple:
    fn = call.get("function") or {}
    name = fn.get("name", "")
    t0 = time.perf_counter()
    tool = ctx.extra_tools.get(name) or REGISTRY.get(name)
    args, why = _parse_args(call)
    if why:
        return await _reject_args(ctx, call, why)
    rec = (ctx.channel or {}).get("eval_consult_calls")
    if rec is not None and (ctx.channel or {}).get("consult"):
        rec.append({"name": name, "args": args})    # SPEC §154.13: what a specialist called in an eval turn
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
        ctx.channel.get("eval_attempts", []).append({"tool": name, "args": args})   # SPEC §735: recorded, assertable
        return call.get("id") or "", name, eval_policy.DENIED.format(name=name), False, 0, entry
    if llm.tool_blocked_for_model(name, getattr(ctx, "model", "")):
        # SPEC 73.9 / audit P-11: finance and health data never reach a non-local model unless the install allowed it
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "privacy-denied", None, None, 0, False,
                             "privacy.cloud_model_blocked")
        return (call.get("id") or "", name, f"{name}: not available while the conversation runs on a cloud model "
                "(finance and health data stay on this server). Switch to a local model to use it.", False, 0, entry)
    if ephemeral.active(ctx.channel) and not ephemeral.allowed(name, tool):
        # SPEC §713: a temporary chat changes nothing and keeps nothing: refused before the handler, so no write,
        # send, approval, job, artifact or idempotency row can start
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "ephemeral-denied", None,
                             None, 0, False, "ephemeral.denied")
        return call.get("id") or "", name, ephemeral.DENIED.format(name=name), False, 0, entry
    if ephemeral.active(ctx.channel) and name in ephemeral.DRAFTED:
        from ..tools import ephemeral_confirm
        if not ephemeral_confirm.CONFIRMING.get():
            # SPEC §713.7: held as a draft in memory; it runs only through `confirm_action` after the person's explicit yes
            entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "ephemeral-draft", None, None, 0, True)
            return (call.get("id") or "", name, ephemeral_confirm.make_draft(ctx, name, args), True, 0, entry)
    # SPEC §218: the key of an effectful call is claimed BEFORE the handler runs (and before
    # any await, so parallel calls of a step are ordered deterministically). A repeat of a
    # call that already happened is answered, never executed.
    if (ctx.principal.space is not None and name in spaces_mod.PERSONAL_READ_TOOLS and name not in ctx.extra_tools
            and (ctx.session is None or not spaces_mod.runs_as_person(ctx.principal, name, _brain_project_of(ctx)))):
        # backstop: a personal tool of a work-space principal never runs as the space (it would read the
        # space's scope), and never in unattended work (no session): only through `_person_ctx`
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "refused", None, None, 0, False,
                             "tool.not_offered")
        return (call.get("id") or "", name, f"{name}: tool not available in this conversation.", False, 0, entry)
    if (ctx.principal.space is not None and name in spaces_mod.PERSONAL_READ_TOOLS and name not in ctx.extra_tools
            and not await spaces_mod.fresh_unshared(ctx.principal)):
        # somebody may have been invited since the context was cached (60 s): ask again, now
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "refused", None, None, 0, False,
                             "tool.not_offered")
        return (call.get("id") or "", name, f"{name}: tool not available in this conversation.", False, 0, entry)
    if egress.is_private_read(name):
        ctx.private_read = True
    if ctx.private_read and name in egress.EGRESS_AFTER_PRIVATE:
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "private-egress-denied", None, None, 0,
                             False, "private.egress_denied")
        return (call.get("id") or "", name, egress.denied_text(name), False, 0, entry)
    if ctx.tainted and ctx.principal.space is not None and name in spaces_mod.TAINT_DENIED:
        # fence-removal plan: personal data was read in this conversation; nothing may persist into the project now
        entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "tainted-denied", None, None, 0, False,
                             "tainted.denied")
        return (call.get("id") or "", name, f"{name}: not available in this conversation any more, because it used "
                "the person's private data. Answer in the chat only; do not save it to the project.", False, 0, entry)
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
            fx = eval_fixtures.tool_result(ctx.channel, name, tool) if eval_policy.active(ctx.channel) else None
            if fx is not None:
                out, ok, err = fx          # SPEC §735: the case decides what the server tool answers
            else:
                run_ctx, snap = await _person_ctx(ctx, name)
                try:
                    out, ok = await _run_handler(tool, run_ctx, args, timeout, ctx, rep), True
                finally:
                    if run_ctx is not ctx:
                        _write_back(ctx, run_ctx, snap)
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
        except Exception as e:  # noqa: BLE001 — a tool must not bring the turn down
            log.exception("strumento %s fallito", name)
            missing = _missing_required(tool, args)
            if missing and isinstance(e, (KeyError, TypeError, ValueError, AttributeError)):
                # N7: the handler could not run without a required parameter: name it (the opaque «errore (KeyError)»
                # made the model repeat the same call until the loop guard stopped it). A handler with its own
                # fallback for a missing value (ask_brain uses the user's text) never gets here.
                out, ok, err = (f"{name}: missing required parameter(s): {', '.join(missing)}. Parameters: "
                                f"{packs_mod.params_line(tool.parameters)}. Call {name} again with all the required "
                                "parameters."), False, "args.missing"
            else:
                out, ok, err = f"{name}: errore ({type(e).__name__}).", False, type(e).__name__
            outcome = idempotency.UNKNOWN
        finally:
            close_report(token)
            broker_mod.SPACE.reset(sp_token)
    raw_out = out
    if ok and egress.is_private_read(name) and isinstance(raw_out, str):
        ctx.private_words |= public_search.vocab_of(raw_out)       # what only a document said (public_web_search gate)
    plain_refusal = ok and idempotency.refused(raw_out)       # SPEC §235: for the undo log only
    out = _tool_output(tool, name, out, ok)
    ms = round((time.perf_counter() - t0) * 1000)
    # "Soft" error: the tool answered the model, but the source failed
    # (HA returning 500, blocked URL...). It counts as a failure in the log.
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
                         args, rep.get("results"), ms, ok, err, attempts=rep.get("attempts", 1))
    if rep.get("detail"):
        entry["detail"] = rep["detail"]         # SPEC §153.2: «parte 2/3» on the step
    if rep.get("display"):
        entry["display"] = rep["display"]       # SPEC «turn timeline»: a progress_list
    return call.get("id") or "", name, out, ok, ms, entry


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
    if name in (packs_mod.LOAD, packs_mod.USE) and st.ctx.packs is not None:
        # SPEC §745: the pack dispatchers are not in an agent's list; the tool they open is checked on its own
        # name (here for load_tools, in `_use_tool` for use_tool)
        return True
    if name == "run_code" and st.ctx.packs is not None and st.ctx.packs.pack_of(name) is not None:
        # SPEC §997: offered to this turn's agent by CODE_MODE_AGENTS; what it may call is the agent's own list
        return True
    return st.agent is None or st.agent.allows(name, device=device)


async def _refuse(ctx: ToolContext, call: dict) -> tuple:
    name = (call.get("function") or {}).get("name", "")
    entry = toollog.emit(ctx.turn_id, ctx.principal.user_id, name, "refused", None, None, 0,
                         False, "tool.not_offered")
    msg = f"{name}: tool not available in this conversation."
    pk = getattr(ctx, "packs", None)
    if pk is not None:
        # SPEC §751: point to the way in instead of leaving the model with a dead end
        msg += (" Tools in packs are reached with load_tools(packs) then use_tool(name, args). "
                + pk._listing())
    return (call.get("id") or "", name, msg, False, 0, entry)


DEEP_RESEARCH_MODE = "deep_research"
IMAGE_MODE = "image"


async def _image_block(ctx: ToolContext, step_log: "steps.StepLog", timings: Dict[str, Any],
                       text: str, agent: Optional["agents.AgentTurn"]) -> str:
    """Runs `generate_image` for the composer's «Generate image» mode (SPEC §712) and returns the
    block that tells the model what happened. The text of the message IS the prompt; the server
    calls the tool, the model only acknowledges. The same guards as a model's own call apply
    (`IMAGE_GEN`, `IMAGE_GEN_USERS`, space, agent, limits, paid confirmation)."""
    if ("generate_image" not in REGISTRY or (agent is not None and not agent.allows("generate_image"))
            or not spaces_mod.tool_allowed(ctx.principal, "generate_image")):
        timings["tools"].append({"tool": "generate_image", "name": "generate_image", "source": None,
                                 "results": None, "ms": 0, "ok": False, "err": "agent.not_allowed",
                                 "mode": IMAGE_MODE})
        return ("[Image mode turned on by the user, but drawing pictures is NOT available in this chat: "
                "say so in one sentence and do not describe a picture.]")
    call = {"id": "img0", "function": {"name": "generate_image",
                                       "arguments": json.dumps({"prompt": text[:2000]})}}
    args = json.loads(call["function"]["arguments"])
    await step_log.tool_start("img0", "generate_image", args)
    _cid, _name, out, ok, ms, entry = await _orch._exec_tool(ctx, call)
    await step_log.tool_end("img0", "generate_image", args, ok, ms, error=None if ok else out)
    timings["tools"].append({**entry, "mode": IMAGE_MODE})
    if ok and str(out).startswith("Generated"):
        return ("[Image mode turned on by the user: the picture was ALREADY generated by the server and is "
                f"shown below the message. Outcome: {out}\nDo not call generate_image again.]")
    if ok and str(out).startswith("NOT DONE YET"):
        return ("[Image mode turned on by the user: the picture is NOT generated yet. "
                f"{out}\nDo not call generate_image again in this turn.]")
    return (f"[Image mode turned on by the user, but no picture was made: {out}\n"
            "Explain the problem in one sentence and do not call generate_image again.]")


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
    from ..tools import web as web_tools
    ctx.research = {"memory_ok": web_tools.memory_allowed(ctx, agent), "pending": resumed}
    call = {"id": "deep0", "function": {"name": "deep_research",
                                        "arguments": json.dumps({"topic": text[:2000]})}}
    args = json.loads(call["function"]["arguments"])
    await step_log.tool_start("deep0", "deep_research", args)
    _cid, _name, out, ok, ms, entry = await _orch._exec_tool(ctx, call)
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
    if ok and kind == "done":
        return ("[Deep Search mode turned on by the user: the in-depth research FINISHED inside this turn. "
                f"{out}\nAnswer with the report; start no other research.]")
    return (f"[Deep Search mode turned on by the user, but the research did NOT start: {out}\n"
            "Explain the problem in one sentence.]")
