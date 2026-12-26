# SPDX-License-Identifier: MPL-2.0
"""Keeps the home page's slow aggregates warm, so no request pays for them.

Started once from the app's startup hook. It computes the stats of every
registered person right after a restart and then every few minutes, and does
the same for the CRM birthday index. Every step is isolated: a failure is
logged as a class name (never contents) and the loop goes on.
"""
import asyncio
import time
from typing import List

STATS_EVERY = 900.0      # the request path refreshes at 60 s; this covers quiet hours
CRM_EVERY = 600.0        # the birthday index lives 15 min

_TASKS: List["asyncio.Task"] = []


async def _warm_stats(swr_put) -> None:
    from .identity import known_users, merge_scopes, registry
    from .overview import _stats_compute, _stats_key
    users = registry()["users"]
    for user in sorted(u for u in known_users() if users.get(u, {}).get("kind") == "human"):
        try:
            scopes = merge_scopes(user)
            await swr_put(_stats_key(user, scopes), 60.0, lambda u=user, s=scopes: _stats_compute(u, s))
        except Exception as e:  # noqa: BLE001
            print(f"warm: stats skipped ({type(e).__name__})")


async def _warm_crm() -> None:
    from . import pim_client
    from .crm import _birthday_index, _monica_token_for
    from .identity import known_users, registry
    if pim_client.on("crm"):
        return      # the native address book answers from its own tables: nothing to warm in the Monica caches
    users = registry()["users"]
    for user in sorted(u for u in known_users() if users.get(u, {}).get("kind") == "human"):
        if not _monica_token_for(user):
            continue
        try:
            await _birthday_index(user)
        except Exception as e:  # noqa: BLE001
            print(f"warm: crm skipped ({type(e).__name__})")


async def _loop(step, every: float) -> None:
    await asyncio.sleep(2.0)         # let the app finish starting first
    while True:
        started = time.monotonic()
        try:
            await step()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            print(f"warm: step failed ({type(e).__name__})")
        await asyncio.sleep(max(5.0, every - (time.monotonic() - started)))


async def _force(key, ttl, produce):
    """Recompute `key` now (single-flight with any request doing the same)."""
    from . import swr as _s
    # ttl 0 + a huge max_stale would serve the old value; we want a fresh one,
    # so ask for the producer's own run and let it store the result.
    return await asyncio.shield(_s._run(key, produce))


def start() -> None:
    if _TASKS:
        return
    _TASKS.append(asyncio.ensure_future(_loop(lambda: _warm_stats(_force), STATS_EVERY)))
    _TASKS.append(asyncio.ensure_future(_loop(_warm_crm, CRM_EVERY)))
