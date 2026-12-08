# SPDX-License-Identifier: AGPL-3.0-only
"""Procedural memory (SPEC §159): ERI writes its own skills.

A *learned* skill is a person's own skill (owner = that person) that ERI
wrote: a short procedure — when to use it, the steps, the checks, the
pitfalls — for a task that recurs. Facts stay in the memories; this is how
to DO something. Ported from what worked in the old harness (`skill_manage`): save a
procedure after a multi-step task that succeeded, after the person corrected
how it was done, after a «Non va» diagnosis whose fix is a way of working,
or when the person says «ricordati come si fa».

Three ways in, one gate (`save`):
- the `save_skill` tool, during a turn (explicit requests, corrections);
- `review_episode`, when a conversation ends (`memory_end`): a background
  model call reads the conversation (tool NAMES, never their results) and
  decides whether a procedure is worth keeping or an existing one needs a fix;
- `after_feedback`, when a «Non va» diagnosis is ready (`feedback`).

What the gate guarantees: the person did not turn learning off; the text has
no credential (the redaction patterns of §152); at most
`SKILLS_LEARN_DAILY_MAX` writes a day; ERI changes only skills it wrote
itself (a person's own skill is never touched: ERI suggests the change);
a new procedure that looks like an existing one is refused with the matching
ids, so ERI improves the existing one instead of piling up near-duplicates.
Saved at once, `on_request`, target chat; every change is a version and
the person can undo it (Studio → Skill).
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import (DESC_CHARS, NAME_CHARS, SCOPE_PERSONAL, SCOPE_WORK, TARGET_CHAT, Entry, Skill,
               count_owned, create, entries, learn_pref, learned_limits, limits, note_bad, note_correction,
               search, set_state, slug, store, stored, update, with_body)
from brain_core import llm_guard
from brain_core.llm_text import completion_text

log = logging.getLogger("brain-assist.skills.learn")

REASONS = ("task", "correction", "diagnosis", "explicit", "import")
BY = "eri"
STATS: Dict[str, int] = {"reviewed": 0, "created": 0, "updated": 0, "refused": 0, "nothing": 0,
                         "errors": 0}


class Refused(Exception):
    """A write the gate refused: `code` for logs and tests, `text` for the model."""

    def __init__(self, code: str, text: str, similar: Sequence[Entry] = ()):
        super().__init__(code)
        self.code, self.text, self.similar = code, text, list(similar)


def _flag(name: str, default: str) -> bool:
    return (os.getenv(name, default) or default).strip().lower() not in ("0", "false", "no", "off")


def install_default() -> bool:
    """`SKILLS_LEARN` (default on): may ERI write procedures, for people who
    did not choose."""
    return _flag("SKILLS_LEARN", "on")


def enabled_for(user_id: str) -> bool:
    p = learn_pref(user_id)
    return install_default() if p is None else p


def daily_max() -> int:
    try:
        return max(1, int(os.getenv("SKILLS_LEARN_DAILY_MAX", "5")))
    except ValueError:
        return 5


def looks_secret(text: str) -> bool:
    from ..feedback.trace import _SECRETS
    return any(rx.search(text or "") for rx in _SECRETS)


_PRIVATE = [re.compile(p) for p in (
    r"[\w.+-]+@[\w-]+\.[\w.-]+",                                      # an e-mail address
    r"(?<![\w.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\w.])",  # a LAN address
    r"(?<!\w)\+\d[\d ().-]{7,}\d",                                        # an international phone number
    r"(?i)\b[\w-]+\.(?:local|lan|internal|home\.arpa)\b",              # a private host name
)]


def looks_private(text: str) -> bool:
    """A work-space procedure is read by the whole space: no e-mail address, LAN address,
    phone number or private host name in it (Beacon's rule for memory that becomes a skill)."""
    return any(rx.search(text or "") for rx in _PRIVATE)


def has_trigger(description: str) -> bool:
    """The description decides WHEN the skill is loaded, so it must name the trigger."""
    return bool(re.match(r"(?i)\s*use (this )?(skill )?when\b", description or ""))


def writes_today(user_id: str, now: Optional[float] = None) -> int:
    t = (now if now is not None else time.time()) - 86400
    r = store().rows("SELECT COUNT(*) AS n FROM skill_versions v JOIN skills s ON s.id = v.skill_id "
                     "WHERE s.owner=? AND v.by=? AND v.at >= ? AND v.reason <> 'import'", (user_id, BY, t))
    return int(r[0]["n"]) if r else 0


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def similar(user_id: str, name: str, description: str, skip: str = "") -> List[Entry]:
    """The person's own skills that look like the same procedure: same name,
    close names (difflib ≥ 0.8), or the name's words all found in theirs and a
    strong description match."""
    mine = [e for e in entries(user_id) if e.skill.owner == user_id and e.skill.id != skip]
    out: List[Entry] = []
    n = _norm(name)
    for e in mine:
        en = _norm(e.skill.name)
        if n and (n == en or slug(name) == slug(e.skill.name)
                  or difflib.SequenceMatcher(None, n, en).ratio() >= 0.8):
            out.append(e)
    seen = {e.skill.id for e in out}
    for score, e in search(mine, f"{name} {description}", 5):
        if e.skill.id not in seen and score >= 9:
            out.append(e)
            seen.add(e.skill.id)
    return out[:5]


def _clean(v: Any, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def save(user_id: str, *, name: str, description: str, body: str, why: str, sid: str = "",
         scope: str = SCOPE_PERSONAL, ctx: Optional[Dict[str, Any]] = None, force_new: bool = False,
         enabled: bool = True, now: Optional[float] = None) -> Tuple[str, Skill]:
    """Create (or, with `sid`, improve) one of the person's learned
    procedures. Returns ("created"|"updated", skill); raises `Refused`."""
    if why not in REASONS:
        why = "task"
    if not user_id:
        raise Refused("skills.learn_no_person", "Procedures belong to a person: nothing saved.")
    if not enabled_for(user_id):
        raise Refused("skills.learn_off", "The user turned off learned procedures (Studio → Skill): "
                      "nothing saved. Do not mention it unless they ask.")
    name, description = _clean(name, NAME_CHARS), _clean(description, DESC_CHARS)
    body = (body or "").replace("\r\n", "\n").strip()
    lim = learned_limits()
    if not name or not description or not body:
        raise Refused("skills.learn_incomplete", "A procedure needs a name, a one-line description "
                      "(«Use when …») and a body with the steps.")
    # a candidate from another agent is reviewed by the person: a skill's own limit
    cap = limits()["body"] if why == "import" else lim["max_chars"]
    if len(body) > cap:
        raise Refused("skills.learn_too_long", f"Too long ({len(body)} characters, max {cap}): "
                      "keep only the steps, checks and pitfalls that matter.")
    if looks_secret(f"{name}\n{description}\n{body}"):
        raise Refused("skills.learn_secret", "It contains something that looks like a credential "
                      "(token, password, key): never store secrets in a procedure. Remove it and refer "
                      "to where the secret is kept instead.")
    if why != "import" and not has_trigger(description):
        raise Refused("skills.learn_trigger", "The description must start with «Use when …» and name the trigger "
                      "(a request, a command, an error): it decides when the procedure is loaded. Rewrite it.")
    if scope == SCOPE_WORK and why != "import" and looks_private(f"{name}\n{description}\n{body}"):
        raise Refused("skills.learn_private", "It holds an e-mail address, a LAN address, a phone number or a "
                      "private host name, and a work-space procedure is read by the whole space. Remove it "
                      "and say where to find it instead.")
    if why != "import" and writes_today(user_id, now) >= daily_max():
        raise Refused("skills.learn_daily_max", "Enough procedures saved today: nothing saved. Do not retry.")
    if sid:
        s = stored(sid)
        if s is None or s.owner != user_id:
            raise Refused("skills.not_found", f"No procedure «{sid}» of this user.")
        if not s.learned:
            raise Refused("skills.learn_not_mine", f"«{s.name}» was written by the user: do not change it. "
                          "Suggest the change in one sentence; they edit it in Studio → Skill.")
        old = with_body(s)
        if (old.name, old.description, old.body) == (name, description, body):
            return "updated", old
        out = update(sid, {"name": name, "description": description, "body": body}, by=BY, reason=why)
        if why == "correction":
            note_correction(user_id, sid)
        STATS["updated"] += 1
        return "updated", out
    if not force_new:
        dup = similar(user_id, name, description)
        if dup:
            lines = "; ".join(f"{e.skill.id} — {e.skill.name}" for e in dup)
            raise Refused("skills.learn_similar", "Similar skills already exist: " + lines + ". Improve the "
                          "right one instead (read it with load_skill, then save_skill with its id), or pass "
                          "new=true if this really is a different task.", dup)
    from .collection import max_per_person
    if count_owned(user_id) >= max_per_person():
        raise Refused("skills.too_many", "The user has too many skills: nothing saved.")
    s = create(user_id, name, description, body, "on_request", BY, target=TARGET_CHAT, learned=why,
               learned_ctx=json.dumps({k: v for k, v in (ctx or {}).items() if v}, ensure_ascii=False))
    # where it applies: the space it was learned in (a personal one may hold personal details)
    set_state(user_id, s.id, scope=scope if scope in (SCOPE_PERSONAL, SCOPE_WORK) else SCOPE_PERSONAL,
              **({} if enabled else {"enabled": False}))
    STATS["created"] += 1
    return "created", s


def saved_line(action: str, s: Skill) -> str:
    """What the tool returns after a write (the model tells the person)."""
    verb = "Saved the new procedure" if action == "created" else "Updated the procedure"
    return (f"{verb} «{s.name}» (id {s.id}) among the user's skills. Tell them in ONE short line, "
            f"e.g. «Ho salvato la procedura «{s.name}»: la trovi in Studio → Skill, dove puoi "
            "modificarla o annullarla.» It is listed for you from tomorrow; in this conversation "
            "you already know it.")


# ── the review at the end of a conversation ─────────────────────────────────

CORRECTION = re.compile(
    r"(?i)(^|\b)(no[,.!]\s|non (così|cosi|va bene|è così|e' cosi)|sbagliat|si fa così|si fa cosi|"
    r"devi (prima|sempre|usare)|la prossima volta|ricorda(ti)? (che|come|di)|invece di|"
    r"not like that|next time|you should have|always do|remember how)")
TRIVIAL = {"home_control", "home_state", "weather", "camera_look", "camera_privacy", "timer", "load_skill",
           "ask_user", "artifact", "mostra_ui"}


def min_tools() -> int:
    try:
        return max(2, int(os.getenv("SKILLS_LEARN_MIN_TOOLS", "4")))
    except ValueError:
        return 4


def worth_review(turns: List[Dict[str, Any]]) -> Optional[str]:
    """Why an ended conversation may hold a procedure (`task` | `correction`),
    or None: a turn that used at least `SKILLS_LEARN_MIN_TOOLS` tools that are
    not mere remote controls, or a later message that corrects ERI. A
    conversation in which ERI already saved one is left alone."""
    if any("save_skill" in (t.get("tools") or []) for t in turns):
        return None
    for i, t in enumerate(turns):
        if i and CORRECTION.search(t.get("user") or ""):
            return "correction"
    if any(len([n for n in t.get("tools") or [] if n and n not in TRIVIAL]) >= min_tools() for t in turns):
        return "task"
    return None


REVIEW = """You maintain the PROCEDURAL memory of ERI, a personal assistant: short skills that say HOW to do a task this user asks for again and again. Read the conversation below (each assistant turn lists the tools it called, in order) and decide whether ONE procedure is worth saving or fixing.

Save (action "create") only when the conversation shows a multi-step task that ended well and is likely to recur, or a way of working the user asked for or corrected ("no, si fa così"). Fix (action "update", with the id) when a procedure listed below was used or is about this task and the conversation shows it is wrong, incomplete or outdated. Otherwise action "none" — that is the usual answer.

A procedure must be grounded in THIS conversation: say in "evidence" which steps or correction in it justify the procedure (one sentence, no quotes of personal data). Prefer a workflow, a convention or the cause of a failure that keeps coming back; a gotcha tied to one file or one incident stays out. Do not save what the project's own docs (CLAUDE.md, AGENTS.md, README) already say.

Never save: facts about the user (those are memories), a one-off answer, trivia, anything that is true only today, secrets (tokens, passwords, keys), and personal details beyond what the steps need. Do not save what ERI already does by default.

The procedure, in English:
- name: 2-6 words, the task (e.g. "Monthly expense report").
- description: one line, "Use when <trigger>. <what it does>." (max 200 characters). The trigger is what decides when the procedure is loaded, so name it concretely (a request, a command, an error text), never "when needed".
- body: Markdown, under 2500 characters, with the sections "## When to use", "## Steps" (numbered, naming ERI's tools), "## Checks" and "## Pitfalls" (only those with content).
For "update" return the WHOLE new text (keep what was right).

Answer ONLY with JSON: {"action": "none"|"create"|"update", "id": "", "name": "", "description": "", "body": "", "reason": "task"|"correction", "evidence": ""}

Procedures the user already has:
{existing}
{used}
Conversation:
{conversation}
"""


def schema() -> Dict[str, Any]:
    s = {"type": "string"}
    return {"type": "json_schema", "json_schema": {"name": "procedure", "strict": True, "schema": {
        "type": "object", "additionalProperties": False,
        "required": ["action", "id", "name", "description", "body", "reason", "evidence"],
        "properties": {"action": {"type": "string", "enum": ["none", "create", "update"]},
                       "id": s, "name": s, "description": s, "body": s,
                       "reason": {"type": "string", "enum": ["task", "correction"]},
                       "evidence": s}}}}


def _render(turns: List[Dict[str, Any]], who: str, chars: int = 12000) -> str:
    rows = []
    for t in turns:
        if t.get("user"):
            rows.append(f"{who}: {t['user']}")
        if t.get("tools"):
            rows.append("(tools: " + ", ".join(t["tools"][:30]) + ")")
        if t.get("answer"):
            rows.append(f"assistant: {t['answer']}")
    return "\n".join(rows)[-chars:]


def parse(raw: str) -> Optional[Dict[str, str]]:
    s = (raw or "").strip()
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("action") not in ("none", "create", "update"):
        return None
    return {k: str(d.get(k) or "") for k in ("action", "id", "name", "description", "body", "reason", "evidence")}


def model() -> str:
    from ..config import settings
    return ((os.getenv("SKILLS_LEARN_MODEL") or os.getenv("MEMORY_END_SESSION_MODEL") or "").strip()
            or settings().batch_model)


async def review_episode(user_id: str, turns: List[Dict[str, Any]], *, who: str = "user",
                         scope: str = SCOPE_PERSONAL, ctx: Optional[Dict[str, Any]] = None
                         ) -> Optional[Dict[str, Any]]:
    """The end-of-conversation review (memory_end). None = not reviewed;
    otherwise what happened. Never raises."""
    why = worth_review(turns)
    if why is None or not enabled_for(user_id):
        return None
    from .. import llm
    from ..untrusted import wrap_untrusted
    try:
        mine = [e for e in entries(user_id) if e.skill.owner == user_id]
        existing = "\n".join(f"- {e.skill.id} — {e.skill.name}: {e.skill.description}"
                             for e in mine if e.skill.learned)[:4000] or "(none)"
        used_ids = {i for t in turns for i in t.get("skills") or []}
        used = [with_body(e.skill) for e in mine if e.skill.id in used_ids and e.skill.learned]
        used_txt = "".join(f"\nUsed in this conversation — {s.id} ({s.name}):\n{s.body[:3000]}\n" for s in used)
        prompt = REVIEW.replace("{existing}", existing).replace("{used}", used_txt).replace(
            "{conversation}", wrap_untrusted("conversation", _render(turns, who)))
        STATS["reviewed"] += 1
        with llm.background():
            out = await llm.chat([{"role": "user", "content": prompt}], None, model(), max_tokens=3000,
                                 response_format=schema(), template_kwargs=llm_guard.no_thinking())
        msg = out.get("message") or {}
        d = parse(completion_text(msg))
        if d is None or d["action"] == "none" or not d["body"].strip():
            STATS["nothing"] += 1
            return {"action": "none", "why": why}
        reason = d["reason"] if d["reason"] in ("task", "correction") else why
        sid = d["id"].strip() if d["action"] == "update" else ""
        # a «create» that looks like an existing procedure is refused (learn_similar): the
        # reviewer saw only its name, and replacing a text it did not read would lose steps
        action, s = save(user_id, name=d["name"], description=d["description"], body=d["body"],
                         why=reason, sid=sid, scope=scope,
                         ctx={**(ctx or {}), "evidence": _clean(d["evidence"], 300)})
        log.info("procedura %s per %s: %s (%s)", action, user_id, s.id, reason)
        return {"action": action, "id": s.id, "name": s.name, "why": reason}
    except Refused as e:
        STATS["refused"] += 1
        log.info("procedura non salvata per %s: %s", user_id, e.code)
        return {"action": "refused", "code": e.code, "why": why}
    except Exception as e:  # noqa: BLE001 - the memory of a conversation must not fail on this
        STATS["errors"] += 1
        log.warning("revisione delle procedure fallita per %s: %s", user_id, type(e).__name__)
        return {"action": "error", "error": type(e).__name__, "why": why}


# ── «Non va» (SPEC §152) ─────────────────────────────────────────────────────

def after_feedback(person: str, message: Dict[str, Any], verdict: Dict[str, Any], *,
                   space_id: Optional[str] = None, ctx: Optional[Dict[str, Any]] = None
                   ) -> Optional[Dict[str, Any]]:
    """A diagnosis is ready: the learned procedures the answer used count one
    «Non va» more; a fix that is a way of working becomes (or improves) a
    procedure of the person. Returns what was saved, or None. Never raises."""
    try:
        used = [i for i in ((message.get("meta") or {}).get("skills") or []) if isinstance(i, str)]
        mine = {e.skill.id: e.skill for e in entries(person) if e.skill.owner == person}
        for sid in used:
            if sid in mine and mine[sid].learned:
                note_bad(person, sid)
        p = verdict.get("procedure") or {}
        if not (p.get("name") and p.get("steps")):
            return None
        target = next((sid for sid in used if sid in mine and mine[sid].learned), "")
        steps = p["steps"].strip()
        desc = p.get("when") or p["name"]
        desc = desc if desc.lower().startswith("use when") else f"Use when {desc[0].lower()}{desc[1:]}"

        def improve(sid: str) -> Tuple[str, Skill]:
            # an existing procedure keeps its name and text: the fix is added to it
            old = with_body(stored(sid))  # type: ignore[arg-type]
            add = f"## Fix after a «Non va»\n{steps}"
            return save(person, name=old.name, description=old.description,
                        body=f"{old.body.rstrip()}\n\n{add}", why="diagnosis", sid=sid, ctx=ctx)
        try:
            if target:
                action, s = improve(target)
            else:
                body = steps if "## " in steps else "## Steps\n" + steps
                if p.get("when"):
                    body = f"## When to use\n{p['when'].strip()}\n\n{body}"
                action, s = save(person, name=p["name"], description=desc, body=body, why="diagnosis",
                                 scope=SCOPE_WORK if space_id else SCOPE_PERSONAL, ctx=ctx)
        except Refused as e:
            if e.code == "skills.learn_similar" and e.similar and e.similar[0].skill.learned:
                action, s = improve(e.similar[0].skill.id)
            else:
                log.info("procedura dalla diagnosi non salvata per %s: %s", person, e.code)
                return {"action": "refused", "code": e.code}
        return {"action": action, "id": s.id, "name": s.name}
    except Exception as e:  # noqa: BLE001 - the verdict is stored either way
        log.warning("procedura dalla diagnosi: %s", type(e).__name__)
        return None


def counts() -> Dict[str, Any]:
    return {"enabled": install_default(), "stats": dict(STATS), "limits": learned_limits(),
            "daily_max": daily_max(), "min_tools": min_tools()}
