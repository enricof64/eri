# SPDX-License-Identifier: AGPL-3.0-only
"""`eri-capture` command line (SPEC §810.3).

    eri-capture hook {claude|codex|pi}          hook payload on stdin (what the CLIs call)
    eri-capture ingest --client NAME [--transcript FILE|-] [--cwd DIR] [--session ID]
    eri-capture context [--cwd DIR]             print the recalled context (SessionStart for any CLI)
    eri-capture flush                           send the spool now
    eri-capture doctor                          configuration, server, spool
    eri-capture configure --url URL --token-file FILE
    eri-capture install --client {claude|codex|pi} --target PATH [--yes]
    eri-capture uninstall --client ... --target PATH [--yes]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import core


def _hook(client: str) -> int:
    """Always exit 0 and stay quiet on errors: a hook must never disturb the CLI."""
    t0 = time.time()
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        from .hooks import handle
        out = handle(client, payload)
        if out:
            sys.stdout.write(out)
    except Exception as e:
        core.log(f"hook {client} error: {type(e).__name__}: {e}")
    core.log(f"hook {client} {int((time.time() - t0) * 1000)}ms") if os.environ.get("ERI_CAPTURE_DEBUG") else None
    return 0


def _doctor() -> int:
    ok = True
    print(f"home        : {core.home()}")
    print(f"server      : {core.server_url() or '(not set: ERI_CAPTURE_URL or `configure`)'}")
    print(f"token       : {'set' if core.token() else 'MISSING'}")
    ok &= bool(core.server_url() and core.token())
    if ok:
        d = core._get("/v1/capture/status", {}, 3.0)
        if d is None:
            print("status      : server unreachable or token refused")
            ok = False
        else:
            print(f"status      : ok, {d.get('sessions')} sessions, {d.get('events')} events, summariser={d.get('summariser')}")
    sp = core._spool_dir()
    files = [f for f in os.listdir(sp) if f.endswith(".jsonl")]
    print(f"spool       : {len(files)} session file(s) waiting")
    return 0 if ok else 1


def main(argv) -> int:
    ap = argparse.ArgumentParser(prog="eri-capture", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hook"); h.add_argument("client")
    g = sub.add_parser("ingest"); g.add_argument("--client", required=True)
    g.add_argument("--transcript", default="-"); g.add_argument("--cwd", default=""); g.add_argument("--session", default="")
    c = sub.add_parser("context"); c.add_argument("--cwd", default="")
    sub.add_parser("flush"); sub.add_parser("doctor")
    cf = sub.add_parser("configure"); cf.add_argument("--url", required=True); cf.add_argument("--token-file", required=True)
    for name in ("install", "uninstall"):
        i = sub.add_parser(name); i.add_argument("--client", required=True, choices=("claude", "codex", "pi"))
        i.add_argument("--target", required=True); i.add_argument("--yes", action="store_true")
        i.add_argument("--command", default="")
    a = ap.parse_args(argv)
    if a.cmd == "hook":
        return _hook(a.client)
    if a.cmd == "ingest":
        from .generic import ingest
        print(json.dumps(ingest(a.client, a.transcript, a.cwd, a.session)))
        return 0
    if a.cmd == "context":
        cwd = a.cwd or os.getcwd()
        if not core.opted_out(cwd):
            print(core.recall(core.project_slug(cwd)))
        return 0
    if a.cmd == "flush":
        print(json.dumps(core.flush(force=True)))
        return 0
    if a.cmd == "doctor":
        return _doctor()
    if a.cmd == "configure":
        if not core.url_allowed(a.url):
            print("refused: https is required unless the server is on loopback or a private network", file=sys.stderr)
            return 2
        try:
            mode = os.stat(os.path.expanduser(a.token_file)).st_mode & 0o777
        except OSError:
            print("the token file does not exist", file=sys.stderr)
            return 2
        if mode & 0o077:
            print(f"refused: the token file is {oct(mode)}; make it private first (chmod 600)", file=sys.stderr)
            return 2
        print(core.write_config(a.url, a.token_file))
        return 0
    from . import install
    return install.run(a.cmd, a.client, a.target, a.yes, a.command)
