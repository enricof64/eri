#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""RAM per container and per process, from the host, read only (no docker exec).

Usage: python3 ram_probe.py [container ...] [--json out.json]
Default containers: the ERI first-party services running here.
Per container (cgroup v2 memory.stat + memory.swap.current): anon, file, shmem, kernel, swap,
footprint = anon + swap (the "impronta" of eri-rust-migration-plan.md).
Per process (/proc/<pid>/status): RssAnon, RssFile, RssShmem, VmSwap, and a short command name.
"""
import json, os, subprocess, sys

DEFAULT = ["brain-assist", "eri-brain-api", "eri-rag-api", "eri-mcp", "eri-mcp-coding", "eri-brain-ingest",
           "eri-brain-dashboard", "code-runner", "code-egress", "code-hostd", "code-docker-proxy",
           "eri-attachments-attachment-gate-1", "eri-attachments-attachment-docker-proxy-1", "browser-egress",
           "browser-agent", "finance-agent", "chef-agent", "health-agent", "noop-bridge", "vdirsyncer", "wa-bridge",
           "codegraph", "litellm", "postgresql16-mem0"]
MiB = 1024 * 1024


def cg_stat(cid):
    base = f"/sys/fs/cgroup/docker/{cid}"
    st = {}
    for line in open(f"{base}/memory.stat"):
        k, v = line.split(); st[k] = int(v)
    swap = int(open(f"{base}/memory.swap.current").read())
    pids = [int(p) for p in open(f"{base}/cgroup.procs").read().split()]
    return st, swap, pids


def proc(pid):
    d = {}
    try:
        for line in open(f"/proc/{pid}/status"):
            if line.startswith(("RssAnon", "RssFile", "RssShmem", "VmSwap", "Name")):
                k, v = line.split(":", 1); d[k] = v.strip()
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return None
    kb = lambda k: int(d.get(k, "0 kB").split()[0]) // 1024
    return {"pid": pid, "name": d.get("Name"), "cmd": cmd[:90], "anon": kb("RssAnon"), "file": kb("RssFile"),
            "shmem": kb("RssShmem"), "swap": kb("VmSwap")}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    jout = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
    if jout in args:
        args.remove(jout)
    names = args or DEFAULT
    out = {}
    for n in names:
        try:
            cid = subprocess.check_output(["docker", "inspect", "-f", "{{.Id}}", n], stderr=subprocess.DEVNULL).decode().strip()
            st, swap, pids = cg_stat(cid)
        except Exception:  # noqa: BLE001
            continue
        procs = [p for p in (proc(x) for x in pids) if p]
        out[n] = {"anon": st["anon"] // MiB, "file": st["file"] // MiB, "shmem": st.get("shmem", 0) // MiB,
                  "kernel": st.get("kernel", 0) // MiB, "swap": swap // MiB, "footprint": (st["anon"] + swap) // MiB,
                  "procs": procs}
    print(f"{'container':44s} {'anon':>6s} {'swap':>6s} {'foot':>6s} {'file':>6s} {'shm':>5s}  procs")
    for n, d in out.items():
        print(f"{n:44s} {d['anon']:6d} {d['swap']:6d} {d['footprint']:6d} {d['file']:6d} {d['shmem']:5d}  {len(d['procs'])}")
        for p in sorted(d["procs"], key=lambda p: -(p["anon"] + p["swap"])):
            if p["anon"] + p["swap"] >= 2:
                print(f"    pid {p['pid']:>8d} anon {p['anon']:5d} swap {p['swap']:5d} file {p['file']:5d}  {p['cmd'][:70]}")
    if jout:
        json.dump(out, open(jout, "w"), indent=1)


if __name__ == "__main__":
    main()
