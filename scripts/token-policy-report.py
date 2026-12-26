#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Dry run of TOKEN_POLICY_STRICT: lists the tokens it would refuse, by NAME and last use. Changes nothing.

    BRAIN_REST_TOKEN=... python3 scripts/token-policy-report.py [--url http://eri-brain-api:8050] [--json]

Reads GET /v1/mcp-tokens/policy-report with the service credential. Prints names, scopes, owners and dates; never a token,
a hash or a prefix. Exit status 0 always (it is a report); 2 when the service cannot be reached.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default=os.environ.get("ERI_BRAIN_API_URL", "http://eri-brain-api:8050"))
    ap.add_argument("--json", action="store_true", help="print the raw report")
    a = ap.parse_args(argv)
    token = os.environ.get("BRAIN_REST_TOKEN", "")
    req = urllib.request.Request(a.url.rstrip("/") + "/v1/mcp-tokens/policy-report",
                                 headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            rep = json.load(r)
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"cannot read the report: {type(e).__name__}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(rep, indent=2))
        return 0
    print(f"TOKEN_POLICY_STRICT is {'ON' if rep.get('strict') else 'off'}; idle default {rep.get('idle_days_default')} days; "
          f"{rep.get('count', 0)} token(s) flagged, {len(rep.get('would_be_refused', []))} would be refused:")
    for t in rep.get("tokens", []):
        mark = "REFUSED" if t["name"] in rep.get("would_be_refused", []) else "       "
        print(f"  {mark} {t['name']:<32} scope={t['user_scope']:<16} owner={t['created_by'] or '-':<10} "
              f"last_used={t['last_used_at'] or 'never'}  [{', '.join(t['problems'])}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
