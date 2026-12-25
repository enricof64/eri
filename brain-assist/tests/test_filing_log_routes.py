# SPDX-License-Identifier: MPL-2.0
"""`/v1/filing/log`, `/v1/filing/log/{id}/undo`, `/v1/filing/status` (SPEC §999.9): the person's own rows without names, one-tap undo through
the filer's delegated session, nobody else's rows. Invented names."""
import asyncio

import pytest

from assist import files_session
from assist.filing import decide as D, executor as X, log as L, routes as R, store as S
from assist.mcp_client import broker
from conftest import bearer
from test_filing_executor import BILLS, INBOX, FakeFiles, dec, it

A, B, W = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_agent")


@pytest.fixture
def world(fake, tmp_path, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice-phone")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob-phone")
    fake.add_token("sbmcp_agent", "alice", ["alice"], name="pi-agent")
    monkeypatch.setenv("FILING_SETTINGS_STORE", str(tmp_path / "filing.json"))
    monkeypatch.setenv("FILING_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("MCP_BROKER_KEY_FILE", str(tmp_path / "k.pem"))
    monkeypatch.setenv("FILING_MODE", "live")
    monkeypatch.setenv("FILING_FILES_URL", "http://files.example:8795")
    monkeypatch.setattr(L.FilingLog, "_key", lambda self: b"k" * 32)
    broker.reset()
    asyncio.run(S.put("alice", {"enabled": True, "spaces": {"houses": {"allow": True}}}, "app"))
    ff = FakeFiles()
    seen = []
    monkeypatch.setattr(R, "port_factory", lambda person, token: (seen.append(token), ff)[1])
    yield ff, seen
    broker.reset()


def filed(ff):
    u = ff.add("houses", INBOX, "Gas bill.pdf", b"gas")
    ex = X.Executor(ff, L.FilingLog(), "alice")
    r = asyncio.run(ex.file_item(dec(), it(u), approved=True))
    assert r.ok
    return u, r.log_id


def test_the_log_lists_the_persons_own_rows_without_names_and_nobody_elses(client, world):
    ff, _ = world
    u, rid = filed(ff)
    rows = client.get("/v1/filing/log", headers=A).json()["rows"]
    assert [r["id"] for r in rows] == [rid] and rows[0]["state"] == "done" and rows[0]["evidence"] == ["rule:r1"]
    assert "Gas bill" not in str(rows) and "name_from" not in rows[0] and "name_to" not in rows[0]
    assert client.get("/v1/filing/log", headers=B).json()["rows"] == []
    assert client.post(f"/v1/filing/log/{rid}/undo", headers=B).status_code == 404, "another person's row does not exist for you"
    assert client.get("/v1/filing/log", headers=W).status_code == 403


def test_one_tap_undo_goes_through_the_filers_own_narrowed_session(client, world):
    ff, seen = world
    u, rid = filed(ff)
    r = client.post(f"/v1/filing/log/{rid}/undo", headers=A)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert ff.items["houses"][u]["parent"] == INBOX and ff.items["houses"][u]["name"] == "Gas bill.pdf"
    import base64, json
    claims = json.loads(base64.urlsafe_b64decode(seen[-1].split(".")[1] + "=="))
    assert claims["agt"] == "filing" and claims["sp"] == ["houses"] and claims["sub"] == "alice"
    assert client.post(f"/v1/filing/log/{rid}/undo", headers=A).status_code == 409, "undone twice is not undone twice"


def test_undo_after_a_human_moved_it_is_a_409_and_changes_nothing(client, world):
    ff, _ = world
    u, rid = filed(ff)
    ff.items["houses"][u]["parent"] = "d-taxes"
    r = client.post(f"/v1/filing/log/{rid}/undo", headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "filing.moved_by_person"
    assert ff.items["houses"][u]["parent"] == "d-taxes"


def test_undo_needs_the_consent_switch_and_the_status_says_where_things_stand(client, world):
    ff, _ = world
    u, rid = filed(ff)
    asyncio.run(S.put("alice", {"enabled": False}, "app"))
    r = client.post(f"/v1/filing/log/{rid}/undo", headers=A)
    assert r.status_code == 403 and r.json()["error"]["code"] == "filing.not_enabled", "the person turned the filer off: no delegated session"
    st = client.get("/v1/filing/status", headers=A).json()
    assert st["mode"] == "live" and st["enabled"] is False and st["spaces"] == ["houses"] and st["counts"]["last_24h"] >= 0 and st["gate"]["passed"] is False
