# SPDX-License-Identifier: MPL-2.0
"""The triage worker (SPEC §1002.1): from a synced stranger's issue to an internal note and, at most, one template reply.

The sync engine calls :func:`consider` right after it applied an issue to eri-brain-api. Triage works from the forge payload
the engine just fetched (in memory); it never reads the ticket routes, so the quarantine needs no exception here and
none anywhere else. Every decision ends in ``POST /v1/internal/tickets/triage/{id}/outcome``; the server enforces the
limits in the same transaction. Nothing in this module raises into the sync loop."""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from . import config, gate, runner as runner_mod, sanitize, schema, templates

log = logging.getLogger("brain-assist.tickets.triage")

STATS: Counter = Counter()          # counts only; the owner's digest line reads these
PATH = "/v1/internal/tickets/triage"


@dataclass
class Job:
    tracker: Dict[str, Any]
    host: str
    owner: str
    name: str
    issue: Any
    comments: Sequence[Any]
    ticket_id: str
    own_login: str = ""
    app: bool = False                   # the tracker syncs through the GitHub App (the only way a reply can be sent)
    extra: Dict[str, Any] = field(default_factory=dict)


# ── the server, through the sync engine's service credential ────────────────────────

async def _api(method: str, path: str, json: Any = None) -> Any:
    from ..sync import engine
    return await engine.mem0(method, path, json=json)


# ── the entry point of the engine ────────────────────────────────────────────

def consider(tr: Dict[str, Any], repo: Any, cred: Any, issue: Any, comments: Sequence[Any], applied: Dict[str, Any],
             *, importing: bool = False) -> str:
    """Cheap eligibility, then queue the job. Returns a code (for tests and the audit log); never raises."""
    try:
        meta = tr.get("meta") or {}
        if config.mode_for(meta) == "off":
            return _count("off")
        if importing:
            return _count("import")
        if issue.is_pull_request:
            return _count("pull_request")
        if issue.state != "open":
            return _count("closed")
        if getattr(issue, "locked", False):
            return _count("locked")
        if gate.is_bot(issue.author_type, issue.author):
            return _count("bot")
        ap = applied or {}
        tid = str(ap.get("ticket_id") or "")
        if not tid or ap.get("dropped"):
            return _count("no_ticket")
        # only what the owner named starts a triage: a new ticket, an edit of its title or body, a new comment. A
        # maintainer's label or assignee change on an old issue is none of these.
        if not (ap.get("created") or ({"title", "body"} & set(ap.get("changed") or ())) or ap.get("comments")):
            return _count("no_trigger")
        from ...code import github_app
        job = Job(tr, repo.host, repo.owner, repo.name, issue, list(comments or []), tid,
                  own_login=str(getattr(cred, "account", "") or ""),
                  app=github_app.parse_connection(str(meta.get("connection_id") or "")) is not None)
        return submit(job)
    except Exception:  # noqa: BLE001 — triage never breaks the sync
        log.warning("triage: consider failed")
        return _count("error")


_Q: Optional[asyncio.Queue] = None
_WORKER: Optional[asyncio.Task] = None


def _count(code: str) -> str:
    STATS[code] += 1
    return code


def submit(job: Job) -> str:
    global _Q, _WORKER
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return _count("no_loop")
    if _Q is None:
        _Q = asyncio.Queue(maxsize=config.queue_max())
    try:
        _Q.put_nowait(job)
    except asyncio.QueueFull:
        return _count("queue_full")
    if _WORKER is None or _WORKER.done():
        _WORKER = loop.create_task(_loop())
    return _count("queued")


async def _loop() -> None:
    assert _Q is not None
    while True:
        try:
            job = await asyncio.wait_for(_Q.get(), timeout=60)
        except asyncio.TimeoutError:
            return                                  # idle: the next submit starts a new worker
        try:
            out = await process(job)
            log.info("triage: %s", out)
        except Exception:  # noqa: BLE001
            _count("error")
            log.warning("triage: job failed")


def reset() -> None:
    global _Q, _WORKER
    STATS.clear()
    _Q = None
    if _WORKER is not None and not _WORKER.done():
        _WORKER.cancel()
    _WORKER = None


def digest_line() -> str:
    """Counts only (no text, no names) for the owner's digest; empty when nothing happened."""
    s = STATS
    keys = ("triaged", "replied_auto", "held", "suspicious", "withheld", "refused", "unavailable")
    if not any(s[k] for k in keys):
        return ""
    return "Issue triage: " + ", ".join(f"{k.replace('_', ' ')} {s[k]}" for k in keys if s[k])


# ── one job ──────────────────────────────────────────────────────────────────

def _slug(job: Job) -> str:
    return f"{job.owner}/{job.name}"


def _note(job: Job, res: Optional[schema.Result], code: str, plan: str = "") -> str:
    lines = [f"Automatic triage of issue #{int(job.issue.number)} ({_slug(job)}): {code}."]
    if res is not None:
        lines.append(f"Verdict: {res.verdict}.")
        if res.summary:
            lines.append(f"Summary (not published unless it passed the filter): {res.summary}")
        if res.questions:
            lines.append("Missing information: " + ", ".join(res.questions) + ".")
        if res.log_excerpt:
            lines.append("Log excerpt (internal only):\n" + res.log_excerpt)
    if plan:
        lines.append("Fix plan (read-only; nothing was pushed, a pull request needs the owner's approval):\n" + plan[:3000])
    return "\n\n".join(lines)


async def _record(job: Job, h: str, verdict: str, note: str, reply: Optional[Dict[str, Any]] = None,
                  suspicious: bool = False) -> Dict[str, Any]:
    body: Dict[str, Any] = {"content_hash": h, "verdict": verdict, "note": note, "suspicious": suspicious}
    if reply:
        body["reply"] = reply
    return await _api("POST", f"{PATH}/{job.ticket_id}/outcome", body)


def _template_for(res: schema.Result) -> Optional[str]:
    return {"reproduced": "reproduced", "need_info": "need_info", "not_reproduced": "need_info"}.get(res.verdict)


async def process(job: Job, *, runner: Optional[runner_mod.SandboxRunner] = None) -> str:
    """Triage one issue. Returns a short code; the only side effects are the outcome call and the counters."""
    tr, issue = job.tracker, job.issue
    mode = config.mode_for(tr.get("meta"))
    if mode == "off":
        return _count("off")
    st = await _api("GET", f"{PATH}/{job.ticket_id}/state")
    if not st.get("stranger"):
        return _count("not_stranger")
    ext = gate.external_comments(job.comments, job.own_login)
    h = gate.content_hash(issue, ext)
    if st.get("last_hash") == h:
        return _count("unchanged")
    text = gate.text_of(issue, ext)
    sus = gate.suspicion(text)
    if sus:
        await _record(job, h, "unsafe", f"Automatic triage: the text looks aimed at the assistant ({sus}). "
                      "Nothing was run and nothing was sent.", suspicious=True)
        return _count("suspicious")
    wrapped = gate.wrap(issue.number, issue, ext)
    run = runner or runner_mod.get_runner()
    target = runner_mod.RepoTarget(job.owner, job.name, "", f"https://{job.host}/{job.owner}/{job.name}.git")
    if config.repro_on() and getattr(run, "isolated", False) is True:
        out = await _run(run, target, wrapped)
    else:                                   # reproduction stage off, or no isolated profile: nothing is executed
        out = runner_mod.RunnerOutput("unavailable")
    res: Optional[schema.Result] = None
    pre = False                                    # nothing ran: the reply is a request, not a claim about a run
    read_texts: List[str] = []
    plan = ""
    if out.status == "ok":
        res = schema.parse(out.raw)
        if res is not None and res.verdict == "reproduced" and not (config.repro_on() and getattr(run, "isolated", False) is True):
            res = None                      # a 'reproduced' verdict is impossible without the isolated profile
        read_texts = list(out.read_texts or [])
        if res is None:
            await _record(job, h, "skipped", "Automatic triage: the sandbox answered, but not in the expected shape. Nothing was sent.")
            return _count("bad_result")
    elif out.status == "unavailable":
        missing = gate.missing_basics(text)
        if not missing:
            await _record(job, h, "skipped", "Automatic triage: the sandbox is not available and the report looks complete. "
                          "Nothing was run and nothing was sent.")
            return _count("unavailable")
        res = schema.Result("need_info", "", missing)
        pre = True
        STATS["unavailable"] += 1
    else:
        await _record(job, h, "skipped", f"Automatic triage: the sandbox run ended with '{out.status}'. Nothing was sent.")
        return _count(out.status if out.status in runner_mod.STATUSES else "error")
    if res.verdict == "reproduced":
        try:
            p = await run.plan_fix(target, wrapped, res.summary, timeout_s=config.run_timeout_s())
            plan = p.plan if p.status == "ok" else ""
        except Exception:  # noqa: BLE001
            plan = ""
    reply, why = _build_reply(job, res, h, mode, text, read_texts, gate.maintainer_engaged(job.comments, job.own_login), pre)
    note = _note(job, res, "reply " + ("prepared" if reply else f"withheld ({why})"), plan)
    got = await _record(job, h, res.verdict, note, reply)
    STATS["triaged"] += 1
    state = got.get("reply", "none")
    if state == "pending":
        STATS["replied_auto"] += 1
    elif state == "held":
        STATS["held"] += 1
    elif reply:
        STATS["refused"] += 1
        return f"refused:{got.get('refused')}"
    else:
        STATS["withheld"] += 1
    return f"{res.verdict}:{state}"


async def _run(run: runner_mod.SandboxRunner, target: runner_mod.RepoTarget, wrapped: str) -> runner_mod.RunnerOutput:
    try:
        return await asyncio.wait_for(run.reproduce(target, wrapped, timeout_s=config.run_timeout_s()),
                                      timeout=config.run_timeout_s() + 30)
    except asyncio.TimeoutError:
        return runner_mod.RunnerOutput("timeout")
    except Exception:  # noqa: BLE001
        return runner_mod.RunnerOutput("error")


def _build_reply(job: Job, res: schema.Result, h: str, mode: str, issue_text: str, read_texts: List[str],
                 engaged: bool, pre: bool = False):
    """(reply dict or None, reason). Fails closed: any doubt is no reply."""
    from ... import speaker
    tpl = "precheck" if pre else _template_for(res)
    if tpl is None:
        return None, "no_public_template"
    if engaged:
        return None, "maintainer_engaged"
    if not job.app:
        return None, "needs_app"
    summary = sanitize.clean_summary(res.summary, repo_slug=_slug(job), docs_hosts=config.docs_hosts(),
                                     issue_text=issue_text, read_texts=read_texts)
    if summary is None:
        return None, "filter"
    qs = templates.questions_for("need_info", res.questions or (["steps", "version", "environment"]
                                                                 if res.verdict == "not_reproduced" else []))
    params: Dict[str, Any] = {"name": templates.clean_name(speaker.speaker_name(job.tracker.get("meta", {}).get("triage_person"))),
                              "summary": summary}
    if tpl in ("need_info", "precheck"):
        if not qs:
            return None, "no_questions"
        params["questions"] = qs
    lang = templates.detect_lang(issue_text)
    body = templates.render(tpl, lang, params)
    if body is None:
        return None, "render"
    return {"mode": "pending" if mode == "auto" else "held", "template": tpl, "lang": lang, "params": params,
            "body": body}, "ok"
