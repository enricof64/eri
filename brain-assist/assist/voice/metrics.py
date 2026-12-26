# SPDX-License-Identifier: MPL-2.0
"""Voice turn instrumentation (SPEC §224): numbers only.

Three things, all additive and best effort (a failure here never touches a turn):

* ``record`` builds the per-turn timeline stored on the assistant message as
  ``meta.voice`` (internal: ``public_message`` does not return it). Marks are
  offsets in ms from ``audio_end`` (the server's ``t0``); durations are named
  ``*_ms`` too but are not marks. No audio and no text is kept here.
* ``Shadow`` replays ``router.route`` on the live partial transcripts and only
  COUNTS how often the partial agrees with the final one. Nothing is launched.
* ``COUNTERS`` aggregates the shadow results in memory, shown by ``/health/deep``
  under ``voice`` (it never changes the health status).

``VOICE_METRICS=0`` turns the recording off, ``VOICE_SHADOW_PARTIALS=0`` the
shadow counters (both default on: they change nothing the person hears).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence

log = logging.getLogger("brain-assist.voice_metrics")

MAX_MS = 600_000
#: offsets from `audio_end`, in the order they happen in a turn
MARK_ORDER = ("stt_end_ms", "first_delta_ms", "first_piece_ms", "first_audio_ms", "total_ms")
STABLE_MAX_WORDS = 40


def _flag(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None or not v.strip():
        return default
    return v.strip().lower() not in ("0", "false", "no", "off")


def enabled() -> bool:
    return _flag("VOICE_METRICS", True)


def shadow_enabled() -> bool:
    return _flag("VOICE_SHADOW_PARTIALS", True)


def _ms(v: Any) -> Optional[int]:
    try:
        if v is None or isinstance(v, bool):
            return None
        n = int(round(float(v)))
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= MAX_MS else None


def record(timings: Dict[str, Any], *, first_delta_ms: Any = None, first_piece_ms: Any = None,
           first_audio_ms: Any = None, vad_tail_ms: Any = None, stt_end_ms: Any = None,
           endpoint_hint: Any = None, client_first_audio_ms: Any = None,
           shadow: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The ``meta.voice`` of one voice turn from the turn's timings. Missing
    fields are left out; marks that go backwards (a clock glitch) are dropped,
    never invented. Only numbers and tool names are kept."""
    t = timings or {}
    out: Dict[str, Any] = {}
    for key, v in (("vad_tail_ms", vad_tail_ms), ("stt_ms", t.get("stt")),
                   ("stt_early_lead_ms", t.get("stt_early")), ("route_ms", t.get("route")),
                   ("prefetch_ms", t.get("prefetch")), ("llm_first_token_ms", t.get("llm_first_token"))):
        n = _ms(v)
        if n is not None:
            out[key] = n
    pre: Dict[str, int] = {}
    for e in (t.get("tools") or [])[:40]:
        if isinstance(e, dict) and e.get("prefetch") and e.get("tool") and _ms(e.get("ms")) is not None:
            pre[str(e["tool"])[:40]] = _ms(e["ms"]) or 0
    if pre:
        out["prefetch_tools"] = pre
    if endpoint_hint is not None:           # the §161.1 hint the server sent: 1 complete, 0 unfinished
        out["endpoint_hint"] = 1 if endpoint_hint else 0
    # a true offset from `audio_end` (it includes a wait for a partial still in flight)
    marks = {"stt_end_ms": stt_end_ms if stt_end_ms is not None else t.get("stt"), "first_delta_ms": first_delta_ms,
             "first_piece_ms": first_piece_ms, "first_audio_ms": first_audio_ms,
             "total_ms": t.get("total")}
    last = 0
    for k in MARK_ORDER:
        n = _ms(marks[k])
        if n is None or n < last:
            continue
        out[k] = last = n
    c = _ms(client_first_audio_ms)
    if c is not None:                       # the phone's clock: never part of the marks
        out["client_first_audio_ms"] = c
    if shadow:
        out["shadow"] = shadow
    return out


def trailing_silence_ms(pcm: bytes, window: int = 512, rate: int = 16000) -> Optional[int]:
    """Ms of quiet at the end of the PCM16 audio of a turn: the silence the
    phone's VAD waited for before it sent ``audio_end`` (None when no voice).
    Scans from the end and stops at the first loud window (the tail is short)."""
    from . import rt as voice_rt
    try:
        n = len(pcm) - len(pcm) % 2
        step = window * 2                            # bytes per window
        starts = list(range(0, n, step))          # windows aligned from the start, as _loud_windows
        quiet = 0
        for i in reversed(starts):
            if any(voice_rt._loud_windows(pcm[i:min(i + step, n)], window)):
                return round(quiet * window * 1000 / rate)
            quiet += 1
    except Exception:  # noqa: BLE001
        return None
    return None


def persist(mid: str, voice: Dict[str, Any]) -> bool:
    """Merge ``voice`` into the stored message's ``meta.voice``. Never raises."""
    if not mid or not voice:
        return False
    try:
        from ..history import service as h
        st = h.store()
        m = st.get_message(mid)
        if m is None:
            return False
        cur = dict((m.get("meta") or {}).get("voice") or {})
        cur.update(voice)
        return bool(st.update_message_meta(mid, {"voice": cur}))
    except Exception:  # noqa: BLE001
        log.exception("voice metrics not stored")
        return False


def persist_speaker(conversation_id: Optional[str], turn_id: str, verdict: Optional[str]) -> bool:
    """Record on the spoken turn's USER message who the phone's speaker check said spoke (`meta.speaker`:
    `user` | `other` | `unknown`). Read by the end-of-conversation memory: only `user` lets a fact count as
    said by the person. Never raises."""
    v = verdict if verdict in ("user", "other") else "unknown"
    if not conversation_id or not turn_id:
        return False
    try:
        from ..history import service as h
        st = h.store()
        m = st.find_user_message_by_turn(conversation_id, turn_id)
        if m is None:
            return False
        return bool(st.update_message_meta(m["id"], {"speaker": v}))
    except Exception:  # noqa: BLE001
        log.exception("speaker verdict not stored")
        return False


# ── shadow mode on the partial transcripts ───────────────────────────────────

_WORD = re.compile(r"[\wàèéìòóù']+", re.IGNORECASE)


def words(text: str) -> List[str]:
    return [w.lower() for w in _WORD.findall(text or "")][:200]


def route_info(text: str, device_tools: Sequence[str] = ()) -> Optional[tuple]:
    """What ``route`` decides about a text: (comparable key, prefetch calls as
    (tool, canonical args)). None when it cannot be computed."""
    try:
        from .. import router
        r = router.route(text, list(device_tools))
        pre = [(str(n), json.dumps(a, sort_keys=True, default=str)) for n, a in r.prefetch]
        return json.dumps({"g": sorted(r.groups), "p": pre}, sort_keys=True), pre
    except Exception:  # noqa: BLE001
        return None


def _common_prefix(a: List[str], b: List[str]) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


class Counters:
    KEYS = ("turns", "turns_with_partials", "partials", "route_equal", "route_equal_stable",
            "with_prefetch", "with_prefetch_route_equal", "stable_prefix_equal", "stable_words_total",
            "lead_ms_total")

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.c = {k: 0 for k in self.KEYS}
        # per prefetched tool of the final route: n, tool_equal (the last partial
        # prefetched the same tool), args_equal (same tool AND args), lead_ms_total
        self.tools: Dict[str, Dict[str, int]] = {}

    def add(self, res: Dict[str, Any]) -> None:
        c = self.c
        c["turns"] += 1
        if not res.get("partials"):
            return
        c["turns_with_partials"] += 1
        c["partials"] += int(res["partials"])
        c["route_equal"] += 1 if res.get("route_equal") else 0
        c["route_equal_stable"] += 1 if res.get("route_equal_stable") else 0
        if res.get("final_prefetch"):
            c["with_prefetch"] += 1
            c["with_prefetch_route_equal"] += 1 if res.get("route_equal") else 0
        c["stable_prefix_equal"] += 1 if res.get("stable_prefix_equal") else 0
        c["stable_words_total"] += int(res.get("stable_words") or 0)
        c["lead_ms_total"] += int(res.get("lead_ms") or 0)
        for name, d in (res.get("tools") or {}).items():
            if len(self.tools) >= 40 and name not in self.tools:
                continue
            t = self.tools.setdefault(name, {"n": 0, "tool_equal": 0, "args_equal": 0, "lead_ms_total": 0})
            t["n"] += 1
            t["tool_equal"] += 1 if d.get("tool_equal") else 0
            t["args_equal"] += 1 if d.get("args_equal") else 0
            t["lead_ms_total"] += int(d.get("lead_ms") or 0)

    def snapshot(self) -> Dict[str, Any]:
        return {**self.c, "tools": {k: dict(v) for k, v in self.tools.items()}}


COUNTERS = Counters()
MAX_PARTIALS = 120


class Shadow:
    """The partials of ONE turn. Keeps per partial only its time, a route key
    and the prefetch tool names with their args, plus the last two word lists
    (for the stable prefix); no text is stored, all of it is dropped at the
    final transcript."""

    def __init__(self, device_tools: Sequence[str] = ()) -> None:
        self.device_tools = tuple(device_tools)
        self.n = 0
        self.rows: List[tuple] = []         # (perf_counter, key, prefetch)
        self.words: List[List[str]] = []

    def observe(self, text: str) -> None:
        if not (text or "").strip():
            return
        self.n += 1
        info = route_info(text, self.device_tools)
        self.rows = (self.rows + [(time.perf_counter(), info[0] if info else None,
                                   info[1] if info else None)])[-MAX_PARTIALS:]
        self.words = (self.words + [words(text)])[-2:]

    def finish(self, final_text: str, end_t: Optional[float] = None) -> Dict[str, Any]:
        """Compare with the final transcript (`end_t`: the `audio_end` instant,
        for the lead), count, and return the per-turn numbers for
        ``meta.voice.shadow`` ({} when there was no partial)."""
        if self.n == 0:
            COUNTERS.add({})
            return {}
        finfo = route_info(final_text, self.device_tools)
        fkey, fpre = (finfo if finfo else (None, []))
        fwords = words(final_text)
        last_eq = fkey is not None and bool(self.rows) and self.rows[-1][1] == fkey
        stable = len(self.rows) >= 2 and self.rows[-2][1] is not None and self.rows[-2][1] == self.rows[-1][1]
        stable_n = _common_prefix(self.words[0], self.words[1]) if len(self.words) == 2 else 0
        stable_n = min(stable_n, STABLE_MAX_WORDS)
        prefix_eq = stable_n > 0 and fwords[:stable_n] == self.words[-1][:stable_n]
        end = end_t if end_t is not None else time.perf_counter()

        def lead(pred) -> int:
            """ms before the end that the trailing run of partials satisfying
            `pred` began (0 when the last partial does not satisfy it)."""
            first = None
            for t, key, pre in reversed(self.rows):
                if not pred(key, pre):
                    break
                first = t
            return max(0, round((end - first) * 1000)) if first is not None else 0
        tools: Dict[str, Dict[str, Any]] = {}
        for name, args in fpre:
            tools[name] = {
                "tool_equal": bool(self.rows) and any(n == name for n, _a in (self.rows[-1][2] or [])),
                "args_equal": bool(self.rows) and (name, args) in (self.rows[-1][2] or []),
                "lead_ms": lead(lambda _k, pre, n=name, a=args: (n, a) in (pre or []))}
        res = {"partials": self.n, "route_equal": last_eq, "route_equal_stable": bool(stable and last_eq),
               "final_prefetch": bool(fpre), "stable_words": stable_n, "stable_prefix_equal": prefix_eq,
               "lead_ms": lead(lambda key, _p: key is not None and key == fkey) if last_eq else 0,
               "tools": tools}
        COUNTERS.add(res)
        out = {k: (int(v) if isinstance(v, bool) else v) for k, v in res.items() if k != "tools"}
        if tools:   # names and booleans only, never args
            out["tools"] = {n: {k: (int(v) if isinstance(v, bool) else v) for k, v in d.items()}
                            for n, d in tools.items()}
        return out
