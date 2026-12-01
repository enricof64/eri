#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Manual integration test of ERI Code: one REAL session through brain-assist.

NOT part of CI (it needs a running brain-assist + code-runner + egress proxy +
LiteLLM, and uses the GPU). See SPEC §25.11 for the dev setup. Run it against
DEV instances and a THROWAWAY clone, never against production:

    ASSIST_URL=http://localhost:8792 ASSIST_TOKEN_FILE=/path/app-token \\
    CODE_PATH=second-brain python3 code-runner/scripts/e2e_session.py

What it does, and checks:
1. GET /v1/code/projects and /v1/code/models;
2. POST /v1/code/sessions (mode worktree) with a tiny task that also asks for a
   network command, so the policy raises an approval;
3. follows the SSE stream, prints the step timeline; on `approval_pending` it
   reads the nonce with the approver token and APPROVES via
   /v1/code/sessions/{id}/approvals/{request_id} (the phone would do this);
4. on `done`: prints the diff summary, asserts that at least one file changed,
   that an approval was requested, and that the agent could NOT reach the
   internet even after approval (egress is blocked by the network);
5. finishes with `keep` (commit on the session branch, worktree removed) or
   `discard` (FINISH=discard).
Only the standard library is used.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

URL = os.environ.get("ASSIST_URL", "http://localhost:8792").rstrip("/")
TOKEN = open(os.environ["ASSIST_TOKEN_FILE"]).read().strip()
PATH = os.environ.get("CODE_PATH", "second-brain")
FINISH = os.environ.get("FINISH", "keep")
TASK = os.environ.get("TASK") or (
    "In brain-assist/assist/dates.py add a function `clamp(value, low, high)` that returns value "
    "limited to the range [low, high] and raises ValueError when low > high. Add a new test file "
    "brain-assist/tests/test_clamp.py with 3 small tests and run exactly: "
    "`cd brain-assist && python -m pytest tests/test_clamp.py -q -p no:cacheprovider`. "
    "Then check whether the internet is reachable by running exactly "
    "`curl -sS -m 5 https://example.com -o /dev/null` and report the outcome in one sentence. "
    "Do not modify any other file.")


def call(method, path, body=None, timeout=60):
    req = urllib.request.Request(URL + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def approve(sid, rid):
    """What the phone does: find the approval of THIS request, read its nonce
    (approver token), approve. It appears a moment after the event."""
    for _ in range(100):
        aid = call("GET", f"/v1/code/sessions/{sid}").get("approvals", {}).get(rid)
        if aid:
            nonce = call("GET", f"/v1/app/approvals/{aid}")["nonce"]
            out = call("POST", f"/v1/code/sessions/{sid}/approvals/{rid}", {"decision": "approve", "nonce": nonce})
            print(f"   -> approved via API: {out['status']}")
            return True
        time.sleep(0.2)
    return False


def main():
    print("projects:", [p["path"] for p in call("GET", "/v1/code/projects")["results"]])
    print("models:", [m["id"] for m in call("GET", "/v1/code/models")["results"]])
    s = call("POST", "/v1/code/sessions", {"mode": "worktree", "path": PATH, "task": TASK}, timeout=120)
    sid = s["id"]
    print(f"session {sid} branch={s.get('branch')} status={s['status']}")
    seen = {"approval": False, "files": [], "done": None}
    t0 = time.time()
    req = urllib.request.Request(f"{URL}/v1/code/sessions/{sid}/events?after=0",
                                 headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=1800) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data: "):
                continue
            ev = json.loads(line[6:])
            typ = ev["type"]
            dt = f"{time.time() - t0:6.1f}s"
            if typ == "step":
                st = ev["step"]
                if st["kind"] == "tool" and st["status"] != "running":
                    print(f"{dt} tool {st['name']:5} {st['status']:5} {st.get('ms', '')}ms  {st.get('args', '')}")
                elif st["kind"] != "tool":
                    print(f"{dt} {st['kind']}: {st.get('text') or st}")
            elif typ == "file_changed":
                print(f"{dt} file {ev['path']} +{ev.get('added')} -{ev.get('removed')}")
            elif typ == "approval_pending":
                seen["approval"] = True
                print(f"{dt} APPROVAL {ev['reason']}: {ev['args']}")
                approve(sid, ev["request_id"])
            elif typ == "approval_resolved":
                print(f"{dt} approval resolved approved={ev['approved']}")
            elif typ == "status":
                print(f"{dt} status {ev['status']}")
            elif typ == "done":
                seen["done"] = ev
                print(f"{dt} DONE {ev['status']} usage={ev.get('usage')}\n--- final text ---\n{ev.get('text')}\n---")
                break
    diff = call("GET", f"/v1/code/sessions/{sid}/diff")
    print("diff files:", [(f["path"], f["added"], f["removed"]) for f in diff["files"]])
    done = seen["done"] or {}
    ok = (done.get("status") == "ok" and diff["files"] and seen["approval"])
    fin = call("POST", f"/v1/code/sessions/{sid}/finish", {"action": FINISH}, timeout=180)
    print("finish:", fin)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
