# SPDX-License-Identifier: AGPL-3.0-only
"""Scheduled tasks (SPEC §20): «every Monday at 8 review the expenses», run
by an agent (default ERI) with read-only tools; the result goes to a chat in
the system project «Scheduled tasks» and arrives as a notification.

- `cron`    — cron expressions, UI presets, timezone-aware next run
- `store`   — SQLite store of schedules and runs (claim-before-run)
- `runner`  — in-process scheduler (one worker) and the execution of a run
- `routes`  — `/v1/schedules` API
- `delivery` — where a result goes: push, chat, WhatsApp (SPEC §876)
- `system`, `automations` — the read-only list of every recurring job of a person (SPEC §876)
- `system_rows`, `system_routes` — exact-time rows of the system jobs (SPEC §890)
"""
from . import runner, system_rows  # noqa: F401
from .automations import router as automations_router  # noqa: F401
from .routes import router  # noqa: F401
from .runner import register_agent_resolver  # noqa: F401
from .system_routes import router as exact_router  # noqa: F401  (SPEC §890, off unless SYSTEM_JOBS_MODE)


async def start() -> None:
    await runner.start()
    await system_rows.start()      # returns at once unless SYSTEM_JOBS_MODE is tick/exact


async def stop() -> None:
    await system_rows.stop()
    await runner.stop()
