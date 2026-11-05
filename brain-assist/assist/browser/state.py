"""Which browser session a conversation drives (SPEC §157.1), and its rules.

A `Tab` binds one browser-service session to one owner and one conversation
(or, outside a conversation, one ERI session). In memory only: a restart of
brain-assist (or of the service) loses it, and the next browser tool opens a
fresh session — the model is told the page was lost.

Per tab:
- the task budget: steps and time since it opened (`BROWSER_TASK_MAX_STEPS`,
  `BROWSER_TASK_MAX_S`); over it the tools refuse until `browser_close`;
- the «allow for this session» rules approved by the owner (§157.3):
  `host|category`, at most 20, never for payments, deletions, credentials,
  legal terms or account settings (`policy.REMEMBERABLE`);
- `private`: the conversation read private data (exfiltration guard, §157.5),
  sticky for the tab's life.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from . import policy

MAX_RULES = 20


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, default)))
    except ValueError:
        return default


def max_steps() -> int:
    return max(5, _env_int("BROWSER_TASK_MAX_STEPS", 80))


def max_seconds() -> int:
    return max(60, _env_int("BROWSER_TASK_MAX_S", 1800))


@dataclass
class Tab:
    bsid: str
    owner: str
    key: str
    created: float = field(default_factory=time.time)
    steps: int = 0
    url: str = ""
    title: str = ""
    rules: Set[str] = field(default_factory=set)
    private: bool = False
    conversation_id: Optional[str] = None

    def over_budget(self) -> Optional[str]:
        if self.steps >= max_steps():
            return f"{self.steps} steps"
        if time.time() - self.created >= max_seconds():
            return f"{int((time.time() - self.created) // 60)} minutes"
        return None

    def allowed(self, host: str, category: str) -> bool:
        if category not in policy.REMEMBERABLE:
            return False
        return policy.remembered_key(host if category != "exfil" else "*", category) in self.rules

    def remember(self, host: str, category: str) -> bool:
        if category not in policy.REMEMBERABLE or len(self.rules) >= MAX_RULES:
            return False
        self.rules.add(policy.remembered_key(host if category != "exfil" else "*", category))
        return True

    def public(self) -> Dict[str, object]:
        return {"id": self.bsid, "url": self.url, "title": self.title, "steps": self.steps,
                "created": int(self.created), "conversation_id": self.conversation_id,
                "allowed": sorted(self.rules)}


TABS: Dict[Tuple[str, str], Tab] = {}


def key_of(ctx) -> Tuple[str, str]:
    owner = ctx.principal.user_id
    conv = (ctx.conversation or {}).get("id") or (ctx.channel or {}).get("conversation_id") \
        or getattr(ctx.session, "conversation_id", None)
    if conv:
        return owner, f"c:{conv}"
    return owner, f"s:{getattr(ctx.session, 'id', '') or 'none'}"


def current(ctx) -> Optional[Tab]:
    return TABS.get(key_of(ctx))


def bind(ctx, bsid: str) -> Tab:
    owner, key = key_of(ctx)
    tab = Tab(bsid=bsid, owner=owner, key=key,
              conversation_id=key[2:] if key.startswith("c:") else None)
    TABS[(owner, key)] = tab
    return tab


def drop(owner: str, bsid: str) -> Optional[Tab]:
    for k, t in list(TABS.items()):
        if t.owner == owner and t.bsid == bsid:
            return TABS.pop(k)
    return None


def find(owner: str, bsid: str) -> Optional[Tab]:
    """The tab of THIS owner with that session id (another owner's: None)."""
    for t in TABS.values():
        if t.owner == owner and t.bsid == bsid:
            return t
    return None


def mine(owner: str) -> List[Tab]:
    return [t for t in TABS.values() if t.owner == owner]


def site_of(host: str) -> str:
    """The site a saved login belongs to: the host without `www.` (the same
    rule as the browser service's `profiles.site_of`)."""
    h = (host or "").strip().lower().rstrip(".")
    return h[4:] if h.startswith("www.") else h


def reset() -> None:
    TABS.clear()
