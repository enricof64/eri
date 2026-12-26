# SPDX-License-Identifier: MPL-2.0
"""What a session looks like from outside: the public row, cost, steps, notification text, modes."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from .. import steps as _steps
from .texts import TEXTS
from .texts import t
from .access import assistant
from .session_store import CLOSED, payer, update
from .advisor import advisor_view


def public(r: Dict[str, Any], live: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {k: r.get(k) for k in ("id", "conversation_id", "mode", "path", "title", "model",
                                 "planner_model", "status", "created", "updated", "pr_url", "branch",
                                 "plan_state")}
    out["session_mode"] = r.get("session_mode") or "classic"
    out["code_mode"] = r.get("code_mode") or "classic"
    out["deep_link"] = f"brain://code/{r['id']}"
    # runner request id -> phone approval id (GET /v1/app/approvals/{id} has the nonce)
    out["approvals"] = json.loads(r.get("approvals") or "{}")
    out["summary"] = r.get("summary")
    # SPEC §125: what the clients show for the models (name, reasoning; never the alias)
    from . import model_choice
    out["model_info"] = model_choice.describe(r.get("model"))
    out["planner_model_info"] = model_choice.describe(r.get("planner_model"))
    out["paid"] = bool(r.get("paid"))
    out["advisor"] = advisor_view(r)
    out["cost"] = session_cost(r)
    out["awaiting_first_message"] = bool(r.get("first_context"))
    # SPEC §97: the PR status, live or the row's cache (absent = no PR: shape unchanged)
    pr = live.get("pr") if live and live.get("pr") is not None else json.loads(r.get("pr_status") or "null")
    if pr:
        out["pr"] = {k: v for k, v in pr.items() if k != "notified_sha"}
    if r.get("space_id"):              # SPEC §55 (personal rows: shape unchanged)
        out.update({k: r.get(k) for k in ("space_id", "project_id", "ticket_id", "author", "visibility")})
        out["visibility"] = r.get("visibility") or "project"
        if r.get("ticket_id"):
            # SPEC §85: the way back to the ticket ERI works on (the Lavoro shell opens it)
            out["ticket_link"] = f"brain://work/{r['space_id']}/tickets/{r['ticket_id']}"
    if live:
        for k in ("status", "branch", "base", "usage", "last_text", "last_outcome", "pending_approvals",
                  "seq", "error", "commit", "runs", "remotes", "repo", "check", "queue", "budget",
                  "parked", "resumable", "memory", "usage_by_model", "session_mode", "code_mode", "code_modes",
                  "plan_tasks", "plan", "auto", "context_usage", "permission_mode", "permission_modes", "host_tools",
                  # SPEC §90: the live activity line and the access regime of the banner
                  "activity", "full_access", "session_rules",
                  # SPEC §779: the session board's compact line (absent while the board is off)
                  "board",
                  # SPEC §138: internet after a private read (open | guarded | on)
                  "net_access"):
            if k in live:
                out[k] = live[k]
        if r["status"] in CLOSED:
            out["status"] = r["status"]
            out["resumable"] = False
    return out


def session_cost(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Estimated spend of a session on paid models (None = none used)."""
    if not r.get("paid"):
        return None
    from .. import paid_models
    try:
        u = paid_models.usage(payer(r), ref=r["id"])
    except Exception:  # noqa: BLE001
        return None
    return {"amount": u["total"]["amount"], "currency": u["total"]["currency"], "estimated": True}


def record_paid(r: Dict[str, Any], usage_by_model: Dict[str, Dict[str, Any]]) -> None:
    """Store the paid-model tokens of a run (delta since the last record:
    the runner's counters are per session)."""
    if not r.get("paid") or not usage_by_model:
        return
    from .. import model_registry, paid_models
    done = json.loads(r.get("paid_recorded") or "{}")
    for model, u in usage_by_model.items():
        if not model_registry.is_paid(model):
            continue
        tin = int(u.get("input") or 0) + int(u.get("cache_read") or 0)
        tout = int(u.get("output") or 0)
        crd = int(u.get("cache_read") or 0)
        prev = done.get(model) or {}
        d_in, d_out = tin - int(prev.get("input") or 0), tout - int(prev.get("output") or 0)
        d_cr = crd - int(prev.get("cache_read") or 0)          # SPEC §373: the runner reports the cache reads
        if d_in > 0 or d_out > 0:
            paid_models.record(payer(r), model, "code", r["id"], max(0, d_in), max(0, d_out),
                               cache_read=min(max(0, d_cr), max(0, d_in)))
        done[model] = {"input": tin, "output": tout, "cache_read": crd}
    update(r["id"], paid_recorded=json.dumps(done))


def steps_of(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Latest version of each step since the last user message (SPEC §23)."""
    out: Dict[str, Dict[str, Any]] = {}
    for ev in events:
        if ev.get("type") == "user_message":
            out = {}
        elif ev.get("type") == "step":
            st = ev.get("step") or {}
            out[str(st.get("id"))] = st
    return _steps.sanitize(list(out.values()))


def _last_check(buf: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for ev in reversed(buf):
        if ev.get("type") == "check":
            return ev
    return None


def _mmss(seconds: Any) -> str:
    try:
        s_ = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    return f"{s_ // 60}:{s_ % 60:02d}"


def done_notification(r: Dict[str, Any], ev: Dict[str, Any], check: Optional[Dict[str, Any]] = None
                      ) -> Dict[str, Any]:
    """The end-of-run push (SPEC §25.14): outcome, what changed, the check,
    time, LLM calls and (paid models) the cost; tap / «Apri» = the session."""
    status = str(ev.get("status") or "error")
    text = str(ev.get("text") or "").strip()
    files = ev.get("files") or []
    a = assistant(r.get("owner"))
    plan = ev.get("plan") or {}
    pstate = plan.get("state") if status == "ok" else None
    if pstate == "proposed" and plan.get("revision"):
        title = t("plan_revised_title", assistant=a, n=plan["revision"])
    elif pstate in ("proposed", "blocked", "failed", "archived"):
        title = t(f"plan_{pstate}_title", assistant=a, task=(plan.get("error") or {}).get("task") or "")
    elif status == "cap":
        title = t("done_cap", assistant=a)
    elif status == "paused":
        title = t("done_paused", assistant=a)
    elif status == "ok":
        title = t("done_ok", assistant=a)
    elif status == "interrupted":
        title = t("done_interrupted", assistant=a)
    else:
        title = t("done_fail", assistant=a, status=t(f"outcome_{status}") if f"outcome_{status}" in TEXTS
                  else status)
    lines = [f"«{(r.get('title') or '')[:80]}»"]
    if pstate == "proposed":
        lines.append(t("plan_ready_body", change=plan.get("change") or "", n=int(plan.get("total") or 0)))
    elif plan.get("total"):
        lines.append(t("plan_progress", done=plan.get("done") or 0, total=plan["total"]))
    if pstate in ("blocked", "failed", "exploring") and (plan.get("error") or {}).get("message"):
        lines.append(str(plan["error"]["message"])[:200])
    elif status != "ok" and ev.get("error"):
        lines.append(str(ev["error"])[:200])
    elif text:
        lines.append(text[:280] + ("…" if len(text) > 280 else ""))
    if files:
        lines.append(t("n_files", n=len(files)) + ": " + ", ".join(str(f.get("path")) for f in files[:4])
                     + ("…" if len(files) > 4 else ""))
    facts = []
    if check and check.get("ok") is not None:
        facts.append(t("check_ok") if check.get("ok") else t("check_fail"))
    if ev.get("elapsed_s"):
        facts.append(_mmss(ev["elapsed_s"]))
    u = ev.get("usage") or {}
    if u.get("llm_calls"):
        facts.append(t("n_calls", n=u["llm_calls"]))
    cost = session_cost(r)
    if cost and cost.get("amount"):
        facts.append(f"≈ {cost['amount']:.3f} {cost['currency']}")
    if facts:
        lines.append(" · ".join(facts))
    if status in ("interrupted", "error", "stall", "timeout", "budget", "cap", "paused") or pstate in ("blocked", "failed"):
        lines.append(t("hint_resume"))
    return {"title": title, "body": "\n".join(x for x in lines if x).strip() or title,
            "deep_link": f"brain://code/{r['id']}"}


# ── session creation ────────────────────────────────────────────────────────

def resolve_mode(code_mode: Optional[str], session_mode: Optional[str], permission_mode: Optional[str],
                 plan_tasks: bool = False) -> Tuple[str, bool]:
    """Map legacy session_mode/permission_mode to code_mode/plan_tasks.

    Returns: (effective_code_mode, effective_plan_tasks)

    Mapping: session_mode task → plan + plan_tasks True; auto → semi_auto; plan → plan
    permission_mode: ask→classic, auto→semi_auto, plan→plan, bypass→full_auto
    Priority: code_mode wins; then session_mode; then permission_mode; else classic
    """
    # If code_mode is already provided, validate and use it
    if code_mode:
        return code_mode, plan_tasks

    # Map session_mode
    if session_mode == "task":
        return "plan", True
    elif session_mode == "auto":
        return "semi_auto", plan_tasks
    elif session_mode == "plan":
        return "plan", plan_tasks

    # Map permission_mode
    if permission_mode == "bypass":
        return "full_auto", plan_tasks
    elif permission_mode == "auto":
        return "semi_auto", plan_tasks
    elif permission_mode == "plan":
        return "plan", plan_tasks
    elif permission_mode == "ask":
        return "classic", plan_tasks

    # Default
    return "classic", plan_tasks


def mode_label(m: str) -> str:
    """Return the translation label for a code mode."""
    return t(f"mode_{m}")


def row_model_id(m: Any, entry: Dict[str, Any]) -> str:
    """What the session row stores for a model entry: the registry id, or the
    entry's own id when reasoning chose another one (alias, `<id>@<option>`)."""
    plain = m.upstream or m.id
    return m.id if entry.get("id") == plain else str(entry["id"])


def context_policy() -> Dict[str, float]:
    """SPEC §372: the owner's context settings (the chat's, `context.cfg`/`context.margin`) as the runner
    wants them: the share of the window at which ERI Code compacts by itself and the safety margins. The
    window itself stays the provider's. Read at each session start / message / model change, so a change
    in the dashboard reaches the next run (`context.refresh_settings` keeps the values within a minute)."""
    from .. import context
    return {"condense_at": round(context.cfg()["condense_at"], 4),
            "margin_local": round(context.margin(False), 4), "margin_cloud": round(context.margin(True), 4)}
