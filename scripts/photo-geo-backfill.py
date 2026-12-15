#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Photo Geo Backfill — geotag Immich assets from the Dawarich GPS timeline.

For every Immich asset WITHOUT GPS, find the nearest Dawarich point within
±30 minutes of the photo timestamp; if found, write lat/lon to the asset via
`PUT /api/assets/{id}`. Immich re-runs reverse geocoding automatically, so
city/state/country appear shortly after the update.

Conservative: skips the asset if the nearest point is farther than 30 min.
Idempotent: once an asset has GPS it is excluded from future runs.

Usage:
  photo-geo-backfill.py [--dry-run] [--limit N] [--no-push]

Appends one summary line per run to scripts/logs/photo-geo.log.
Sends a WhatsApp one-liner (brain-assist push route) when at least one asset was updated.

Tokens are read from the running containers (same source of truth as the
ingest stack), so nothing secret lives in this file.
"""

import argparse
import bisect
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

import requests

IMMICH_URL = "http://localhost:2283"
DAWARICH_URL = "http://localhost:3750"
DAWARICH_HEADERS = {"X-Forwarded-Proto": "https", "Host": os.getenv("DAWARICH_HOST", "")}
# brain-assist push endpoint (docker-compose.yml publishes it on 127.0.0.1:8790);
# ERI_PUSH_URL (or the legacy HERMES_PUSH_URL) in the env file overrides it.
DEFAULT_PUSH_URL = "http://127.0.0.1:8790/v1/internal/push/push"
SECOND_BRAIN_ENV = os.environ.get("SECOND_BRAIN_ENV_FILE", "/etc/second-brain/second_brain.env")
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "photo-geo.log")

MAX_DELTA_S = 30 * 60          # ±30 min matching window
PAGE_SIZE = 1000               # both APIs handle 1000/page fine


def container_env(container: str, var: str) -> str:
    out = subprocess.run(
        ["docker", "exec", container, "printenv", var],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    if not out:
        raise RuntimeError(f"{var} empty in container {container}")
    return out


def _env_file_value(*names: str) -> str | None:
    """First non-empty value among `names` in the Second Brain env file."""
    found: dict = {}
    try:
        with open(SECOND_BRAIN_ENV) as f:
            for line in f:
                k, sep, v = line.partition("=")
                if sep and k in names and v.strip():
                    found.setdefault(k, v.strip())
    except OSError:
        pass
    return next((found[n] for n in names if n in found), None)


def push_target() -> tuple[str, str | None]:
    """(url, secret): ERI_PUSH_* first, legacy HERMES_PUSH_* as fallback."""
    url = _env_file_value("ERI_PUSH_URL", "HERMES_PUSH_URL") or DEFAULT_PUSH_URL
    return url, _env_file_value("ERI_PUSH_SECRET", "HERMES_PUSH_SECRET")


def push_whatsapp(message: str) -> bool:
    """HMAC one-liner via the brain-assist push route. Never raises."""
    try:
        url, secret = push_target()
        if not secret:
            print("WARNING: ERI_PUSH_SECRET not set: notification NOT sent", file=sys.stderr)
            return False
        body = json.dumps({"message": message}, ensure_ascii=False).encode()
        sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        r = requests.post(
            url, data=body, timeout=10,
            headers={"Content-Type": "application/json",
                     "X-Hub-Signature-256": f"sha256={sig}"},
        )
        return r.status_code == 200
    except Exception as e:  # noqa: BLE001 — push must never kill the run
        print(f"push failed: {e}", file=sys.stderr)
        return False


# ---------------------------------------------------------------- Dawarich

def fetch_dawarich_points(token: str) -> list[tuple[int, float, float]]:
    """All GPS points as a timestamp-sorted list of (unix_ts, lat, lon)."""
    points: list[tuple[int, float, float]] = []
    page, total_pages = 1, 1
    while page <= total_pages:
        r = requests.get(
            f"{DAWARICH_URL}/api/v1/points",
            params={"api_key": token,
                    "start_at": "2000-01-01T00:00:00Z",
                    "end_at": "2100-01-01T00:00:00Z",
                    "page": page, "per_page": PAGE_SIZE},
            headers=DAWARICH_HEADERS, timeout=60,
        )
        r.raise_for_status()
        total_pages = int(r.headers.get("x-total-pages", page))
        for p in r.json():
            try:
                ts = int(p["timestamp"])
                lat, lon = float(p["latitude"]), float(p["longitude"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
                continue
            points.append((ts, lat, lon))
        page += 1
    points.sort()
    return points


def nearest_point(points, ts_list, ts: int):
    """(delta_seconds, lat, lon) of the point closest in time to ts."""
    i = bisect.bisect_left(ts_list, ts)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(points):
            d = abs(points[j][0] - ts)
            if best is None or d < best[0]:
                best = (d, points[j][1], points[j][2])
    return best


# ------------------------------------------------------------------ Immich

def parse_asset_ts(asset: dict) -> int | None:
    """Best-effort UTC unix timestamp for when the photo was taken."""
    exif = asset.get("exifInfo") or {}
    for iso in (exif.get("dateTimeOriginal"), asset.get("fileCreatedAt")):
        if not iso:
            continue
        try:
            return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
        except ValueError:
            continue
    return None


def iter_assets_without_gps(api_key: str):
    """Yield every Immich asset (any type) whose EXIF has no GPS."""
    page = "1"
    while page:
        r = requests.post(
            f"{IMMICH_URL}/api/search/metadata",
            headers={"x-api-key": api_key, "Content-Type": "application/json"},
            json={"withExif": True, "size": PAGE_SIZE, "page": int(page)},
            timeout=120,
        )
        r.raise_for_status()
        block = r.json()["assets"]
        for a in block["items"]:
            exif = a.get("exifInfo") or {}
            if exif.get("latitude") is None or exif.get("longitude") is None:
                yield a
        page = block.get("nextPage")


def update_asset_gps(api_key: str, asset_id: str, lat: float, lon: float) -> dict:
    r = requests.put(
        f"{IMMICH_URL}/api/assets/{asset_id}",
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        json={"latitude": lat, "longitude": lon},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


# -------------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="match but do not write")
    ap.add_argument("--limit", type=int, default=0, help="stop after N updates (0 = no limit)")
    ap.add_argument("--no-push", action="store_true", help="skip the WhatsApp push")
    args = ap.parse_args()

    t0 = time.time()
    immich_key = container_env("eri-brain-ingest", "IMMICH_API_KEY")
    dawarich_token = container_env("eri-brain-ingest", "DAWARICH_TOKEN")

    points = fetch_dawarich_points(dawarich_token)
    if not points:
        print("No Dawarich points — aborting.", file=sys.stderr)
        return 1
    ts_list = [p[0] for p in points]
    print(f"Dawarich: {len(points)} points, "
          f"{datetime.fromtimestamp(ts_list[0], tz=timezone.utc):%Y-%m-%d} → "
          f"{datetime.fromtimestamp(ts_list[-1], tz=timezone.utc):%Y-%m-%d}")

    scanned = updated = skipped_far = skipped_no_ts = errors = 0
    for asset in iter_assets_without_gps(immich_key):
        scanned += 1
        ts = parse_asset_ts(asset)
        if ts is None:
            skipped_no_ts += 1
            continue
        near = nearest_point(points, ts_list, ts)
        if near is None or near[0] > MAX_DELTA_S:
            skipped_far += 1
            continue
        delta, lat, lon = near
        tag = "DRY" if args.dry_run else "SET"
        print(f"[{tag}] {asset['id']} {asset.get('originalFileName','?')} "
              f"taken={datetime.fromtimestamp(ts, tz=timezone.utc):%Y-%m-%d %H:%M}Z "
              f"Δ={delta//60}m → {lat:.5f},{lon:.5f}")
        if not args.dry_run:
            try:
                update_asset_gps(immich_key, asset["id"], lat, lon)
            except Exception as e:  # noqa: BLE001 — keep going, count it
                errors += 1
                print(f"  update failed: {e}", file=sys.stderr)
                continue
        updated += 1
        if args.limit and updated >= args.limit:
            break

    dur = time.time() - t0
    mode = "dry-run" if args.dry_run else "live"
    summary = (f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {mode} "
               f"no_gps_scanned={scanned} updated={updated} "
               f"skipped_no_match={skipped_far} skipped_no_timestamp={skipped_no_ts} "
               f"errors={errors} dawarich_points={len(points)} took={dur:.0f}s")
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    with open(LOG_FILE, "a") as f:
        f.write(summary + "\n")
    print(summary)

    if updated and not args.dry_run and not args.no_push:
        ok = push_whatsapp(f"📍 Photo geo backfill: {updated} foto geotaggate "
                           f"dalla timeline Dawarich ({skipped_far} senza match)")
        print(f"WhatsApp push: {'delivered' if ok else 'FAILED'}")

    return 0 if errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
