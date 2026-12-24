# SPDX-License-Identifier: MPL-2.0
"""scripts/demo_smoke_check.py against a local fake of the app routes (always run), and the opt-in boot of the real stack.

The boot test is skipped unless ERI_DEMO_SMOKE=1: it builds images and starts a stack (scripts/demo-smoke.sh), minutes of work."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_s = importlib.util.spec_from_file_location("demo_smoke_check", ROOT / "scripts" / "demo_smoke_check.py")
chk = importlib.util.module_from_spec(_s)
_s.loader.exec_module(chk)

GOOD = {
    "/v1/me": {"user_id": "demo-reviewer"},
    "/v1/app/memory-list": {"memories": [{"memory": "Alice lives in Lindenmoor. Contact carla.verdana@example.org"}]},
    "/v1/tasks/": {"configured": True, "tasks": [{"title": "Call Aerolux"}]},
    "/v1/notes": {"notes": [{"title": "Gift ideas"}]},
    "/v1/history/conversations": {"conversations": [{"title": "Summarise my week"}]},
    "/v1/mail/mailboxes": {"mailboxes": [{"id": "file-1"}]},
    "/v1/app/birthdays": {"count": 1, "birthdays": [{"name": "Carla Verdana"}]},
    "/v1/agenda/widget": {"events": [{"title": "Family dinner"}]},
    "/v1/finance/view/status": {"enabled": True},
    "/v1/files/session": {"token": "eyJ.x.y"},
    "/v1/files/spaces": {"spaces": [{"name": "demo-reviewer"}]},
}


class Fake(BaseHTTPRequestHandler):
    routes = GOOD
    status = {}

    def log_message(self, *a):
        pass

    def _do(self):
        if self.headers.get("Authorization") not in ("Bearer sbmcp_test", "Bearer eyJ.x.y"):
            self.send_response(401)
            self.end_headers()
            return
        code = self.status.get(self.path, 200)
        body = json.dumps(self.routes.get(self.path, {})).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    do_GET = do_POST = _do


@pytest.fixture()
def server():
    handler = type("H", (Fake,), {"routes": dict(GOOD), "status": {}})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield handler, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def check(url, token="sbmcp_test", require=(), files=True):
    out = []
    return chk.run(chk.Http(url, token), require, say=out.append, files_http=chk.Http(url, "") if files else None), out


def test_all_modules_answering_is_a_pass(server):
    _h, url = server
    fails, out = check(url)
    assert fails == 0 and "10 passed, 0 skipped, 0 failed" in out[-1]


def test_a_missing_backend_is_a_skip_unless_required(server):
    h, url = server
    h.status["/v1/mail/mailboxes"] = 404
    h.routes["/v1/tasks/"] = {"configured": False, "tasks": []}
    fails, out = check(url)
    assert fails == 0 and "2 skipped" in out[-1]
    fails, out = check(url, require=["mail", "tasks"])
    assert fails == 2 and sum("required, but skipped" in l for l in out) == 2


def test_files_needs_the_session_and_the_files_host(server):
    h, url = server
    fails, out = check(url, files=False)
    assert fails == 0 and any("files" in l and "skip" in l for l in out)
    fails, _ = check(url, files=False, require=["files"])
    assert fails == 1
    h.status["/v1/files/session"] = 403
    fails, out = check(url, require=["files"])
    assert fails == 1


def test_an_empty_module_is_a_skip_and_a_server_error_a_failure(server):
    h, url = server
    h.routes["/v1/notes"] = {"notes": []}
    h.status["/v1/history/conversations"] = 500
    fails, out = check(url)
    assert fails == 1 and any("HTTP 500" in l for l in out) and any("no notes" in l for l in out)


def test_a_refused_token_fails_everything(server):
    _h, url = server
    fails, _out = check(url, token="wrong")
    assert fails == len(chk.CHECKS)


def test_real_looking_data_in_an_answer_is_a_failure(server):
    h, url = server
    h.routes["/v1/notes"] = {"notes": [{"title": "mail me at someone@gmail.com or call +33 6 12 34 56 78"}]}
    fails, out = check(url)
    assert fails == 1 and any("non-invented e-mail" in l and "phone" in l for l in out)


def test_unreachable_server_fails():
    fails, out = check("http://127.0.0.1:9")
    assert fails == len(chk.CHECKS) and "cannot reach" in out[0]


def test_token_file_formats(tmp_path):
    f = tmp_path / "c"
    f.write_text("Server address : x\nToken          : sbmcp_abc\n")
    assert chk.read_token(str(f)) == "sbmcp_abc"
    f.write_text("sbmcp_bare\n")
    assert chk.read_token(str(f)) == "sbmcp_bare"


def test_script_syntax_and_opt_in_notice():
    sh = ROOT / "scripts" / "demo-smoke.sh"
    assert subprocess.run(["sh", "-n", str(sh)]).returncode == 0
    text = sh.read_text(encoding="utf-8")
    assert "OPT-IN" in text and "HEAVY_LOCK" in text and "trap cleanup EXIT" in text
    assert "must=\"identity,brain,tasks,notes,chat,mail" in text, "what the boot enables must pass, not skip"
    assert "docker compose down -v" in text, "the throwaway stack is always removed"


@pytest.mark.skipif(os.environ.get("ERI_DEMO_SMOKE") != "1", reason="boots the real stack: set ERI_DEMO_SMOKE=1 (minutes, needs Docker)")
def test_boot_the_demo_stack_and_check_every_module():
    r = subprocess.run(["scripts/demo-smoke.sh"], cwd=ROOT, capture_output=True, text=True, timeout=3300)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
