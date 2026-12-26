# SPDX-License-Identifier: MPL-2.0
"""Smoke test of the code-hostd image, run INSIDE it by image-smoke.sh, with no privilege at all:

    docker run -i --rm --network none --read-only --tmpfs /tmp --cap-drop ALL \
      -e CODE_SERVER_ROOT=/tmp/root -e CODE_HOST_EXEC=local -e CODE_HOSTD_SOCKET=/tmp/run/hostd.sock \
      -e CODE_HOSTD_KEY=<64 hex> --entrypoint python IMAGE - < hostd-selftest.py

`local` exec mode with a fake server root under /tmp: the broker's real socket protocol, the approval signatures and
every module it imports lazily (pyreadonly, asklist, classic_params, autorules) are exercised, without `pid: host`,
`privileged` or nsenter. Exit 0 = all good; any assertion = non-zero.
"""
import os
import sys
import threading

ROOT = os.environ["CODE_SERVER_ROOT"]
os.makedirs(os.path.join(ROOT, "etc"), exist_ok=True)
with open(os.path.join(ROOT, "etc", "motd"), "w") as f:
    f.write("hello from the fake host\n")

from code_runner import asklist, fullauto, hostd, readonly  # noqa: E402

srv = hostd.serve(hostd.SOCKET)
threading.Thread(target=srv.serve_forever, daemon=True).start()
sock = hostd.SOCKET
meta = {"session": "smoke1", "project": "server"}


def call(action, req, m=None):
    return hostd.call(sock, action, req, m if m is not None else meta, timeout=20)


r = call("ping", {})
assert r == {"ok": True, "mode": "local", "root": ROOT}, r
assert oct(os.stat(sock).st_mode & 0o777) == "0o600"

r = call("execute", {"op": "read", "path": "/etc/motd"})
assert r.get("ok") and "fake host" in r.get("output", ""), r

w = {"op": "write", "path": "/etc/new.conf", "content": "x=1\n"}
r = call("execute", w, {**meta, "approval": "rid-1"})
assert not r.get("ok") and "not signed" in r.get("error", ""), r          # an unsigned phone approval is refused
r = call("execute", w)
assert not r.get("ok") and "no approval id" in r.get("error", ""), r
r = call("execute", w, hostd.sign(w, {**meta, "approval": "rid-1"}))
assert r.get("ok"), r
with open(os.path.join(ROOT, "etc", "new.conf")) as f:
    assert f.read() == "x=1\n"

e = {"op": "exec", "command": "echo broker-ok", "cwd": "/"}
r = call("execute", e, hostd.sign(e, {**meta, "approval": "rid-2"}))
assert r.get("ok") and "broker-ok" in r.get("output", ""), r
r = call("execute", {"op": "exec", "command": "rm -rf /etc", "cwd": "/"}, {**meta, "approval": "auto:x"})
assert not r.get("ok") and "not a read-only command" in r.get("error", ""), r

# the lazily imported policy modules, as the broker uses them
assert readonly.classify("python3 -c 'print(1)'", host=True, cwd="/").readonly in (True, False)
assert readonly.classify("ls -la /etc", host=True, cwd="/").readonly
cat, _ = fullauto.host_exec_class("systemctl restart nginx", list(fullauto.DEFAULT_PROTECTED), session="smoke1")
assert cat in asklist.CATEGORIES, cat
assert asklist.verdict("semi_auto", asklist.HOST_WRITE) in ("ask", "auto", "block")
asklist.relaxed()                                                           # imports classic_params
# the approval policy of the person (`approval_policy`, imported by asklist.verdict) and the ids it adds
sc = os.path.join(ROOT, "tmp-sc")
c = {"op": "exec", "command": "rm -rf /srv/other", "cwd": "/"}
r = call("execute", c, hostd.sign(c, {**meta, "approval": "semiauto:ownrw:abc"}))     # not a cleanup: refused by the broker
assert not r.get("ok") and "refused by code-hostd" in r.get("error", ""), r
d = {"op": "exec", "command": "rm -rf /etc", "cwd": "/"}
r = call("execute", d, hostd.sign(d, {**meta, "approval": "policy:abc"}))           # the person's policy cannot lift a floor category
assert not r.get("ok") and "refused by code-hostd" in r.get("error", ""), r
r = call("execute", e, hostd.sign(e, {**meta, "approval": "policy:abc"}))           # a member's policy id never runs the server's own categories
assert not r.get("ok") and "refused by code-hostd" in r.get("error", ""), r
r = call("execute", e, hostd.sign(e, {**meta, "approval": "policy-admin:abc"}))     # an administrator's policy id: allowed above the floor
assert r.get("ok") and "broker-ok" in r.get("output", ""), r
u = {"op": "exec", "command": "python3 -c 'print(1)'", "cwd": "/"}                 # cannot be classified: a member's ids refuse, the admin's takes it
r = call("execute", u, hostd.sign(u, {**meta, "approval": "fullauto:abc"}))
assert not r.get("ok") and "refused by code-hostd" in r.get("error", ""), r
r = call("execute", u, hostd.sign(u, {**meta, "approval": "fullauto-admin:abc"}))
assert r.get("ok") or "refused by code-hostd" not in r.get("error", ""), r
k = {"op": "exec", "command": "curl http://localhost:1/x", "cwd": "/"}              # an automatic id needs the runner's hardened curl
r = call("execute", k, hostd.sign(k, {**meta, "approval": "fullauto:abc"}))
assert not r.get("ok") and "not hardened" in r.get("error", ""), r

# the member's positive allowlist (SPEC §998.4, `allowlist`): not one of its forms = refused for a member's id, taken for an admin's
r = call("execute", e, hostd.sign(e, {**meta, "approval": "semiauto:abc"}))
assert not r.get("ok") and "refused by code-hostd" in r.get("error", ""), r
r = call("execute", e, hostd.sign(e, {**meta, "approval": "semiauto-admin:abc"}))
assert not r.get("ok") and "refused by code-hostd" in r.get("error", ""), r          # SPEC 998.2d: an unclassified command asks in Semi-auto, for an administrator too
r = call("execute", e, hostd.sign(e, {**meta, "approval": "fullauto-admin:abc"}))
assert r.get("ok") and "broker-ok" in r.get("output", ""), r
lax = {"op": "exec", "command": "echo $(uname)", "cwd": "/"}                        # the unsigned read id is the strict classifier
r = call("execute", lax, {**meta, "approval": "auto:readonly:x"})
assert not r.get("ok") and "not a read-only command" in r.get("error", ""), r
r = call("execute", lax, {**meta, "approval": "adminread:x"})                      # the administrator's wider read: signed
assert not r.get("ok") and "not signed" in r.get("error", ""), r
r = call("execute", lax, hostd.sign(lax, {**meta, "approval": "adminread:x"}))
assert r.get("ok"), r
from code_runner import allowlist  # noqa: E402
assert allowlist.member_exec_category(asklist.HOST_EXEC, "echo x", "/", ())[0] == asklist.HOST_UNCHECKED

loaded = sorted(m for m in sys.modules if m.startswith("code_runner"))
print("hostd selftest ok:", " ".join(loaded))
srv.shutdown()
