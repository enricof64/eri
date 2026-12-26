# SPDX-License-Identifier: MPL-2.0
"""ERI Code's model catalog against the router key of the runner (19/12).

ERI Code and ERI Chat read ONE catalog (`model_registry`: the base models, `ASSIST_CHAT_MODELS`,
`ASSIST_CODE_MODELS`, the owner's local-model switches, the API models), with a flag per surface
(`uses`, `code_roles`). What differs is the KEY: a chat turn goes to LiteLLM with brain-assist's key, a Code
session through the code-egress proxy with the runner's own key. A model the catalog offers to Code but that
key does not allow answered a bare LiteLLM 403 (`key_model_access_denied: The requested model 'local' is not
available for this API key`) in the middle of a session.

The trap that made it hard to see: the id LiteLLM receives is not always the catalog id. A model whose
reasoning goes by request parameters (`ASSIST_REASONING_PARAMS`, `thinking.kwargs`) runs as
`<id>@<option>` with its `upstream` (e.g. `local`); an alias-form model runs as its level alias. So the
check resolves every reasoning option of every Code row with `model_choice.entry` — exactly what a session
would send — and compares THOSE ids with what the key allows (`GET /egress/upstream-models` on the runner,
which asks the router with the key).

Note: the router's `/v1/models` does NOT list the models registered at runtime (API models, provider-bundle
ids such as `<bundle>/vendor/model`) and does not filter by key, so the runner's egress proxy also reads the
key's effective allow-list from `GET /key/info` and merges the two; `/v1/models` alone is the fallback.

Fail-open on purpose: when the runner or LiteLLM cannot be asked, nothing is hidden or refused here (the
egress proxy still answers a named `egress.model_not_allowed_by_key`)."""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Iterable, List, Optional

from .. import model_registry as mr
from ..errors import ApiError

log = logging.getLogger("brain-assist.code.key_access")

TTL_S = 60.0
_state: Dict[str, Any] = {"at": 0.0, "ids": None, "problems": [], "checked": 0.0}


def reset() -> None:
    _state.update(at=0.0, ids=None, problems=[], checked=0.0)


async def allowed(fresh: bool = False) -> Optional[frozenset]:
    """The router model ids the runner's key may call, or None when unknown (never a false refusal)."""
    now = time.monotonic()
    if not fresh and _state["ids"] is not None and now - _state["at"] < TTL_S:
        return _state["ids"]
    from .runner_client import runner
    try:
        d = await runner("GET", "/egress/upstream-models", timeout=10)
        raw = (d or {}).get("models") if isinstance(d, dict) else None
        if not isinstance(raw, list):
            return None          # malformed answer: unknown, never a false refusal
        ids = frozenset(str(x) for x in raw)
    except Exception as e:  # noqa: BLE001 - an older runner (404), runner or router down: unknown
        log.debug("code key check unavailable (%s)", type(e).__name__)
        return _state["ids"] if _state["ids"] is not None and now - _state["at"] < 10 * TTL_S else None
    if not ids:
        return None          # a key that lists nothing is a router quirk, not "everything is refused"
    changed = _state["ids"] is not None and ids != _state["ids"]
    _state.update(at=now, ids=ids)
    if changed and _state["checked"]:
        # the key was widened (or narrowed): the doctor's list follows now, not at its next 6-hour round
        _state.update(problems=problems_for(ids), checked=time.time())
    return ids


def wire_ids(entry: Dict[str, Any]) -> List[str]:
    """The LiteLLM model a runner entry really calls: its `upstream` (parameter form) or its id."""
    return [str(entry.get("upstream") or entry.get("id") or "")]


def needs(m: mr.Model, reg: Optional[mr.Registry] = None) -> Dict[Optional[str], str]:
    """{reasoning option (None = no reasoning): LiteLLM id it calls} for one Code model."""
    from . import model_choice
    reg = reg if reg is not None else mr.load()
    opts = list(model_choice.options(m.id, reg).get("reasoning_options") or []) or [None]
    out: Dict[Optional[str], str] = {}
    for o in opts:
        try:
            out[o] = wire_ids(model_choice.entry(m, o, reg))[0]
        except mr.RegistryError:
            continue
    return out


def missing(m: mr.Model, ids: Optional[Iterable[str]], reg: Optional[mr.Registry] = None) -> Dict[Optional[str], str]:
    """The options of `m` whose LiteLLM model the key does not allow ({} = all fine, or unknown key)."""
    if ids is None:
        return {}
    have = set(ids)
    return {o: w for o, w in needs(m, reg).items() if w and w not in have}


def _reason(miss: Dict[Optional[str], str]) -> str:
    names = ", ".join(sorted(set(miss.values())))
    return f"not allowed by the ERI Code router key (needs: {names})"


def _trim(row: Dict[str, Any], denied: List[str]) -> None:
    """The row's reasoning caps without the refused options (every field the clients read)."""
    opts = [o for o in (row.get("reasoning_options") or []) if o not in denied]
    row["reasoning_options"] = opts
    first = opts[0] if opts else None
    if isinstance(row.get("reasoning_options_detail"), list):
        row["reasoning_options_detail"] = [d for d in row["reasoning_options_detail"]
                                           if isinstance(d, dict) and d.get("id") not in denied]
    if isinstance(row.get("reasoning_levels"), list):
        row["reasoning_levels"] = [lv for lv in row["reasoning_levels"] if lv not in denied]
    for k in ("start_reasoning", "default_reasoning_option", "default_reasoning"):
        if row.get(k) in denied:
            row[k] = first
    if row.get("default_reasoning_level") in denied:
        row["default_reasoning_level"] = next(iter(row.get("reasoning_levels") or []), None)


def annotate(rows: List[Dict[str, Any]], ids: Optional[Iterable[str]], reg: Optional[mr.Registry] = None) -> List[Dict[str, Any]]:
    """The rows of `GET /v1/code/models`, marked against the key: a model none of whose options the key
    allows → `available: false` + `reason` (kept in the list, so a stored default does not silently vanish);
    some options refused → `reasoning_denied` (the options the picker must not offer) and `reasoning_options`
    without them."""
    if ids is None:
        return rows
    reg = reg if reg is not None else mr.load()
    out = []
    for r in rows:
        m = reg.models.get(str(r.get("id") or ""))
        if m is None:
            out.append(r)
            continue
        row = dict(r)
        miss = missing(m, ids, reg)
        if miss:
            allopts = needs(m, reg)
            if len(miss) >= len(allopts):
                row["available"] = False
                row["reason"] = _reason(miss)
            else:
                denied = [o for o in miss if o is not None]
                row["reasoning_denied"] = denied
                _trim(row, denied)
                row["key_note"] = _reason(miss)
        out.append(row)
    return out


async def ensure(entries: List[Dict[str, Any]]) -> None:
    """Before a session starts or changes model: 422 `code.model_key` naming the router model the runner's
    key does not allow, instead of a bare 403 halfway through the run. Unknown key → nothing."""
    ids = await allowed()
    if ids is None:
        return
    bad = [w for e in entries for w in wire_ids(e) if w and w not in ids]
    if bad:
        raise ApiError(422, "code.model_key",
                       f"this model needs the router model {', '.join(sorted(set(bad)))!s}, which the ERI Code key "
                       "does not allow: add it to that key's models (router) or pick another model")


async def check() -> List[str]:
    """The doctor: every Code model (base, ASSIST_CHAT_MODELS / ASSIST_CODE_MODELS, local switches) whose
    router model the runner's key does not allow, one ERROR line each. [] when fine or unknown."""
    from . import access
    try:
        c = access.cfg()
    except Exception:  # noqa: BLE001
        return []
    if not c.get("url") or not c.get("token"):
        return []                          # ERI Code is not configured here
    ids = await allowed(fresh=True)
    if ids is None:
        return []
    problems = problems_for(ids, log_them=True)
    _state.update(problems=problems, checked=time.time())
    return problems


def problems_for(ids: Iterable[str], log_them: bool = False) -> List[str]:
    """`<model>[@<option>] -> <LiteLLM id>` for every Code model option the key refuses."""
    try:
        reg = mr.load()
    except mr.RegistryError:
        return []
    problems = []
    for m in reg.models.values():
        if "code" not in m.uses or not m.enabled:
            continue
        miss = missing(m, ids, reg)
        for o, w in sorted(miss.items(), key=lambda x: str(x[0])):
            problems.append(f"{m.id}{'@' + o if o else ''} -> {w}")
            if log_them:
                log.error("ERI Code offers %r%s but the runner's router key does not allow %r: sessions with it "
                          "fail with 403 (add it to the key, or set `uses` without code)", m.id,
                          f" (reasoning {o})" if o else "", w)
    return problems


def status() -> Dict[str, Any]:
    return {"problems": list(_state["problems"]), "checked": bool(_state["checked"])}
