# SPDX-License-Identifier: MPL-2.0
"""Runs one case of shared/docker-proxy-golden/cases.jsonl against the Python proxy.

The golden file is the contract between this implementation and the Rust one
(rust/bins/eri-docker-proxy, tests/golden.rs). `gen.py` builds the inputs and
records what THIS code answers; `test_golden.py` checks the file is current;
`cargo test` reads the same file and must answer the same.

Everything a case needs is in the case itself:

- `cfg`: every Config field the policy reads (no hidden defaults);
- `platform`: the ERI_HOST_PLATFORM profile for the forbidden paths;
- `{B}`, `{P}`, `{S}` in inputs and outputs: the temporary base directory, its
  `projects` and `state` bind roots, created with the layout FS_DIRS/FS_LINKS;
- `fs_ops`: changes made to that layout before the case runs (rename, symlink,
  rmdir), e.g. a directory swapped for a symlink between create and start;
- `daemon`: what the fake Docker daemon answers to an inspect (wire cases);
- `{LEN}` in the head of a wire request: the byte length of the body, written
  after the placeholders are replaced (paths have a different length per run).

Outputs are plain data: `{"ok": true}`, `{"denied": [status, reason]}`,
`{"error": "<exception class>"}` (the Python code raised something that is not a
policy decision: the server then closes the connection without an answer).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import fields, replace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from docker_proxy import config as config_mod, hostplatform  # noqa: E402
from docker_proxy.config import Config, forbidden, parse_size  # noqa: E402
from docker_proxy.rules import Denied, check_create, check_start, image_allowed, labelled, route  # noqa: E402
from docker_proxy.server import Proxy  # noqa: E402

FS_DIRS = (
    "projects/demo/.git/worktrees/wt-code-demo-1",
    "projects/wt-code-demo-1",
    "projects/notes",
    "projects/tc",
    "projects/a-file-parent",
    "state/sessions/s1/agent",
    "state/envs/e1",
    "outside",
)
FS_FILES = ("projects/a-file-parent/plain.txt",)
FS_LINKS = (("projects/escape", "outside"), ("projects/alias", "projects/notes"))

FULL_ID = "f" * 64
LABEL = "eri.code.session"

# Config fields as JSON: tuples become lists. `upstream`/`listen` are set by the wire runner.
_TUPLES = {f.name for f in fields(Config) if f.type in ("Tuple[str, ...]",)}


def make_fs() -> dict:
    base = os.path.realpath(tempfile.mkdtemp(prefix="dpg-"))
    for d in FS_DIRS:
        os.makedirs(os.path.join(base, d))
    for f in FS_FILES:
        with open(os.path.join(base, f), "w") as fh:
            fh.write("x")
    for link, target in FS_LINKS:
        os.symlink(os.path.join(base, target), os.path.join(base, link))
    return {"{P}": os.path.join(base, "projects"), "{S}": os.path.join(base, "state"), "{B}": base}


def drop_fs(places: dict) -> None:
    shutil.rmtree(places["{B}"], ignore_errors=True)


def sub(obj, places):
    """Placeholders -> real paths, recursively."""
    if isinstance(obj, str):
        for k, v in places.items():
            obj = obj.replace(k, v)
        return obj
    if isinstance(obj, list):
        return [sub(x, places) for x in obj]
    if isinstance(obj, dict):
        return {sub(k, places): sub(v, places) for k, v in obj.items()}
    return obj


def unsub(text: str, places: dict) -> str:
    """Real paths -> placeholders (the roots first: they are below the base)."""
    for k in ("{P}", "{S}", "{B}"):
        text = text.replace(places[k], k)
    return text


def apply_fs_ops(ops, places) -> None:
    for op in ops or []:
        kind, *args = op
        args = [sub(a, places) for a in args]
        if kind == "rename":
            os.rename(args[0], args[1])
        elif kind == "symlink":            # symlink <target> <link>
            os.symlink(args[0], args[1])
        elif kind == "rmdir":
            os.rmdir(args[0])
        elif kind == "mkdir":
            os.makedirs(args[0])
        else:
            raise ValueError(kind)


def build_cfg(d: dict, places: dict) -> Config:
    kw = {}
    for k, v in sub(d, places).items():
        kw[k] = tuple(v) if isinstance(v, list) else v
    return Config(**kw)


def use_platform(name: str) -> None:
    config_mod.FORBIDDEN_PATHS = hostplatform.resolve(name)[1]


def _denied(e: Denied, places) -> dict:
    return {"denied": [e.status, unsub(e.reason, places)]}


def _error(e: BaseException) -> dict:
    return {"error": type(e).__name__}


def run(case: dict) -> dict:
    places = make_fs()
    try:
        use_platform(case.get("platform", "generic"))
        apply_fs_ops(case.get("fs_ops"), places)
        return _run(case, places)
    finally:
        drop_fs(places)


def _run(case, places):
    kind = case["kind"]
    if kind == "wire":
        return asyncio.run(_wire(case, places))
    if kind == "config":
        try:
            c = Config.from_env(sub(case["env"], places))
        except Exception as e:  # noqa: BLE001 - the Python service would not start
            return _error(e)
        return {"parsed": unsub_obj(_parsed(c), places), "problems": [unsub(p, places) for p in c.problems()]}
    if kind == "size":
        try:
            return {"value": parse_size(case["text"])}
        except Exception as e:  # noqa: BLE001
            return _error(e)
    if kind == "forbidden":
        return {"value": forbidden(case["path"])}
    if kind == "platform":
        name, paths = hostplatform.resolve(case["value"])
        return {"name": name, "paths": list(paths)}
    cfg = build_cfg(case["cfg"], places)
    try:
        if kind == "route":
            rt = route(case["method"], sub(case["target"], places), cfg)
            return {"action": rt.action, "path": rt.path, "query": rt.query, "container": rt.container,
                    "suffix": rt.suffix, "upgrade": rt.upgrade}
        if kind == "create":
            raw = sub(case["body"], places).encode("utf-8")
            try:
                payload = json.loads(raw or b"null")
            except ValueError:
                raise Denied("create body is not JSON", 400) from None
            check_create(payload, cfg)
            return {"ok": True}
        if kind == "start":
            check_start(json.loads(sub(case["inspect"], places)), cfg)
            return {"ok": True}
        if kind == "labelled":
            return {"value": labelled(json.loads(case["inspect"]), cfg)}
        if kind == "image":
            return {"value": image_allowed(json.loads(case["image"]), cfg)}
    except Denied as e:
        return _denied(e, places)
    except Exception as e:  # noqa: BLE001 - recorded: the server would close the connection
        return _error(e)
    raise ValueError(f"unknown kind {kind}")


def unsub_obj(obj, places):
    if isinstance(obj, str):
        return unsub(obj, places)
    if isinstance(obj, list):
        return [unsub_obj(x, places) for x in obj]
    if isinstance(obj, dict):
        return {k: unsub_obj(v, places) for k, v in obj.items()}
    return obj


def _parsed(c: Config) -> dict:
    out = {}
    for f in fields(Config):
        v = getattr(c, f.name)
        out[f.name] = list(v) if isinstance(v, tuple) else v
    return out


# ── wire: the real server in front of a scripted daemon ─────────────────────

DEFAULT_INSPECT = {
    "abc123": json.dumps({"Id": FULL_ID, "Config": {"Labels": {LABEL: "s1"}}}),
    "eri-code-abc-1": json.dumps({"Id": FULL_ID, "Config": {"Labels": {LABEL: "s1"}}}),
    "missing": None,
}
UNLABELLED = json.dumps({"Id": FULL_ID, "Config": {"Labels": {"other": "x"}}})


def daemon_reply(status: int, body: str) -> bytes:
    """Byte for byte what the scripted daemon sends (the Rust test daemon sends the same)."""
    b = body.encode("utf-8")
    return (f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(b)}\r\nConnection: close\r\n\r\n").encode() + b


class Daemon:
    """The scripted daemon of the wire cases. Same behaviour as tests/golden.rs::Daemon."""

    def __init__(self, inspect: dict):
        self.inspect = inspect
        self.requests: list[bytes] = []

    async def handle(self, reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
            return
        lines = head.decode("latin-1").split("\r\n")
        method, target, _ = lines[0].split(" ", 2)
        n = 0
        for ln in lines[1:]:
            k, _, v = ln.partition(":")
            if k.strip().lower() == "content-length":
                n = int(v.strip())
        body = await reader.readexactly(n) if n else b""
        self.requests.append(head + body)
        if "/attach" in target:
            writer.write(b"HTTP/1.1 101 UPGRADED\r\nContent-Type: application/vnd.docker.raw-stream\r\n"
                         b"Connection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
            await writer.drain()
            data = await reader.read()
            writer.write(b"echo:" + data)
            await writer.drain()
            writer.close()
            return
        path = target.split("?", 1)[0]
        if method == "GET" and "/containers/" in path and path.endswith("/json"):
            ref = path.split("/containers/")[1].split("/")[0]
            if ref in self.inspect:
                body_s = self.inspect[ref]
                out = daemon_reply(404, json.dumps({"message": f"No such container: {ref}"})) if body_s is None \
                    else daemon_reply(200, body_s)
            else:
                out = daemon_reply(200, UNLABELLED)
        elif method == "POST" and path.endswith("/containers/create"):
            out = daemon_reply(201, json.dumps({"Id": FULL_ID, "Warnings": []}))
        elif method == "GET":
            out = daemon_reply(200, "{}")
        else:
            out = daemon_reply(204, "")
        writer.write(out)
        await writer.drain()
        writer.close()


def normalise(data: bytes, places: dict) -> str:
    """latin-1 text with placeholders and `Content-Length: *` (path lengths vary per run)."""
    text = unsub(data.decode("latin-1"), places)
    return re.sub(r"\r\nContent-Length: \d+", "\r\nContent-Length: *", text)


def wire_bytes(raw: str, places: dict) -> bytes:
    """The client's bytes: placeholders replaced, then `{LEN}` in the head = byte length of what follows it."""
    data = sub(raw, places).encode("latin-1")
    head, sep, rest = data.partition(b"\r\n\r\n")
    if sep and b"{LEN}" in head:
        data = head.replace(b"{LEN}", str(len(rest)).encode()) + sep + rest
    return data


async def _wire(case, places):
    d = case.get("daemon") or {}
    inspect = dict(DEFAULT_INSPECT)
    inspect.update(sub(d.get("inspect") or {}, places))
    daemon = Daemon(inspect)
    base = places["{B}"]
    up, front = os.path.join(base, "up.sock"), os.path.join(base, "front.sock")
    dsrv = None
    if not d.get("down"):
        dsrv = await asyncio.start_unix_server(daemon.handle, path=up)
    cfg = replace(build_cfg(case["cfg"], places), upstream=up)
    proxy = Proxy(cfg)
    psrv = await asyncio.start_unix_server(proxy.handle, path=front, limit=64 * 1024)
    try:
        r, w = await asyncio.open_unix_connection(front)
        w.write(wire_bytes(case["raw"], places))
        await w.drain()
        w.write_eof()   # the client always half-closes after its bytes (an attach ends its stdin)
        data = await asyncio.wait_for(r.read(), 10)
        w.close()
    finally:
        psrv.close()
        if dsrv:
            dsrv.close()
    return {"response": normalise(data, places) if data else None,
            "upstream": [normalise(x, places) for x in daemon.requests]}
