# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §253: the eri CLI's sessions mirrored read-only (assist/code/cli_sync.py)."""
import pytest

from assist import model_registry
from assist.code import cli_sync

from conftest import bearer

CLI = bearer("sbmcp_cli")
CLI2 = bearer("sbmcp_cli2")
APP = bearer("sbmcp_app")
CLEO = bearer("sbmcp_cleo")
CLEO_CLI = bearer("sbmcp_cleocli")
SID = "11111111-aaaa-bbbb-cccc-000000000001"


@pytest.fixture
def sync(fake, tmp_path, monkeypatch):
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "erin,cleo",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_CLI_STORE": str(tmp_path / "cli.sqlite"),
                 "CODE_WATCH": "0", "MODEL_REGISTRY_FILE": "", "CODE_CLI_SYNC": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("CODE_TOKEN_NAMES", raising=False)
    model_registry.reset()
    cli_sync.reset()
    fake.add_token("sbmcp_cli", "erin+family", ["erin", "family"], name="eri-cli-erin-mac")
    fake.add_token("sbmcp_cli2", "erin+family", ["erin", "family"], name="eri-cli-erin-pc")
    fake.add_token("sbmcp_app", "erin+family", ["erin", "family"], name="app-erin")
    fake.add_token("sbmcp_cleo", "cleo+family", ["cleo", "family"], name="app-cleo")
    fake.add_token("sbmcp_hermes", "erin+family", ["erin", "family"], name="hermes-erin")
    fake.add_token("sbmcp_cleocli", "cleo+family", ["cleo", "family"], name="eri-cli-cleo-mac")
    yield
    cli_sync.reset()


def ev(i, kind="message", **body):
    return {"id": f"e{i}", "seq": i, "kind": kind, "body": body or {"role": "user", "text": f"hello {i}"}}


def post(client, events, headers=CLI, sid=SID, **session):
    return client.post(f"/v1/code/cli/ingest/{sid}", headers=headers,
                       json={"session": {"title": "t", "cwd": "~/proj", "machine_name": "mac", **session}, "events": events})


def test_off_by_default(client, sync, monkeypatch):
    monkeypatch.delenv("CODE_CLI_SYNC")
    assert client.get("/v1/code/cli/sync/config", headers=CLI).json() == {"enabled": False}
    assert post(client, [ev(0)]).status_code == 404
    assert client.get("/v1/code/sessions?include=cli", headers=APP).status_code == 200


def test_upload_is_idempotent_and_resumable(client, sync):
    r = post(client, [ev(0), ev(1)])
    assert r.status_code == 200 and r.json()["accepted"] == 2 and r.json()["last_seq"] == 1
    r = post(client, [ev(1), ev(2)])
    assert r.json()["accepted"] == 1 and r.json()["duplicate"] == 1 and r.json()["last_seq"] == 2
    assert client.get(f"/v1/code/cli/ingest/{SID}", headers=CLI).json() == {"last_seq": 2}
    unknown = "22222222-aaaa-bbbb-cccc-000000000002"
    assert client.get(f"/v1/code/cli/ingest/{unknown}", headers=CLI).json() == {"last_seq": -1}


def test_listed_and_read_by_the_owner_from_any_client(client, sync):
    post(client, [ev(0), ev(1, "tool_call", tool="bash", args={"command": "ls"})])
    rows = client.get("/v1/code/cli/sessions", headers=APP).json()["results"]
    assert len(rows) == 1 and rows[0]["origin"] == "cli" and rows[0]["read_only"] and rows[0]["machine"] == "mac"
    sid = rows[0]["id"]
    assert sid.startswith("cli-") and SID not in sid
    evs = client.get(f"/v1/code/cli/sessions/{sid}/events?after=0", headers=APP).json()["results"]
    assert [e["seq"] for e in evs] == [1] and evs[0]["body"]["tool"] == "bash"


def test_existing_list_only_with_include_cli(client, sync):
    post(client, [ev(0)])
    plain = client.get("/v1/code/sessions", headers=APP).json()["results"]
    assert plain == []
    with_cli = client.get("/v1/code/sessions?include=cli", headers=APP).json()["results"]
    assert [r["origin"] for r in with_cli] == ["cli"]


def test_every_code_session_route_refuses_a_cli_id(client, sync):
    post(client, [ev(0)])
    sid = client.get("/v1/code/cli/sessions", headers=APP).json()["results"][0]["id"]
    base = f"/v1/code/sessions/{sid}"
    calls = [("GET", ""), ("PATCH", ""), ("DELETE", ""), ("GET", "/events"), ("POST", "/model"), ("POST", "/advisor"),
             ("POST", "/message"), ("POST", "/files"), ("GET", "/shared"), ("POST", "/resume"), ("POST", "/abort"),
             ("POST", "/compact"), ("POST", "/net-access"), ("POST", "/host-access"), ("POST", "/direct-exec"),
             ("GET", "/diff"), ("POST", "/check"), ("GET", "/pr"), ("POST", "/merge"), ("POST", "/extend"),
             ("POST", "/approvals/x"), ("POST", "/finish"), ("GET", "/plan"), ("POST", "/plan/review"), ("POST", "/mode")]
    for m, tail in calls:
        r = client.request(m, base + tail, headers=APP, json={})
        assert r.status_code in (404, 405, 409, 422), (m, tail, r.status_code)
        assert r.status_code != 200, (m, tail)
        if r.status_code == 409:
            assert r.json()["error"]["code"] == "code.read_only" or "read" in r.text
    # the ones that name the session must say read-only, not hand it to a runner
    assert client.post(base + "/message", headers=APP, json={"text": "x"}).json()["error"]["code"] == "code.read_only"
    assert client.post(base + "/abort", headers=APP, json={}).json()["error"]["code"] == "code.read_only"


def test_isolation_between_people_and_machines(client, sync):
    post(client, [ev(0)])
    sid = client.get("/v1/code/cli/sessions", headers=APP).json()["results"][0]["id"]
    assert client.get("/v1/code/cli/sessions", headers=CLEO).json()["results"] == []
    assert client.get(f"/v1/code/cli/sessions/{sid}", headers=CLEO).status_code == 404
    assert client.get(f"/v1/code/cli/sessions/{sid}/events", headers=CLEO).status_code == 404
    assert client.delete(f"/v1/code/cli/sessions/{sid}", headers=CLEO).status_code == 404
    # the same Pi session id from another machine of the same person is another row
    post(client, [ev(0)], headers=CLI2)
    assert len(client.get("/v1/code/cli/sessions", headers=APP).json()["results"]) == 2
    # a person cannot overwrite another's by guessing: each uploader's key includes its own owner and machine
    post(client, [ev(0), ev(1)], headers=CLEO_CLI)
    assert len(client.get("/v1/code/cli/sessions", headers=CLEO).json()["results"]) == 1
    assert len(client.get("/v1/code/cli/sessions", headers=APP).json()["results"]) == 2


def test_any_code_client_of_the_owner_uploads_and_the_machine_comes_from_the_token(client, sync):
    # a CLI paired with a «Collega l'app» code carries an `app-<owner>` token, not an `eri-cli-` one
    assert post(client, [ev(0)], headers=APP).status_code == 200
    assert post(client, [ev(0)], headers=bearer("nope")).status_code == 401
    fake_hermes = bearer("sbmcp_hermes")
    # a token of the owner that is not one of the owner's ERI Code clients (a bot, an MCP server) does not upload
    assert post(client, [ev(0)], headers=fake_hermes).status_code == 403
    r = client.post(f"/v1/code/cli/ingest/{SID}", headers=CLI,
                    json={"session": {"machine": "someone-else", "owner": "cleo"}, "events": [ev(0)]})
    assert r.status_code == 200
    assert client.get("/v1/code/cli/sessions", headers=CLEO).json()["results"] == []


def test_server_refuses_what_still_looks_like_a_secret(client, sync):
    canary = "sbmcp_" + "a1b2c3d4e5f6a7b8"
    r = post(client, [ev(0), ev(1, role="user", text=f"token {canary}"),
                      ev(2, role="user", text="-----BEGIN OPENSSH PRIVATE KEY-----")])
    d = r.json()
    assert d["accepted"] == 1 and sorted(x["why"] for x in d["rejected"]) == ["secret", "secret"]
    sid = client.get("/v1/code/cli/sessions", headers=APP).json()["results"][0]["id"]
    dump = client.get(f"/v1/code/cli/sessions/{sid}/events", headers=APP).text
    assert canary not in dump and "PRIVATE KEY" not in dump
    assert client.post(f"/v1/code/cli/ingest/{SID}", headers=CLI, json={"session": {"title": canary}, "events": []}).status_code == 422


def test_caps_and_bad_shapes(client, sync, monkeypatch):
    r = post(client, [ev(0, role="assistant", text="x" * (cli_sync.MAX_EVENT_BYTES + 1)), ev(1, "weird"),
                      {"id": "bad id!", "seq": 2, "kind": "message", "body": {}}])
    assert r.status_code == 200 and r.json()["accepted"] == 0
    assert sorted(x["why"] for x in r.json()["rejected"]) == ["shape", "shape", "too_big"]
    assert post(client, [], sid="bad sid").status_code in (404, 422)
    assert client.post(f"/v1/code/cli/ingest/{SID}", headers=CLI,
                       json={"events": [ev(i) for i in range(cli_sync.MAX_BATCH + 1)]}).status_code == 422
    monkeypatch.setattr(cli_sync, "MAX_SESSION_BYTES", 100)
    assert post(client, [ev(9, role="user", text="y" * 200)]).status_code == 413


def test_rate_limit_counts_posts_only(client, sync):
    for _ in range(cli_sync.RATE_PER_MIN * 2):
        assert client.get(f"/v1/code/cli/ingest/{SID}", headers=CLI).status_code == 200
    codes = [post(client, []).status_code for _ in range(cli_sync.RATE_PER_MIN + 2)]
    assert codes[-1] == 429 and codes[0] == 200


def test_pi_session_ids_fit(client, sync):
    # Pi: uuidv7 by default, any [A-Za-z0-9._-] id starting and ending alphanumeric when asked for
    for sid in ("0194a3b2-7c1e-7a55-9d2f-3c4b5a6d7e8f", "a", "my.session_1", "x" * 80):
        assert post(client, [ev(0)], sid=sid).status_code == 200, sid
    for sid in ("-bad", "bad-", "a" * 81):
        assert post(client, [], sid=sid).status_code in (404, 422), sid


def test_all_spaces_list_includes_cli_rows(client, sync):
    post(client, [ev(0)])
    r = client.get("/v1/code/sessions?all_spaces=true&include=cli", headers=APP).json()["results"]
    assert [x["origin"] for x in r if x.get("origin")] == ["cli"]
    r = client.get("/v1/code/sessions?all_spaces=true", headers=APP).json()["results"]
    assert not [x for x in r if x.get("origin")]


def test_delete_and_purge_machine_and_retention(client, sync, monkeypatch):
    post(client, [ev(0)])
    post(client, [ev(0)], headers=CLI2)
    assert client.delete("/v1/code/cli/ingest", headers=CLI).json() == {"deleted": 1}
    rows = client.get("/v1/code/cli/sessions", headers=APP).json()["results"]
    assert len(rows) == 1
    assert client.delete(f"/v1/code/cli/sessions/{rows[0]['id']}", headers=APP).json() == {"deleted": True}
    assert client.get("/v1/code/cli/sessions", headers=APP).json()["results"] == []
    post(client, [ev(0)])
    monkeypatch.setenv("CODE_CLI_RETENTION_DAYS", "1")
    cli_sync._q("UPDATE cli_sessions SET updated=updated-9*86400")
    post(client, [], sid="33333333-aaaa-bbbb-cccc-000000000003")   # any write sweeps
    rows = client.get("/v1/code/cli/sessions", headers=APP).json()["results"]
    assert all(r["id"] != cli_sync._store_id("erin", "eri-cli-erin-mac", SID) for r in rows)
    assert cli_sync._q("SELECT COUNT(*) AS n FROM cli_events")[0]["n"] == 0


def test_work_space_is_refused_in_this_phase(client, sync, monkeypatch):
    from types import SimpleNamespace
    from assist.auth import Principal
    p = Principal(user_id="erin", scopes=("erin",), token_name="eri-cli-erin-mac", declared_scope="erin",
                  space=SimpleNamespace(id="ws_1"))
    with pytest.raises(Exception) as e:
        cli_sync._personal(p)
    assert getattr(e.value, "code", "") == "cli_sync.personal_only"
    assert cli_sync.list_for(p) == []


def test_a_session_carries_the_ticket_it_was_started_for(client, sync):
    """SPEC §482: `eri --ticket ID` labels the mirrored session; the label is a bounded token, never free text."""
    assert post(client, [ev(0)], ticket="ERI-42").status_code == 200
    rows = client.get("/v1/code/cli/sessions", headers=CLI).json()["results"]
    assert rows[0]["ticket"] == "ERI-42"
    assert post(client, [ev(1)], ticket="no spaces allowed").status_code == 422
