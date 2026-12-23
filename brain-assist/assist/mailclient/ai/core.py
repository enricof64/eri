# SPDX-License-Identifier: MPL-2.0
"""What every AI feature of ERI Mail shares: which model, whether it may read this mailbox, one structured call, a token budget.

Model roles, never model names in code. The operator maps two roles to the router's aliases in the environment:

    MAIL_AI_FAST_MODEL     classification, summaries, extraction (a non-thinking local alias)
    MAIL_AI_QUALITY_MODEL  reply drafting where wording matters (a reasoning local alias); defaults to the fast one

Both fall back to the existing assistant model, then to the batch role. A role that does not resolve to a LOCAL model is a cloud
model: it is refused unless the mailbox itself allows it (`audience.ai_cloud`, the person's own key). Fails closed.

The call is one chat completion with no tools, run in the router's BACKGROUND lane for batch work so a person's interactive chat is
never queued behind a mailbox scan, and never retried (a failed call costs one slot, not a loop). Tokens are counted from the
router's `usage`; what is logged is the feature, the duration and the counts, never a byte of mail.
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import logging
import os
import re
import time
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple

from ... import llm
from ...config import settings
from ...errors import ApiError
from .. import assist as AI

log = logging.getLogger("brain-assist.mailclient.ai")

PROMPT_VERSION = "m6.1"                      # bump to invalidate every cached result when a prompt changes
ROLES = ("fast", "quality")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BIDI = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200b\u200e\u200f\ufeff"
_CHARS_PER_TOKEN = 3.5                       # a conservative estimate for mixed Latin-script mail


def model_for(role: str) -> str:
    if role not in ROLES:
        raise ValueError(role)
    fast = os.getenv("MAIL_AI_FAST_MODEL") or os.getenv("MAIL_ASSIST_MODEL") or os.getenv("MAIL_MODEL") or settings().batch_model
    if role == "quality":
        return os.getenv("MAIL_AI_QUALITY_MODEL") or fast
    return fast


def gate(model: str, audience: Dict[str, Any]) -> Dict[str, Any]:
    """The model's description for the answer, or a refusal: a cloud model reads this mailbox only when the person allowed it."""
    local = not AI.is_cloud(model)
    if not local and not audience.get("ai_cloud"):
        raise ApiError(403, "mail.ai_cloud_off", "this mailbox does not allow a cloud model to read its mail: use a local model or allow it in the mailbox settings")
    return {"name": model.split("/")[-1], "local": local}


def clean(v: Any, n: int) -> str:
    """Model or mail text made safe to store and show as text: no control or bidi characters, bounded."""
    s = _CTRL.sub("", str(v or "").replace("\r\n", "\n"))
    return "".join(c for c in s if c not in _BIDI).strip()[:n]


def tokens_of(text: str) -> int:
    return int(len(text or "") / _CHARS_PER_TOKEN) + 1


def fit(parts: List[str], budget_tokens: int) -> Tuple[List[str], bool]:
    """The newest parts (the list is oldest first) that fit the budget, each cut to a share; `True` when something was dropped or cut."""
    if budget_tokens <= 0:
        return [], bool(parts)
    out: List[str] = []
    left = budget_tokens
    cut = False
    for p in reversed(parts):
        t = tokens_of(p)
        if t > left:
            room = int(left * _CHARS_PER_TOKEN)
            if room > 200:
                out.append(p[:room])
            cut = True
            break
        out.append(p)
        left -= t
    cut = cut or len(out) < len(parts)
    return list(reversed(out)), cut


def version_of(*parts: Any) -> str:
    """A short stable hash of what a result depends on (message ids and dates, the model, the prompt version): the cache key."""
    h = hashlib.sha256()
    for p in parts:
        h.update(json.dumps(p, sort_keys=True, default=str).encode())
        h.update(b"\x00")
    return h.hexdigest()[:32]


def parse_json(text: str) -> Dict[str, Any]:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


# ── counters and the background budget ──────────────────────────────────────

class Meter:
    """In-memory, per process: calls and tokens per feature, and a rolling hour of background tokens. Nothing here names a person or a mailbox."""

    def __init__(self) -> None:
        self.by_feature: Dict[str, Dict[str, int]] = collections.defaultdict(lambda: {"calls": 0, "prompt": 0, "completion": 0, "errors": 0, "ms": 0})
        self._bg: Deque[Tuple[float, int]] = collections.deque()

    def note(self, feature: str, usage: Dict[str, Any], ms: int, background: bool, *, error: bool = False) -> int:
        f = self.by_feature[feature]
        p, c = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
        f["calls"] += 1
        f["prompt"] += p
        f["completion"] += c
        f["ms"] += ms
        f["errors"] += 1 if error else 0
        if background:
            self._bg.append((time.time(), p + c))
        return p + c

    def bg_used(self, window_s: int = 3600) -> int:
        cut = time.time() - window_s
        while self._bg and self._bg[0][0] < cut:
            self._bg.popleft()
        return sum(t for _, t in self._bg)

    def snapshot(self) -> Dict[str, Any]:
        return {"features": {k: dict(v) for k, v in self.by_feature.items()}, "background_tokens_last_hour": self.bg_used(),
                "background_budget_per_hour": bg_budget()}


METER = Meter()


def bg_budget() -> int:
    try:
        return max(0, int(os.getenv("MAIL_AI_BG_TOKENS_PER_HOUR") or 300000))
    except ValueError:
        return 300000


def bg_room() -> int:
    return max(0, bg_budget() - METER.bg_used())


_SEM: Dict[int, asyncio.Semaphore] = {}
_FLIGHT: Dict[str, "asyncio.Future[Any]"] = {}


def _sem() -> asyncio.Semaphore:
    """One concurrent AI call per process by default: mail work is patient, the GPU is shared (`MAIL_AI_CONCURRENCY`)."""
    loop = id(asyncio.get_running_loop())
    if loop not in _SEM:
        _SEM.clear()
        try:
            n = max(1, min(4, int(os.getenv("MAIL_AI_CONCURRENCY") or 1)))
        except ValueError:
            n = 1
        _SEM[loop] = asyncio.Semaphore(n)
    return _SEM[loop]


async def single_flight(key: str, make: Callable[[], Awaitable[Any]]) -> Any:
    """The same work asked twice at once (a double tap, two tabs) is done once and both get the answer."""
    loop = asyncio.get_running_loop()
    fl = _FLIGHT.get(key)
    if fl is not None:
        return await asyncio.shield(fl)
    fut: "asyncio.Future[Any]" = loop.create_future()
    _FLIGHT[key] = fut
    try:
        res = await make()
        fut.set_result(res)
        return res
    except BaseException as e:  # noqa: BLE001 - handed to the waiters, then re-raised to the first caller
        fut.set_exception(e)
        fut.exception()                        # retrieved: no "never retrieved" noise when nobody else waits
        raise
    finally:
        _FLIGHT.pop(key, None)


async def call(feature: str, role: str, system: str, user: str, *, audience: Dict[str, Any], max_tokens: int = 900,
               background: bool = False, timeout: float = 90, chat: Any = None, temperature: Optional[float] = None) -> Dict[str, Any]:
    """One structured call. Returns `{data, model, usage, ms}` where `data` is the parsed JSON object (empty when the model gave none).
    `chat` is a test seam; production resolves `llm.chat` at call time."""
    model = model_for(role)
    info = gate(model, audience)
    fn = chat or llm.chat
    t0 = time.perf_counter()
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    kw = {} if temperature is None else {"temperature": temperature}
    async with _sem():
        try:
            if background:
                with llm.background():
                    res = await fn(msgs, None, model, max_tokens, timeout, **kw)
            else:
                res = await fn(msgs, None, model, max_tokens, timeout, **kw)
        except ApiError as e:
            METER.note(feature, {}, round((time.perf_counter() - t0) * 1000), background, error=True)
            log.info("mail ai %s: model call failed (%s)", feature, e.code)
            raise ApiError(503, "mail.ai_unavailable", "ERI cannot answer right now: try again in a moment") from None
    ms = round((time.perf_counter() - t0) * 1000)
    usage = res.get("usage") or {}
    if not usage:                                              # a router that gives no usage: an estimate beats a hole in the budget
        usage = {"prompt_tokens": tokens_of(system + user), "completion_tokens": tokens_of(str((res.get("message") or {}).get("content") or ""))}
    total = METER.note(feature, usage, ms, background)
    log.info("mail ai %s: %d ms, %d tokens, %s", feature, ms, total, "background" if background else "interactive")
    return {"data": parse_json(str((res.get("message") or {}).get("content") or "")), "model": info, "usage": usage, "ms": ms}
