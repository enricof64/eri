# SPDX-License-Identifier: MPL-2.0
"""Background jobs and the model each one runs on (SPEC 840).

The owner picks, per job, a model of the registry (local or API) and one of that model's thinking options, in
Settings > Models. The choice is stored and resolved by brain-assist (it owns the registry and the models'
thinking records); the other services (eri-brain-api, eri-brain-ingest) ask brain-assist at run time through `fetch()`.

`JOBS` is the ONE list. To add a job: add a `Job` here, an i18n label pair in the dashboard catalogues
(`tab.sistema.jobs.job.<id>` and `.desc`), and call `job_models.chat(...)` (brain-assist) or `fetch(...)` (other
services) where the job calls its model. Nothing else: the endpoints and the page read this list.

Order: the job's own override > the default of all jobs (set in the UI) > the built-in default (the install's batch
role). The per-job environment variables are only a one-time seed of the store on the first start.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Tuple

log = logging.getLogger("brain_core.job_models")

DEFAULT = "default"


@dataclass(frozen=True)
class Job:
    id: str
    #: the service that runs it (informative: shown in the page)
    service: str
    #: `private` = it reads personal text (the privacy policy of SPEC 826.7 applies); `public` = public feeds
    data: str = "private"
    #: environment variables that pinned its model before the settings existed: read ONLY by the one-time seed
    #: (brain-assist `job_models._seed`), never at run time
    seed_env: Tuple[str, ...] = ()


JOBS: Tuple[Job, ...] = (
    Job("briefing", "brain-assist", seed_env=("JOBS_MODEL",)),
    Job("birthdays", "brain-assist", seed_env=("JOBS_MODEL",)),
    Job("news_digest", "brain-assist", data="public", seed_env=("NEWS_DIGEST_MODEL", "NEWS_MODEL", "JOBS_MODEL")),
    Job("finance_brief", "brain-assist"),
    Job("proactive", "brain-assist", seed_env=("PROACTIVE_MODEL",)),
    Job("self_review", "brain-assist", seed_env=("SELF_REVIEW_MODEL",)),
    Job("memory_end", "brain-assist", seed_env=("MEMORY_END_SESSION_MODEL",)),
    Job("mail_autoreply", "brain-assist", seed_env=("MAIL_MODEL", "JOBS_MODEL")),
    Job("journal_analysis", "eri-brain-api"),
    Job("graph_refresh", "eri-brain-api"),
    Job("session_summary", "eri-brain-api"),
    Job("distill", "eri-brain-ingest", seed_env=("DISTILL_MODEL",)),
    Job("autotag", "eri-brain-ingest", seed_env=("AUTOTAG_MODEL",)),
)
BY_ID: Dict[str, Job] = {j.id: j for j in JOBS}


def env_pin(job: Job, env: Optional[Mapping[str, str]] = None) -> Tuple[str, str]:
    """(variable, value) of the first legacy environment variable that pinned this job's model (for the one-time seed), else ('', '')."""
    e = os.environ if env is None else env
    for k in job.seed_env:
        v = str(e.get(k, "") or "").strip()
        if v:
            return k, v
    return "", ""


# ── client side: the services that are not brain-assist ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class Choice:
    """What a job runs on. `model` '' = keep the job's own model (today's behaviour). `extras` go into the request
    body as they are (`chat_template_kwargs` for a local model, a top-level `reasoning_effort` for an API one).
    The thinking tokens count against `max_tokens`: `body()` raises it to `max_tokens_floor`. Read `content` only:
    a thinking model may leave it empty when the budget runs out, never fall back to `reasoning_content`."""
    model: str = ""
    extras: Dict[str, Any] = field(default_factory=dict)
    max_tokens_floor: int = 0
    local: bool = True
    source: str = DEFAULT

    def body(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """`body` with the model, the thinking parameters and the token floor of this choice applied."""
        out = dict(body)
        if self.model:
            out["model"] = self.model
        if self.source != "default":
            out.pop("chat_template_kwargs", None)       # the job's own «thinking off» must not fight the owner's choice
            out.pop("reasoning_effort", None)
            out.update(self.extras)
        if self.max_tokens_floor and "max_tokens" in out:
            out["max_tokens"] = max(int(out["max_tokens"]), self.max_tokens_floor)
        return out


_CACHE: Dict[str, Tuple[float, Choice]] = {}
_LOCK = threading.Lock()
TTL_S = 60.0


def _token() -> str:
    tok = (os.getenv("ASSIST_INTERNAL_TOKEN") or "").strip()
    path = (os.getenv("ASSIST_INTERNAL_TOKEN_FILE") or "").strip()
    if not tok and path:
        try:
            with open(path, encoding="utf-8") as f:
                tok = f.read().strip()
        except OSError:
            tok = ""
    return tok


def fetch(job: str, *, transport: Any = None) -> Choice:
    """The choice for `job`, from brain-assist (cached ~60 s). ANY failure (no token, unreachable, unknown job) is the
    default choice: a job never stops because the settings could not be read."""
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(job)
        if hit and now - hit[0] < TTL_S:
            return hit[1]
    choice = Choice()
    tok = _token()
    if tok and job in BY_ID:
        try:
            import httpx
            url = (os.getenv("ASSIST_URL") or "http://brain-assist:8000").rstrip("/")
            with httpx.Client(timeout=3.0, transport=transport) as c:
                r = c.get(f"{url}/v1/internal/job-models/{job}", headers={"Authorization": f"Bearer {tok}"})
            if r.status_code == 200:
                d = r.json()
                choice = Choice(model=str(d.get("model") or ""), extras=dict(d.get("extras") or {}),
                                max_tokens_floor=int(d.get("max_tokens_floor") or 0), local=bool(d.get("local", True)),
                                source=str(d.get("source") or DEFAULT))
        except Exception as e:  # noqa: BLE001 - unreachable, malformed: today's behaviour
            log.warning("job model for %s not read (%s): using the job's own model", job, type(e).__name__)
    with _LOCK:
        _CACHE[job] = (now, choice)
    return choice


def reset_cache() -> None:
    with _LOCK:
        _CACHE.clear()
