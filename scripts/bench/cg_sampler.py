#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Sample anon / file / memory.current of containers matching a name prefix, every 0.5 s, for N seconds.
  python3 cg_sampler.py eribench- 180 > out.json
Reports, per container, the PEAK of anon (the RAM that cannot be reclaimed) separately from the peak of
memory.current (which includes page cache: images, .so files, data files, reclaimable under pressure).
"""
import json, subprocess, sys, time

prefix, secs = sys.argv[1], float(sys.argv[2])
peak = {}
end = time.time() + secs
while time.time() < end:
    try:
        rows = subprocess.check_output(["docker", "ps", "--filter", f"name={prefix}", "--format", "{{.Names}} {{.ID}}"],
                                       stderr=subprocess.DEVNULL).decode().split("\n")
    except Exception:  # noqa: BLE001
        rows = []
    for r in filter(None, rows):
        name, short = r.split()
        try:
            cid = subprocess.check_output(["docker", "inspect", "-f", "{{.Id}}", short], stderr=subprocess.DEVNULL).decode().strip()
            base = f"/sys/fs/cgroup/docker/{cid}"
            st = dict(l.split() for l in open(f"{base}/memory.stat"))
            cur = int(open(f"{base}/memory.current").read())
        except Exception:  # noqa: BLE001
            continue
        p = peak.setdefault(name, {"anon_peak_mib": 0, "file_at_anon_peak_mib": 0, "current_peak_mib": 0, "samples": 0})
        a = int(st["anon"]) // 2**20
        if a > p["anon_peak_mib"]:
            p["anon_peak_mib"], p["file_at_anon_peak_mib"] = a, int(st["file"]) // 2**20
        p["current_peak_mib"] = max(p["current_peak_mib"], cur // 2**20)
        p["samples"] += 1
    time.sleep(0.5)
print(json.dumps(peak, indent=1))
