# SPDX-License-Identifier: MPL-2.0
"""Tiered retention (SPEC §822): keep what the local model DISTILLED, expire the RAW verbatim data.

Stdlib only: brain-assist copies this single file into its image (`brain_core/retention.py`), eri-brain-api
imports it from the package. Two things live here and nowhere else, so every service agrees on them:

* the POLICY: which classes exist, the per-person number of days (0 = keep forever, default 90; 7 for call recordings), the
  mode switch `RETENTION_MODE=off|dry_run|live`, the age buckets and the content-free audit line;
* the ENGINE: `run_class()` walks the candidates of one class and applies the four safety rules in a
  fixed order (keep flag, distillation gate, age, mode), and `purge_layers()` deletes ONE item from
  every layer in lockstep. A class is an adapter (`candidates()` + its ordered layers); the SQL and the
  files stay in the service that owns the data.

Decisions, written down because they are easy to get wrong:

* NO stored `expires_at`. Age is computed at purge time from the item's own `created` stamp and the
  CURRENT per-person setting, so changing N applies retroactively (shortening it expires old items
  the next night; lengthening it only protects what is still there: a purged item never comes back).
  A stored `expires_at` would need a backfill and would go stale on every change of N.
* The distillation GATE is a property of the item, decided by the adapter (`Candidate.distilled`):
  a call is distilled when its summary exists, a coding session when it was summarised, a diary entry
  when its analysis exists. An item that is old enough but NOT distilled is never touched: it is
  counted as `undistilled` in the report (and the adapter may retry the distillation) instead of
  being silently kept forever.
* The raw row is purged LAST. Index and derived layers (vectors, graph cache, files) go first, so a
  crash in the middle leaves a raw row whose derived copies are already gone (the next night finishes
  it: every layer is idempotent) and never a derived copy of data that no longer exists.
* A report and an audit line carry class, age bucket and layer names only: never a text, a title, an
  id, a number or a person's name.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

log = logging.getLogger("brain.retention")

DEFAULT_DAYS = 90
MAX_DAYS = 3650
MODES = ("off", "dry_run", "live")
_RANK = {m: i for i, m in enumerate(MODES)}
DAY = 86400.0


def _call_recording_default() -> int:
    """Days a call recording (audio + raw transcript) is kept when the person never chose: 7 (owner decision
    2026-12-27: the extracted facts are the keepsake, the recording is a working copy).
    `CALL_RECORDING_RETENTION_DAYS` overrides it for the whole instance (read when the module loads, so set it on
    brain-assist AND eri-brain-api); a person's own value in Settings still wins. 0 = forever."""
    raw = os.environ.get("CALL_RECORDING_RETENTION_DAYS", "").strip()
    try:
        n = int(float(raw)) if raw else 7
    except ValueError:
        return 7
    return 7 if n < 0 else min(n, 3650)


@dataclass(frozen=True)
class ClassSpec:
    id: str
    service: str            # who owns the data: "eri-brain-api" or "assist"
    default_days: int       # what a person who never chose gets
    distillation: str       # what the gate checks (shown in the docs and the report)
    layers: Sequence[str]   # lockstep order, raw row last


CLASSES: Dict[str, ClassSpec] = {c.id: c for c in (
    ClassSpec("calls", "assist", _call_recording_default(), "summary",
              ("audio_file", "transcript")),
    ClassSpec("journal_audio", "eri-brain-api", DEFAULT_DAYS, "analysis",
              ("graph_cache", "memory_text")),
    ClassSpec("capture", "eri-brain-api", DEFAULT_DAYS, "session summary",
              ("capture_events",)),
    # An SMS has nothing to distil: the server copy mirrors the phone, which keeps the originals. It is
    # therefore NEVER expired unless the person (or the legacy PHONE_SMS_RETENTION_DAYS) says so.
    ClassSpec("sms", "eri-brain-api", 0, "none (mirror of the phone)",
              ("sms_rows",)),
    # A «Non va» report keeps the question and the answer of a chat turn (`trace`) so the cause can be diagnosed.
    # Once the diagnosis (verdict) exists, or it failed for good, the copy of the conversation has no more use:
    # the verdict and the ticket stay (audit 2026-12-04 P-6, P-15).
    ClassSpec("feedback", "assist", 180, "verdict",
              ("trace",)),
    # The «Supersession trail» journal entries: a line per fact that was replaced, with the old value. Nothing to
    # distil (they ARE the change log); a year is what a person can reasonably still ask «what did I think back then».
    ClassSpec("supersession", "eri-brain-api", 365, "none (change log)",
              ("graph_cache", "trail_row")),
)}


def mode(env: Optional[Dict[str, str]] = None) -> str:
    """`RETENTION_MODE`: off | dry_run | live. Unset or garbage = dry_run (never destructive by accident)."""
    v = str((env if env is not None else os.environ).get("RETENTION_MODE", "") or "").strip().lower()
    return v if v in MODES else "dry_run"


def effective_mode(*requested: str) -> str:
    """The most cautious of the modes asked for: `live` needs every party to say live."""
    ms = [m if m in MODES else "dry_run" for m in requested]
    return min(ms, key=lambda m: _RANK[m]) if ms else "dry_run"


def clamp_days(value: Any, default: int = DEFAULT_DAYS) -> int:
    """A day count: 0 = forever, 1..MAX_DAYS; None/garbage/negative = `default`. Never raises."""
    if value is None or isinstance(value, bool):
        return default
    try:
        n = int(float(str(value).strip()))
    except (ValueError, TypeError):
        return default
    if n < 0:
        return default
    return min(n, MAX_DAYS)


def days_for(prefs: Optional[Dict[str, Any]], cls: str, legacy: Optional[int] = None) -> int:
    """The person's days for a class: their own choice, else the legacy env value (sms), else the class default."""
    spec = CLASSES[cls]
    raw = (prefs or {}).get(cls)
    if raw is not None:
        return clamp_days(raw, spec.default_days)
    if legacy is not None and legacy > 0:
        return min(int(legacy), MAX_DAYS)
    return spec.default_days


def cutoff(now: float, days: int) -> Optional[float]:
    """Items created BEFORE this instant are old enough; None = keep forever."""
    return None if days <= 0 else now - days * DAY


def age_bucket(created: float, now: float) -> str:
    d = max(0.0, (now - float(created)) / DAY)
    for lim, name in ((30, "<30d"), (90, "30-90d"), (180, "90-180d"), (365, "180-365d")):
        if d < lim:
            return name
    return ">365d"


def audit_line(cls: str, bucket: str, layers: Dict[str, int], mode_: str) -> str:
    """One line per purged item. No content, no id, no person: class, age bucket, layers touched, mode."""
    ls = ",".join(f"{k}={v}" for k, v in sorted(layers.items()))
    return f"retention-audit class={cls} age={bucket} mode={mode_} layers={ls}"


@dataclass
class Candidate:
    """One item old enough to be looked at. `ref` is opaque to the engine (the adapter's own key)."""
    ref: Any
    created: float
    distilled: bool
    keep: bool = False


@dataclass
class ClassReport:
    cls: str
    mode: str
    eligible: int = 0           # old enough, distilled, not kept: purged (live) or would be (dry_run)
    purged: int = 0             # live only
    undistilled: int = 0        # old enough but never distilled: NOT touched, flagged here
    retried: int = 0            # undistilled items the adapter managed to distil during this run
    kept: int = 0               # old enough but flagged keep
    failed: int = 0
    layers: Dict[str, int] = field(default_factory=dict)
    buckets: Dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {"class": self.cls, "mode": self.mode, "eligible": self.eligible, "purged": self.purged,
                "undistilled": self.undistilled, "retried": self.retried, "kept": self.kept,
                "failed": self.failed, "layers": dict(self.layers), "age": dict(self.buckets)}


LayerFn = Callable[[Any], int]   # purge ONE item from ONE layer, idempotent, returns rows/files removed


def purge_layers(ref: Any, layers: Sequence[tuple]) -> Dict[str, int]:
    """Delete one item from every layer, in order, raw row LAST (the caller lists it last).

    `layers` is `[(name, fn)]`. A layer that raises stops the walk and the exception propagates: the item is
    then half-purged and the next run finishes it (every layer is idempotent), so nothing is ever reported
    as purged when a layer still holds a copy. This is the shared interface the cascade deletions use
    (`forget_fact` and the retention job): same shape, same order rule."""
    done: Dict[str, int] = {}
    for name, fn in layers:
        done[name] = int(fn(ref) or 0)
    return done


class ClassAdapter:
    """What a class provides. The engine never sees SQL, paths or text."""
    cls = ""

    def users(self) -> List[str]:
        raise NotImplementedError

    def candidates(self, user: str, before: float, limit: int) -> List[Candidate]:
        """Items of `user` created before `before` that still hold raw data, oldest first, at most `limit`."""
        raise NotImplementedError

    def layers(self, user: str) -> List[tuple]:
        """`[(name, fn(ref))]` in lockstep order, raw row last."""
        raise NotImplementedError

    def retry_distill(self, user: str, cand: Candidate) -> bool:
        """Try to produce the missing distilled record. True when it now exists. Default: cannot."""
        return False


def preview_class(adapter: ClassAdapter, prefs_by_user: Dict[str, Dict[str, Any]], now: Optional[float] = None,
                  limit: int = 1000, legacy: Optional[int] = None,
                  only_user: Optional[str] = None) -> Dict[str, int]:
    """Counts only, for the «purge now» preview: what a live run would delete, per person's own setting."""
    return {k: v for k, v in run_class(adapter, prefs_by_user, "dry_run", now=now, limit=limit,
                                       legacy=legacy, audit=False, retry=False,
                                       only_user=only_user).as_dict().items()
            if k in ("eligible", "undistilled", "kept")}


def run_class(adapter: ClassAdapter, prefs_by_user: Dict[str, Dict[str, Any]], mode_: str,
              now: Optional[float] = None, limit: int = 200, legacy: Optional[int] = None,
              audit: bool = True, retry: bool = True,
              only_user: Optional[str] = None, max_retry: int = 5) -> ClassReport:
    """One class, all people (or `only_user`). Idempotent; at most `limit` items per person per run."""
    now = time.time() if now is None else now
    rep = ClassReport(adapter.cls, mode_)
    if mode_ == "off":
        return rep
    retries_left = max_retry     # model calls per run are bounded: a backlog is worked down over several nights
    users = [only_user] if only_user else list(adapter.users())
    for user in users:
        days = days_for(prefs_by_user.get(user), adapter.cls, legacy)
        before = cutoff(now, days)
        if before is None:
            continue
        for cand in adapter.candidates(user, before, limit):
            # safety, in this order: never younger than the retention (the adapter filters, re-checked here),
            # never a kept item, never an undistilled one
            if cand.created >= before:
                continue
            if cand.keep:
                rep.kept += 1
                continue
            distilled = cand.distilled
            if not distilled:
                if mode_ == "live" and retry and retries_left > 0:
                    retries_left -= 1
                    try:
                        distilled = bool(adapter.retry_distill(user, cand))
                    except Exception:  # noqa: BLE001 — a model that times out must not stop the run
                        log.warning("retention: distillation retry failed class=%s", adapter.cls)
                        distilled = False
                    if distilled:
                        rep.retried += 1
                if not distilled:
                    rep.undistilled += 1
                    continue
            rep.eligible += 1
            bucket = age_bucket(cand.created, now)
            rep.buckets[bucket] = rep.buckets.get(bucket, 0) + 1
            if mode_ != "live":
                continue
            try:
                done = purge_layers(cand.ref, adapter.layers(user))
            except Exception:  # noqa: BLE001 — half-purged: the next night finishes it
                rep.failed += 1
                log.warning("retention: purge failed class=%s age=%s", adapter.cls, bucket)
                continue
            rep.purged += 1
            for k, v in done.items():
                rep.layers[k] = rep.layers.get(k, 0) + v
            if audit:
                log.info(audit_line(adapter.cls, bucket, done, mode_))
    return rep
