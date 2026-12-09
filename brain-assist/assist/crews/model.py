# SPDX-License-Identifier: AGPL-3.0-only
"""The pure rules of a crew (SPEC §854.2): slots, flow, validation. No I/O except the model check, injected."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

from ..errors import ApiError

KINDS = ("chat", "coding", "remote")
NOTIFY = ("push", "chat", "call")                  # how the person is reached (SPEC §854.13); only `push` acts today
CONSENTS = ("classic", "plan", "semi_auto", "full_auto")   # ERI Code's own modes (SPEC §25), `classic` = ask for each action
_MACHINE = re.compile(r"^m_[0-9a-f]{20}$")
FLOWS = ("pipeline", "fanout", "review_loop")
import os

SLOTS_DEFAULT = 10            # CREWS_MAX_SLOTS; the hand-off tree's fan-out cap (§427.1) is separate: see 854.2


def max_slots() -> int:
    try:
        return max(1, min(20, int(os.getenv("CREWS_MAX_SLOTS", SLOTS_DEFAULT))))
    except ValueError:
        return SLOTS_DEFAULT

LEAD = "lead"
ROLE_CHARS = 600
NAME_CHARS = 80
_SLOT_ID = re.compile(r"^[a-z][a-z0-9_-]{0,23}$")
_PROJECT = re.compile(r"^pr_[0-9A-Za-z]{10,40}$")

# The coding template (SPEC §854.2): Hub agents by id (`agent_hub`), installed first, then the crew points at them.
CODING_TEMPLATE: Dict[str, Any] = {
    "id": "coding", "name": "Coding crew", "origin": "eri", "validated": True, "source": "shipped", "description": "Plan, write and review a change.",
    "lead": {"id": LEAD, "kind": "chat", "agent_hub": "chief-of-staff",
             "role": "Frame the goal for the team and, at the end, answer the person with what was done."},
    "slots": [
        {"id": "planner", "kind": "chat", "agent_hub": "planner",
         "role": "Produce a short, ordered plan of the change: files, risks, tests. Do not write the code."},
        {"id": "writer", "kind": "coding", "agent_hub": "coder",
         "role": "Implement the plan in a worktree and run the checks. If reviewer notes are given, fix every one of them."},
        {"id": "reviewer", "kind": "chat", "agent_hub": "code-reviewer", "consent": "classic",
         "role": "Review the change against the plan. Start your answer with APPROVED if it is fine, otherwise with "
                 "CHANGES: and a numbered list of what to fix."},
    ],
    "flow": {"type": "review_loop", "steps": ["planner", "writer", "reviewer"], "max_rounds": 2},
    "autonomy": "classic",
    "max_parallel": 2,
}


def _bad(code: str, msg: str) -> ApiError:
    return ApiError(422, "crews." + code, msg)


def clean_slot(raw: Any, model_ok: Optional[Callable[[str], bool]] = None, lead: bool = False) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise _bad("slot_invalid", "a slot is an object")
    sid = str(raw.get("id") or (LEAD if lead else "")).strip().lower()
    if not _SLOT_ID.match(sid) or (lead and sid != LEAD) or (not lead and sid == LEAD):
        raise _bad("slot_id", "slot id: lowercase letters, digits, - and _ (max 24); «lead» is the lead's only")
    kind = str(raw.get("kind") or "chat").strip().lower()
    if kind not in KINDS:
        raise _bad("slot_kind", "slot kind: one of " + ", ".join(KINDS))
    if lead and kind != "chat":
        raise _bad("slot_kind", "the lead is a chat agent")
    out: Dict[str, Any] = {"id": sid, "kind": kind}
    agent = str(raw.get("agent") or "").strip()
    if kind == "chat" and not agent:
        raise _bad("slot_agent", f"slot {sid}: a chat slot names a stored agent")
    if agent:
        out["agent"] = agent[:120]
    model = str(raw.get("model") or "").strip()
    if model:
        if model_ok is not None and not model_ok(model):
            raise _bad("slot_model", f"slot {sid}: that model is not available to you")
        out["model"] = model
    role = " ".join(str(raw.get("role") or "").split())
    if len(role) > ROLE_CHARS:
        raise _bad("slot_role", f"slot {sid}: role is at most {ROLE_CHARS} characters")
    out["role"] = role
    consent = str(raw.get("consent") or "").strip().lower()
    if consent:
        # an OVERRIDE of the crew's default autonomy (SPEC §854.2), more or less strict; only where it means something
        if consent not in CONSENTS:
            raise _bad("slot_consent", f"slot {sid}: consent is one of " + ", ".join(CONSENTS))
        if kind == "chat" and consent != "classic":
            raise _bad("slot_consent", f"slot {sid}: a chat member can only be set to classic (it then waits for your review); its approvals are your usual gate")
        out["consent"] = consent
    if raw.get("escalate") is True:
        if lead:
            raise _bad("slot_escalate", "the lead is already the point of contact")
        out["escalate"] = True        # this member may notify the person directly, bypassing the lead (explicit opt-in)
    ch = str(raw.get("notify") or "").strip().lower()
    if ch:
        if ch not in NOTIFY:
            raise _bad("slot_notify", f"slot {sid}: notify is one of " + ", ".join(NOTIFY))
        out["notify"] = ch
    if raw.get("human_gate") is True:
        if lead:
            raise _bad("slot_gate", "the lead cannot be a human gate")
        out["human_gate"] = True
    if kind == "remote":
        if raw.get("opt_in") is not True:
            raise _bad("remote_opt_in", f"slot {sid}: a remote slot needs an explicit opt_in: true")
        out["opt_in"] = True
        machine = str(raw.get("machine") or "").strip()
        if not _MACHINE.match(machine):
            raise _bad("slot_machine", f"slot {sid}: a remote slot names a machine (m_…) allowed in the remote-control settings")
        out["machine"] = machine
    return out


def clean_flow(raw: Any, slot_ids: List[str]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise _bad("flow_invalid", "flow is an object")
    typ = str(raw.get("type") or "").strip().lower()
    if typ not in FLOWS:
        raise _bad("flow_type", "flow type: one of " + ", ".join(FLOWS))
    steps = [str(s).strip().lower() for s in (raw.get("steps") or [])]
    if not steps or len(set(steps)) != len(steps) or any(s not in slot_ids for s in steps):
        raise _bad("flow_steps", "flow steps: distinct slot ids of this crew (the lead is not a step)")
    out: Dict[str, Any] = {"type": typ, "steps": steps}
    if typ == "review_loop":
        if len(steps) < 2:
            raise _bad("flow_steps", "a review loop needs at least a writer and a reviewer (the last two steps)")
        try:
            rounds = int(raw.get("max_rounds") or 2)
        except (TypeError, ValueError):
            rounds = 0
        if not 1 <= rounds <= 3:
            raise _bad("flow_rounds", "max_rounds: 1 to 3")
        out["max_rounds"] = rounds
    return out


def effective(crew: Dict[str, Any], slot: Dict[str, Any]) -> str:
    """The autonomy level a slot runs at: its own override, else the crew's default (SPEC §854.2)."""
    return slot.get("consent") or crew.get("autonomy") or "classic"


def gated(crew: Dict[str, Any], slot: Dict[str, Any], implied: bool = True) -> bool:
    """Does the run wait for a person after this member? (SPEC §854.11) `human_gate` says so; so does the level `classic`:
    a coding or remote member at its effective level classic (the crew's default or its own), or a chat member explicitly set to classic.
    Never the lead."""
    if slot.get("id") == LEAD:
        return False
    if slot.get("human_gate"):
        return True
    if not implied:                      # SPEC §857: the person turned «classic implies the gate» off; only the explicit flag counts
        return False
    if slot.get("kind") in ("coding", "remote"):
        return effective(crew, slot) == "classic"
    return slot.get("consent") == "classic"


def fingerprint(crew: Dict[str, Any]) -> str:
    """What a full_auto confirmation covers: the members, their prompts (roles), models, machines, levels, gates and the flow.
    Any change gives another value, so the confirmation is asked again (SPEC §854.2)."""
    import hashlib
    import json as _json
    keys = ("id", "kind", "agent", "model", "role", "machine", "human_gate")
    # also: the project, the parallelism and a digest of each referenced agent's instructions, tools and model (`runner.sealed`),
    # so an edit of a SHARED agent by someone else makes the confirmation necessary again (SPEC §854.2)
    body = {"autonomy": crew.get("autonomy") or "classic", "flow": crew.get("flow"), "project": crew.get("project_id"),
            "parallel": crew.get("max_parallel"), "digests": crew.get("_digests") or {},
            "members": [{**{k: s.get(k) for k in keys}, "level": effective(crew, s)}
                        for s in [crew.get("lead") or {}, *(crew.get("slots") or [])]]}
    return hashlib.sha256(_json.dumps(body, sort_keys=True).encode()).hexdigest()[:24]


def needs_auto_confirm(crew: Dict[str, Any]) -> bool:
    """True when a coding or remote slot would run semi_auto or full_auto."""
    return any(s.get("kind") in ("coding", "remote") and effective(crew, s) in ("semi_auto", "full_auto")
               for s in crew.get("slots") or [])


def has_remote(crew: Dict[str, Any]) -> bool:
    return any(s.get("kind") == "remote" for s in crew.get("slots") or [])


def needs_strong_caller(crew: Dict[str, Any]) -> bool:
    """A crew that drives a machine or runs a coding/remote member automatically may only be created, changed, confirmed or
    started by the person's own browser or app, never by a LAN identity, an agent or a machine token (SPEC §854.4)."""
    return has_remote(crew) or needs_auto_confirm(crew)


def automatic(crew: Dict[str, Any], slot: Dict[str, Any]) -> bool:
    return slot.get("kind") in ("coding", "remote") and effective(crew, slot) in ("semi_auto", "full_auto")


def untrusted_into_automatic(crew: Dict[str, Any], agents: Dict[str, Dict[str, Any]]) -> str:
    """The slot id of a semi_auto/full_auto coding or remote member that would receive free text written by a tool-using chat
    member (which may have read a web page, a mail or a document), else ''. SPEC §854.11: the crew is refused; the member must run
    at classic (it then asks the person for each action) or the tool-using member must not come before it. A fan-out passes
    only the goal, so it cannot carry text between members."""
    flow = crew.get("flow") or {}
    if flow.get("type") == "fanout":
        return ""
    by_id = {s["id"]: s for s in crew.get("slots") or []}
    steps = [x for x in flow.get("steps") or [] if x in by_id]

    def risky(sid: str) -> bool:
        s = by_id[sid]
        if s.get("kind") != "chat":
            return False
        tools = (agents.get(sid) or {}).get("tools")
        return tools is None or bool(tools)
    for i, sid in enumerate(steps):
        if not automatic(crew, by_id[sid]):
            continue
        # a pipeline feeds a step with the steps before it; a review loop also feeds the writer with the reviewer's notes
        feeders = steps[:i] if flow.get("type") == "pipeline" else [x for x in steps if x != sid]
        if any(risky(f) for f in feeders):
            return sid
    return ""


def confirmed(crew: Dict[str, Any]) -> bool:
    c = crew.get("auto_confirmed") or {}
    return bool(c) and c.get("fp") == fingerprint(crew)


def clean(data: Dict[str, Any], model_ok: Optional[Callable[[str], bool]] = None,
          base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The fields to store, from a create body (`base` None) or a partial patch merged over `base`."""
    merged = {**(base or {}), **{k: v for k, v in data.items() if k in (
        "name", "description", "project_id", "lead", "slots", "flow", "max_parallel", "autonomy", "notify")}}
    name = " ".join(str(merged.get("name") or "").split())
    if not name or len(name) > NAME_CHARS:
        raise _bad("name", f"name: 1 to {NAME_CHARS} characters")
    pid = merged.get("project_id") or None
    if pid is not None and not _PROJECT.match(str(pid)):
        raise _bad("project", "project_id: a project id (pr_…)")
    lead = clean_slot(merged.get("lead") or {"kind": "chat", "agent": ""}, model_ok, lead=True)
    slots = [clean_slot(s, model_ok) for s in (merged.get("slots") or [])]
    ids = [s["id"] for s in slots]
    if not slots or len(slots) > max_slots() or len(set(ids)) != len(ids):
        raise _bad("slots", f"slots: 1 to {max_slots()}, distinct ids")
    flow = clean_flow(merged.get("flow") or {}, ids)
    try:
        par = int(merged.get("max_parallel") or 2)
    except (TypeError, ValueError):
        par = 0
    if not 1 <= par <= 4:
        raise _bad("parallel", "max_parallel: 1 to 4")
    autonomy = str(merged.get("autonomy") or "classic").strip().lower()
    if autonomy not in CONSENTS:
        raise _bad("autonomy", "autonomy: one of " + ", ".join(CONSENTS))
    notify = str(merged.get("notify") or "push").strip().lower()
    if notify not in NOTIFY:
        raise _bad("notify", "notify: one of " + ", ".join(NOTIFY))
    return {"name": name, "autonomy": autonomy, "notify": notify, "description": " ".join(str(merged.get("description") or "").split())[:400],
            "project_id": pid, "lead": lead, "slots": slots, "flow": flow, "max_parallel": par}


_TPL_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_HUB_AGENT = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
TEMPLATES_MAX = 40            # templates read from one hub index


def clean_template(raw: Any) -> Optional[Dict[str, Any]]:
    """A crew template from a Hub index (SPEC §854.18): third-party data, so it is rebuilt from the fields we know, shortened and
    checked with the same rules as a crew (slots, flow). Data only: no remote member, no agent id of the person, no model.
    None when it is not a valid template (the caller skips it)."""
    if not isinstance(raw, dict):
        return None
    tid = str(raw.get("id") or "").strip()
    if not _TPL_ID.match(tid):
        return None
    try:
        raw_slots = raw.get("slots")
        if not isinstance(raw_slots, list) or not 1 <= len(raw_slots) <= max_slots():
            return None

        def slot(r: Any, lead: bool) -> Dict[str, Any]:
            if not isinstance(r, dict) or r.get("kind") not in ("chat", "coding"):
                raise _bad("slot_kind", "a template member is chat or coding")
            hub_agent = str(r.get("agent_hub") or "")
            if not _HUB_AGENT.match(hub_agent):
                raise _bad("slot_agent", "a template member names a Hub agent")
            c = clean_slot({**r, "agent": "x", "model": "", "notify": "", "escalate": False, "human_gate": r.get("human_gate")}, None, lead=lead)
            c.pop("agent", None)
            c.pop("escalate", None)
            c["agent_hub"] = hub_agent
            return c

        lead = slot(raw.get("lead"), True)
        slots = [slot(r, False) for r in raw_slots]
        ids = [x["id"] for x in slots]
        if len(set(ids)) != len(ids):
            return None
        flow = clean_flow(raw.get("flow"), ids)
        autonomy = str(raw.get("autonomy") or "classic")
        if autonomy not in CONSENTS:
            return None
        try:
            parallel = max(1, min(4, int(raw.get("max_parallel") or 2)))
        except (TypeError, ValueError):
            parallel = 2
    except ApiError:
        return None
    origin = "eri" if raw.get("origin") == "eri" else "community"
    return {"id": tid, "name": " ".join(str(raw.get("name") or tid).split())[:NAME_CHARS],
            "description": " ".join(str(raw.get("description") or "").split())[:400],
            "lead": lead, "slots": slots, "flow": flow, "autonomy": autonomy, "max_parallel": parallel,
            "origin": origin, "validated": raw.get("validated") is True or origin == "eri", "source": "hub"}
