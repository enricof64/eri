"""SPEC §580: remote control of the eri CLI, phase 1 (assist/code/cli_remote.py). Fictional people only."""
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
    assert poll(client, a).json() == {"messages": []}
    ms = client.get("/v1/code/cli/remote/machines", headers=PHONE).json()["results"]     # read: any client of the owner
    assert ms[0]["online"] and ms[0]["armed"] and ms[0]["read_only"] and "secret" not in str(ms)
    session = ms[0]["session"]
    assert session == cli_sync._store_id("erin", "eri-cli-erin-mac", SID)
    r = send(client, a["machine_id"], session, "list the files")
    assert r.status_code == 200 and r.json()["status"] == "queued"
    got = poll(client, a).json()["messages"]
    assert got == [{"id": r.json()["id"], "session": SID, "text": "list the files"}]
    assert poll(client, a).json() == {"messages": []}                  # handed out once
    assert client.post(f"/v1/code/cli/remote/messages/{got[0]['id']}/ack", headers=mh(CLI, a["secret"]),
                       json={"status": "accepted"}).status_code == 200
    st = client.get(f"/v1/code/cli/remote/machines/{a['machine_id']}/messages", headers=PHONE).json()["results"]
    assert st[0]["status"] == "accepted" and st[0]["chars"] == len("list the files") and "text" not in st[0]


def test_only_the_web_login_may_send(client, remote):
    a, session = live(client)
    mid = a["machine_id"]
    for who, hdr in {"phone": PHONE, "cli": CLI, "lan": LAN, "proxy without source": NOSRC, "no auth": {}}.items():
        r = send(client, mid, session, nonce=f"nonce-{who.replace(chr(32), chr(95))}-1", headers=hdr)
        assert r.status_code in (401, 403), (who, r.status_code)
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/revoke", headers=PHONE).status_code == 403
    assert send(client, mid, session, nonce="nonce-web-1").status_code == 200


def test_no_other_person_can_see_or_send(client, remote):
    a, session = live(client)
    mid = a["machine_id"]
    r = send(client, mid, session, headers=CLEO_WEB)
    assert r.status_code == 404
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
        assert poll(client, a).json() == {"messages": []}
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
    assert client.post(f"/v1/code/cli/remote/machines/{mid}/revoke", headers=WEB).status_code == 200
    assert poll(client, a).status_code == 403                                 # the CLI stops
    assert send(client, mid, session, nonce="nonce-rev-0002").status_code == 409
    again = client.post("/v1/code/cli/remote/arm", headers=CLI, json={})
    assert again.status_code == 403                                           # `eri remote enable` cannot undo a revoke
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
        if rel in ("code/cli_remote.py", "code/__init__.py", "main.py"):
            continue
        if re.search(r"cli_remote", f.read_text(encoding="utf-8")):
            offenders.append(rel)
    assert offenders == []


def test_it_is_not_among_the_tools_the_model_sees():
    from assist import tools
    names = set(getattr(tools, "REGISTRY", {}) or {}) | set(getattr(tools, "SCHEMAS", {}) or {})
    assert not any("cli_remote" in n or "remote_control" in n for n in names)
