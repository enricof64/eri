# SPDX-License-Identifier: AGPL-3.0-only
"""The advisor of a session (a second model the main one may consult): view, offer, switch."""
from __future__ import annotations

from typing import Any, Dict, Optional

from ..auth import Principal
from ..errors import ApiError
from .session_store import CLOSED, row, update
import assist.code.runner_client as runner_client


ADVISOR_MAX_USES = 3


def advisor_view(r: Dict[str, Any]) -> Dict[str, Any]:
    """What the clients show of a session's advisor (SPEC §193): on/off, the model (id + name)."""
    mid = r.get("advisor_model") or None
    label = None
    if mid:
        from .. import model_registry
        try:
            m = model_registry.load().models.get(mid)
        except model_registry.RegistryError:
            m = None
        label = m.label if m else mid
    return {"enabled": bool(r.get("advisor_on")) and bool(mid), "model": mid, "label": label}


# SPEC §203: the runner's crash offer is an approval of this tool; `NO_ADVISOR_MODEL` is the reason prefix of
# the refusal when the person has no API model (the runner tells the agent)
ADVISOR_CRASH_TOOL = "advisor_crash"


NO_ADVISOR_MODEL = "no_advisor_model"


def _advisor_usable(p: Principal, mid: str) -> bool:
    """An API model of THIS person for the Code advisor: paid, enabled, for Code, theirs to use, available."""
    from .. import model_registry
    person, scope = model_registry.caller(p)
    try:
        reg = model_registry.load()
        m = reg.models.get(mid)
        return bool(m and m.paid and m.enabled and "code" in m.uses and model_registry.may_use(m, person, scope)
                    and model_registry.available(m, reg, "code")[0])
    except model_registry.RegistryError:
        return False


def advisor_offer_model(p: Principal, r: Dict[str, Any]) -> str:
    """The model the crash offer proposes (SPEC §203): the one the person already picked for the advisor of this
    session, else the first API model of theirs that is usable and within its budget; "" = none. One model,
    named on the card: a different one is picked from the advisor menu before (the offer then uses it)."""
    from .. import model_registry, paid_models
    cands = [str(r.get("advisor_model") or "")]
    try:
        cands += list(model_registry.load().models)
    except model_registry.RegistryError:
        pass
    for mid in dict.fromkeys(c for c in cands if c):
        if not _advisor_usable(p, mid):
            continue
        try:
            paid_models.ensure_budget(mid, model_registry.caller(p)[0])
        except ApiError:
            continue
        return mid
    return ""


async def set_advisor(p: Principal, r: Dict[str, Any], enabled: bool, model: Optional[str]) -> Dict[str, Any]:
    """SPEC §193: turn the advisor of a session on or off, and pick its model — an API model, never a local one
    (the point is a stronger second opinion). It takes effect from the NEXT run: the engine starts once per run.
    The session becomes a paid one (the consultation is the advisor model's usage, recorded with the session's
    cost); the budget is checked here and the client asked the confirmation, as for a paid executor."""
    from .. import model_registry, paid_models
    from . import model_choice
    if r["status"] in CLOSED:
        raise ApiError(409, "code.state", f"session is {r['status']}")
    mid = (model or r.get("advisor_model") or "").strip()
    if not enabled:
        await runner_client.runner("POST", f"/sessions/{r['id']}/advisor", {"enabled": False})
        update(r["id"], advisor_on=0, **({"advisor_model": mid} if mid else {}))
        return advisor_view(row(r["id"]) or r)
    if not mid:
        raise ApiError(422, "code.advisor_model", "pick the model of the advisor")
    if not _advisor_usable(p, mid):
        raise ApiError(422, "code.advisor_model", "the advisor is an API model: pick one of yours")
    reg = model_registry.load()
    m = reg.models[mid]
    paid_models.ensure_budget(mid, model_registry.caller(p)[0])    # 402 code.budget_exceeded
    spec = model_choice.entry(m, None, reg)
    await runner_client.runner("POST", f"/sessions/{r['id']}/advisor",
                 {"enabled": True, "model": spec, "max_uses": ADVISOR_MAX_USES})
    update(r["id"], advisor_model=mid, advisor_on=1, paid=1)
    return advisor_view(row(r["id"]) or r)
