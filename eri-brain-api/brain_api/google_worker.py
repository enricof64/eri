# SPDX-License-Identifier: MPL-2.0
"""Runs the Google mirror inside eri-brain-api (SPEC §310.7).

Why here and not in eri-brain-ingest: the worker needs the refresh token in clear. eri-brain-api
already holds the connector keyring, the person's Nextcloud connection and Postgres, so
the token never crosses a service boundary and no internal route hands secrets out.

Opt-in: starts only when Google is configured (client id/secret/redirect) and
`GOOGLE_SYNC=0` is not set. One task, sequential, a lease per calendar (several processes
never sync the same calendar), blocking SQL off the event loop, and nothing in the loop can
take the API down.
"""
import asyncio
import logging
import os
import time
from typing import Any, Dict, Optional

import httpx
from brain_core import dav as _dav
from brain_core.connectors.caldav import collections_home, creds_for

from . import google_api as gapi
from . import google_store as gst
from .config import CALDAV_OWNER, NC_PASS, NC_URL, NC_USER, SHARED_SCOPE
from .google_dav import Dav
from .google_sync import LEASE_S, Engine, NoNextcloud, SharedNextcloud
from .identity import _keyring, service_config

log = logging.getLogger("brain_api.google.worker")
IDLE_S = 30
_TASK: Optional[asyncio.Task] = None


class _QuietGoogleUrls(logging.Filter):
    """httpx logs every request URL at INFO. Google and CalDAV URLs carry account ids,
    calendar ids (an e-mail for the primary calendar) and user names: drop those lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        m = record.getMessage()
        return not ("googleapis.com" in m or "accounts.google.com" in m or "/remote.php/dav/" in m)


def quiet_http_logs() -> None:
    for name in ("httpx", "httpcore"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, _QuietGoogleUrls) for f in lg.filters):
            lg.addFilter(_QuietGoogleUrls())


def _truthy(v) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "si", "on")


def nextcloud_account(user: str):
    """(url, user, password) of the person's OWN Nextcloud, or raises.

    * their `caldav` row, else their `nextcloud` row;
    * the environment account (NEXTCLOUD_*) only for CALDAV_OWNER, and only when that owner
      is a person (not the shared scope): it is then their own account;
    * refused (`SharedNextcloud`) when the connection is flagged `shared_account`, when the
      person is listed in NC_SHARED_ACCOUNTS, or when it resolves to the environment account
      although they are not its owner: the ingest files that calendar under the shared scope.
    """
    caldav, nc = service_config(user, "caldav"), service_config(user, "nextcloud")
    if _truthy(caldav.get("shared_account")) or _truthy(nc.get("shared_account")):
        raise SharedNextcloud()
    if user in {u.strip().lower() for u in os.getenv("NC_SHARED_ACCOUNTS", "").split(",") if u.strip()}:
        raise SharedNextcloud()
    env_ok = bool(CALDAV_OWNER) and user == CALDAV_OWNER and CALDAV_OWNER != SHARED_SCOPE
    url, usr, pwd = creds_for(user, caldav, nc, (NC_URL, NC_USER, NC_PASS) if env_ok else ("", "", ""),
                              CALDAV_OWNER if env_ok else "")
    if not (url and usr and pwd):
        raise NoNextcloud()
    if not env_ok and NC_URL and url.rstrip("/") == NC_URL.rstrip("/") and usr == NC_USER:
        raise SharedNextcloud()
    return url, usr, pwd


async def _dav_for(user: str) -> Dav:
    url, usr, pwd = await asyncio.to_thread(nextcloud_account, user)
    await _dav.aensure("caldav", url, usr, pwd)
    home, _origin = collections_home(url, usr, str(service_config(user, "caldav").get("flavor") or ""))
    return Dav(home, usr, pwd)


async def _notify(user: str, title: str, body: str) -> None:
    from .tasks import ASSIST_URL, _assist_internal_token
    tok = _assist_internal_token()
    if not tok:
        raise RuntimeError("no internal token")
    async with httpx.AsyncClient(timeout=10) as cl:
        r = await cl.post(f"{ASSIST_URL}/v1/internal/notify", headers={"Authorization": f"Bearer {tok}"},
                          json={"user_id": user, "title": title, "body": body,
                                "deep_link": "/?settings=collegamenti&focus=google"})
    if r.status_code >= 300:
        raise RuntimeError(f"notify {r.status_code}")


def _refresh_for(acc: Dict[str, Any]) -> str:
    return gst.open_secrets(acc, _keyring()).get("refresh_token", "")


def engine() -> Engine:
    return Engine(gst, _dav_for, _refresh_for, _notify, threaded=True)


async def loop_once(eng: Engine) -> bool:
    row = await asyncio.to_thread(gst.claim_next, LEASE_S)
    if not row:
        return False
    outcome = await eng.run_one(row)
    if outcome not in ("ok", "removed"):
        log.warning("google sync: calendar of %s ended with %s", row["user_id"], outcome)
    return True


async def retry_notifications(eng: Engine) -> int:
    """A push that failed (no internal token yet, brain-assist down) is tried again: an
    account that needs reconnecting must never stay silent. Hourly, from the idle loop."""
    n = 0
    for user, account_id in await eng._db("unnotified_reauth"):
        await eng._tell_reauth(user, account_id)
        n += 1
    return n


async def _run() -> None:
    eng = engine()
    quiet_http_logs()
    last_retry = 0.0
    while True:
        try:
            if time.time() - last_retry > 3600:
                last_retry = time.time()
                await retry_notifications(eng)
            if not await loop_once(eng):
                await asyncio.sleep(IDLE_S)
        except asyncio.CancelledError:
            raise
        except Exception as e:                       # e.g. database down: wait and try again
            log.error("google sync loop: %s", type(e).__name__)
            await asyncio.sleep(IDLE_S)


def start() -> bool:
    """Called at startup. False when disabled or unconfigured."""
    global _TASK
    if os.getenv("GOOGLE_SYNC", "1") == "0" or not gapi.available():
        return False
    try:
        if _keyring() is None:
            return False
    except Exception:
        return False
    if _TASK is None or _TASK.done():
        _TASK = asyncio.get_event_loop().create_task(_run(), name="google-sync")
    return True
