#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Shadow run: the Python and the Rust docker proxy side by side, same requests, same fake daemon.

Nothing here touches a real Docker daemon. A scripted daemon (the one of the
golden cases, code-docker-proxy/tests/golden_harness.py) listens on a unix
socket in a scratch directory; both proxies are configured with the same
variables and pointed at it. Every request is sent to both, and the answers
AND the bytes each proxy sent to the daemon must be identical.

    # 1. local processes (the Python package from this checkout, a built binary)
    python3 rust/bins/eri-docker-proxy/parity/shadow.py --rust rust/target/release/eri-docker-proxy

    # 2. the images, through the shadow compose file (see compose.shadow.yml)
    python3 rust/bins/eri-docker-proxy/parity/shadow.py --dir /tmp/eri-dp-shadow --prefix /shadow

Requests: the golden wire cases that use the default configuration, then
`--fuzz N` random mutations of real create bodies and request targets
(seeded: `--seed`). `--bench N` also times N requests per endpoint class and
reads the resident memory of each proxy (RssAnon, VmRSS) at rest and after
the load. Exit status 1 when any answer differs. Only counts and hashes go to
the report; nothing leaves the machine.

`--replay FILE` adds recorded requests to the same run against the scripted
daemon (dry: nothing is executed anywhere): JSON lines `{"method", "target",
"headers", "body_b64"}`, or the DENY/ALLOW lines of a proxy log (method and
path only, no body).

`--live-readonly` (compose mode only) swaps the scripted daemon for a REAL one,
read-only: see live_readonly.py. The proxies still never see the daemon socket,
a relay in the scratch directory is the only thing connected to it, and it
forwards nothing but validated GET/HEAD. In this mode `--fuzz`, `--bench`,
`--replay` and `--rust` are refused: all of them send writes. With `--prepare`, --live-readonly
makes the scratch directory private (0770, group --socket-gid).
    python3 .../shadow.py --dir "$DOCKER_PROXY_SHADOW_DIR" --live-readonly --duration 3600 \\
        --docker-sock /var/run/docker.sock --stop-file "$DOCKER_PROXY_SHADOW_DIR/STOP"
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import random
import re
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "code-docker-proxy" / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import golden_harness as H  # noqa: E402
import live_readonly as L  # noqa: E402

IMAGE = "registry.example/acme/code-sandbox"
LABEL = "eri.code.session"


def env_for(listen: str, upstream: str, p: str, s: str) -> dict:
    return {
        "DOCKER_PROXY_LISTEN": f"unix://{listen}",
        "DOCKER_PROXY_UPSTREAM": upstream,
        "DOCKER_PROXY_IMAGES": f"{IMAGE}:,code-sandbox:latest",
        "DOCKER_PROXY_NETWORKS": "code-sandbox",
        "DOCKER_PROXY_BIND_ROOTS": f"{p},{s}",
        "DOCKER_PROXY_SOCKET_MODE": "666",
        "ERI_HOST_PLATFORM": "generic",
        "ERI_LOG_LEVEL": "error",
    }


# ── the daemon, in a thread ─────────────────────────────────────────────────

class DaemonThread:
    def __init__(self, path: str):
        self.daemon = H.Daemon(dict(H.DEFAULT_INSPECT))
        self.path = path
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(asyncio.start_unix_server(self.daemon.handle, path=path))
            os.chmod(path, 0o666)       # the Rust image runs as an unprivileged user
            ready.set()
            self.loop.run_forever()

        threading.Thread(target=run, daemon=True).start()
        ready.wait(10)

    def mark(self) -> int:
        return len(self.daemon.requests)

    def since(self, mark: int) -> list[bytes]:
        return list(self.daemon.requests[mark:])


def send(sock_path: str, raw: bytes, timeout: float = 15.0) -> bytes:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(sock_path)
    try:
        s.sendall(raw)
        s.shutdown(socket.SHUT_WR)
        out = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                return out
            out += chunk
    except (ConnectionResetError, BrokenPipeError):
        return out
    finally:
        s.close()


def one(daemon: DaemonThread, sock_path: str, raw: bytes) -> tuple[bytes, list[bytes]]:
    m = daemon.mark()
    resp = send(sock_path, raw)
    time.sleep(0.002)                   # the daemon handler appends before it answers; this is margin
    return resp, daemon.since(m)


# ── requests ───────────────────────────────────────────────────────────────

def golden_requests(places: dict) -> list[bytes]:
    out = []
    gold = ROOT / "shared" / "docker-proxy-golden" / "cases.jsonl"
    for line in gold.read_text().splitlines():
        c = json.loads(line)
        if c["kind"] != "wire" or c.get("daemon") or c.get("fs_ops"):
            continue
        if c["cfg"].get("max_body", 1024 * 1024) != 1024 * 1024:
            continue
        out.append(H.wire_bytes(c["raw"], places))
    return out


JUNK = [None, True, False, 0, 1, -1, 2 ** 40, 10 ** 30, 0.0, -0.0, 1.5, 1e300, "", "x", "ALL", "none", "rw",
        "code-sandbox", "/", "/etc", "é", "K", "\x00", [], [0], [""], ["ALL"], {}, {"a": 1}, {"Name": "nofile"}]
TARGETS = ["/_ping", "/version", "/containers/create", "/containers/json", "/containers/abc123/start",
           "/containers/abc123/attach", "/containers/abc123/kill", "/containers/abc123/json", "/containers/abc123/logs",
           "/containers/abc123", "/containers/missing/kill", "/containers/postgres/kill", "/networks/code-sandbox",
           "/networks/host", f"/images/{IMAGE}:x/json", "/images/json", "/info", "/exec/x/start", "/build"]
QUERIES = ["", "?all=1", "?signal=KILL", "?force=1&v=1", "?name=eri-code-z", "?name=evil", '?filters={"label":["a"]}',
           "?filters=%7B%7D", "?x=1", "?a", "?&", "?tail=%E9", "?all=é", "?size=1&size=1", "?stream=1&stdin=1"]


def fuzz_requests(n: int, rnd: random.Random, places: dict) -> list[bytes]:
    from_gen = __import__("importlib").import_module("gen_cases_bodies")
    out = []
    for _ in range(n):
        if rnd.random() < 0.5:
            body = from_gen.good_body()
            hc = body["HostConfig"]
            target = rnd.choice([body, hc])
            for _ in range(rnd.randint(1, 3)):
                k = rnd.choice(list(target) + ["Extra", "Privileged", "Binds", "Tmpfs", "Ulimits"])
                if rnd.random() < 0.15:
                    target.pop(k, None)
                else:
                    target[k] = rnd.choice(JUNK + [hc.get("Binds"), ["{P}/notes:/w:ro"], {"/tmp": "size=1m"}])
            text = H.sub(json.dumps(body), places)
            raw = (f"POST /v1.47/containers/create?name=eri-code-{rnd.randint(0, 99)} HTTP/1.1\r\nHost: docker\r\n"
                   f"Content-Length: {len(text.encode())}\r\n\r\n").encode() + text.encode()
        else:
            method = rnd.choice(["GET", "POST", "DELETE", "HEAD", "PUT", "Get"])
            prefix = rnd.choice(["", "/v1.47", "/v1.4", "/v123.1"])
            t = prefix + rnd.choice(TARGETS) + rnd.choice(QUERIES)
            raw = f"{method} {t} HTTP/1.1\r\nHost: docker\r\n\r\n".encode("latin-1")
        out.append(raw)
    return out


LOG_LINE = re.compile(r"\b(?:DENY|ALLOW) ([A-Z]+) (/\S*)")


def replay_requests(path: str) -> list[bytes]:
    """Recorded requests, rebuilt as wire bytes. For the scripted daemon ONLY (dry replay)."""
    out = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("{"):
            r = json.loads(line)
            body = base64.b64decode(r["body_b64"]) if r.get("body_b64") else b""
            headers = {"Host": "docker", **r.get("headers", {})}
            if body and not any(k.lower() in ("content-length", "transfer-encoding") for k in headers):
                headers["Content-Length"] = str(len(body))
            head = f"{r['method']} {r['target']} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            out.append(head.encode("latin-1") + b"\r\n" + body)
        else:
            m = LOG_LINE.search(line)
            if m:
                out.append(f"{m.group(1)} {m.group(2)} HTTP/1.1\r\nHost: docker\r\n\r\n".encode("latin-1"))
    return out


# ── processes and memory ────────────────────────────────────────────────────

def mem_of(pid: int) -> dict:
    out = {}
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            k, _, v = line.partition(":")
            if k in ("VmRSS", "RssAnon", "RssFile", "VmSwap"):
                out[k] = int(v.split()[0])           # KiB
    except OSError:
        pass
    return out


def container_pid(name: str) -> int:
    return int(subprocess.check_output(["docker", "inspect", "-f", "{{.State.Pid}}", name], text=True).strip())


def wait_socket(path: str, t: float = 20.0) -> None:
    end = time.time() + t
    while time.time() < end:
        if os.path.exists(path):
            try:
                send(path, b"")
                return
            except OSError:
                pass
        time.sleep(0.05)
    raise SystemExit(f"no proxy on {path}")


def bench(daemon, socks: dict, places: dict, n: int) -> dict:
    body = H.sub(json.dumps(__import__("gen_cases_bodies").good_body()), places).encode()
    kinds = {
        "ping (forwarded)": b"GET /v1.47/_ping HTTP/1.1\r\nHost: docker\r\n\r\n",
        "create (validated, forwarded)": (b"POST /v1.47/containers/create?name=eri-code-b HTTP/1.1\r\nHost: docker\r\n"
                                          b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body),
        "kill (label check + forward)": b"POST /v1.47/containers/abc123/kill?signal=KILL HTTP/1.1\r\nHost: docker\r\n\r\n",
        "denied (exec)": b"POST /v1.47/containers/abc123/exec HTTP/1.1\r\nHost: docker\r\n\r\n",
    }
    res = {}
    for name, path in socks.items():
        res[name] = {}
        for kind, raw in kinds.items():
            times = []
            for _ in range(n):
                t0 = time.perf_counter()
                send(path, raw)
                times.append((time.perf_counter() - t0) * 1000)
            times.sort()
            res[name][kind] = {"p50_ms": round(statistics.median(times), 3),
                               "p95_ms": round(times[int(0.95 * (n - 1))], 3),
                               "p99_ms": round(times[int(0.99 * (n - 1))], 3)}
    return res


def prepare(base: str, prefix: str, private_gid: int | None = None) -> None:
    """The scratch directory of the compose mode: the bind roots (layout of the golden
    cases, symlinks written with the containers' paths) and write access for the
    unprivileged Rust container, which creates its socket here."""
    os.makedirs(base, exist_ok=True)
    if private_gid is None:
        os.chmod(base, 0o777)
    else:                                # live mode: the relay is in here, nobody else gets in
        # root:gid on the server; unprivileged (CI) can only hand the group to one it belongs to,
        # and a gid it cannot take still fails loudly: the directory is never left half-private.
        os.chown(base, 0 if os.geteuid() == 0 else -1, private_gid)
        os.chmod(base, 0o770)
    for d in H.FS_DIRS:
        os.makedirs(os.path.join(base, "roots", d), exist_ok=True)
    for f in H.FS_FILES:
        Path(base, "roots", f).write_text("x")
    for link, target in H.FS_LINKS:
        lp = os.path.join(base, "roots", link)
        if not os.path.lexists(lp):
            os.symlink(os.path.join(prefix, "roots", target), lp)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rust", help="local mode: path of the eri-docker-proxy binary")
    ap.add_argument("--dir", help="compose mode: the shared directory (DOCKER_PROXY_SHADOW_DIR)")
    ap.add_argument("--prefix", default="/shadow", help="compose mode: where --dir is mounted in the containers")
    ap.add_argument("--fuzz", type=int, default=None, help="default 2000 (refused with --live-readonly)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--bench", type=int, default=0)
    ap.add_argument("--report")
    ap.add_argument("--prepare", action="store_true", help="compose mode: create the scratch layout and exit")
    ap.add_argument("--replay", help="dry replay of recorded requests against the scripted daemon")
    live = ap.add_argument_group("--live-readonly", "a REAL daemon, reads only (see live_readonly.py)")
    live.add_argument("--live-readonly", action="store_true")
    live.add_argument("--docker-sock", default="/var/run/docker.sock", help="the real daemon socket, opened by the relay only")
    live.add_argument("--socket-gid", type=int, default=10001, help="group of the unprivileged Rust image (compose.shadow-live.yml); the scratch directory and the relay socket are private to it")
    live.add_argument("--duration", type=float, default=3600.0, help="seconds, hard cap (default 1 h)")
    live.add_argument("--interval", type=float, default=60.0, help="seconds between rounds")
    live.add_argument("--max-requests", type=int, default=20000)
    live.add_argument("--max-ids", type=int, default=5, help="containers inspected per round")
    live.add_argument("--live-image", default="registry.example/acme/code-sandbox:x")
    live.add_argument("--live-network", default="code-sandbox")
    live.add_argument("--stop-file", help="the run ends at the next request after this file appears")
    live.add_argument("--status-file", help="counters rewritten after every round")
    a = ap.parse_args()
    if a.live_readonly:
        for flag, bad in (("--fuzz", a.fuzz), ("--bench", a.bench), ("--replay", a.replay),
                          ("--rust", a.rust)):
            if bad:
                ap.error(f"--live-readonly cannot be combined with {flag}: it sends writes")
        if not a.dir:
            ap.error("--live-readonly needs --dir (compose mode)")
    if a.fuzz is None:
        a.fuzz = 2000
    sys.path.insert(0, str(ROOT / "shared" / "docker-proxy-golden"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_cases_bodies", ROOT / "shared/docker-proxy-golden/gen.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["gen_cases_bodies"] = mod

    procs = []
    if a.prepare:
        if not a.dir:
            ap.error("--prepare needs --dir")
        prepare(os.path.realpath(a.dir), a.prefix, a.socket_gid if a.live_readonly else None)
        return 0
    if a.dir:                                      # compose mode
        base = os.path.realpath(a.dir)
        prepare(base, a.prefix, a.socket_gid if a.live_readonly else None)
        places = {"{P}": f"{a.prefix}/roots/projects", "{S}": f"{a.prefix}/roots/state", "{B}": f"{a.prefix}/roots"}
        up = os.path.join(base, "upstream.sock")
        if os.path.exists(up):
            os.unlink(up)
        sfx = "-live" if a.live_readonly else ""
        daemon = L.ReadOnlyRelay(up, a.docker_sock, gid=a.socket_gid) if a.live_readonly else DaemonThread(up)
        socks = {"python": os.path.join(base, "python.sock"), "rust": os.path.join(base, "rust.sock")}
        pids = {"python": container_pid(f"code-docker-proxy-shadow{sfx}"), "rust": container_pid(f"eri-docker-proxy-shadow{sfx}")}
    else:                                          # local mode
        if not a.rust:
            ap.error("--rust BIN or --dir DIR")
        places = H.make_fs()
        base = places["{B}"]
        daemon = DaemonThread(os.path.join(base, "upstream.sock"))
        socks = {"python": os.path.join(base, "python.sock"), "rust": os.path.join(base, "rust.sock")}
        pids = {}
        for name, cmd, cwd in (("python", [sys.executable, "-m", "docker_proxy.server"], ROOT / "code-docker-proxy"),
                               ("rust", [os.path.abspath(a.rust)], None)):
            env = dict(os.environ, **env_for(socks[name], os.path.join(base, "upstream.sock"), places["{P}"], places["{S}"]))
            env["PYTHONPATH"] = str(ROOT / "code-docker-proxy")
            p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            procs.append(p)
            pids[name] = p.pid
    try:
        for s in socks.values():
            wait_socket(s)
        time.sleep(0.5)
        report = {"mode": "compose" if a.dir else "local", "memory_kib": {"idle": {k: mem_of(v) for k, v in pids.items()}}}
        if a.live_readonly:
            stop = threading.Event()
            for sig in (signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, lambda *_: stop.set())
            report["mode"] = "live-readonly"
            report.update(L.live_run(daemon, socks, duration=a.duration, interval=a.interval, max_requests=a.max_requests,
                                     image=a.live_image, network=a.live_network, max_ids=a.max_ids,
                                     stop_file=a.stop_file, status_file=a.status_file, should_stop=stop.is_set))
            report["memory_kib"]["after_run"] = {k: mem_of(v) for k, v in pids.items()}
            text = json.dumps(report, indent=2, ensure_ascii=False)
            print(text)
            if a.report:
                Path(a.report).write_text(text)
            return 1 if (report["status_diffs"] or report["body_diffs"] or report["upstream_diffs"]) else 0
        reqs = golden_requests(places) + fuzz_requests(a.fuzz, random.Random(a.seed), places)
        if a.replay:
            reqs += replay_requests(a.replay)
        diffs, statuses = [], {}
        for raw in reqs:
            got = {name: one(daemon, path, raw) for name, path in socks.items()}
            if got["python"] != got["rust"]:
                diffs.append({"request_sha256": hashlib.sha256(raw).hexdigest()[:16],
                              "request_head": raw.split(b"\r\n", 1)[0].decode("latin-1")[:120],
                              "python": got["python"][0][:200].decode("latin-1"), "rust": got["rust"][0][:200].decode("latin-1"),
                              "upstream_equal": got["python"][1] == got["rust"][1]})
            st = got["python"][0][9:12].decode("latin-1") or "closed"
            statuses[st] = statuses.get(st, 0) + 1
        report.update(requests=len(reqs), differences=len(diffs), statuses=statuses, first_differences=diffs[:10])
        report["memory_kib"]["after_parity"] = {k: mem_of(v) for k, v in pids.items()}
        if a.bench:
            report["latency"] = bench(daemon, socks, places, a.bench)
            report["memory_kib"]["after_bench"] = {k: mem_of(v) for k, v in pids.items()}
        text = json.dumps(report, indent=2, ensure_ascii=False)
        print(text)
        if a.report:
            Path(a.report).write_text(text)
        return 1 if diffs else 0
    finally:
        if a.live_readonly and a.dir and isinstance(daemon, L.ReadOnlyRelay):
            daemon.close()
        for p in procs:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        if not a.dir:
            H.drop_fs(places)


if __name__ == "__main__":
    sys.exit(main())
