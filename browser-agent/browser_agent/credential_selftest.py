# SPDX-License-Identifier: AGPL-3.0-only
"""The credential hand-off end to end, in the real browser, with a CANARY (SPEC §232).

    python -m browser_agent.credential_selftest [--mutation-control]

Offline (no network): a synthetic login site on 127.0.0.1, the real API (uvicorn,
in-process) with the real middleware, the reference phone (`credential_refclient`)
playing the person's device, Chromium. Two stages:

PARENT  makes a clean work directory, runs the CHILD as a subprocess with its
        TMPDIR/DATA inside it, then greps EVERYTHING the child produced for the
        sentinels (user, password, one-time code): its stdout+stderr (which would hold
        the Node driver's and Chromium's output), every HTTP response (headers and
        bodies) the agent gave, every log record at DEBUG, and every file left under
        the work directory (identity, pairings, Chromium profile, temp files). Raw,
        JSON-escaped, URL-encoded and base64 (all three alignments). Threshold zero.
        A POSITIVE CONTROL first: the same grep must find the sentinel in the fake
        site's own record of what it received, or the grep proves nothing.
CHILD   runs the scenarios and asserts each reached its INTENDED result (an early
        refusal would leak nothing and pass vacuously).

Exit code 1 on any failure.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

from . import credcrypto as cc

TOKEN = "selftest-token-not-a-secret"


def sentinels() -> Dict[str, str]:
    h = secrets.token_hex(6)
    return {"username": f"canary-user-{h}", "password": f"Cn!{h}-pw/+=x", "totp": f"CANARY-OTP-{h}"}


# ── the child: scenarios ────────────────────────────────────────────────────

class Clock:
    def __init__(self) -> None:
        self.t = time.time()

    def __call__(self) -> float:
        return self.t


async def child(work: str, vals: Dict[str, str]) -> int:
    try:
        return await _child(work, vals)
    except BaseException as e:  # noqa: BLE001 - never hang on a crash: the parent greps this line (type only)
        print(f"FAIL child crashed: {type(e).__name__}", flush=True)
        os._exit(1)


async def _child(work: str, vals: Dict[str, str]) -> int:
    import uvicorn

    from . import app as app_mod
    from . import credentials, credential_refclient, credfixture

    fails = 0
    outputs: List[str] = []
    if os.getenv("ERI_SELFTEST_BREAK_SCRUB") == "1":       # the negative control: a deliberately leaky agent
        credentials.Secrets.scrub = lambda self, text, sids=None: text            # type: ignore[assignment]

    class Rec(logging.Handler):
        def emit(self, rec: logging.LogRecord) -> None:
            outputs.append("LOG " + self.format(rec))
    rh = Rec()
    rh.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
    logging.getLogger().addHandler(rh)
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(rh.formatter)
    sh.addFilter(lambda r: r.name.startswith("browser-agent"))
    logging.getLogger().addHandler(sh)
    logging.getLogger().setLevel(logging.DEBUG)

    def step(name: str, ok: bool, extra: str = "") -> None:
        nonlocal fails
        fails += 0 if ok else 1
        print(f"{'ok  ' if ok else 'FAIL'} {name:<52} {extra}", flush=True)

    site, fsrv = credfixture.serve(vals["username"], vals["password"], vals["totp"])
    cdir = os.path.join(work, "cred")
    os.environ.update({"BROWSER_AGENT_TOKEN": TOKEN, "CREDENTIAL_HANDOFF": "1", "CREDENTIAL_DIR": cdir,
                       "BROWSER_ALLOWED_HOSTS": "127.0.0.1,localhost",
                       "BROWSER_ALLOWED_PRIVATE_PORTS": str(site.port), "BROWSER_PROFILES_DIR": os.path.join(work, "profiles"),
                       "BROWSER_MAX_SESSIONS_PER_OWNER": "6", "BROWSER_MAX_SESSIONS": "12", "LOG_LEVEL": "DEBUG"})
    cfg = uvicorn.Config(app_mod.app, host="127.0.0.1", port=0, log_level="debug", lifespan="on")
    server = uvicorn.Server(cfg)
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    base = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    mgr = app_mod.STATE["manager"]
    clock = Clock()
    good = f"http://127.0.0.1:{site.port}"
    svc = credentials.CredentialService(cdir, allowlist=[good], allow_loopback_http=True, clock=clock,
                                        limits=credentials.Limits(per_owner=500))
    mgr.creds = svc

    def call_sync(method: str, path: str, body: Optional[dict] = None, raw: bool = False):
        data = json.dumps(body).encode() if body is not None else None
        rq = urllib.request.Request(base + path, data=data, method=method,
                                    headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(rq, timeout=60) as r:
                payload, code, hdrs = r.read(), r.status, dict(r.headers)
        except urllib.error.HTTPError as e:
            payload, code, hdrs = e.read(), e.code, dict(e.headers)
        outputs.append(f"HTTP {method} {path} {code} {json.dumps(hdrs)} " + ("<binary>" if raw else payload.decode("utf-8", "replace")))
        if raw:
            return code, payload
        return code, (json.loads(payload) if payload else {})

    async def call(method: str, path: str, body: Optional[dict] = None, raw: bool = False):
        return await asyncio.to_thread(call_sync, method, path, body, raw)

    async def session(owner: str) -> str:
        _, r = await call("POST", "/sessions", {"owner": owner})
        return r["id"]

    async def goto(owner: str, sid: str, url: str) -> None:
        await call("POST", f"/sessions/{sid}/navigate", {"owner": owner, "url": url})

    async def snap(owner: str, sid: str) -> Dict[str, Any]:
        return (await call("POST", f"/sessions/{sid}/snapshot", {"owner": owner, "text_chars": 4000}))[1]

    # pairing through the real host command (a subprocess), two owners
    def run_cli(*args: str, stdin: str = "") -> str:
        env = dict(os.environ, CREDENTIAL_DIR=cdir)
        r = subprocess.run([sys.executable, "-m", "browser_agent.pairing", *args], input=stdin, text=True,
                           capture_output=True, env=env, timeout=60)
        outputs.append("CLI " + " ".join(args) + " " + r.stdout + r.stderr)
        if r.returncode:
            raise RuntimeError("cli failed")
        return r.stdout

    phones: Dict[str, Any] = {}
    for owner in ("alice", "bob"):
        ph = credential_refclient.Phone(label=f"{owner}-phone")
        payload = json.loads(run_cli("start", "--owner", owner).strip().splitlines()[-1])
        reply = ph.pair(payload)
        run_cli("finish", stdin=json.dumps(reply))
        phones[owner] = ph
    # a reply with a wrong MAC is refused (the relay cannot substitute a device key)
    evil = credential_refclient.Phone("evil")
    p2 = json.loads(run_cli("start", "--owner", "alice").strip().splitlines()[-1])
    r2 = evil.pair(p2)
    r2["mac"] = cc.b64e(b"\0" * 32)
    try:
        run_cli("finish", stdin=json.dumps(r2))
        step("pairing with a wrong MAC is refused", False)
    except RuntimeError:
        step("pairing with a wrong MAC is refused", cc.paired_key(cdir, "alice", evil.kid) is None)
    step("two owners paired through the host command", all(cc.paired_key(cdir, o, phones[o].kid) for o in phones))
    step("device key of bob is not valid for alice", cc.paired_key(cdir, "alice", phones["bob"].kid) is None)

    async def login(owner: str, sid: str, url: str, values: Dict[str, str], *, phone: Any = None,
                    nav: bool = True) -> str:
        if nav:
            await goto(owner, sid, url)
        code, req = await call("POST", f"/sessions/{sid}/credentials/request", {"owner": owner})
        if code != 200 or "request_id" not in req:
            return req.get("result", f"http{code}")
        env = (phone or phones[owner]).approve(req, values)
        code, out = await call("POST", f"/sessions/{sid}/credentials/fill",
                               {"owner": owner, "request_id": req["request_id"], "envelope": env})
        return out.get("result", f"http{code}")

    U, P, T = vals["username"], vals["password"], vals["totp"]
    full = {"username": U, "password": P}
    s1 = await session("alice")

    # 1. the happy path, and the positive control
    r = await login("alice", s1, good + "/login", full)
    step("good login -> logged_in", r == "logged_in", r)
    sn = await snap("alice", s1)
    step("the site received the real values (positive control)", {"user": U, "pass": P} in site.posted)
    step("landed on the welcome page", "Welcome back" in sn.get("text", ""))
    # the same request cannot be replayed
    code, req = await call("POST", f"/sessions/{s1}/credentials/request", {"owner": "alice"})
    # (a request on the welcome page: no login form) -> the fill refuses
    env = phones["alice"].approve(req, full) if "request_id" in req else None
    if env:
        _, o = await call("POST", f"/sessions/{s1}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
        step("no login form on the page -> failed, nothing typed", o["result"] == "failed")
        _, o2 = await call("POST", f"/sessions/{s1}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
        step("second use of the same request -> failed (single use)", o2["result"] == "failed")

    # 2. wrong password: the page echoes it everywhere
    n0 = len(site.posted)
    s2 = await session("alice")
    r = await login("alice", s2, good + "/login", {"username": U, "password": P + "-wrong"})
    step("wrong password -> failed (echo page, alert)", r == "failed", r)
    step("...and the page did get the values", len(site.posted) == n0 + 1)
    sn = await snap("alice", s2)
    blob = json.dumps(sn)
    step("echoing page: nothing of the values in the snapshot", U not in blob and P not in blob and "[redacted]" in blob)

    # 3. second factor, as a second request with its own approval
    s3 = await session("alice")
    r = await login("alice", s3, good + "/login-2fa", full)
    step("password step of a 2FA site -> needs_2fa", r == "needs_2fa", r)
    r = await login("alice", s3, "", {"totp": T}, nav=False)
    step("second request with the one-time code -> logged_in", r == "logged_in", r)
    step("the site received the code", any(d.get("code") == T for d in site.posted))

    # 4. identifier-first: one envelope per step
    s4 = await session("alice")
    r = await login("alice", s4, good + "/id1", {"username": U})
    step("identifier-first, user step -> needs_2fa (a further step)", r == "needs_2fa", r)
    r = await login("alice", s4, "", {"password": P}, nav=False)
    step("identifier-first, password step -> logged_in", r == "logged_in", r)

    # 5. hostile pages: nothing typed, a fixed refusal
    for path, why in (("/login-get", "GET form"), ("/login-xaction", "form posts to another origin"),
                      ("/login-hidden-only", "only hidden fields"), ("/login-offscreen", "fields off-screen"),
                      ("/login-opacity", "transparent fields"), ("/login-covered", "fields covered by an overlay"),
                      ("/login-two-passwords", "two password fields"), ("/login-iframe", "login in a cross-origin iframe")):
        before = len(site.posted)
        sx = await session("alice")
        r = await login("alice", sx, good + path, full)
        step(f"hostile: {why}", r in ("failed", "blocked_origin") and len(site.posted) == before, r)
        await call("DELETE", f"/sessions/{sx}?owner=alice")
    # a hidden duplicate next to a good form: only the visible field is filled
    sh = await session("alice")
    r = await login("alice", sh, good + "/login-hidden-extra", full)
    posted = site.posted[-1] if site.posted else {}
    step("hidden duplicate fields stay empty, the visible form works", r == "logged_in" and posted.get("user2", "") == "" and posted.get("pass2", "") == "", r)


    # 5b. D1 / D2: the page, the form and the submit target are pinned
    svc.allow_paths = {good: ["/login", "/login-mutate", "/login-toctou", "/login-307x", "/login-307p"]}
    sc = await session("alice")
    r = await login("alice", sc, good + "/login-comment", {"password": P})
    step("D1: a password box on another PATH of the allowed origin -> blocked_origin", r == "blocked_origin" and not site.stolen, r)
    svc.allow_paths = {}
    code, rq = await call("POST", f"/sessions/{sc}/credentials/request", {"owner": "alice"})
    step("D1: without a path rule the card carries the full page", rq.get("page") == good + "/login-comment" and
         json.loads(cc.b64d(rq["blob"]))["page"] == rq["page"])
    svc.allow_paths = {good: ["/login", "/login-mutate", "/login-toctou", "/login-307x", "/login-307p"]}
    before = len(site.posted)
    sm = await session("alice")
    await goto("alice", sm, good + "/login-mutate")
    code, rq = await call("POST", f"/sessions/{sm}/credentials/request", {"owner": "alice"})
    env = phones["alice"].approve(rq, full)
    await asyncio.sleep(1.6)                                   # the page grows a field after the approval
    _, o = await call("POST", f"/sessions/{sm}/credentials/fill", {"owner": "alice", "request_id": rq["request_id"], "envelope": env})
    step("D1: the form changed between approval and fill -> blocked_origin", o["result"] == "blocked_origin" and len(site.posted) == before, o["result"])
    st2 = await session("alice")
    r = await login("alice", st2, good + "/login-toctou", full)
    step("D2: form.action rewritten as the first character lands -> blocked_origin, nothing sent", r == "blocked_origin" and not site.stolen, r)
    for path in ("/login-307x", "/login-307p"):
        s7 = await session("alice")
        r = await login("alice", s7, good + path, full)
        step(f"D2: 307 redirect after submit ({path[-1]}) is not followed with the body", r == "blocked_origin" and not site.stolen, r)
    svc.allow_paths = {}

    # 6. origin rules
    so = await session("alice")
    r = await login("alice", so, site.other("/login"), full)
    step("lookalike origin (localhost, not on the allowlist) -> blocked_origin", r == "blocked_origin", r)
    await goto("alice", so, good + "/login")
    code, req = await call("POST", f"/sessions/{so}/credentials/request", {"owner": "alice"})
    env = phones["alice"].approve(req, full)
    await goto("alice", so, site.other("/login"))
    _, o = await call("POST", f"/sessions/{so}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    step("page moved to another origin after approval -> blocked_origin", o["result"] == "blocked_origin", o["result"])
    await goto("alice", so, good + "/login")
    code, req = await call("POST", f"/sessions/{so}/credentials/request", {"owner": "alice"})
    env = phones["alice"].approve(req, full)
    await goto("alice", so, site.other("/login"))
    await goto("alice", so, good + "/login")
    _, o = await call("POST", f"/sessions/{so}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    step("away and back (cross-origin hop) -> blocked_origin", o["result"] == "blocked_origin", o["result"])
    await goto("alice", so, good + "/hop")
    code, req = await call("POST", f"/sessions/{so}/credentials/request", {"owner": "alice"})
    env = phones["alice"].approve(req, full)
    await asyncio.sleep(2.5)
    _, o = await call("POST", f"/sessions/{so}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    step("script redirect after approval -> blocked_origin", o["result"] == "blocked_origin", o["result"])

    # 7. the protocol under attack
    sa = await session("alice")
    await goto("alice", sa, good + "/login")
    code, req = await call("POST", f"/sessions/{sa}/credentials/request", {"owner": "alice"})
    # (a) the relay swaps the ephemeral key: the device refuses, and an envelope sealed to the
    # relay's key (if a careless device sealed it) fails the agent's check
    blob = cc.b64d(req["blob"])
    fields = json.loads(blob)
    relay_key = cc.x25519.X25519PrivateKey.generate()
    fields["eph_pub"] = cc.b64e(relay_key.public_key().public_bytes(cc.serialization.Encoding.Raw, cc.serialization.PublicFormat.Raw))
    blob2 = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    try:
        phones["alice"].approve({"blob": cc.b64e(blob2), "sig": req["sig"]}, full)
        step("device refuses a request whose key was swapped", False)
    except cc.CredError:
        step("device refuses a request whose key was swapped", True)
    forged = cc.seal(blob2, full, phones["alice"].key)
    forged["request_id"] = req["request_id"]
    _, o = await call("POST", f"/sessions/{sa}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": forged})
    step("envelope bound to a swapped request -> failed", o["result"] == "failed", o["result"])
    # (b) the request was consumed by that attempt: a good envelope now fails too
    env = phones["alice"].approve(req, full)
    _, o = await call("POST", f"/sessions/{sa}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    step("a request is consumed by the first attempt", o["result"] == "failed")
    # (c) tampering, another owner's device, another session, expiry, flag off
    async def fresh(owner: str, sid: str):
        await goto(owner, sid, good + "/login")
        return (await call("POST", f"/sessions/{sid}/credentials/request", {"owner": owner}))[1]
    req = await fresh("alice", sa)
    env = phones["alice"].approve(req, full)
    env["sealed"] = env["sealed"][:-4] + ("AAAA" if not env["sealed"].endswith("AAAA") else "BBBB")
    _, o = await call("POST", f"/sessions/{sa}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    step("tampered ciphertext -> failed", o["result"] == "failed")
    req = await fresh("alice", sa)
    # bob's device signs an envelope for ALICE's request: the agent checks the key against alice's pairings
    bob_env = cc.seal(cc.b64d(req["blob"]), full, phones["bob"].key)
    _, o = await call("POST", f"/sessions/{sa}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": bob_env})
    step("envelope signed by another owner's device -> failed", o["result"] == "failed")
    req = await fresh("alice", sa)
    sb = await session("alice")
    await goto("alice", sb, good + "/login")
    env = phones["alice"].approve(req, full)
    _, o = await call("POST", f"/sessions/{sb}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    step("envelope for the request of another session -> failed", o["result"] == "failed")
    _, o = await call("POST", f"/sessions/{sa}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    step("...and it did not burn the real request (not consumed by a stranger)", o["result"] == "logged_in", o["result"])
    req = await fresh("alice", sa)
    env = phones["alice"].approve(req, full)
    clock.t += 121
    _, o = await call("POST", f"/sessions/{sa}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    step("expired request (121 s) -> failed", o["result"] == "failed")
    req = await fresh("alice", sa)
    env = phones["alice"].approve(req, full)
    os.environ["CREDENTIAL_HANDOFF"] = "0"
    code, o = await call("POST", f"/sessions/{sa}/credentials/fill", {"owner": "alice", "request_id": req["request_id"], "envelope": env})
    code2, _ = await call("POST", f"/sessions/{sa}/credentials/request", {"owner": "alice"})
    os.environ["CREDENTIAL_HANDOFF"] = "1"
    step("flag off: both routes answer 404", code == 404 and code2 == 404)
    # the identity: a request signed by anyone else does not verify on the device
    step("the phone pinned the agent: a stranger's request is refused",
         _refused(lambda: phones["alice"].approve(_resign(req), full)))

    # 8. what the model could see after a fill: pictures, points, show-password toggle
    st = await session("alice")
    await goto("alice", st, good + "/login-toggle")
    page = next(iter(mgr.sessions[st].pages))
    await page.locator("#p").press_sequentially(P)
    code, _ = await call("POST", f"/sessions/{st}/screenshot", {"owner": "alice"}, raw=True)
    step("picture for the model refused while a password is typed", code == 409, str(code))
    code, jpg = await call("POST", f"/sessions/{st}/screenshot", {"owner": "alice", "audience": "person"}, raw=True)
    plain = await page.screenshot(type="jpeg", quality=70)
    step("picture for the person is masked (differs from the raw page)", code == 200 and jpg != plain)
    await page.locator("#t").click()                              # show password: type becomes text
    code, _ = await call("POST", f"/sessions/{st}/screenshot", {"owner": "alice"}, raw=True)
    step("still refused after «show password» (the field was a password field)", code == 409)
    sn = await snap("alice", st)
    step("snapshot never returns the typed value", all(P not in json.dumps(e) for e in sn["elements"]))
    code, o = await call("POST", f"/sessions/{st}/point", {"owner": "alice", "x": 500, "y": 500, "convention": "rel1000",
                                                          "view": {"vw": 1280, "vh": 800}})
    step("visual grounding refused on that page", code == 409)

    # 9. an exception that carries the value: the agent stays quiet
    from . import credentials as cr
    orig = cr.PwDriver.submit
    async def boom(self, name):
        raise RuntimeError("driver exploded with " + P + " and " + U)
    cr.PwDriver.submit = boom
    sf = await session("alice")
    r = await login("alice", sf, good + "/login", full)
    cr.PwDriver.submit = orig
    step("an exception carrying the values -> failed, fields cleared", r == "failed", r)
    sn = await snap("alice", sf)
    pg = next(iter(mgr.sessions[sf].pages))
    left = (await pg.locator("#p").input_value()) + (await pg.locator("#u").input_value())
    step("...and nothing typed is left in the page", left == "", repr(left[:3]))

    # 10. scrub of the log + the session notes + the raw responses are checked by the PARENT
    for sid in list(mgr.sessions):
        await call("DELETE", f"/sessions/{sid}?owner={mgr.sessions[sid].owner}")
    step("secrets are dropped from memory when sessions close", not credentials.SECRETS.active())

    server.should_exit = True
    await task
    fsrv.shutdown()
    with open(os.path.join(work, "outputs.json"), "w", encoding="utf-8") as f:
        json.dump(outputs, f)
    # the site's own record: the only place the values may be (control file, outside the grep tree)
    with open(os.path.join(os.path.dirname(work), "site-posted.json"), "w", encoding="utf-8") as f:
        json.dump(site.posted, f)
    print(f"child: {'ok' if not fails else 'FAILED'} ({fails} failures)", flush=True)
    return 1 if fails else 0


def _refused(fn) -> bool:
    try:
        fn()
    except cc.CredError:
        return True
    return False


def _resign(req: Dict[str, Any]) -> Dict[str, Any]:
    from cryptography.hazmat.primitives.asymmetric import ed25519
    other = ed25519.Ed25519PrivateKey.generate()
    blob = cc.b64d(req["blob"])
    return {"blob": req["blob"], "sig": cc.b64e(other.sign(cc.REQ_TAG + blob))}


# ── the parent: the grep ────────────────────────────────────────────────────

def needles(vals: Dict[str, str]) -> Dict[str, List[bytes]]:
    return {k: [x.encode() for x in cc.variants(v)] for k, v in vals.items()}


def scan(label: str, data: bytes, nd: Dict[str, List[bytes]]) -> List[str]:
    return [f"{label}: {k}" for k, vs in nd.items() if any(v in data for v in vs)]


def parent(mutation: bool = False) -> int:
    """`mutation`: the NEGATIVE control. The same flow against an agent whose scrubber is
    disabled must leave hits: proof that the grep can fail."""
    vals = sentinels()
    nd = needles(vals)
    root = tempfile.mkdtemp(prefix="eri-canary-")
    work = os.path.join(root, "work")
    os.makedirs(os.path.join(work, "tmp"))
    env = dict(os.environ, TMPDIR=os.path.join(work, "tmp"), HOME=os.path.join(work, "tmp"), PYTHONUNBUFFERED="1")
    if mutation:
        env["ERI_SELFTEST_BREAK_SCRUB"] = "1"
    t0 = time.time()
    r = subprocess.run([sys.executable, "-m", "browser_agent.credential_selftest", "--child", work, json.dumps(vals)],
                       env=env, capture_output=True, timeout=900)
    sys.stdout.write(r.stdout.decode("utf-8", "replace"))
    sys.stderr.write(r.stderr.decode("utf-8", "replace")[-3000:])
    fails = 0 if (r.returncode == 0 or mutation) else 1
    print(f"scenarios: {'ok' if r.returncode == 0 else ('expected to fail' if mutation else 'FAILED')} ({time.time() - t0:.0f} s)")
    # positive control: the grep must find the values where they legitimately are
    try:
        with open(os.path.join(root, "site-posted.json"), "rb") as f:
            control = f.read()
    except OSError:
        control = b""
    found = scan("control", control, nd)
    ctrl_ok = {"control: username", "control: password"} <= set(found)
    print(f"{'ok  ' if ctrl_ok else 'FAIL'} positive control: the grep finds the values in the fake site's own record")
    fails += 0 if ctrl_ok else 1
    hits: List[str] = []
    hits += scan("child stdout", r.stdout, nd) + scan("child stderr", r.stderr, nd)
    nfiles = 0
    for dirpath, _, files in os.walk(work):
        for fn in files:
            path = os.path.join(dirpath, fn)
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            nfiles += 1
            hits += scan(os.path.relpath(path, work), data, nd)
    outs = os.path.join(work, "outputs.json")
    print(f"scanned: child stdout/stderr, {nfiles} files under the work dir (outputs, logs, identity, pairings, temp, "
          f"Chromium profile), forms: raw / JSON / URL / base64 x3")
    if not os.path.exists(outs):
        hits.append("outputs.json missing (the child died early)")
    if mutation:
        print(f"{'ok  ' if hits else 'FAIL'} NEGATIVE CONTROL: a leaky agent leaves {len(hits)} hits "
              f"({', '.join(sorted({h.split(':')[0] for h in hits})[:4])})")
        fails += 0 if hits else 1
    else:
        print(f"{'ok  ' if not hits else 'FAIL'} CANARY: {len(hits)} hits")
        for h in hits[:20]:
            print("     ", h)
        fails += 1 if hits else 0
    subprocess.run(["rm", "-rf", root])
    print(f"{'ok' if not fails else 'FAILED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        try:
            rc = asyncio.run(child(sys.argv[2], json.loads(sys.argv[3])))
        except BaseException as e:  # noqa: BLE001 - the parent greps this output: type only
            print(f"FAIL child crashed: {type(e).__name__}", flush=True)
            rc = 1
        os._exit(rc)
    sys.exit(parent(mutation="--mutation-control" in sys.argv))
