# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §580 + §771 phase 1: remote control of the eri CLI (assist/code/cli_remote.py). Fictional people only."""
import json
import pathlib
import re
import time

import httpx
import pytest

from assist import model_registry
from assist.code import cli_remote, cli_sync

from conftest import bearer

SECRET = "s" * 40
WEB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "erin@example.org", "X-Brain-Identity-Source": "oidc"}
LAN = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "erin@example.org", "X-Brain-Identity-Source": "lan"}
NOSRC = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "erin@example.org"}
CLI = bearer("sbmcp_cli")
PHONE = bearer("sbmcp_phone")
CLEO_WEB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "cleo@example.org", "X-Brain-Identity-Source": "oidc"}
SID = "11111111-aaaa-bbbb-cccc-000000000001"


@pytest.fixture
def remote(fake, tmp_path, monkeypatch):
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "erin,cleo",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_CLI_STORE": str(tmp_path / "cli.sqlite"),
                 "CODE_WATCH": "0", "MODEL_REGISTRY_FILE": "", "CODE_CLI_SYNC": "1", "CODE_CLI_REMOTE": "1",
                 "ASSIST_PROXY_SECRET": SECRET, "ASSIST_LAN_IDENTITY": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("CODE_TOKEN_NAMES", raising=False)
    model_registry.reset()
    cli_sync.reset()
    cli_remote.reset()
    fake.users = [{"user_id": "erin", "display_name": "Erin", "kind": "human"},
                  {"user_id": "cleo", "display_name": "Cleo", "kind": "human"}]
    fake.add_token("sbmcp_cli", "erin+family", ["erin", "family"], name="eri-cli-erin-mac")
    fake.add_token("sbmcp_cli_oidc", "erin+family", ["erin", "family"], name="app-erin-eri-cli-pc")
    fake.add_token("sbmcp_phone", "erin+family", ["erin", "family"], name="app-erin")
    fake.add_token("sbmcp_cleocli", "cleo+family", ["cleo", "family"], name="eri-cli-cleo-mac")

    def by_email(req):
        from urllib.parse import unquote
        return httpx.Response(200, json={"erin@example.org": {"user_id": "erin", "scopes": ["erin", "family"]},
                                         "cleo@example.org": {"user_id": "cleo", "scopes": ["cleo", "family"]}}
                              .get(unquote(req.url.path.rsplit("/", 1)[-1]), {"user_id": None, "scopes": []}))
    for e in ("erin@example.org", "cleo@example.org"):
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email
    yield
    cli_remote.reset()
    cli_sync.reset()


def arm(client, headers=CLI, name="mac"):
    r = client.post("/v1/code/cli/remote/arm", headers=headers, json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()


def mh(headers, secret):
    return {**headers, "X-ERI-Machine": secret}


def poll(client, a, headers=CLI, sid=SID, wait=0):
    return client.get(f"/v1/code/cli/remote/poll?sid={sid}&wait={wait}", headers=mh(headers, a["secret"]))


def live(client, a=None, headers=CLI):
    a = a or arm(client, headers)
    assert poll(client, a, headers).status_code == 200
    return a, cli_sync._store_id("erin", "eri-cli-erin-mac", SID) if headers is CLI else None


def send(client, mid, session, text="hello", nonce="nonce-0001", headers=WEB):
    return client.post(f"/v1/code/cli/remote/machines/{mid}/message", headers=headers,
                       json={"session": session, "text": text, "nonce": nonce})


def test_off_by_default(client, remote, monkeypatch):
    monkeypatch.delenv("CODE_CLI_REMOTE")
    assert client.get("/v1/code/cli/remote/config", headers=CLI).json() == {"enabled": False}
    assert client.post("/v1/code/cli/remote/arm", headers=CLI, json={}).status_code == 404
    assert client.get("/v1/code/cli/remote/machines", headers=WEB).status_code == 404
    monkeypatch.setenv("CODE_CLI_REMOTE", "1")
    monkeypatch.delenv("CODE_CLI_SYNC")           # needs the mirror too
    assert client.get("/v1/code/cli/remote/config", headers=CLI).json() == {"enabled": False}


def test_arm_poll_send_deliver_ack(client, remote):
    a = arm(client)
    assert a["secret"].startswith("ecm1.") and a["machine_id"].startswith("m_")
    assert poll(client, a).json()["messages"] == []
    ms = client.get("/v1/code/cli/remote/machines", headers=PHONE).json()["results"]     # read: any client of the owner
    assert ms[0]["online"] and ms[0]["armed"] and ms[0]["read_only"] and ms[0]["state"] == "idle" and "secret" not in str(ms)
    session = ms[0]["session"]
    assert session == cli_sync._store_id("erin", "eri-cli-erin-mac", SID)
    r = send(client, a["machine_id"], session, "list the files")
    assert r.status_code == 200 and r.json()["status"] == "queued"
    got = poll(client, a).json()["messages"]
    assert got == [{"id": r.json()["id"], "session": SID, "kind": "prompt", "text": "list the files"}]
    assert poll(client, a).json()["messages"] == []                  # handed out once
    assert client.post(f"/v1/code/cli/remote/messages/{got[0]['id']}/ack", headers=mh(CLI, a["secret"]),
                       json={"status": "accepted"}).status_code == 200
    st = client.get(f"/v1/code/cli/remote/machines/{a['machine_id']}/messages", headers=PHONE).json()["results"]
    assert st[0]["status"] == "accepted" and st[0]["chars"] == len("list the files") and "text" not in st[0]


def test_only_the_owners_own_clients_may_drive(client, remote, fake):
    a, session = live(client)
    mid = a["machine_id"]
    fake.add_token("sbmcp_agent", "erin+family", ["erin", "family"], name="hermes-agent")
    for who, hdr in {"cli": CLI, "lan": LAN, "proxy without source": NOSRC, "no auth": {}, "agent": bearer("sbmcp_agent")}.items():
        r = send(client, mid, session, nonce=f"nonce-{who.replace(chr(32), chr(95))}-1", headers=hdr)
        assert r.status_code in (401, 403), (who, r.status_code)
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/revoke", headers=CLI).status_code == 403
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/revoke", headers=LAN).status_code in (401, 403)
    assert send(client, mid, session, nonce="nonce-web-1").status_code == 200
    assert send(client, mid, session, nonce="nonce-phone-1", headers=PHONE).status_code == 200      # the app of the same person
    cfg = client.get("/v1/code/cli/remote/config", headers=PHONE).json()
    assert cfg["can_drive"] and not cfg["web_sender"]
    assert not client.get("/v1/code/cli/remote/config", headers=CLI).json()["can_drive"]


def test_no_other_person_can_see_or_send(client, remote, fake):
    a, session = live(client)
    mid = a["machine_id"]
    r = send(client, mid, session, headers=CLEO_WEB)
    assert r.status_code == 404
    fake.add_token("sbmcp_cleophone", "cleo+family", ["cleo", "family"], name="app-cleo")
    assert send(client, mid, session, nonce="nonce-cleo-02", headers=bearer("sbmcp_cleophone")).status_code == 404
    assert client.get("/v1/code/cli/remote/machines", headers=CLEO_WEB).json()["results"] == []
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/revoke", headers=CLEO_WEB).status_code == 404


def test_a_phone_token_is_not_a_machine(client, remote):
    assert client.post("/v1/code/cli/remote/arm", headers=PHONE, json={}).status_code == 403
    assert client.post("/v1/code/cli/remote/arm", headers=WEB, json={}).status_code == 403
    assert arm(client, bearer("sbmcp_cli_oidc"))["machine_id"]               # `app-<owner>-eri-cli-*` is a CLI login


def test_the_payload_has_no_way_to_ask_for_more(client, remote):
    a, session = live(client)
    base = {"session": session, "text": "x", "nonce": "nonce-extra-1"}
    for extra in ({"mode": "bypass"}, {"command": "rm -rf /"}, {"tool": "bash"}, {"access": "auto"}):
        r = client.post(f"/v1/code/cli/remote/machines/{a['machine_id']}/message", headers=WEB, json={**base, **extra})
        assert r.status_code == 422, extra


def test_limits_and_hygiene(client, remote):
    a, session = live(client)
    mid = a["machine_id"]
    assert send(client, mid, session, "x" * 4001).status_code == 422
    assert send(client, mid, session, "\x00\x07 \x1b").status_code == 422                   # only control chars
    secret = "token ghp_" + "A" * 30
    assert send(client, mid, session, secret, nonce="nonce-leak-1").json()["error"]["code"] == "remote.secret"
    r = send(client, mid, session, "hi\x1b[2Jthere", nonce="nonce-ctrl-1")
    assert r.status_code == 200
    assert poll(client, a).json()["messages"][0]["text"] == "hi[2Jthere"                    # control characters gone
    # idempotent by nonce
    r1 = send(client, mid, session, "once", nonce="nonce-dup-0001")
    r2 = send(client, mid, session, "once", nonce="nonce-dup-0001")
    assert r1.json()["id"] == r2.json()["id"] and r2.json().get("duplicate")


def test_queue_and_rate_caps(client, remote):
    a, session = live(client)
    mid = a["machine_id"]
    for i in range(3):
        assert send(client, mid, session, f"m{i}", nonce=f"nonce-q-000{i}").status_code == 200
    assert send(client, mid, session, "m3", nonce="nonce-q-0003").json()["error"]["code"] == "remote.busy"
    cli_remote.reset()
    # 10 a minute per person
    a2 = a
    codes = []
    for i in range(12):
        poll(client, a2)                                   # drain
        codes.append(send(client, mid, session, f"r{i}", nonce=f"nonce-r-{i:04d}").status_code)
        poll(client, a2)
    assert 429 in codes


def test_never_queued_for_later(client, remote, monkeypatch):
    a, session = live(client)
    mid = a["machine_id"]
    r = send(client, mid, session, "go", nonce="nonce-ttl-0001")
    assert r.status_code == 200
    real = time.time
    with monkeypatch.context() as m:
        m.setattr(cli_remote.time, "time", lambda: real() + 120)             # past the TTL
        assert poll(client, a).json()["messages"] == []
    st = client.get(f"/v1/code/cli/remote/machines/{mid}/messages", headers=PHONE).json()["results"]
    assert st[0]["status"] == "expired"


def test_offline_machine_is_a_409(client, remote, monkeypatch):
    a, session = live(client)
    real = time.time
    monkeypatch.setattr(cli_remote.time, "time", lambda: real() + 300)
    r = send(client, a["machine_id"], session, nonce="nonce-off-0001")
    assert r.status_code == 409 and r.json()["error"]["code"] == "remote.offline"


def test_only_the_live_session_can_be_named(client, remote):
    a, session = live(client)
    other = cli_sync._store_id("erin", "eri-cli-erin-mac", "22222222-aaaa-bbbb-cccc-000000000002")
    r = send(client, a["machine_id"], other, nonce="nonce-sess-0001")
    assert r.status_code == 409 and r.json()["error"]["code"] == "remote.not_live"
    r = send(client, a["machine_id"], "not-a-session", nonce="nonce-sess-0002")
    assert r.status_code == 422


def test_revoke_kills_the_machine_at_once(client, remote):
    a, session = live(client)
    mid = a["machine_id"]
    send(client, mid, session, "pending", nonce="nonce-rev-0001")
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/revoke", headers=PHONE).status_code == 200   # «Scollega» from the app
    assert poll(client, a).status_code == 403                                 # the CLI stops
    assert send(client, mid, session, nonce="nonce-rev-0002").status_code == 409
    again = client.post("/v1/code/cli/remote/arm", headers=CLI, json={})
    assert again.status_code == 403                                           # `eri remote enable` cannot undo a revoke
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/restore", headers=PHONE).status_code == 403    # web login only
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/restore", headers=WEB).status_code == 200
    b = arm(client)                                                           # allowed again, by the machine's own consent
    assert b["secret"] != a["secret"] and poll(client, a).status_code == 403  # the old secret stays dead
    st = client.get(f"/v1/code/cli/remote/machines/{mid}/messages", headers=PHONE).json()["results"]
    assert st[0]["status"] == "expired"


def test_the_machine_secret_is_required_and_rotates(client, remote):
    a = arm(client)
    assert client.get(f"/v1/code/cli/remote/poll?sid={SID}&wait=0", headers=CLI).status_code == 403
    assert client.get(f"/v1/code/cli/remote/poll?sid={SID}&wait=0", headers=mh(CLI, "ecm1.wrong")).status_code == 403
    b = arm(client)
    assert poll(client, a).status_code == 403 and poll(client, b).status_code == 200
    assert client.post("/v1/code/cli/remote/disarm", headers=mh(CLI, b["secret"])).status_code == 200
    assert poll(client, b).status_code == 403


def test_the_secret_is_stored_hashed_and_audit_has_no_content(client, remote, tmp_path):
    a, session = live(client)
    send(client, a["machine_id"], session, "the quick brown fox", nonce="nonce-aud-0001")
    poll(client, a)
    import sqlite3
    c = sqlite3.connect(tmp_path / "cli.sqlite")
    dump = "\n".join(str(r) for t in ("cli_machines", "cli_remote_audit") for r in c.execute(f"SELECT * FROM {t}"))
    assert a["secret"] not in dump and "quick brown fox" not in dump
    rows = client.get("/v1/code/cli/remote/audit", headers=PHONE).json()["results"]
    assert {"arm", "send", "deliver"} <= {r["action"] for r in rows}
    assert "fox" not in str(rows)


def test_a_cross_site_browser_is_refused(client, remote):
    a, session = live(client)
    r = client.post(f"/v1/code/cli/remote/machines/{a['machine_id']}/message",
                    headers={**WEB, "Origin": "https://evil.example", "Host": "assist.example"},
                    json={"session": session, "text": "x", "nonce": "nonce-xsite-01"})
    assert r.status_code == 403


# ── structure: this must never become something the model can call ───────────

def test_no_model_facing_module_imports_it():
    root = pathlib.Path(cli_remote.__file__).resolve().parents[1]
    offenders = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel in ("code/cli_remote.py", "code/__init__.py", "main.py", "crews/remote_slot.py"):
            continue
        if re.search(r"cli_remote", f.read_text(encoding="utf-8")):
            offenders.append(rel)
    assert offenders == []


def test_only_the_crews_runner_side_may_import_the_crew_remote_slot_and_the_runner():
    """`crews.remote_slot` is the one door to the machines and `crews.runner` drives it: besides the crews package, only the
    background-job body (via `crews.job`) and the scheduler's crew branch (`crews.schedule`) may import them (SPEC §854.4)."""
    root = pathlib.Path(cli_remote.__file__).resolve().parents[1]
    allowed = {"bgtasks.py", "schedules/runner.py"}
    offenders = []
    for f in root.rglob("*.py"):
        rel = f.relative_to(root).as_posix()
        if rel.startswith("crews/") or rel in allowed:
            continue
        if re.search(r"crews\.(remote_slot|runner)|from \.crews import[^\n]*\b(remote_slot|runner)\b|from \.+crews\.(remote_slot|runner)", f.read_text(encoding="utf-8")):
            offenders.append(rel)
    assert offenders == []
    for rel in allowed:                                   # and those two only reach it through the narrow modules
        src = (root / rel).read_text(encoding="utf-8")
        assert "remote_slot" not in src


def test_it_is_not_among_the_tools_the_model_sees():
    from assist import tools
    names = set(getattr(tools, "REGISTRY", {}) or {}) | set(getattr(tools, "SCHEMAS", {}) or {})
    assert not any("cli_remote" in n or "remote_control" in n for n in names)


# ── SPEC §771 phase 1: interrupt, mode, approvals, state, stream ─────────────

def live2(client, state="running", mode="classic"):
    """A machine that speaks protocol 2 (follows the session's permission mode)."""
    a = arm(client)
    r = client.get(f"/v1/code/cli/remote/poll?sid={SID}&wait=0&state={state}&mode={mode}&proto=2", headers=mh(CLI, a["secret"]))
    assert r.status_code == 200
    return a, cli_sync._store_id("erin", "eri-cli-erin-mac", SID)


def ctl(client, mid, session, nonce, headers=PHONE, **fields):
    return client.post(f"/v1/code/cli/remote/machines/{mid}/message", headers=headers,
                       json={"session": session, "nonce": nonce, **fields})


def open_q(client, a, command="npm test", kind="command"):
    r = client.post("/v1/code/cli/remote/requests", headers=mh(CLI, a["secret"]), json={"kind": kind, "command": command, "cwd": "/home/x/p"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def pollj(client, a, **q):
    qs = "&".join(f"{k}={v}" for k, v in {"sid": SID, "wait": 0, "proto": 2, **q}.items())
    return client.get(f"/v1/code/cli/remote/poll?{qs}", headers=mh(CLI, a["secret"])).json()


@pytest.fixture(autouse=True)
def _nonotify(monkeypatch):
    monkeypatch.setenv("CODE_CLI_REMOTE_NOTIFY", "0")
    monkeypatch.setenv("CODE_CLI_STREAM_TICK_S", "0.05")
    monkeypatch.setenv("CODE_CLI_STREAM_MAX_S", "0.6")


def test_state_rides_on_the_poll(client, remote, monkeypatch):
    a, session = live2(client, "running", "plan")
    m = client.get("/v1/code/cli/remote/machines", headers=PHONE).json()["results"][0]
    assert (m["state"], m["mode"], m["read_only"]) == ("running", "plan", False)
    assert m["modes"] == ["classic", "plan", "semi_auto", "full_auto"]
    pollj(client, a, state="idle")
    assert client.get("/v1/code/cli/remote/machines", headers=PHONE).json()["results"][0]["state"] == "idle"
    real = time.time
    monkeypatch.setattr(cli_remote.time, "time", lambda: real() + 130)               # stale > 2 min
    assert client.get("/v1/code/cli/remote/machines", headers=PHONE).json()["results"][0]["state"] == "offline"


def test_an_old_machine_only_takes_prompts(client, remote):
    a, session = live(client)                                                        # protocol 1
    assert ctl(client, a["machine_id"], session, "nonce-int-0001", kind="interrupt").status_code == 409
    assert ctl(client, a["machine_id"], session, "nonce-pro-0001", kind="prompt", text="hi").status_code == 200


def test_interrupt_goes_first_and_drops_queued_prompts(client, remote):
    a, session = live2(client)
    mid = a["machine_id"]
    assert ctl(client, mid, session, "nonce-p-00001", kind="prompt", text="one").status_code == 200
    r = ctl(client, mid, session, "nonce-i-00001", kind="interrupt")
    assert r.status_code == 200
    got = pollj(client, a)["messages"]
    assert [g["kind"] for g in got] == ["interrupt"]                                  # the queued prompt did not survive the stop
    assert "interrupt" in {x["action"] for x in client.get("/v1/code/cli/remote/audit", headers=PHONE).json()["results"]}


def test_mode_change_and_the_auto_confirmation(client, remote):
    a, session = live2(client)
    mid = a["machine_id"]
    assert ctl(client, mid, session, "nonce-m-00001", kind="mode", mode="plan").status_code == 200
    r = ctl(client, mid, session, "nonce-m-00002", kind="mode", mode="full_auto")
    assert r.status_code == 422 and r.json()["error"]["code"] == "remote.auto_confirm"
    assert ctl(client, mid, session, "nonce-m-00003", kind="mode", mode="semi_auto").status_code == 422
    assert ctl(client, mid, session, "nonce-m-00004", kind="mode", mode="full_auto", auto_confirmed=True).status_code == 200
    assert ctl(client, mid, session, "nonce-m-00005", kind="mode", mode="bypass").status_code == 422
    got = pollj(client, a)["messages"]
    assert [(g["kind"], g["mode"]) for g in got] == [("mode", "plan"), ("mode", "full_auto")]


def test_kinds_are_closed_and_exact(client, remote):
    a, session = live2(client)
    mid = a["machine_id"]
    bad = [{"kind": "prompt"}, {"kind": "prompt", "text": "x", "mode": "plan"}, {"kind": "interrupt", "text": "x"},
           {"kind": "answer", "decision": "allow"}, {"kind": "exec", "text": "x"}, {"kind": "mode", "mode": "plan", "command": "ls"},
           {"kind": "prompt", "text": "x", "remember": True}, {"kind": "prompt", "text": "x", "auto_confirmed": True}]
    for i, f in enumerate(bad):
        assert ctl(client, mid, session, f"nonce-bad-{i:04d}", **f).status_code == 422, f


def test_request_lifecycle_answer_wins_once(client, remote):
    a, session = live2(client)
    mid = a["machine_id"]
    rid = open_q(client, a, "pip install " + "ghp_" + "A" * 30)
    rs = client.get(f"/v1/code/cli/remote/machines/{mid}/requests", headers=PHONE).json()["results"]
    assert rs[0]["id"] == rid and rs[0]["status"] == "open" and 40 <= rs[0]["expires_in"] <= 45
    assert "ghp_" not in rs[0]["command"]                                              # masked before it is stored
    assert client.get("/v1/code/cli/remote/machines", headers=PHONE).json()["results"][0]["state"] == "waiting"
    assert ctl(client, mid, session, "nonce-a-00001", kind="answer", request_id=rid, decision="allow", remember=True).status_code == 200
    r2 = ctl(client, mid, session, "nonce-a-00002", kind="answer", request_id=rid, decision="deny")      # second answer
    assert r2.status_code == 409 and r2.json()["error"]["code"] == "remote.question_closed"
    got = pollj(client, a)["messages"]
    assert got[0]["kind"] == "answer" and got[0]["request_id"] == rid and got[0]["decision"] == "allow" and got[0]["remember"] is True
    assert client.get(f"/v1/code/cli/remote/machines/{mid}/requests?status=all", headers=PHONE).json()["results"][0]["status"] == "allowed"
    # the terminal answered first: the card closes and a late phone answer is refused
    rid2 = open_q(client, a)
    assert client.post(f"/v1/code/cli/remote/requests/{rid2}/resolve", headers=mh(CLI, a["secret"]), json={"decision": "deny"}).status_code == 200
    assert ctl(client, mid, session, "nonce-a-00003", kind="answer", request_id=rid2, decision="allow").json()["error"]["code"] == "remote.question_closed"
    assert ctl(client, mid, session, "nonce-a-00004", kind="answer", request_id="q_" + "0" * 20, decision="allow").status_code == 409


def test_request_expires_in_45s_and_expiry_is_a_deny(client, remote, monkeypatch):
    a, session = live2(client)
    mid = a["machine_id"]
    rid = open_q(client, a)
    real = time.time
    monkeypatch.setattr(cli_remote.time, "time", lambda: real() + 46)
    pollj(client, a)                                                                   # the machine keeps polling
    r = ctl(client, mid, session, "nonce-e-00001", kind="answer", request_id=rid, decision="allow")
    assert r.status_code == 409 and r.json()["error"]["code"] == "remote.question_closed"      # too late: never an allow
    rs = client.get(f"/v1/code/cli/remote/machines/{mid}/requests?status=all", headers=PHONE).json()["results"]
    assert rs[0]["status"] == "expired"
    assert "expire" in {x["action"] for x in client.get("/v1/code/cli/remote/audit", headers=PHONE).json()["results"]}


def test_request_ttl_env_is_bounded(monkeypatch):
    monkeypatch.setenv("CODE_CLI_REMOTE_Q_TTL", "5")
    assert cli_remote.q_ttl_s() == 10
    monkeypatch.setenv("CODE_CLI_REMOTE_Q_TTL", "999")
    assert cli_remote.q_ttl_s() == 120
    monkeypatch.delenv("CODE_CLI_REMOTE_Q_TTL")
    assert cli_remote.q_ttl_s() == 45


def test_requests_need_the_machine_secret_and_a_live_session(client, remote):
    a = arm(client)
    assert client.post("/v1/code/cli/remote/requests", headers=CLI, json={"command": "ls"}).status_code == 403
    assert client.post("/v1/code/cli/remote/requests", headers=PHONE, json={"command": "ls"}).status_code == 403
    r = client.post("/v1/code/cli/remote/requests", headers=mh(CLI, a["secret"]), json={"command": "ls"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "remote.not_live"
    live2(client)
    r = client.post("/v1/code/cli/remote/requests", headers=mh(CLI, a["secret"]), json={"command": "ls", "path": "/etc"})
    assert r.status_code == 422                                                         # closed shape


def test_revoke_closes_open_requests_and_the_secret(client, remote):
    a, session = live2(client)
    mid = a["machine_id"]
    rid = open_q(client, a)
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/revoke", headers=PHONE).status_code == 200
    rs = client.get(f"/v1/code/cli/remote/machines/{mid}/requests?status=all", headers=PHONE).json()["results"]
    assert rs[0]["id"] == rid and rs[0]["status"] == "expired"
    assert client.post("/v1/code/cli/remote/requests", headers=mh(CLI, a["secret"]), json={"command": "ls"}).status_code == 403


def test_audit_of_the_new_kinds_has_no_content(client, remote, tmp_path):
    a, session = live2(client)
    mid = a["machine_id"]
    rid = open_q(client, a, "rm -rf the-secret-folder")
    ctl(client, mid, session, "nonce-au-0001", kind="answer", request_id=rid, decision="deny")
    ctl(client, mid, session, "nonce-au-0002", kind="mode", mode="plan")
    ctl(client, mid, session, "nonce-au-0003", kind="interrupt")
    rows = client.get("/v1/code/cli/remote/audit", headers=PHONE).json()["results"]
    assert {"request", "answer", "mode", "interrupt"} <= {r["action"] for r in rows}
    assert "the-secret-folder" not in str(rows)


def seed_mirror(client, n=3):
    ev = [{"id": f"e{i}", "seq": i, "kind": "message", "body": {"role": "user", "text": f"m{i}"}} for i in range(n)]
    r = client.post(f"/v1/code/cli/ingest/{SID}", headers=CLI, json={"session": {"title": "t"}, "events": ev})
    assert r.status_code == 200, r.text


def sse(client, session, headers=PHONE, extra=None):
    out, cur = [], {}
    with client.stream("GET", f"/v1/code/cli/sessions/{session}/stream", headers={**headers, **(extra or {})}) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line == "":
                if cur:
                    out.append(cur)
                cur = {}
            elif not line.startswith((":", "retry")):
                k, _, v = line.partition(": ")
                cur[k] = v
    return out


def test_stream_replays_and_resumes_from_last_event_id(client, remote):
    import json as _j
    a, session = live2(client)
    seed_mirror(client)
    evs = sse(client, session)
    mirror = [e for e in evs if e["event"] == "mirror"]
    assert [e["id"] for e in mirror] == ["0", "1", "2"] and _j.loads(mirror[1]["data"])["body"]["text"] == "m1"
    st = _j.loads([e for e in evs if e["event"] == "state"][0]["data"])
    assert st["state"] == "running" and st["can_drive"] and st["online"]
    again = [e for e in sse(client, session, extra={"Last-Event-ID": "1"}) if e["event"] == "mirror"]
    assert [e["id"] for e in again] == ["2"]                                            # nothing repeated, nothing lost
    assert [e for e in sse(client, session, extra={"Last-Event-ID": "2"}) if e["event"] == "mirror"] == []


def test_stream_carries_requests_and_acks_and_tells_the_machine_someone_watches(client, remote):
    import json as _j
    a, session = live2(client)
    seed_mirror(client, 1)
    rid = open_q(client, a)
    ctl(client, a["machine_id"], session, "nonce-s-00001", kind="prompt", text="hello")
    evs = sse(client, session)
    req = [_j.loads(e["data"]) for e in evs if e["event"] == "request"]
    assert req and req[0]["id"] == rid and req[0]["status"] == "open" and "expires_in" in req[0]
    assert any(e["event"] == "ack" and _j.loads(e["data"])["status"] == "queued" for e in evs)
    assert _j.loads([e for e in evs if e["event"] == "state"][0]["data"])["state"] == "waiting"
    w = pollj(client, a)
    assert w["watch"] is True and w["flush_s"] == 2                                      # the stream was just open
    cli_remote._watch.clear()
    w = pollj(client, a)
    assert w["watch"] is False and w["flush_s"] == 10


def test_stream_is_the_owners_alone(client, remote):
    a, session = live2(client)
    seed_mirror(client, 1)
    assert client.get(f"/v1/code/cli/sessions/{session}/stream", headers=CLEO_WEB).status_code == 404
    assert client.get(f"/v1/code/cli/sessions/{session}/stream").status_code in (401, 403)
    assert client.get(f"/v1/code/cli/sessions/{session}/events?after=-1", headers=PHONE).status_code == 200   # the poll fallback stays


def test_stream_off_when_the_feature_is_off(client, remote, monkeypatch):
    a, session = live2(client)
    seed_mirror(client, 1)
    monkeypatch.delenv("CODE_CLI_REMOTE")
    assert client.get(f"/v1/code/cli/sessions/{session}/stream", headers=PHONE).status_code == 404


def test_board_messages_are_closed_rate_limited_and_audited_without_text(client, remote):
    """SPEC §779.4: the phone drives a terminal's session board with the closed op set, ids and text only."""
    a, session = live2(client)
    mid = a["machine_id"]
    ops = [{"op": "add", "title": "Write the handler", "prompt": "SECRET-LOOKING-BODY"}, {"op": "run"}]
    r = ctl(client, mid, session, "nonce-b-00001", kind="board", rev=0, ops=ops)
    assert r.status_code == 200, r.text
    got = pollj(client, a)["messages"]
    assert got[0]["kind"] == "board" and got[0]["rev"] == 0 and got[0]["ops"] == ops
    rows = client.get("/v1/code/cli/remote/audit", headers=PHONE).json()["results"]
    row = next(x for x in rows if x["action"].startswith("board."))
    assert "SECRET-LOOKING-BODY" not in json.dumps(rows) and "Write the handler" not in json.dumps(rows)   # lengths only
    assert row["action"] == "board.add" and "add::" in row["detail"]
    assert ctl(client, mid, session, "nonce-pp-0001", kind="board", rev=0, ops=[{"op": "edit", "card": "c1", "parallel_ok": True}]).status_code == 200
    bad = [{"ops": [{"op": "exec", "command": "ls"}]}, {"ops": [{"op": "add", "title": "x", "command": "rm -rf /"}]},
           {"ops": [{"op": "edit", "card": "c1", "path": "/etc/passwd"}]}, {"ops": []}, {"rev": 0}, {"ops": [{"op": "run"}] * 21}]
    for i, f in enumerate(bad):
        assert ctl(client, mid, session, f"nonce-bb-{i:04d}", kind="board", **{"rev": 0, **f}).status_code == 422, f
    assert ctl(client, mid, session, "nonce-bt-0001", kind="board", rev=0, ops=[{"op": "run"}], text="x").status_code == 422


def test_a_board_drag_does_not_starve_approvals(client, remote):
    a, session = live2(client)
    mid = a["machine_id"]
    for i in range(cli_remote.MAX_CONTROL_QUEUED):                               # the control queue is full ...
        assert ctl(client, mid, session, f"nonce-c-{i:05d}", kind="mode", mode="plan").status_code == 200
    # ... and board messages still go through, in their own bucket and queue
    assert ctl(client, mid, session, "nonce-bd-0001", kind="board", rev=0, ops=[{"op": "run"}]).status_code == 200


# ── SPEC §854.4: a crew's remote slot ────────────────────────────────────────

def _erin(name="app-erin", **kw):
    from assist.auth import Principal
    return Principal("erin", ("erin", "family"), name, "erin+family", **kw)


def test_crew_optin_is_web_login_only_and_off_by_default(client, remote):
    a, session = live(client)
    mid = a["machine_id"]
    assert client.get("/v1/code/cli/remote/machines", headers=PHONE).json()["results"][0]["crew_ok"] is False
    for h in (PHONE, LAN, NOSRC, CLI):                    # no phone, no LAN, no unproven proxy identity, never a machine
        assert client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=h, json={"enabled": True}).status_code == 403
    r = client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=WEB, json={"enabled": True})
    assert r.status_code == 200 and r.json()["machine"]["crew_ok"] is True
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=CLEO_WEB, json={"enabled": True}).status_code == 404
    with pytest.raises(Exception):
        client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=WEB, json={"enabled": True, "x": 1}).raise_for_status()


def test_crew_cannot_drive_without_the_machine_optin_or_as_a_stranger(client, remote):
    import asyncio
    from assist.errors import ApiError
    a, session = live(client)
    client.get(f"/v1/code/cli/remote/poll?sid={SID}&wait=0&proto=2&state=idle&mode=classic", headers=mh(CLI, a["secret"]))
    mid = a["machine_id"]
    with pytest.raises(ApiError) as e:
        asyncio.run(cli_remote.crew_drive(_erin(), mid, "x"))
    assert e.value.code == "remote.crew_not_allowed"
    client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=WEB, json={"enabled": True})
    with pytest.raises(ApiError) as e:                      # unrestricted: ERI Code's own gate (or ours) refuses
        asyncio.run(cli_remote.crew_drive(_erin(unrestricted=True), mid, "x"))
    assert e.value.code in ("remote.not_allowed", "code.forbidden")
    from assist.auth import Principal
    with pytest.raises(ApiError) as e:                      # another person's principal: not found, never «not allowed»
        asyncio.run(cli_remote.crew_drive(Principal("cleo", ("cleo",), "app-cleo", "cleo"), mid, "x"))
    assert e.value.code == "remote.not_found"
    with pytest.raises(ApiError) as e:
        asyncio.run(cli_remote.crew_drive(_erin(), mid, "x", mode="yolo"))
    assert e.value.code == "remote.bad_mode"
    with pytest.raises(ApiError) as e:                      # the automatic modes need the explicit confirmation, as in ERI Code
        asyncio.run(cli_remote.crew_drive(_erin(), mid, "x", mode="full_auto"))
    assert e.value.code == "remote.auto_confirm"


def test_crew_drive_sends_the_mode_then_the_prompt_and_returns_the_answer(client, remote):
    import asyncio
    import json as _json
    a, session = live(client)
    mid = a["machine_id"]
    client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=WEB, json={"enabled": True})
    pollj_ = lambda **q: client.get(f"/v1/code/cli/remote/poll?sid={SID}&wait=0&proto=2&" + "&".join(f"{k}={v}" for k, v in q.items()),
                                    headers=mh(CLI, a["secret"]))
    pollj_(state="idle", mode="classic")

    async def machine():
        # plays the CLI: takes what is queued, acks it, says it is running, then idle with an answer in the mirror
        seen = []
        for _ in range(200):
            await asyncio.sleep(0.01)
            rows = cli_remote._q("SELECT id, kind, status FROM cli_remote_inbox WHERE machine_id=?", (mid,))
            for r in rows:
                if r["status"] == "queued":
                    cli_remote._exec("UPDATE cli_remote_inbox SET status='accepted' WHERE id=?", (r["id"],))
                    seen.append(r["kind"])
                    if r["kind"] == "prompt":
                        cli_remote._exec("UPDATE cli_machines SET state='running' WHERE id=?", (mid,))
                        await asyncio.sleep(0.05)
                        c = cli_sync._db()
                        with c:
                            c.execute("INSERT INTO cli_events (session_id,event_id,seq,ts,kind,body,bytes) VALUES (?,?,?,?,?,?,?)",
                                      (session, "e1", 5, 1.0, "message", _json.dumps({"role": "assistant", "text": "done: 3 files"}), 10))
                        c.close()
                        cli_remote._exec("UPDATE cli_machines SET state='idle' WHERE id=?", (mid,))
                        return seen
        return seen

    async def both():
        m = asyncio.ensure_future(machine())
        out = await cli_remote.crew_drive(_erin(), mid, "run the tests", mode="plan", timeout_s=20, poll_s=0.02)
        return out, await m
    out, seen = asyncio.run(both())
    assert out == "done: 3 files" and seen == ["mode", "prompt"]          # the consent mode first, then the prompt
    audit = client.get("/v1/code/cli/remote/audit", headers=PHONE).json()
    acts = [x["action"] for x in (audit.get("results") or audit.get("audit") or [])]
    assert "crew.send" in acts and "crew.mode" in acts and "run the tests" not in str(audit)


def test_crew_drive_times_out_and_interrupts(client, remote):
    import asyncio
    from assist.errors import ApiError
    a, session = live(client)
    mid = a["machine_id"]
    client.get(f"/v1/code/cli/remote/poll?sid={SID}&wait=0&proto=2&state=idle&mode=classic", headers=mh(CLI, a["secret"]))
    client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=WEB, json={"enabled": True})
    with pytest.raises(ApiError) as e:
        asyncio.run(cli_remote.crew_drive(_erin(), mid, "x", timeout_s=0.2, poll_s=0.05))
    assert e.value.code == "remote.crew_timeout"
    kinds = [r["kind"] for r in cli_remote._q("SELECT kind FROM cli_remote_inbox WHERE machine_id=?", (mid,))]
    assert "interrupt" in kinds


def test_crew_needs_a_machine_that_speaks_protocol_2(client, remote):
    import asyncio
    from assist.errors import ApiError
    a, session = live(client)                                   # polled without `proto`: protocol 1 (prompts only)
    mid = a["machine_id"]
    client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=WEB, json={"enabled": True})
    with pytest.raises(ApiError) as e:
        asyncio.run(cli_remote.crew_drive(_erin(), mid, "x"))
    assert e.value.code == "remote.unsupported"


def test_the_machines_previous_mode_is_put_back_even_after_a_timeout_and_the_audit_names_the_crew(client, remote):
    import asyncio
    from assist.errors import ApiError
    a, session = live(client)
    mid = a["machine_id"]
    client.get(f"/v1/code/cli/remote/poll?sid={SID}&wait=0&proto=2&state=idle&mode=semi_auto", headers=mh(CLI, a["secret"]))
    client.post(f"/v1/code/cli/remote/machines/{mid}/crew", headers=WEB, json={"enabled": True})
    with pytest.raises(ApiError) as e:
        asyncio.run(cli_remote.crew_drive(_erin(), mid, "x", mode="plan", timeout_s=0.2, poll_s=0.05, ref="crew=cr_x run=r1"))
    assert e.value.code == "remote.crew_timeout"
    rows = cli_remote._q("SELECT kind, payload FROM cli_remote_inbox WHERE machine_id=? ORDER BY ts", (mid,))
    modes = [json.loads(r["payload"])["mode"] for r in rows if r["kind"] == "mode"]
    assert modes == ["plan", "semi_auto"]                          # asked for plan, then the person's own semi_auto is back
    audit = client.get("/v1/code/cli/remote/audit", headers=PHONE).json()
    rows_ = audit.get("results") or audit.get("audit") or []
    assert any(x["action"] == "crew.mode" and "crew=cr_x run=r1" in (x.get("detail") or "") for x in rows_)
    assert any("restore" in (x.get("detail") or "") for x in rows_) and "x" not in [x.get("detail") for x in rows_ if x["action"] == "crew.send"]
