#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""What the fact_key POLICY rules (SPEC §287) would have left alive, and a soft restore: DRY-RUN unless --apply.

Through `POST /v1/memories/fact-key-restore` (the logic and the safety live there). Counts only, per person, per bucket,
per class and per day: no memory text is returned or printed, and keys outside the ingest prompt vocabulary show as
`other_<hash>`. Apply removes only the `superseded` tag from `restore_candidate` rows (compare-and-set on the pointer);
`superseded_by` / `superseded_at` stay as the trail and `restored_at` / `restored_from` are added. The owner decides.

    python3 memory-factkey-restore.py --user alice                   # report, writes nothing
    python3 memory-factkey-restore.py --user alice --since 2026-10-25 --until 2026-10-25
    python3 memory-factkey-restore.py --user alice --apply --max-apply 200
"""
import argparse, json, os, sys, urllib.parse, urllib.request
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
    req = urllib.request.Request(f"{ERI_BRAIN_API_URL}{path}", method="POST", data=b"", headers={"Content-Type": "application/json"})
    if _token():
        req.add_header("Authorization", f"Bearer {_token()}")
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True, help="one person per run: the scopes are never mixed")
    ap.add_argument("--apply", action="store_true", help="write (default: dry-run)")
    ap.add_argument("--max-apply", type=int, default=200)
    ap.add_argument("--since", default="")
    ap.add_argument("--until", default="")
    a = ap.parse_args(argv)
    q = urllib.parse.urlencode({"user_id": a.user, "dry_run": "false" if a.apply else "true", "max_apply": a.max_apply,
                                "since": a.since, "until": a.until})
    r = api_post("/v1/memories/fact-key-restore?" + q)
    print(("APPLIED" if a.apply else "DRY RUN") + f" for {r['user_id']} (rule mode in the server: {r['mode']})")
    print(f"  superseded rows carrying a fact_key: {r['superseded_with_key']}")
    for b, n in r["by_bucket"].items():
        print(f"    {b:26s} {n}")
    print("  by policy and bucket (what the registry says each row is):")
    for pol, per in r.get("by_policy_and_bucket", {}).items():
        print(f"    {pol}: " + ", ".join(f"{b}={n}" for b, n in per.items()))
    print("  by bucket and class:")
    for b, per in r["by_bucket_and_class"].items():
        print(f"    {b}: " + ", ".join(f"{c}={n}" for c, n in sorted(per.items(), key=lambda x: -x[1])[:25]))
    print("  restore candidates by day: " + (", ".join(f"{d}={n}" for d, n in r["restore_candidates_by_day"].items()) or "none"))
    print(f"  restore candidates whose survivor is itself superseded: {r['restore_candidates_chained']}")
    if a.apply:
        print(f"  applied {r['applied']}, remaining {r['remaining']}")
    else:
        print("  nothing written; add --apply only after the owner has read this")
    return 0


if __name__ == "__main__":
    sys.exit(main())
