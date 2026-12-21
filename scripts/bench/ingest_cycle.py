#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Duration of the nightly ingest cycle, read from the log of eri-brain-ingest (READ ONLY: `docker logs`).

  python3 ingest_cycle.py [--container eri-brain-ingest] [--since 48h] [--json out.json]

The cycle logs `=== Ingest avviato <iso> ===` and, at the end, either `=== Ingest completato ===` (INFO) or
`=== Ingest completato con sorgenti fallite: a, b ===` (ERROR). The duration is end minus start of the LAST cycle that
has both lines. A cycle with failed sources is NOT comparable with a clean one: `ok` and `failed_sources` say which it was.
Like `turns` and `caddy`, this reads what already happened: two rounds of run_all.sh read the SAME cycle (it is one
measurement, not two). It measures last night's cycle only if the bench starts after the 01:00 cycle has finished.
Output keys: duration_total (seconds, matches compare.py's KEEP), ok, failed_sources, started, ended, cycles_seen.
"""
import argparse, datetime, json, re, subprocess, sys

TS = r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3})"
START = re.compile(TS + r" \w+ === Ingest avviato")
END = re.compile(TS + r" (\w+) === Ingest completato(?: con sorgenti fallite: (.*?))? ===")


def ts(d, ms):
    return datetime.datetime.strptime(d, "%Y-%m-%d %H:%M:%S") + datetime.timedelta(milliseconds=int(ms))


def parse(lines):
    cycles, start = [], None
    for ln in lines:
        m = START.search(ln)
        if m:
            start = ts(*m.groups()); continue
        m = END.search(ln)
        if m and start is not None:
            end = ts(m.group(1), m.group(2)); failed = [x.strip() for x in (m.group(4) or "").split(",") if x.strip()]
            cycles.append({"started": start.isoformat(), "ended": end.isoformat(), "duration_total": round((end - start).total_seconds(), 1),
                           "ok": not failed, "failed_sources": failed})
            start = None
    return cycles


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--container", default="eri-brain-ingest")
    ap.add_argument("--since", default="48h")
    ap.add_argument("--json")
    ap.add_argument("--file", help="read a saved log instead of docker logs (tests)")
    a = ap.parse_args()
    if a.file:
        text = open(a.file, encoding="utf-8", errors="replace").read()
    else:
        r = subprocess.run(["docker", "logs", "--since", a.since, a.container], capture_output=True, text=True)
        text = r.stdout + r.stderr
    cycles = parse(text.splitlines())
    out = dict(cycles[-1]) if cycles else {"error": "no complete ingest cycle in the log window"}
    out["cycles_seen"] = len(cycles)
    s = json.dumps(out, indent=1)
    print(s)
    if a.json:
        open(a.json, "w").write(s + "\n")
    return 0 if cycles else 1


if __name__ == "__main__":
    sys.exit(main())
