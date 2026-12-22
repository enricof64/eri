# SPDX-License-Identifier: MPL-2.0
"""What a merchant IS (SPEC 943.8.4), resolved in order, stopping at the first hit:
  1. the person's own alias/profile  2. the cached lookup (TTL 90 days, GLOBAL, keyed by the normalised name only)
  3. a web lookup NOW (injected `search`/`summarise`; behind the flag, the person's opt-in and a daily cap)  4. unknown.

PRIVACY (SPEC 943.12): the only thing that leaves the server is the normalised merchant DISPLAY NAME plus the generic word
«subscription» or «company». Every outgoing query is recorded in `Lookup.sent` so a test can assert on the exact string. A name that
looks like a person's transfer, is shorter than 3 characters or is all digits is never looked up. A claim without a source is never
stored. On a search outage a stale cache entry is served (flagged) rather than nothing. Nothing about the person is in the cache."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Sequence

from .merchants import lookup_name_ok
from .store_subs import KINDS, SubsStore

TTL_DAYS = 90
DEFAULT_CAP = 50
GENERIC_WORDS = ("subscription", "company")
Search = Callable[[str], Awaitable[Sequence[Mapping[str, Any]]]]                 # query -> [{title, url, snippet}]
Summarise = Callable[[str, Sequence[Mapping[str, Any]]], Awaitable[Mapping[str, Any]]]   # local model: (name, results) -> claims


@dataclass
class Lookup:
    store: SubsStore
    search: Optional[Search] = None
    summarise: Optional[Summarise] = None
    cap: int = DEFAULT_CAP
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    sent: List[str] = field(default_factory=list)                              # every outgoing query, for the privacy test

    async def resolve(self, person: str, key: str, display: str, allow_web: bool, word: str = "subscription") -> Dict[str, Any]:
        if word not in GENERIC_WORDS:
            word = "subscription"
        for a in await self.store.aliases(person):                           # 1. the person's own definition
            if a.key == key:
                p = next((x for x in await self.store.profiles(person) if x.id == a.merchant_id), None)
                if p is not None:
                    return {"status": "person", "name": p.name, "kind": p.kind, "what_it_is": p.what_it_is, "service_group": p.service_group,
                            "sources": list(p.sources)}
        if not lookup_name_ok(display):
            return {"status": "never_looked_up", "name": display, "reason": "not a merchant name"}
        ck = display.strip().lower()
        now = self.clock()
        hit = await self.store.cache_get(ck)                                   # 2. the cache
        if hit and hit["expires_at"] > now:
            return {"status": "cache", **hit["result"], "sources": hit["sources"]}
        if not allow_web or self.search is None or self.summarise is None:
            if hit:
                return {"status": "cache", "stale": True, **hit["result"], "sources": hit["sources"]}
            return {"status": "unknown", "name": display, "reason": "web lookup is off" if not allow_web else "not available"}
        if await self.store.lookups_today(now.date()) >= self.cap:
            if hit:
                return {"status": "cache", "stale": True, **hit["result"], "sources": hit["sources"]}
            return {"status": "unknown", "name": display, "reason": "daily lookup limit reached"}
        query = f"{display.strip()} {word}"                                      # 3. the ONLY thing that leaves the server
        self.sent.append(query)
        await self.store.lookups_bump(now.date())
        try:
            results = list(await self.search(query))
            if not results:
                return {"status": "unknown", "name": display, "reason": "nothing found"}
            got = dict(await self.summarise(display, results))
        except Exception:  # noqa: BLE001 - an outage never breaks the screen
            if hit:
                return {"status": "cache", "stale": True, **hit["result"], "sources": hit["sources"]}
            return {"status": "unknown", "name": display, "reason": "web lookup unavailable"}
        if got.get("ambiguous"):
            return {"status": "unknown", "name": display, "reason": "several unrelated companies match: ask the person"}
        srcs: List[Dict[str, str]] = []
        for c in got.get("claims") or []:                                        # a claim without a source is dropped
            r = next((x for x in results if x.get("url") and x["url"] == c.get("source_url")), None)
            if r is not None and c.get("text"):
                srcs.append({"title": str(r.get("title") or "")[:120], "url": str(r["url"])[:300], "fetched_at": now.isoformat(), "text": str(c["text"])[:200]})
        if not srcs:
            return {"status": "unknown", "name": display, "reason": "no cited source"}
        kind = got.get("kind") if got.get("kind") in KINDS else "other"
        result = {"name": display, "kind": kind, "what_it_is": srcs[0]["text"], "service_group": str(got.get("service_group") or "")[:60]}
        pub = [{k: v for k, v in s.items() if k != "text"} for s in srcs]
        await self.store.cache_put(ck, result, pub, now, now + timedelta(days=TTL_DAYS))
        return {"status": "web", **result, "sources": pub}
