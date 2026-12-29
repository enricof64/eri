# SPDX-License-Identifier: MPL-2.0
"""Automatic recording of outcomes in the AGENT LEDGER (docs/dev/agent-ledger.md), from MACHINE signals.

The agent ledger is a per-project record of what was tried and how it ended. People and agents write to it through
tools; this module is the other writer: the platform itself. Where a place in brain-assist already holds a structured
outcome, it sends it to eri-brain-api `POST /v1/ledger/machine` as DATA and the server derives the outcome, the approach
identity and the evidence by code (`brain_core.agent_ledger_auto`):

* a check's exit code (ERI Code runs the project's check command: `check` event, `rc`);
* the CI conclusion of a session's pull request, and the pull request merged or closed (`pr_watch`, the `merged` event);
* a crew step that ended with an error code (`runner.Run`).

Rules, all deliberate:

* OFF unless `LEDGER_AUTO_RECORD` is on (and the server's `AGENT_LEDGER_ENABLED` + `AGENT_LEDGER_AUTO_ENABLED`).
* BEST EFFORT and fire-and-forget: a ledger that is down, off or slow never delays or fails a session, a watcher or a crew.
* NO FREE TEXT. Only exit codes, error codes, ids, the project's check command (its first words), file paths and
  content fingerprints. Nothing a model wrote and no command output ever leaves through here.
* SAME OWNER AND SCOPE as the coding-session journal: the person (or the work scope) that owns the session, the
  project's slug. A private session of a work space records nothing (the ledger is read by the whole space).
* Not wired, on purpose: consult sub-turns and background tasks that are not bound to a project (there is no project
  to file them under), and crews of a work space (their owner scope is resolved elsewhere); both are skipped silently.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any, Dict, Optional, Tuple

log = logging.getLogger("brain-assist.ledger-auto")

_SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_TIMEOUT_S = 6.0
_TASKS: set = set()


def enabled() -> bool:
    return (os.getenv("LEDGER_AUTO_RECORD") or "").strip().lower() not in ("", "0", "false", "no", "off")


def _slug(value: Any) -> Optional[str]:
    s = str(value or "").strip().lower()
    return s if _SLUG.fullmatch(s) else None


def session_target(r: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """(owner, project slug) of an ERI Code session row, the way the coding journal files it; None = record nothing."""
    from .code import memory
    if r.get("space_id") and r.get("visibility") == "private":
        return None
    raw = (r.get("project_slug") if r.get("space_id") else None) or memory.project_slug(r.get("path"))
    slug = _slug(raw)
    owner = str(r.get("owner") or "").strip()
    return (owner, slug) if owner and slug else None


async def send(owner: str, slug: str, signal: Dict[str, Any]) -> bool:
    """POST one signal. True when the server took it; never raises."""
    from .brain import _m, _req
    try:
        await asyncio.wait_for(_req("POST", _m("/v1/ledger/machine"), timeout=_TIMEOUT_S,
                                    json={"user_id": owner, "project": slug, "signal": signal}), _TIMEOUT_S + 1)
        return True
    except Exception as e:  # noqa: BLE001 - the ledger is optional: off, missing or down is fine
        log.info("ledger signal not recorded: %s", type(e).__name__)
        return False


def fire(owner: str, slug: str, signal: Dict[str, Any]) -> None:
    """Schedule `send` without waiting for it (and keep a reference so the task is not collected)."""
    if not enabled():
        return
    try:
        t = asyncio.get_running_loop().create_task(send(owner, slug, signal))
    except RuntimeError:
        return
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)


async def drain() -> None:
    """Wait for the signals in flight (tests, shutdown)."""
    while _TASKS:
        await asyncio.gather(*list(_TASKS), return_exceptions=True)


def _safe(fn):
    """A signal helper never raises into its caller (a watcher, a poll loop, a crew)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except Exception:  # noqa: BLE001
            log.debug("ledger signal skipped", exc_info=True)
    return wrapper


# ── ERI Code ────────────────────────────────────────────────────────────────

@_safe
def on_check(r: Dict[str, Any], ev: Dict[str, Any]) -> None:
    """The runner's `check` event: the check command's exit code and the fingerprints of the files it ran against."""
    if not enabled() or ev.get("rc") is None:
        return
    tgt = session_target(r)
    command = str(ev.get("command") or r.get("check") or "").strip()
    if tgt is None or not command:
        return
    fire(*tgt, {"kind": "check", "rc": ev.get("rc"), "command": command[:200], "ref": f"{r.get('id')}-{ev.get('seq') or 0}",
                "files": [{"path": f.get("path"), "fp": f.get("fp")} for f in (ev.get("files") or [])[:3]
                          if isinstance(f, dict)]})


@_safe
def on_pr(r: Dict[str, Any], state: str, number: Any, sha: Any = None) -> None:
    """A session's pull request ended: `merged` or `closed` (open ones are not an outcome)."""
    tgt = session_target(r) if enabled() else None
    if tgt is None or not isinstance(number, int) or isinstance(number, bool):
        return
    sig: Dict[str, Any] = {"kind": "pr", "state": state, "pr": number}
    if re.fullmatch(r"[0-9a-f]{7,40}", str(sha or "").lower()):
        sig["sha"] = str(sha).lower()
    fire(*tgt, sig)


@_safe
def on_ci(r: Dict[str, Any], conclusion: str, number: Any, sha: Any = None, failed_check: str = "") -> None:
    """The CI conclusion of a session's pull request head (`success` / `failure`; anything else is not an outcome)."""
    tgt = session_target(r) if enabled() else None
    if tgt is None or conclusion not in ("success", "failure") or not isinstance(number, int) or isinstance(number, bool):
        return
    sig: Dict[str, Any] = {"kind": "ci", "conclusion": conclusion, "pr": number, "check": str(failed_check or "ci")[:80]}
    if re.fullmatch(r"[0-9a-f]{7,40}", str(sha or "").lower()):
        sig["sha"] = str(sha).lower()
    fire(*tgt, sig)


# ── crews ───────────────────────────────────────────────────────────────────

async def _crew_slug(p: Any, crew: Dict[str, Any]) -> Optional[str]:
    """The ledger slug of the crew's project, resolved like the coding slot does; None when it cannot be."""
    pid = crew.get("project_id")
    if not pid:
        return None
    from .tools import code_task
    cands = await code_task.candidates(p)
    c = next((x for x in cands if x.get("id") == pid), None)
    return _slug((c or {}).get("slug"))


@_safe
def crew_step_failed(p: Any, crew: Dict[str, Any], step: str, code: str, run: str) -> None:
    """A crew step ended with an error code (`crews.member_timeout`, ...). Personal crews attached to a project only."""
    if not enabled() or not crew.get("project_id"):
        return
    try:
        from . import spaces
        if spaces.space_id(p) is not None:
            return                                   # a work space's crew: its owner scope is not resolved here
        owner = str(p.user_id or "").strip()
    except Exception:  # noqa: BLE001
        return
    sig = {"kind": "step", "step": "crew", "code": str(code or "").lower()[:48],
           "subject_id": f"{crew.get('id')}:{step}".lower()[:100], "ref": re.sub(r"[^A-Za-z0-9._-]", "-", str(run))[:80]}

    async def go() -> None:
        try:
            slug = await asyncio.wait_for(_crew_slug(p, crew), _TIMEOUT_S)
        except Exception as e:  # noqa: BLE001
            log.info("crew project not resolved for the ledger: %s", type(e).__name__)
            return
        if owner and slug:
            await send(owner, slug, sig)

    try:
        t = asyncio.get_running_loop().create_task(go())
    except RuntimeError:
        return
    _TASKS.add(t)
    t.add_done_callback(_TASKS.discard)


# ── advisory claims (parallel coding slots) ─────────────────────────────────

def claims_enabled() -> bool:
    return (os.getenv("LEDGER_CLAIMS") or "").strip().lower() not in ("", "0", "false", "no", "off")


async def claim(owner: str, slug: str, subject: str, *, agent: str, run_id: str, note: str = "", minutes: int = 30) -> Optional[Dict[str, Any]]:
    """Declare "this run is working on `subject`" to the ledger. Advisory: returns the answer (`id`, `conflict`, `text`)
    or None when claims are off, unreachable or refused. Never raises, never blocks the caller on a refusal."""
    if not claims_enabled() or not owner or not _slug(slug):
        return None
    from .brain import _m, _req
    try:
        d = await asyncio.wait_for(_req("POST", _m("/v1/ledger/claims"), timeout=_TIMEOUT_S, json={
            "user_id": owner, "project": slug, "subject": subject, "minutes": minutes, "note": note[:120],
            "agent": agent[:64], "run_id": run_id[:128]}), _TIMEOUT_S + 1)
        return d if isinstance(d, dict) else None
    except Exception as e:  # noqa: BLE001
        log.info("ledger claim not made: %s", type(e).__name__)
        return None


async def release(owner: str, slug: str, claim_id: Any) -> None:
    if not claims_enabled() or not isinstance(claim_id, int):
        return
    from .brain import _m, _req
    try:
        await asyncio.wait_for(_req("POST", _m("/v1/ledger/claims/release"), timeout=_TIMEOUT_S,
                                    json={"user_id": owner, "project": slug, "claim": claim_id}), _TIMEOUT_S + 1)
    except Exception as e:  # noqa: BLE001 - the lease runs out by itself
        log.info("ledger claim not released: %s", type(e).__name__)


def overlap_note(answer: Optional[Dict[str, Any]]) -> str:
    """The advisory text for a task brief: only when someone else holds an overlapping claim, as a data block."""
    if not answer or not answer.get("conflict"):
        return ""
    from . import untrusted
    text = untrusted.unfence_recalled(answer.get("text"))
    return untrusted.wrap_untrusted("agent ledger claims (advisory, unverified)", text) if text else ""
