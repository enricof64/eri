# SPDX-License-Identifier: AGPL-3.0-only
"""Persisted change-detection state, heartbeat file and the rolling sync window."""

import json
import logging
import os
from datetime import datetime, timedelta

from ingest_core.config import FULL_RESCAN_DAYS, INCREMENTAL_SYNC_DAYS, MARKDOWN_DIR
from ingest_core.private import makedirs_private, open_private

log = logging.getLogger("ingest")

# ── Ingest state (change detection) ────────────────────────────────────────
# Remote version markers (WebDAV etag, AFFiNE updatedAt) persisted in the
# markdown volume. Lets us skip downloading/reading files that haven't changed
# since the last cycle, and stop retrying extractions that permanently fail.

STATE_FILE = os.path.join(MARKDOWN_DIR, ".ingest-state.json")

# The heartbeat lives next to the state file, not in /tmp.
#
# WHY (measured 2026-08-01): /tmp is in the container's ephemeral layer and
# disappears on every recreation, while main() reschedules the next cycle at
# last_success_at + 6h — which survives, because STATE_FILE is on a bind mount.
# Together these mean that after a redeploy the container stays `unhealthy`
# until the next cycle: up to 5h15m of guaranteed red, every time. With the
# stack redeployed several times a day, the healthcheck had stopped being a
# signal and had become noise.
#
# Rejected alternative, "fall back to the state file": .ingest-state.json is
# also written on the failure branch, so the check would say "a cycle has
# finished" instead of "a cycle has succeeded" — i.e. a check that stops
# checking while staying green, which is the very defect we are avoiding.
HEARTBEAT_FILE = os.path.join(MARKDOWN_DIR, ".ingest-heartbeat")

def load_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(state: dict):
    try:
        makedirs_private(MARKDOWN_DIR, MARKDOWN_DIR)
        tmp = STATE_FILE + ".tmp"
        with open_private(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log.warning(f"save_state failed: {e}")

def rolling_sync_window(source: str, full_days: int) -> tuple[int, bool]:
    """Small rolling scan most cycles; full reconciliation on a schedule."""
    sync = load_state().get("_sync", {}) or {}
    last = (sync.get(source) or {}).get("full_scan_at")
    if not last and ":" in source:
        # Per-user connectors moved from "immich" to "immich:<user>".
        # Without inheriting the old watermark, the first run after the
        # upgrade looks like a first-ever run and does an unscheduled full
        # scan, which prunes everything beyond the rolling window. Inheriting
        # it keeps the original schedule.
        last = (sync.get(source.split(":", 1)[0]) or {}).get("full_scan_at")
    full = True
    if last:
        try:
            then = datetime.fromisoformat(last)
            if then.tzinfo is not None:
                then = then.astimezone().replace(tzinfo=None)
            full = datetime.now() - then >= timedelta(days=FULL_RESCAN_DAYS)
        except (TypeError, ValueError):
            pass
    return (full_days if full else min(full_days, INCREMENTAL_SYNC_DAYS), full)

def mark_full_scan(source: str):
    state = load_state()
    state.setdefault("_sync", {}).setdefault(source, {})["full_scan_at"] = datetime.now().isoformat()
    save_state(state)

def stale_in_window(known: dict, live_ids: set, prefix: str, start_day: str, full: bool) -> set:
    stale = set(known) - live_ids
    if full:
        return stale
    return {doc_id for doc_id in stale if doc_id.startswith(prefix) and doc_id[len(prefix):] >= start_day}
