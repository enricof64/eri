# SPDX-License-Identifier: AGPL-3.0-only
"""What the model is doing right now, as the egress proxy sees it (SPEC §90).

The egress proxy is the only place that sees every LLM call of a Code session
from start to end: the wait for interactive turns (§25.8), the request going
out, the first token, every streamed token, the final `usage`. This module
keeps, per session, a small state of that call and lets the runner follow it
with a long poll (`GET /activity/{sid}?after=<v>`), so nothing polls while
nothing changes.

Optionally (CODE_LLAMA_SWAP_URL set) the proxy also asks llama-swap, only while
a call waits for its first token and at most once a second:
  - `GET /running` — the model is still loading (a swap) or not loaded yet;
  - `GET /upstream/<model>/slots` — only when that model is already `ready`
    (calling an upstream route of an unloaded model would load it): every slot
    busy = the model is serving someone else (a chat, a cron job, another
    session); a slot whose read prompt grows, of about our size = our
    prefill, with its progress and rate.
Nothing here carries prompt text or answers: counts and timings only — with ONE bounded exception (SPEC §195):
while the model reasons, a few one-line headlines of what it is working on (`lines`, see headlines.py: at most six,
140 characters each, in memory, replaced at every call, never stored or logged) so a ten-minute reasoning shows
progress instead of just «thinking». The reasoning text itself is not kept.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Dict, List, Optional, Tuple

from .headlines import Headlines

# phases of one LLM call (the runner adds its own: queued, tool, approval…)
WAITING_TURN = "waiting_turn"       # chat/voice turns go first (§25.8)
REQUESTING = "requesting"           # sent; nothing more known yet (e.g. a cloud model)
LOADING_MODEL = "loading_model"     # llama-swap is (or will be) loading the model
MODEL_BUSY = "model_busy"           # every slot of the model serves another request
PREFILL = "prefill"                 # the model reads the prompt
THINKING = "thinking"               # reasoning tokens streaming
GENERATING = "generating"           # answer / tool-call tokens streaming
DONE = "done"
ERROR = "error"

EMIT_EVERY_S = 1.0                  # counters (tokens, prefill %) bump the version at most this often
FORGET_AFTER_S = 3600.0             # a session's state is dropped after an hour of silence
PROBE_EVERY_S = 1.0
DEFAULT_CHARS_PER_TOKEN = 3.5      # until the session's first `usage` says better
PREFILL_MATCH = 0.4                 # a reading slot is ours when its prompt is within 40 % of our estimate


class Tracker:
    """The LLM activity of ONE session (last call + a few totals)."""

    def __init__(self) -> None:
        self.v = 0
        self.cond = asyncio.Condition()
        self.touched = time.monotonic()
        self._bumped = 0.0
        self.calls = 0
        self.st: Dict[str, Any] = {"phase": None}
        self._t0 = self._phase_t0 = self._first = 0.0
        self._wait_s = 0.0
        self._chars = 0
        self._hl = Headlines()
        # characters of the request per prompt token, learned from the last call's
        # `usage` (same session = same tokenizer and kind of content)
        self.chars_per_token = DEFAULT_CHARS_PER_TOKEN

    # ── changes ─────────────────────────────────────────────────────────────
    async def _bump(self, force: bool) -> None:
        now = time.monotonic()
        self.touched = now
        if not force and now - self._bumped < EMIT_EVERY_S:
            return
        self._bumped = now
        self.v += 1
        async with self.cond:
            self.cond.notify_all()

    async def phase(self, phase: str, **detail: Any) -> None:
        """Enter `phase` (or refresh its detail); a new phase is sent at once."""
        changed = phase != self.st.get("phase")
        if changed:
            self._phase_t0 = time.monotonic()
            for k in ("interactive", "slots", "prefill", "loading"):
                self.st.pop(k, None)
        self.st["phase"] = phase
        self.st.update(detail)
        await self._bump(changed)

    async def begin(self, model: str, prompt_chars: int) -> None:
        """A call starts; `prompt_chars` = size of its messages + tools (JSON)."""
        self.calls += 1
        self._chars = prompt_chars
        prompt_est = round(prompt_chars / self.chars_per_token) if prompt_chars > 0 else 0
        self._t0 = time.monotonic()
        self._first = 0.0
        self._wait_s = 0.0
        self._hl = Headlines()            # headlines belong to ONE call (SPEC §195)
        last = self.st.get("last")
        self.st = {"phase": None, "model": model, "prompt_est": prompt_est, "tokens": 0,
                   "think_tokens": 0, "upstream": None}
        if last:
            self.st["last"] = last
        await self.phase(REQUESTING)

    def waited(self, seconds: float) -> None:
        self._wait_s = seconds

    async def token(self, kind: str, n: int = 1) -> None:
        now = time.monotonic()
        if not self._first:
            self._first = now
            self.st["ttft_ms"] = round((now - self._t0 - self._wait_s) * 1000)
        key = "think_tokens" if kind == THINKING else "tokens"
        self.st[key] = int(self.st.get(key) or 0) + n
        await self.phase(kind, tps=self.tps(now))

    def tps(self, now: Optional[float] = None) -> Optional[float]:
        """Tokens per second since the first token (all streamed tokens)."""
        if not self._first:
            return None
        dt = (now or time.monotonic()) - self._first
        n = int(self.st.get("tokens") or 0) + int(self.st.get("think_tokens") or 0)
        return round(n / dt, 1) if dt >= 0.25 and n > 1 else None

    def usage(self, u: Dict[str, Any]) -> None:
        det = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
        self.st["usage"] = {"prompt": _int(u.get("prompt_tokens")), "completion": _int(u.get("completion_tokens")),
                            "cached": _int(det.get("cached_tokens"))}

    async def error(self, status: int, code: str = "") -> None:
        self.st["error"] = {"status": status, "code": code[:80]}
        await self.phase(ERROR)

    async def end(self) -> None:
        """The call is over: keep its numbers as `last` (the UI's «last call» line)."""
        now = time.monotonic()
        u = self.st.get("usage") or {}
        if u.get("prompt") and self._chars > 0:
            self.chars_per_token = min(8.0, max(1.5, self._chars / u["prompt"]))
        streamed = int(self.st.get("tokens") or 0) + int(self.st.get("think_tokens") or 0)
        completion = u.get("completion") or streamed
        gen_s = (now - self._first) if self._first else 0.0
        last = {"model": self.st.get("model"), "upstream": self.st.get("upstream"),
                "prompt": u.get("prompt"), "cached": u.get("cached"), "completion": completion or None,
                "ttft_ms": self.st.get("ttft_ms"), "gen_ms": round(gen_s * 1000) if self._first else None,
                "wait_ms": round(self._wait_s * 1000) if self._wait_s >= 0.05 else None,
                "total_ms": round((now - self._t0) * 1000),
                "tps": round(completion / gen_s, 1) if completion and gen_s >= 0.25 else None}
        self.st["last"] = {k: v for k, v in last.items() if v is not None}
        if self.st.get("phase") != ERROR:
            await self.phase(DONE)
        else:
            await self._bump(True)

    # ── reading ─────────────────────────────────────────────────────────────
    async def thought(self, text: str) -> None:
        """A piece of the reasoning passed by: keep only the headlines that come out of it (SPEC §195)."""
        if self._hl.feed(text):
            self.st["lines"] = self._hl.as_list()
            await self._bump(False)

    def snapshot(self) -> Dict[str, Any]:
        out = {k: v for k, v in self.st.items() if v is not None and k != "prompt_est"}
        out["v"] = self.v
        out["calls"] = self.calls
        if self.st.get("phase"):
            out["elapsed_ms"] = round((time.monotonic() - self._phase_t0) * 1000)
            if self._t0 and self.st.get("phase") not in (DONE, ERROR):
                out["call_ms"] = round((time.monotonic() - self._t0) * 1000)
        if self.st.get("phase") in (THINKING, GENERATING):
            out["tps"] = self.tps()
        return out

    async def wait(self, after: int, timeout: float) -> Dict[str, Any]:
        if self.v <= after and timeout > 0:
            async with self.cond:
                try:
                    await asyncio.wait_for(self.cond.wait_for(lambda: self.v > after), timeout)
                except asyncio.TimeoutError:
                    pass
        return self.snapshot()


STORE: Dict[str, Tracker] = {}


def tracker(sid: str) -> Tracker:
    now = time.monotonic()
    for k in [k for k, t in STORE.items() if now - t.touched > FORGET_AFTER_S]:
        STORE.pop(k, None)
    t = STORE.get(sid)
    if t is None:
        t = STORE[sid] = Tracker()
    return t


# ── the streamed answer ─────────────────────────────────────────────────────
class StreamMeter:
    """Reads an OpenAI-style SSE stream as it passes through: which tokens
    (reasoning or answer), the final `usage`, an error chunk. Never keeps text."""

    MAX_LINE = 1 << 20

    def __init__(self) -> None:
        self.buf = b""

    def feed(self, chunk: bytes) -> List[Tuple[str, Any]]:
        self.buf += chunk
        out: List[Tuple[str, Any]] = []
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            out.extend(self._line(line.strip()))
        if len(self.buf) > self.MAX_LINE:        # not an SSE stream: stop looking
            self.buf = b""
        return out

    @staticmethod
    def _line(line: bytes) -> List[Tuple[str, Any]]:
        if not line.startswith(b"data:"):
            return []
        data = line[5:].strip()
        if not data or data == b"[DONE]":
            return []
        try:
            obj = json.loads(data)
        except ValueError:
            return []
        if not isinstance(obj, dict):
            return []
        out: List[Tuple[str, Any]] = []
        if isinstance(obj.get("error"), dict):
            out.append(("error", str(obj["error"].get("code") or obj["error"].get("type") or "")))
        for ch in obj.get("choices") or []:
            d = ch.get("delta") if isinstance(ch, dict) else None
            if not isinstance(d, dict):
                continue
            thought = d.get("reasoning_content") or d.get("reasoning")
            if thought:
                out.append((THINKING, 1))
                if isinstance(thought, str):
                    out.append(("thought", thought))
            if d.get("content") or d.get("tool_calls"):
                out.append((GENERATING, 1))
        if isinstance(obj.get("usage"), dict):
            out.append(("usage", obj["usage"]))
        return out


def prompt_chars(body: Dict[str, Any]) -> int:
    """The size of what the model will read (messages + tools, as JSON): the
    tracker turns it into a token estimate, only to recognise our slot in
    llama.cpp's /slots and to show how much of the prompt is still to read."""
    try:
        return len(json.dumps([body.get("messages") or [], body.get("tools") or []], ensure_ascii=False))
    except (TypeError, ValueError):
        return 0


def upstream_of(headers: Any, swap_url: str) -> Optional[str]:
    """The llama-swap model behind a LiteLLM alias, from LiteLLM's response
    headers (`x-litellm-model-name: openai/<id>`), only when LiteLLM's api base
    IS the configured llama-swap (a cloud model is never probed)."""
    if not swap_url:
        return None
    base = (headers.get("x-litellm-model-api-base") or "").rstrip("/")
    name = headers.get("x-litellm-model-name") or ""
    if not name or not base.startswith(swap_url.rstrip("/")):
        return None
    return name.split("/", 1)[1] if "/" in name else name


# alias -> llama-swap model id, learned from the headers of earlier calls
UPSTREAM: Dict[str, str] = {}


def read_slots(slots: Any, prompt_est: int, prev: Optional[Dict[Any, Tuple[int, float]]] = None,
               now: Optional[float] = None) -> Dict[str, Any]:
    """llama.cpp /slots → {busy, total, prefill?}.

    A slot is READING a prompt when its processed-prompt count grew since the
    previous probe (`prev`, updated in place: (slot id, task id) → (count, t)).
    Measured on beellama/llama.cpp: while reading, `n_prompt_tokens` grows with
    `n_prompt_tokens_processed` (it is not the prompt's total) and `n_decoded`
    still holds the previous task's value, so neither tells a reading slot.
    Ours = the reading slot whose count is closest to our size estimate (and
    not past it by much); `total` is then that estimate, said as such."""
    if not isinstance(slots, list):
        return {}
    now = time.monotonic() if now is None else now
    prev = {} if prev is None else prev
    rows = [s for s in slots if isinstance(s, dict)]
    busy = [s for s in rows if s.get("is_processing")]
    out: Dict[str, Any] = {"busy": len(busy), "total": len(rows)}
    reading = []
    seen = set()
    for s in busy:
        key = (s.get("id"), s.get("id_task"))
        seen.add(key)
        n = _int(s.get("n_prompt_tokens_processed")) or _int(s.get("n_prompt_tokens")) or 0
        before = prev.get(key)
        prev[key] = (n, now)
        if before is not None and n > before[0] and now > before[1]:
            reading.append((s, n, (n - before[0]) / (now - before[1])))
    for key in [k for k in prev if k not in seen]:
        prev.pop(key, None)
    limit = prompt_est * (1 + PREFILL_MATCH) + 512
    mine = [r for r in reading if prompt_est <= 0 or r[1] <= limit]
    if mine:
        s, n, rate = min(mine, key=lambda r: abs(r[1] - prompt_est))
        pf: Dict[str, Any] = {"done": n, "rate": round(rate)}
        if prompt_est > 0:
            pf["total"] = max(prompt_est, n)
            pf["estimated"] = True
        cached = _int(s.get("n_prompt_tokens_cache"))
        if cached:
            pf["cached"] = cached
        out["prefill"] = pf
    return out


async def probe(client: Any, swap_url: str, tr: Tracker, model: str) -> None:
    """While the call waits for its first token: loading, busy or prefill.
    Cancelled by the caller as soon as tokens flow (or the call ends)."""
    base = swap_url.rstrip("/")
    seen: Dict[Any, Tuple[int, float]] = {}
    while True:
        await asyncio.sleep(PROBE_EVERY_S)
        if tr.st.get("phase") not in (REQUESTING, LOADING_MODEL, MODEL_BUSY, PREFILL):
            return
        up = tr.st.get("upstream") or UPSTREAM.get(model)
        try:
            r = await client.get(f"{base}/running", timeout=2)
            running = r.json().get("running") if r.status_code == 200 else None
        except Exception:  # noqa: BLE001 - best effort, never a blocker
            running = None
        if not isinstance(running, list):
            continue
        rows = [x for x in running if isinstance(x, dict)]
        mine = next((x for x in rows if x.get("model") == up), None) if up else None
        starting = [x for x in rows if x.get("state") == "starting"]
        if up and mine is None:
            await tr.phase(LOADING_MODEL, loading=up)
            continue
        if (mine is not None and mine.get("state") != "ready") or (not up and starting):
            await tr.phase(LOADING_MODEL, loading=(mine or starting[0]).get("model"))
            continue
        if mine is None:
            continue
        try:
            r = await client.get(f"{base}/upstream/{up}/slots", timeout=2)
            info = read_slots(r.json(), int(tr.st.get("prompt_est") or 0), seen) if r.status_code == 200 else {}
        except Exception:  # noqa: BLE001
            info = {}
        if not info:
            continue
        slots = {"busy": info["busy"], "total": info["total"]}
        if info.get("prefill"):
            await tr.phase(PREFILL, slots=slots, prefill=info["prefill"])
        elif info["total"] and info["busy"] >= info["total"]:
            await tr.phase(MODEL_BUSY, slots=slots)
        else:
            await tr.phase(PREFILL, slots=slots)


def _int(v: Any) -> Optional[int]:
    try:
        return int(v) if v is not None and not isinstance(v, bool) else None
    except (TypeError, ValueError):
        return None
