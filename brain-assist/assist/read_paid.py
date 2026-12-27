# SPDX-License-Identifier: MPL-2.0
"""Paid scraping API as one link of the page-read chain (SPEC §929).

Order: direct -> self-hosted browser readers -> THIS -> last-resort reader. It runs only when
a key is configured, the URL is provably public, and today's share of the remaining credits is
not used up. Fail closed: any doubt means no external call and a named reason.

Budget (dynamic, per billing cycle): the cycle starts on the renewal day of the month
(`SEARCH_FIRECRAWL_RENEWAL_DAY`, default 25) and holds `SEARCH_FIRECRAWL_MONTHLY_CREDITS`.
Each day may spend `ceil(credits left at the start of the day / days until renewal)`, so what a
quiet day did not use is shared by the days that follow. Counters persist in one JSON file."""
from __future__ import annotations

import calendar
import ipaddress
import json
import logging
import math
import os
import threading
from datetime import date, datetime, timezone
from typing import Callable, Optional, Sequence
from urllib.parse import urlsplit

from .config import settings

log = logging.getLogger(__name__)
_lock = threading.Lock()

# Names that are never public, whatever DNS says about them.
_PRIVATE_SUFFIXES = (".local", ".internal", ".lan", ".home", ".home.arpa", ".localdomain", ".intranet",
                     ".corp", ".private", ".ts.net", ".localhost")


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _day(y: int, m: int, d: int) -> date:
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


def cycle(today: date, renewal_day: int) -> tuple[date, date]:
    """(start, next renewal): the cycle that contains `today`. A renewal day past the end of a
    short month falls on its last day."""
    rd = min(max(1, renewal_day), 31)
    this = _day(today.year, today.month, rd)
    if today >= this:
        start = this
        ny, nm = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        return start, _day(ny, nm, rd)
    py, pm = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    return _day(py, pm, rd), this


def daily_allowance(credits: int, used_before_today: int, today: date, renewal_day: int) -> int:
    """What today may spend: the credits left at the start of the day over the days until renewal
    (today included)."""
    _, nxt = cycle(today, renewal_day)
    days_left = max(1, (nxt - today).days)
    return max(0, math.ceil(max(0, credits - used_before_today) / days_left))


class Budget:
    """Credits used this cycle and today, persisted. `used_before_today` is frozen at the first
    use of a day so the allowance does not shrink as the day goes."""

    def __init__(self, path: str, now: Callable[[], date] = _today):
        self.path, self.now = path, now

    def _load(self, today: date, renewal_day: int) -> dict:
        start, _ = cycle(today, renewal_day)
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and d.get("cycle") == start.isoformat():
                if d.get("day") != today.isoformat():
                    d["day"], d["before"] = today.isoformat(), int(d.get("used", 0))
                    d["today"] = 0
                return {"cycle": d["cycle"], "used": int(d.get("used", 0)), "day": d["day"],
                        "before": int(d.get("before", 0)), "today": int(d.get("today", 0))}
        except (OSError, ValueError, TypeError):
            pass
        return {"cycle": start.isoformat(), "used": 0, "day": today.isoformat(), "before": 0, "today": 0}

    def state(self, credits: int, renewal_day: int) -> dict:
        today = self.now()
        d = self._load(today, renewal_day)
        allow = daily_allowance(credits, d["before"], today, renewal_day)
        return {"cycle_start": d["cycle"], "used_cycle": d["used"], "used_today": d["today"],
                "allowance_today": allow, "left_today": max(0, allow - d["today"]),
                "left_cycle": max(0, credits - d["used"])}

    def reserve(self, cost: int, credits: int, renewal_day: int) -> bool:
        """Count `cost` credits when today's allowance and the cycle both cover it; the check and
        the write are one step. False when refused or when the counter could not be saved
        (without a counter the cap cannot be kept)."""
        with _lock:
            today = self.now()
            d = self._load(today, renewal_day)
            allow = daily_allowance(credits, d["before"], today, renewal_day)
            if d["today"] + cost > allow or d["used"] + cost > credits:
                return False
            d["used"] += cost
            d["today"] += cost
            try:
                os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(d, f)
                os.replace(tmp, self.path)
            except OSError:
                return False
            return True


def budget() -> Budget:
    return Budget(os.getenv("READ_PAID_STORE", "/data/read_paid_budget.json"))


def configured() -> bool:
    s = settings()
    return bool(s.read_paid_key and s.read_paid_url and s.read_paid_credits > 0)


def public_host_ok(url: str) -> Optional[str]:
    """None when `url` may be sent to an external provider on its text alone; else the reason.
    The name check is conservative: only a dotted public-looking DNS name or a global IP passes.
    DNS is checked separately by `vet_dns`."""
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower().rstrip(".")
        port = p.port
    except ValueError:
        return "private_url"
    if p.scheme not in ("http", "https") or not host or p.username or p.password:
        return "private_url"
    if port not in (None, 80, 443):
        return "private_url"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return None if ip.is_global and not ip.is_multicast else "private_url"
    if "." not in host or host == "localhost" or host.endswith(_PRIVATE_SUFFIXES) or not host.isascii():
        return "private_url"
    if host.isdigit() or host.replace(".", "").isdigit():
        return "private_url"      # 2130706433, 127.1 and other numeric spellings
    return None


async def vet_dns(url: str) -> Optional[str]:
    """None when every address `url` resolves to is public (the same guard the direct fetch uses)."""
    from .tools.web import _check_url
    try:
        await _check_url(url)
    except (ValueError, OSError):
        return "private_url"
    return None


def final_url_ok(final: str) -> bool:
    """A redirect target the provider reports is re-read as text; anything private means the
    answer is dropped (the provider fetched it, but it must not enter the evidence)."""
    return bool(final) and public_host_ok(final) is None


async def read(url: str, limit: int, terms: Sequence[str] = ()) -> tuple[str, str]:
    """(text, why). `why` names the refusal or failure, prefixed `paid_`."""
    from . import research_read
    s = settings()
    if not configured():
        return "", "paid_off"
    why = public_host_ok(url) or await vet_dns(url)
    if why:
        return "", f"paid_{why}"
    if not budget().reserve(max(1, s.read_paid_cost), s.read_paid_credits, s.read_paid_renewal_day):
        return "", "paid_budget"
    headers = {"Authorization": f"Bearer {s.read_paid_key}"}

    def extract(j: dict):
        data = j.get("data") or {}
        final = str((data.get("metadata") or {}).get("sourceURL") or "")
        if final and not final_url_ok(final):
            return ""
        return data.get("markdown")

    text, why = await research_read._post_reader(
        "paid", f"{s.read_paid_url}/v1/scrape",
        {"url": url, "formats": ["markdown"], "timeout": 30000, "onlyMainContent": True},
        extract, limit, terms, headers=headers, tries=1)
    return text, why


def status() -> dict:
    s = settings()
    if not configured():
        return {"configured": False}
    return {"configured": True, **budget().state(s.read_paid_credits, s.read_paid_renewal_day)}
