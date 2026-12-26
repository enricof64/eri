#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Floor of the Python web stack ERI uses: an EMPTY FastAPI route under uvicorn, same image, same Python.

  docker run --rm --network none --cpus 2 -v $PWD:/bench:ro --entrypoint python <brain-assist image> /bench/framework_floor.py
Starts uvicorn (httptools/uvloop if installed, as ERI does) in a subprocess on 127.0.0.1, then 2000 sequential
keep-alive GETs of /x (returns {}) and of /big (returns a ~30 KB JSON list, like /v1/agents). The difference between
these numbers and an ERI route = ERI's own middleware, auth, logic and I/O. A Rust (axum/hyper) server answers the
same /x: measured in the same run (key `axum`) with eri-bench-floor, driven by the SAME Python client. At
~0.05 ms the Python client (http.client) is most of that number: read axum as an upper bound, not as axum's own cost.
"""
import http.client, json, os, subprocess, sys, time

APP = '''
from fastapi import FastAPI
app = FastAPI()
BIG = [{"id": i, "name": f"agent {i}", "desc": "x" * 200, "tags": ["a", "b"]} for i in range(120)]
@app.get("/x")
def x(): return {}
@app.get("/xa")
async def xa(): return {}
@app.get("/big")
async def big(): return BIG
'''


def pct(xs, p):
    xs = sorted(xs); k = (len(xs) - 1) * p / 100; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)


def wait_up(port, path):
    for _ in range(100):
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5); c.request("GET", path); c.getresponse().read(); return c
        except OSError:
            time.sleep(0.1)
    raise SystemExit(f"nothing answers on 127.0.0.1:{port}")


def measure(c):
    """The same client loop for both stacks: 2000 sequential keep-alive GETs per path, first 200 dropped."""
    out = {}
    for path in ("/x", "/xa", "/big"):
        ms = []
        for i in range(2000):
            t = time.perf_counter(); c.request("GET", path); r = c.getresponse(); b = r.read(); ms.append((time.perf_counter() - t) * 1000)
        out[path] = {"p50": pct(ms[200:], 50), "p95": pct(ms[200:], 95), "p99": pct(ms[200:], 99), "bytes": len(b)}
    return out


def main():
    open("/tmp/floorapp.py", "w").write(APP)
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "floorapp:app", "--app-dir", "/tmp", "--port", "8765",
                          "--log-level", "warning", "--no-access-log"])
    out = measure(wait_up(8765, "/xa"))
    p.terminate(); p.wait()
    # Same host, same client, one after the other (never both at once): the axum floor (eri-bench-floor, see axum-floor/).
    binp = os.environ.get("FLOOR_AXUM_BIN", "/floor/eri-bench-floor")
    if os.path.exists(binp):
        a = subprocess.Popen([binp], env={**os.environ, "FLOOR_PORT": "8766"})
        out["axum"] = measure(wait_up(8766, "/xa"))
        a.terminate(); a.wait()
    else:
        out["axum_skipped"] = f"{binp} not found"
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
