#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Daily report of memory supersessions, ALL paths, with an alarm (SPEC §256).

`full-consolidation.py` has its own cap (FULL_MAX_SUPERSEDED, §244) but the biggest peak ever seen (1,492 rows on one
day) came from the write path `mem0-ingest -> POST /v1/memories/ with a fact_key -> _supersede_by_fact_key`, which no
cap covers. This job only COUNTS: it asks `GET /v1/memories/supersession-report` (rows grouped by `superseded_at`,
person, with/without `fact_key`; never text), prints a table and exits 1 when a day in the window exceeds
SUPERSESSION_DAILY_ALARM (default 400, `--threshold` overrides), after a host notification.

READ-ONLY. It writes nothing, not even a journal entry. A first big ingest of a new person trips it once, by design.

    python3 memory-supersession-report.py [--days 7] [--threshold 400] [--user alice]

Cron (proposal, after the nightly consolidation): `ntfy-run memory_supersession_report python3 scripts/memory-supersession-report.py`.
"""
import argparse, json, os, subprocess, sys, urllib.request

MEM0_API = os.getenv("MEM0_API", "http://localhost:8050")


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


def api_get(path: str) -> dict:
    req = urllib.request.Request(f"{MEM0_API}{path}")
    if _token():
        req.add_header("Authorization", f"Bearer {_token()}")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=int(os.getenv("SUPERSESSION_REPORT_DAYS", "7")))
    ap.add_argument("--threshold", type=int, default=int(os.getenv("SUPERSESSION_DAILY_ALARM", "400")))
    ap.add_argument("--user", default="")
    a = ap.parse_args(argv)
    q = f"?days={a.days}&threshold={a.threshold}" + (f"&user_id={a.user}" if a.user else "")
    rep = api_get("/v1/memories/supersession-report" + q)
    print(f"supersessions since {rep['since']} (all paths): {rep['total']} rows")
    for d in rep["daily"]:
        who = ", ".join(f"{u}={n}" for u, n in sorted(d["by_user"].items()))
        print(f"  {d['date']}: {d['total']:5d}  with fact_key {d['with_fact_key']:5d}  outdated by person "
              f"{d['outdated_by_person']:3d}  [{who}]")
    al = rep["alarm"]
    if al["tripped"]:
        msg = (f"supersessions above {al['threshold']}/day on {', '.join(al['days_over'])} "
               "(a first big ingest of a new person does this once: look at it, do not assume a fault)")
        print("ALARM: " + msg)
        subprocess.run(["/usr/local/emhttp/webGui/scripts/notify",
                        "-s", "ERI — many memories superseded in one day", "-d", msg, "-i", "warning"], check=False)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
