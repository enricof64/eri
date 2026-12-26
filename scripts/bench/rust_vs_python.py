#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Rust against Python on the same invented inputs, with a markdown report.

Compares the two Rust finance services that have a Python original with the Python they port, on the
cases of `shared/finance-match-golden/cases.jsonl` and `shared/finance-engine-golden/cases.json`:

    match   `eri-finance-match serve`  against `finance_agent.plan.transfers` / `plan.subscriptions`
    engine  `eri-finance-engine serve` against `finance_agent.scenari` (pac, fire) and `market.analytics.monte_carlo`

Everything is invented (the golden files are). Nothing touches a live service, a database or the network:
the Rust side runs as a throw-away process on a loopback port that THIS script starts and stops.

    # build the two binaries once (see docs/dev/rust.md, "Night benchmark")
    python3 scripts/bench/rust_vs_python.py --match-bin PATH --engine-bin PATH --out report.md [--json raw.json]
    python3 scripts/bench/rust_vs_python.py --python-only --rounds 1      # no binary needed (also what the test runs)

What the numbers mean (they are printed in the report too):

* Python is timed IN PROCESS: no JSON, no socket. Rust is timed as a loopback HTTP round trip with a persistent
  connection: request build, JSON in and out included. The comparison is therefore what a Python caller would
  gain or lose by switching, not a pure language race. Real calls from the finance agent would add the same
  JSON cost on the Python side.
* A pass runs every case once, in a fixed order. `--rounds N` repeats the pass; the report gives the median
  pass and the spread (max-min over median). A ratio whose spread is above `--noise` is marked `noise`.
* The server is shared: the script refuses to measure above `--max-load` (1 minute load average) unless
  `--force`, and records the load before and after. Run it under `nice`, in a quiet window, one thing at a time.
* The Monte Carlo of the two sides does not use the same random stream: it compares speed, not numbers (the
  numbers are held to each other by the golden tests, within stated tolerances).
* Memory: the Rust server's VmRSS / VmHWM (from /proc) after the run, and the Python interpreter's RSS delta
  after importing the reference modules. They are not the same quantity as a production container; see the
  RAM step of run_all.sh for that.
"""
from __future__ import annotations

import argparse
import http.client
import importlib.util
import json
import os
import platform
import signal
import socket
import statistics
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MATCH_GOLDEN = REPO / "shared" / "finance-match-golden" / "cases.jsonl"
ENGINE_GOLDEN = REPO / "shared" / "finance-engine-golden" / "cases.json"
FA_ROOT = REPO / "integrations" / "portfolio-tracker" / "server"


# ---------------------------------------------------------------- small helpers


def rss_kib(pid: int | str = "self", field: str = "VmRSS") -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith(field + ":"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


def load1() -> float:
    try:
        return float(Path("/proc/loadavg").read_text().split()[0])
    except OSError:
        return 0.0


def quantile(xs: list[float], q: float) -> float:
    s = sorted(xs)
    if not s:
        return float("nan")
    i = (len(s) - 1) * q
    lo, hi = int(i), min(int(i) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (i - lo)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fmt_ms(x: float) -> str:
    if x != x:
        return "n/a"
    return f"{x:.3f}" if x < 10 else f"{x:.1f}" if x < 1000 else f"{x:,.0f}"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- the Rust side (a throw-away loopback process)


class RustServer:
    def __init__(self, binary: str, args: list[str], env: dict[str, str], port: int, health: str):
        self.port = port
        self.proc = subprocess.Popen(
            [binary, *args], env={**os.environ, **env}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        deadline = time.time() + 20
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"{binary} exited early (code {self.proc.returncode})")
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                c.request("GET", health)
                if c.getresponse().status == 200:
                    c.close()
                    break
            except OSError:
                time.sleep(0.1)
        else:
            self.stop()
            raise RuntimeError(f"{binary} did not answer {health} in 20 s")
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        data = json.dumps(body).encode()
        self.conn.request("POST", path, data, {"Content-Type": "application/json"})
        r = self.conn.getresponse()
        return r.status, json.loads(r.read())

    def floor_ms(self, health: str, n: int = 300) -> float:
        """Median loopback round trip of a trivial GET: what any call pays before the service does any work."""
        xs = []
        for _ in range(n):
            t0 = time.perf_counter()
            self.conn.request("GET", health)
            self.conn.getresponse().read()
            xs.append((time.perf_counter() - t0) * 1000)
        return statistics.median(xs)

    def memory(self) -> dict[str, int | None]:
        return {"vm_rss_kib": rss_kib(self.proc.pid), "vm_hwm_kib": rss_kib(self.proc.pid, "VmHWM")}

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


# ---------------------------------------------------------------- workloads
# A workload is a list of (label, python_callable, rust_callable | None). Each callable runs ONE case.


def match_workloads(py, srv: RustServer | None):
    cases = [json.loads(line) for line in MATCH_GOLDEN.read_text().splitlines() if line.strip()]
    PlanTx, PlanAccount, T, S = py["PlanTx"], py["PlanAccount"], py["T"], py["S"]
    out = {}

    transfers = [c for c in cases if c["kind"] == "transfers"]
    subs = [c for c in cases if c["kind"] == "subs"]

    def txs_of(c):
        return [
            PlanTx(id=t["id"], day=date.fromisoformat(t["date"]), cents=t["cents"], account=t["account"], desc=t["desc"], tipo=t.get("tipo", ""))
            for t in c["txs"]
        ]

    def py_transfer(c):
        accounts = {a["id"]: PlanAccount(a["id"], a["name"], a["kind"], a["mask"], is_card=a.get("is_card", False)) for a in c["accounts"]}
        pairs = T.candidate_pairs(txs_of(c), accounts, date.fromisoformat(c["today"]))
        return len(T.resolve(pairs, auto_on=c["auto_on"]).auto)

    def rs_transfer(c):
        st, r = srv.post("/v1/match", {"v": 1, "op": "reconcile", "accounts": c["accounts"], "txs": c["txs"],
                                       "params": {"auto": c["auto_on"], "today": c["today"], "max_component": 12}})
        if st != 200:
            raise RuntimeError(f"reconcile answered {st}")
        return len(r["result"]["auto"])

    def py_subs(c):
        today = date.fromisoformat(c["today"])
        streams = S.detect(txs_of(c), today)
        S.events(streams, today)
        return len(streams)

    def rs_subs(c):
        st, r = srv.post("/v1/match", {"v": 1, "op": "subscriptions", "today": c["today"], "txs": c["txs"]})
        if st != 200:
            raise RuntimeError(f"subscriptions answered {st}")
        return len(r["result"]["streams"])

    out["match: transfers (reconcile)"] = ([(c, py_transfer, rs_transfer) for c in transfers], f"{len(transfers)} golden cases")
    out["match: subscriptions"] = ([(c, py_subs, rs_subs) for c in subs], f"{len(subs)} golden cases")
    return out


def engine_workloads(py, srv: RustServer | None):
    g = json.loads(ENGINE_GOLDEN.read_text())
    scenari, analytics = py["scenari"], py["analytics"]
    out = {}

    def run(op, params):
        st, r = srv.post("/v1/run", {"schema": "eri.finance.engine/1", "op": op, "params": params})
        if st != 200 or not r.get("ok"):
            raise RuntimeError(f"{op} answered {st} {r.get('error')}")
        return r["result"]

    def mc_params(i, paths, seed):
        return {"seed": seed, "paths": paths, "horizon_months": i["years"] * 12, "initial": i["initial"], "inflation": i["inflation"],
                "target": i["goal"], "assets": [{"name": "x", "expected_return": i["mu"], "volatility": i["sigma"], "cost": i["cost"]}],
                "contributions": {"monthly": i["monthly"], "growth_per_year": i["contribution_growth"], "timing": "start"}}

    out["engine: pac (projection)"] = ([
        (c["in"],
         lambda i: len(scenari.pac(i["capital"], i["monthly"], i["years"], i["rate"], i["cost"], i["inflation"], i["growth"])),
         lambda i: len(run("projection", {"horizon_months": i["years"] * 12, "initial": i["capital"], "inflation": i["inflation"],
                                          "assets": [{"name": "x", "expected_return": i["rate"], "volatility": 0.0, "cost": i["cost"]}],
                                          "contributions": {"monthly": i["monthly"], "growth_per_year": i["growth"], "timing": "end"}})["years"]))
        for c in g["pac"]], f"{len(g['pac'])} golden cases")
    out["engine: fire (deterministic)"] = ([
        (c["in"],
         lambda i: scenari.fire(i["portfolio"], i["savings"], i["spend"], i["real_return"], i["rate"])["anni"],
         lambda i: run("fire", {"portfolio": i["portfolio"], "annual_savings": i["savings"], "annual_spend": i["spend"],
                                "real_return": i["real_return"], "withdrawal_rate": i["rate"]})["deterministic"]["years"])
        for c in g["fire"]], f"{len(g['fire'])} golden cases")
    out["engine: Monte Carlo, 200 paths, no volatility"] = ([
        (c["in"],
         lambda i: analytics.monte_carlo(paths=200, seed=1, **i)["probability"],
         lambda i: run("forecast", mc_params(i, 200, 1))["target"]["probability_at_end"])
        for c in g["mc_zero_vol"]], f"{len(g['mc_zero_vol'])} golden cases")
    out["engine: Monte Carlo, 20000 paths, volatility"] = ([
        (c["in"],
         lambda i: analytics.monte_carlo(paths=20000, seed=7, **i)["probability"],
         lambda i: run("forecast", mc_params(i, 20000, 11))["target"]["probability_at_end"])
        for c in g["mc_stat"]], f"{len(g['mc_stat'])} golden cases")
    return out


# ---------------------------------------------------------------- measuring


def one_pass(items, which: int) -> tuple[float, list[float]]:
    """Run every case once with the python (1) or rust (2) callable; return (total ms, per-case ms)."""
    per = []
    for item in items:
        arg, fn = item[0], item[which]
        t0 = time.perf_counter()
        fn(arg)
        per.append((time.perf_counter() - t0) * 1000)
    return sum(per), per


def measure(name, items, rounds: int, with_rust: bool, noise: float, floor: float = 0.0) -> dict:
    # warm-up: one pass of each side, not counted (imports, JIT-free but page cache, connection setup)
    one_pass(items, 1)
    if with_rust:
        one_pass(items, 2)
    res = {"name": name, "cases": len(items)}
    for side, which in (("python", 1), ("rust", 2)):
        if side == "rust" and not with_rust:
            continue
        totals, allcases = [], []
        for _ in range(rounds):
            total, per = one_pass(items, which)
            totals.append(total)
            allcases.extend(per)
        med = statistics.median(totals)
        res[side] = {
            "pass_ms_median": med,
            "pass_ms_spread": (max(totals) - min(totals)) / med if med else 0.0,
            "case_ms_p50": quantile(allcases, 0.5),
            "case_ms_p95": quantile(allcases, 0.95),
        }
    if "rust" in res:
        res["ratio"] = res["python"]["pass_ms_median"] / res["rust"]["pass_ms_median"] if res["rust"]["pass_ms_median"] else float("nan")
        spread = max(res["python"]["pass_ms_spread"], res["rust"]["pass_ms_spread"])
        res["noise"] = rounds < 2 or spread > noise
        # compute only: the round trip minus the transport floor of that server, per case. Below 10% of the pass it is
        # inside the resolution of the floor itself, so it is not reported.
        net = res["rust"]["pass_ms_median"] - floor * len(items)
        res["floor_ms"] = floor
        res["ratio_net"] = res["python"]["pass_ms_median"] / net if net > 0.1 * res["rust"]["pass_ms_median"] else None
    return res


def render(meta: dict, results: list[dict]) -> str:
    L = ["# Rust against Python: invented-data benchmark", ""]
    L += [f"- Run: {meta['when']} on `{meta['host']}`, python {meta['python']}",
          f"- Commit: `{meta['commit']}`; rounds per workload: {meta['rounds']}",
          f"- Load average (1 min) before / after: {meta['load_before']:.2f} / {meta['load_after']:.2f}",
          f"- Rust binaries: {meta['rust']}", ""]
    L += ["All inputs are the invented cases of `shared/*-golden/`. Python is timed in process; Rust as a loopback HTTP round trip "
          "(JSON included). Speed-up = Python median pass / Rust median pass. `noise` means the spread of the passes was above "
          f"{meta['noise']:.0%} or there was a single round: do not quote that ratio.", ""]
    L += ["| Workload | Cases | Python pass ms | Rust pass ms | Speed-up (round trip) | Speed-up (compute only) | Python case p50 / p95 ms | Rust case p50 / p95 ms | Spread py / rs |",
          "|---|---:|---:|---:|---:|---:|---|---|---|"]
    for r in results:
        py, rs = r["python"], r.get("rust")
        if rs:
            sp = f"{r['ratio']:.1f}x" + (" (noise)" if r["noise"] else "")
            net = f"{r['ratio_net']:.1f}x" if r.get("ratio_net") else "below floor"
            L.append(f"| {r['name']} | {r['cases']} | {fmt_ms(py['pass_ms_median'])} | {fmt_ms(rs['pass_ms_median'])} | {sp} | {net} | "
                     f"{fmt_ms(py['case_ms_p50'])} / {fmt_ms(py['case_ms_p95'])} | {fmt_ms(rs['case_ms_p50'])} / {fmt_ms(rs['case_ms_p95'])} | "
                     f"{py['pass_ms_spread']:.0%} / {rs['pass_ms_spread']:.0%} |")
        else:
            L.append(f"| {r['name']} | {r['cases']} | {fmt_ms(py['pass_ms_median'])} | not run | n/a | n/a | "
                     f"{fmt_ms(py['case_ms_p50'])} / {fmt_ms(py['case_ms_p95'])} | n/a | {py['pass_ms_spread']:.0%} / n/a |")
    if meta.get("floors"):
        L += ["", "Transport floor (median loopback `GET /health`, persistent connection): "
              + ", ".join(f"{n} {v:.3f} ms" for n, v in meta["floors"].items())
              + ". \"Compute only\" subtracts one floor per case from the Rust pass; when little is left it says `below floor` (the work is smaller than the measurement).", ""]
    L += ["", "## Memory", ""]
    L.append(f"- Python: RSS {meta['py_rss_before_kib'] / 1024:.0f} MiB before importing the reference modules, "
             f"{meta['py_rss_after_kib'] / 1024:.0f} MiB after the run (the interpreter, the modules and the cases of THIS script).")
    for name, m in meta["rust_memory"].items():
        L.append(f"- {name}: VmRSS {m['vm_rss_kib'] / 1024:.1f} MiB, peak VmHWM {m['vm_hwm_kib'] / 1024:.1f} MiB after the run." if m["vm_rss_kib"] else f"- {name}: not measured.")
    L += ["", "## Reading it honestly", "",
          "- A small case set: the golden cases are tiny. A speed-up here says the arithmetic is faster, not that a request to the "
          "finance agent is: the agent spends its time on the database and the model (see the measured baseline in `docs/dev/rust.md`, Measured baseline).",
          "- Monte Carlo uses different random streams on the two sides: speed only. Parity is the job of `cargo test -p eri-finance-engine --test golden`.",
          "- Run once at night, twice, and compare with the previous report: a result is only a result if both rounds agree.", ""]
    return "\n".join(L)


# ---------------------------------------------------------------- main


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--match-bin", help="path of the eri-finance-match binary")
    ap.add_argument("--engine-bin", help="path of the eri-finance-engine binary")
    ap.add_argument("--python-only", action="store_true", help="measure the Python side only (no binary needed)")
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--noise", type=float, default=0.15, help="spread above which a ratio is marked noise (default 15%%)")
    ap.add_argument("--max-load", type=float, default=2.0, help="refuse to start above this 1-minute load average")
    ap.add_argument("--force", action="store_true", help="measure even when the host is busy (the report says so)")
    ap.add_argument("--quick", action="store_true", help="skip the 20000-path Monte Carlo (the test uses it)")
    ap.add_argument("--out", help="write the markdown report here (default: stdout)")
    ap.add_argument("--json", dest="json_out", help="write the raw numbers here")
    a = ap.parse_args(argv)

    if not a.python_only and not (a.match_bin and a.engine_bin):
        ap.error("give --match-bin and --engine-bin, or --python-only")
    if load1() > a.max_load and not a.force and not a.python_only:
        print(f"load average {load1():.2f} is above --max-load {a.max_load}: not measuring (use --force to override)", file=sys.stderr)
        return 3

    rss0 = rss_kib() or 0
    sys.path.insert(0, str(FA_ROOT))
    from finance_agent.plan import subscriptions as S, transfers as T  # noqa: E402
    from finance_agent.plan.types import PlanAccount, PlanTx  # noqa: E402

    py = {"S": S, "T": T, "PlanAccount": PlanAccount, "PlanTx": PlanTx,
          "scenari": load_module("rb_scenari", FA_ROOT / "finance_agent" / "scenari.py"),
          "analytics": load_module("rb_analytics", FA_ROOT / "finance_agent" / "market" / "analytics.py")}

    servers: dict[str, RustServer] = {}
    try:
        load_before = load1()
        if not a.python_only:
            p = free_port()
            servers["eri-finance-match"] = RustServer(a.match_bin, ["serve"], {"ERI_FINANCE_MATCH_LISTEN": f"127.0.0.1:{p}", "ERI_LOG_LEVEL": "error"}, p, "/health")
            p = free_port()
            servers["eri-finance-engine"] = RustServer(a.engine_bin, ["serve"], {"FINANCE_ENGINE_LISTEN": f"127.0.0.1:{p}", "ERI_LOG_LEVEL": "error"}, p, "/health")
        floors = {n: srv.floor_ms("/health") for n, srv in servers.items()}
        results = []
        for build, srv_name in ((match_workloads, "eri-finance-match"), (engine_workloads, "eri-finance-engine")):
            srv = servers.get(srv_name)
            for name, (items, _desc) in build(py, srv).items():
                if a.quick and "20000" in name:
                    continue
                items = [(arg, pf, rf) for arg, pf, rf in items]
                results.append(measure(name, items, a.rounds, srv is not None, a.noise, floors.get(srv_name, 0.0)))
        meta = {
            "when": time.strftime("%Y-%m-%d %H:%M"), "host": platform.node(), "python": platform.python_version(),
            "commit": subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "unknown",
            "rounds": a.rounds, "noise": a.noise, "load_before": load_before, "load_after": load1(),
            "rust": "not run (--python-only)" if a.python_only else f"`{Path(a.match_bin).name}`, `{Path(a.engine_bin).name}` (loopback, started by this script)",
            "py_rss_before_kib": rss0, "py_rss_after_kib": rss_kib() or 0,
            "rust_memory": {n: s.memory() for n, s in servers.items()}, "floors": floors,
        }
        report = render(meta, results)
        if a.out:
            Path(a.out).write_text(report)
        else:
            print(report)
        if a.json_out:
            Path(a.json_out).write_text(json.dumps({"meta": meta, "results": results}, indent=1))
    finally:
        for s in servers.values():
            s.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
