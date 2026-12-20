# SPDX-License-Identifier: MPL-2.0
"""eri-brain-enrich: the LLM side of the ingest (tags of new documents, weekly distillation) as a ONE-SHOT job.

The resident ingest lists sources, downloads, extracts (in a child) and enqueues. Tagging and distillation are LLM
work over many documents: run inside the resident process, whatever they allocate stays in its heap for good. Here
they run in a process that exits when done.

`INGEST_ENRICH_MODE`:
    subprocess (default)  the resident scheduler starts `python enrich.py <job>` in the same container, after each
                          cycle (tags) and on Sunday 03:30 (distillation), waits for it and logs its exit code
    external              the resident does neither: a host cron runs the job, e.g.
                          `docker compose run --rm eri-brain-ingest python enrich.py all`
    inline                as before: both run inside the resident process (rollback)

Jobs: `tags` (the pending tag queue, `ingest_core.autotag_queue`), `distill` (the weekly distillation), `all`.
"""

import asyncio
import contextlib
import logging
import os
import sys

log = logging.getLogger("ingest")

MODE = os.getenv("INGEST_ENRICH_MODE", "subprocess").strip().lower() or "subprocess"
JOBS = ("tags", "distill", "all")


def mode() -> str:
    return MODE if MODE in ("subprocess", "external", "inline") else "subprocess"


async def run_job(job: str) -> int:
    """The job body, in THIS process (the one-shot entry point, or the resident in `inline` mode)."""
    from ingest_core import autotag_queue
    from ingest_core.distill import run_weekly_distill
    if job in ("tags", "all"):
        await autotag_queue.drain()
    if job in ("distill", "all"):
        await run_weekly_distill()
    return 0


def _timeout(job: str) -> float:
    from ingest_core.autotag_queue import AUTOTAG_DRAIN_BUDGET_S
    if job == "tags":
        return AUTOTAG_DRAIN_BUDGET_S + 300
    return float(os.getenv("ENRICH_DISTILL_TIMEOUT_S", "21600") or 21600)   # the weekly pass: hours, not minutes


async def launch(job: str) -> int:
    """What the resident scheduler calls. Returns the job's exit code (0 when it ran nothing on purpose)."""
    m = mode()
    if m == "external":
        log.info(f"enrich {job}: INGEST_ENRICH_MODE=external, left to the external job")
        return 0
    if m == "inline":
        return await run_job(job)
    app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc = await asyncio.create_subprocess_exec(sys.executable, os.path.join(app_dir, "enrich.py"), job,
                                                cwd=app_dir, stdin=asyncio.subprocess.DEVNULL,
                                                start_new_session=True)
    try:
        rc = await asyncio.wait_for(proc.wait(), timeout=_timeout(job))
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=10)
        log.error(f"enrich {job}: one-shot job stopped (timeout or shutdown)")
        return -1
    (log.info if rc == 0 else log.error)(f"enrich {job}: one-shot job finished, exit {rc}")
    return rc


def main(argv: list) -> int:
    job = (argv[:1] or ["all"])[0]
    if job not in JOBS:
        print(f"usage: enrich.py [{'|'.join(JOBS)}]", file=sys.stderr)
        return 2
    return asyncio.run(run_job(job))
