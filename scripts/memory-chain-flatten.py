#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Flatten chains of memory supersession: DRY-RUN unless --apply (SPEC §256).

A superseded memory points (`superseded_by`) at the memory that replaced it, and that one may itself have been replaced
later: about 38% of the superseded rows are the head of such a chain (max depth 18). Nothing reads the pointer, so this
is tidiness, not a fix; do it only when the owner asked.

What it does, through `POST /v1/memories/flatten-chains` (the logic and the safety live there): re-points
`superseded_by` at the LIVE terminal and keeps the previous pointer in `superseded_via` (written once), so the chain is
still reconstructible and the history endpoint still shows the immediate successor. Nothing is deleted, no text or
embedding changes. A link to a missing row, to another person's row, a cycle, a chain longer than 40 hops or an archived
terminal is reported and NEVER re-pointed. A second run finds nothing to do.

    python3 memory-chain-flatten.py --user alice              # report (counts only), writes nothing
    python3 memory-chain-flatten.py --user alice --apply      # writes, at most --max-apply rows per call (default 500)

Exit code 0 always when the API answers: the report is information, not an alarm.
"""
import argparse, json, os, sys, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packages"))
from brain_core import compat_env  # noqa: E402

ERI_BRAIN_API_URL = compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://localhost:8050")  # compat:old-name


def _token() -> str:
    t = os.getenv("BRAIN_REST_TOKEN", "")
    if t:
        return t
    try:
        for line in open(os.environ.get("BRAIN_ENV_FILE", "/etc/second-brain/cron-tokens.env")):
            if line.startswith("BRAIN_REST_TOKEN="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def api_post(path: str) -> dict:
    req = urllib.request.Request(f"{ERI_BRAIN_API_URL}{path}", method="POST", data=b"",
                                 headers={"Content-Type": "application/json"})
    if _token():
        req.add_header("Authorization", f"Bearer {_token()}")
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True, help="one person per run: the scopes are never mixed")
    ap.add_argument("--apply", action="store_true", help="write (default: dry-run)")
    ap.add_argument("--max-apply", type=int, default=500)
    a = ap.parse_args(argv)
    dry = not a.apply
    r = api_post(f"/v1/memories/flatten-chains?user_id={a.user}&dry_run={'true' if dry else 'false'}&max_apply={a.max_apply}")
    print(("DRY RUN" if dry else "APPLIED") + f" for {r['user_id']}")
    print(f"  superseded with a live successor already: {r['superseded_direct']}")
    print(f"  chained (would be / were re-pointed):     {r['chained']}  max hops {r['max_hops']}  by hops {r['hops']}")
    print(f"  left alone: {r['skipped']}")
    if not dry:
        print(f"  applied {r['applied']}, remaining {r['remaining']}")
    else:
        print("  nothing written; add --apply after the owner has read this")
    return 0


if __name__ == "__main__":
    sys.exit(main())
