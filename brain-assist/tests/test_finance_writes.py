# SPDX-License-Identifier: MPL-2.0
"""SPEC §919: finance writes from the apps wait for a phone approval; the card freezes the arguments. finance-agent is mocked."""
import asyncio
import hashlib
import json
import os

import httpx
import pytest

from conftest import bearer
from assist import approvals
from assist.finance import writes as finance_writes

A, B = (bearer(f"sbmcp_{u}") for u in ("alice", "bob"))
BASE = "http://finance:8000"
CSV = b"Date;Description;Amount\n2026-10-01;COFFEE;-3,50\n"
SHA = hashlib.sha256(CSV).hexdigest()
cards = []


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    from assist.mcp_client import crypto, userconn
    from assist.mcp_client import store as mcp_store
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    for u in ("alice", "bob"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    monkeypatch.setenv("MCP_USER_CONNECTORS", "")
    monkeypatch.setenv("MCP_BROKER_TRUSTED", BASE)
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_SECRET_KEY", "k" * 40)
    monkeypatch.setenv("FINANCE_VIEW_BASE", BASE)
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "1")
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("FINANCE_STAGING_DIR", str(tmp_path / "stage"))
    userconn.reset()
    mcp_store.insert({"id": "fin0000000000001", "owner": "alice", "slug": "finance", "name": "ERI Finance", "kind": "openapi", "spec_url": None,
                      "url": BASE, "transport": "auto", "auth_header": "Authorization",
                      "auth_enc": crypto.encrypt("Bearer svc-key", "mcp-server|fin0000000000001|auth"), "enabled": True, "offer_to_eri": False,
                      "tool_allow": [], "tool_deny": [], "tool_settings": {}, "timeout_s": 15.0, "created_by": "alice",
                      "server_info": {"broker": {"connectors": []}}})
    seen = []

    def route(name, answer):
        def h(req):
            seen.append({"path": req.url.path, "user": req.headers.get("x-brain-user"), "query": dict(req.url.params),
                         "method": req.method, "body": req.content})
            return answer(req)
        return h
    fake.routes["POST finance/app/view/v1/native/statement/check"] = route("check", lambda r: httpx.Response(200, json={
        "account": "acc-1", "account_name": "Main account", "format": "csv", "rows": 1, "first": "2026-10-01", "last": "2026-10-01",
        "errors": 0, "balance_in_file": False, "total_in": 2000.0, "total_out": 3.5, "largest": 2000.0, "currency": "EUR",
        "sha256": hashlib.sha256(r.content).hexdigest()}))
    fake.routes["POST finance/app/view/v1/native/statement"] = route("stmt", lambda r: httpx.Response(
        200, json={"inserted": 1, "already_there": 0, "errors": []}))
    fake.routes["POST finance/app/view/v1/native/link/start"] = route("ls", lambda r: httpx.Response(
        200, json={"url": "https://bank.example/consent?s=abc", "state": "st-abcdefgh", "valid_until": None}))
    fake.routes["POST finance/app/view/v1/native/link/complete"] = route("lc", lambda r: httpx.Response(
        200, json={"institution": "Example Bank", "accounts": [{"id": "a1", "name": "Current"}]}))
    fake.routes["POST finance/app/view/v1/native/accounts"] = route("ac", lambda r: httpx.Response(200, json={"id": "acc-9"}))
    fake.routes["GET finance/app/view/v1/native/institutions"] = route("in", lambda r: httpx.Response(200, json={"institutions": []}))
    finance_writes._ASKED.clear()
    finance_writes._LINKS.clear()
    cards.clear()

    async def create_custom(p, channel, session_id, kind, verb, arg, label, payload, title, body, source, **kw):
        cards.append({"kind": kind, "verb": verb, "arg": arg, "label": label, "payload": json.dumps(payload, sort_keys=True),
                      "owner": p.user_id, "title": title, "body": body, "id": f"ap{len(cards)}"})
        return {"status": "created", "row": {"id": f"ap{len(cards) - 1}"}}
    monkeypatch.setattr(approvals, "create_custom", create_custom)
    yield seen, tmp_path
    userconn.reset()


def run(c):
    return asyncio.run(c)


def test_off_by_default_and_without_the_screens(client, world, monkeypatch):
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    r = client.post("/v1/finance/view/accounts", json={"name": "x"}, headers=A)
    assert r.status_code == 404 and r.json()["error"]["code"] == "finance.writes_disabled"
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "1")
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert client.post("/v1/finance/view/accounts", json={"name": "x"}, headers=A).status_code == 404
    assert not cards


def test_a_statement_waits_for_the_card_and_nothing_is_written_before(client, world):
    seen, tmp = world
    r = client.post("/v1/finance/view/statement?account=acc-1&filename=october.csv", content=CSV, headers=A)
    assert r.status_code == 202 and r.json()["status"] == "approval_pending"
    assert r.json()["preview"]["rows"] == 1
    assert [s["path"] for s in seen] == ["/app/view/v1/native/statement/check"]          # the read-only check, no import yet
    c = cards[0]
    pl = json.loads(c["payload"])
    assert c["kind"] == "finance_write" and c["title"] == "Import 1 movement into «Main account»?"
    assert pl["sha256"] == SHA and pl["owner"] == "alice" and pl["account"] == "acc-1" and "october.csv" in c["body"]
    assert "1 movement(s): 2,000.00 EUR in, 3.50 EUR out, the largest 2,000.00 EUR" in c["body"]            # the card carries the row count and the totals
    assert os.path.isfile(os.path.join(str(tmp), "stage", pl["staged"] + ".bin"))
    assert oct(os.stat(os.path.join(str(tmp), "stage", pl["staged"] + ".bin")).st_mode)[-3:] == "600"
    ok, title, text = run(finance_writes.execute_approved({**c, "owner": "alice"}))
    assert ok and "1 new movement" in text
    last = seen[-1]
    assert last["path"] == "/app/view/v1/native/statement" and last["user"] == "alice" and last["body"] == CSV
    assert last["query"]["sha256"] == SHA and last["query"]["account"] == "acc-1"


def test_a_file_changed_after_the_card_or_a_card_of_somebody_else_does_nothing(client, world):
    seen, tmp = world
    client.post("/v1/finance/view/statement?account=acc-1", content=CSV, headers=A)
    c = {**cards[0], "owner": "alice"}
    pl = json.loads(c["payload"])
    path = os.path.join(str(tmp), "stage", pl["staged"] + ".bin")
    open(path, "wb").write(CSV + b"2026-10-02;EVIL;-999\n")
    n = len(seen)
    ok, _t, text = run(finance_writes.execute_approved(c))
    assert not ok and "changed" in text and len(seen) == n
    for bad in ({**c, "owner": "bob"}, {**c, "payload": json.dumps({**pl, "op": "other"})},
                {**c, "payload": json.dumps({**pl, "owner": "bob"})}, {**c, "payload": "not json"}):
        assert not run(finance_writes.execute_approved(bad))[0]
    assert len(seen) == n
    os.unlink(path)
    ok, _t, text = run(finance_writes.execute_approved(c))
    assert not ok and "upload it again" in text


def test_the_cleanup_removes_the_staged_file_when_the_card_is_settled(client, world):
    _, tmp = world
    client.post("/v1/finance/view/statement?account=acc-1", content=CSV, headers=A)
    pl = json.loads(cards[0]["payload"])
    path = os.path.join(str(tmp), "stage", pl["staged"] + ".bin")
    assert os.path.exists(path)
    run(finance_writes._cleanup({"payload": cards[0]["payload"], "status": "denied", "id": "x"}))
    assert not os.path.exists(path)
    assert finance_writes.prune() == 0


def test_old_staged_files_are_pruned(client, world):
    _, tmp = world
    client.post("/v1/finance/view/statement?account=acc-1", content=CSV, headers=A)
    assert finance_writes.prune(now=1e12) == 1


def test_statement_inputs(client, world):
    for q in ("account=../x", "account=acc-1&format=exe", "account="):
        assert client.post(f"/v1/finance/view/statement?{q}", content=CSV, headers=A).status_code in (404, 422)
    assert client.post("/v1/finance/view/statement?account=acc-1", content=b"", headers=A).status_code == 422
    assert client.post("/v1/finance/view/statement?account=acc-1", content=b"x" * (5 * 1024 * 1024 + 1), headers=A).status_code == 413
    assert not cards


def test_link_start_card_then_the_address_is_read_once_and_only_by_its_owner(client, world):
    seen, _ = world
    r = client.post("/v1/finance/view/link/start", json={"institution_id": "XX:Example Bank", "country": "fr"}, headers=A)
    assert r.status_code == 202 and not seen                                           # nothing reaches the finance service yet
    c = cards[0]
    assert c["title"] == "Link «Example Bank» to ERI Finance?" and "never sees your bank credentials" in c["body"]
    assert json.loads(c["payload"]) == {"op": "start_link", "owner": "alice", "institution_id": "XX:Example Bank", "country": "FR"}
    ok, _t, text = run(finance_writes.execute_approved({**c, "owner": "alice", "id": "ap0"}))
    assert ok and "bank.example" not in text and "bank.example" not in json.dumps(_t)   # the address is not in the card's outcome
    assert client.get("/v1/finance/view/link/ap0", headers=B).status_code == 404       # not bob's
    got = client.get("/v1/finance/view/link/ap0", headers=A)
    assert got.status_code == 200 and got.json()["url"].startswith("https://bank.example")
    assert client.get("/v1/finance/view/link/ap0", headers=A).status_code == 404       # once


def test_link_complete_and_account_cards(client, world):
    seen, _ = world
    r = client.post("/v1/finance/view/link/complete", json={"state": "st-abcdefgh", "code": "the-code"}, headers=A)
    assert r.status_code == 202
    ok, title, text = run(finance_writes.execute_approved({**cards[0], "owner": "alice"}))
    assert ok and "Example Bank" in title and "1 account" in text
    assert seen[-1]["path"].endswith("/link/complete") and seen[-1]["user"] == "alice"
    client.post("/v1/finance/view/accounts", json={"name": "Old bank\nline", "kind": "bank", "currency": "eur"}, headers=A)
    pl = json.loads(cards[1]["payload"])
    assert pl["name"] == "Old bank line" and pl["currency"] == "EUR"
    ok, _t, _x = run(finance_writes.execute_approved({**cards[1], "owner": "alice"}))
    assert ok and seen[-1]["path"].endswith("/native/accounts")


def test_the_code_leaves_the_row_once_the_link_is_settled(client, world, monkeypatch):
    client.post("/v1/finance/view/link/complete", json={"state": "st-abcdefgh", "code": "the-code"}, headers=A)
    written = []
    monkeypatch.setattr(approvals, "_write", lambda sql, args=(): written.append(args) or 1)
    run(finance_writes._cleanup({**cards[0], "status": "executed"}))
    assert written and "the-code" not in written[0][0] and "st-abcdefgh" not in written[0][0]


def test_bodies_name_nobody_and_the_hourly_limit(client, world, monkeypatch):
    assert client.post("/v1/finance/view/accounts", json={"name": "x", "person": "bob"}, headers=A).status_code == 422
    assert client.post("/v1/finance/view/link/start", json={"institution_id": "x", "country": "FR", "user": "bob"}, headers=A).status_code == 422
    assert not cards
    monkeypatch.setenv("FINANCE_WRITES_PER_HOUR", "2")
    codes = [client.post("/v1/finance/view/accounts", json={"name": f"n{i}"}, headers=A).status_code for i in range(3)]
    assert codes == [202, 202, 429]
    assert client.post("/v1/finance/view/accounts", json={"name": "b"}, headers=B).status_code == 202      # per person


def test_institutions_is_a_read_the_view_forwards(client, world):
    seen, _ = world
    r = client.get("/v1/finance/view/native/institutions?country=FR", headers=A)
    assert r.status_code == 200 and seen[-1]["query"] == {"country": "FR"}


def test_the_kind_is_never_batched_and_never_auto():
    from assist import approval_batch
    from assist import approval_policy
    assert "finance_write" in approval_batch.NO_BATCH_KINDS
    assert approval_policy.never(approval_policy.class_of("finance_write", "acc-1"))      # a rule can never make it `auto`


# ── SPEC §933: a provider per link, the Powens callback shapes, adoption ────────────────────────────────────────

def test_link_start_carries_the_chosen_provider_only_when_given(client, world):
    seen, _ = world
    client.post("/v1/finance/view/link/start", json={"institution_id": "XX:Example Bank", "country": "FR", "provider": "powens"}, headers=A)
    assert json.loads(cards[0]["payload"])["provider"] == "powens"
    ok, _t, _x = run(finance_writes.execute_approved({**cards[0], "owner": "alice", "id": "ap0"}))
    assert ok and json.loads(seen[-1]["body"])["provider"] == "powens"
    assert client.post("/v1/finance/view/link/start", json={"institution_id": "x", "country": "FR", "provider": "Po wens"},
                       headers=A).status_code == 422


def test_link_complete_accepts_a_powens_callback_with_or_without_state(client, world):
    seen, _ = world
    for body in ({"connection_id": "5"}, {"state": "st-abcdefgh", "connection_id": "5"}):
        assert client.post("/v1/finance/view/link/complete", json=body, headers=A).status_code == 202
    ok, _t, _x = run(finance_writes.execute_approved({**cards[-2], "owner": "alice"}))
    assert ok and json.loads(seen[-1]["body"]) == {"connection_id": "5"}                  # no state invented
    for bad in ({}, {"state": "st-abcdefgh"}, {"connection_id": "5;rm"}):
        assert client.post("/v1/finance/view/link/complete", json=bad, headers=A).status_code == 422


def test_the_connection_id_leaves_the_row_once_the_link_is_settled(client, world, monkeypatch):
    client.post("/v1/finance/view/link/complete", json={"connection_id": "conn-777"}, headers=A)
    written = []
    monkeypatch.setattr(approvals, "_write", lambda sql, args=(): written.append(args) or 1)
    run(finance_writes._cleanup({**cards[0], "status": "executed"}))
    assert written and "conn-777" not in written[0][0]


def test_adopt_is_a_card_first_and_runs_as_its_owner(client, fake, world):
    seen, _ = world
    fake.routes["POST finance/app/view/v1/native/connections/sess-1/adopt"] = lambda req: (
        seen.append({"path": req.url.path, "user": req.headers.get("x-brain-user"), "body": req.content})
        or httpx.Response(200, json={"institution": "Example Bank", "accounts": [{"id": "a1"}, {"id": "a2"}]}))
    r = client.post("/v1/finance/view/connections/sess-1/adopt", json={"institution_id": "XX:Example Bank"}, headers=A)
    assert r.status_code == 202 and not seen                                      # a card, nothing reached the finance service
    assert json.loads(cards[0]["payload"]) == {"op": "adopt_session", "owner": "alice", "session_id": "sess-1",
                                               "institution_id": "XX:Example Bank", "provider": "enable_banking"}
    ok, title, text = run(finance_writes.execute_approved({**cards[0], "owner": "alice"}))
    assert ok and "Example Bank" in title and "2 account" in text
    assert seen[-1]["path"].endswith("/connections/sess-1/adopt") and seen[-1]["user"] == "alice"
    assert client.post("/v1/finance/view/connections/x;y/adopt", json={}, headers=A).status_code in (404, 422)
    assert client.post("/v1/finance/view/connections/sess-1/adopt", json={"who": "bob"}, headers=A).status_code == 422


# ── the Connections page: sync now (dry run first) and remove a connection ───────────────────────────────────────────

def _route(fake, seen, key, answer):
    fake.routes[key] = lambda req: (seen.append({"path": req.url.path, "user": req.headers.get("x-brain-user"), "body": req.content})
                                    or httpx.Response(200, json=answer))


def test_connections_is_a_read_the_view_forwards(client, fake, world):
    seen, _ = world
    _route(fake, seen, "GET finance/app/view/v1/native/connections", {"connections": [{"ref": "a" * 12, "bank": "Example Bank"}]})
    r = client.get("/v1/finance/view/native/connections", headers=A)
    assert r.status_code == 200 and r.json()["connections"][0]["bank"] == "Example Bank" and seen[-1]["user"] == "alice"
    assert client.get("/v1/finance/view/native/connections/remove", headers=A).status_code == 404       # nothing else under that name


def test_sync_with_calls_left_is_a_card_that_says_how_many_and_runs_as_its_owner(client, fake, world):
    seen, _ = world
    _route(fake, seen, "POST finance/app/view/v1/native/sync/check", {"planned_calls": 2, "scope": "the whole «Example Bank» connection"})
    _route(fake, seen, "POST finance/app/view/v1/native/sync", {"inserted": 3, "calls": 2, "deferred": [], "expired": [], "errors": []})
    r = client.post("/v1/finance/view/sync", json={"account": "acc-1"}, headers=A)
    assert r.status_code == 202 and r.json()["status"] == "approval_pending"
    assert [s["path"].rsplit("/", 1)[-1] for s in seen] == ["check"]                       # the dry run only: no bank call yet
    c = cards[0]
    assert "2 request(s)" in c["body"] and "Example Bank" in c["body"]
    assert json.loads(c["payload"]) == {"op": "sync_connection", "owner": "alice", "account": "acc-1"}
    ok, title, text = run(finance_writes.execute_approved({**c, "owner": "alice"}))
    assert ok and title == "Synced: Sync bank now" and "3 new movement(s), 2 bank request(s)" in text
    assert seen[-1]["path"].endswith("/native/sync") and seen[-1]["user"] == "alice" and json.loads(seen[-1]["body"]) == {"account": "acc-1"}


def test_sync_with_no_call_left_is_refused_honestly_and_asks_no_approval(client, fake, world):
    seen, _ = world
    _route(fake, seen, "POST finance/app/view/v1/native/sync/check", {"planned_calls": 0, "deferred": [
        {"where": "Example Bank", "code": "daily_budget", "message": "today's bank call allowance for this account is used up", "next_allowed": "2026-10-13 00:00 UTC"}]})
    r = client.post("/v1/finance/view/sync", json={}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "finance.sync_deferred"
    assert "no bank call was made" in r.json()["error"]["message"] and "allowance" in r.json()["error"]["message"] and "2026-10-13" in r.json()["error"]["message"]
    assert not cards and len(seen) == 1
    assert client.post("/v1/finance/view/sync", json={"account": "a b"}, headers=A).status_code == 422
    assert client.post("/v1/finance/view/sync", json={"owner": "bob"}, headers=A).status_code == 422


def test_remove_is_a_card_naming_the_bank_and_runs_as_its_owner(client, fake, world):
    seen, _ = world
    ref = "0123456789ab"
    _route(fake, seen, "GET finance/app/view/v1/native/connections", {"connections": [{"ref": ref, "bank": "Example <Bank>"}]})
    _route(fake, seen, "POST finance/app/view/v1/native/connections/remove", {"removed": True, "accounts_kept": 2})
    assert client.post("/v1/finance/view/connections/remove", json={"ref": "ffffffffffff"}, headers=A).status_code == 404
    assert client.post("/v1/finance/view/connections/remove", json={"ref": "sess-1"}, headers=A).status_code == 422
    assert not cards
    r = client.post("/v1/finance/view/connections/remove", json={"ref": ref}, headers=A)
    assert r.status_code == 202 and not any(s["path"].endswith("/remove") for s in seen)    # a card; nothing removed yet
    c = cards[0]
    assert c["title"] == "Remove the connection to «Example <Bank>»?" and "stay" in c["body"] and "revoke" in c["body"]
    assert json.loads(c["payload"]) == {"op": "remove_connection", "owner": "alice", "ref": ref}
    ok, title, text = run(finance_writes.execute_approved({**c, "owner": "alice"}))
    assert ok and title.startswith("Removed") and "2 account(s)" in text
    assert seen[-1]["path"].endswith("/connections/remove") and json.loads(seen[-1]["body"]) == {"ref": ref}
    bad = {**c, "owner": "bob"}                                                              # a card of alice's run for somebody else does nothing
    assert run(finance_writes.execute_approved(bad))[0] is False


def test_the_new_writes_are_off_with_the_flag(client, world, monkeypatch):
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "0")
    assert client.post("/v1/finance/view/sync", json={}, headers=A).status_code == 404
    assert client.post("/v1/finance/view/connections/remove", json={"ref": "0123456789ab"}, headers=A).status_code == 404


def test_the_write_allow_list_opens_the_writes_for_the_listed_person_only(client, world, monkeypatch):
    body = {"institution_id": "XX:Example Bank", "country": "fr"}
    monkeypatch.setenv("FINANCE_WRITES_USERS", "bob")
    r = client.post("/v1/finance/view/link/start", json=body, headers=A)                 # alice is not on the list
    assert r.status_code == 404 and r.json()["error"]["code"] == "finance.writes_disabled"
    assert not cards
    assert client.get("/v1/finance/view/link/some-id", headers=A).status_code == 404
    ok, _title, text = run(finance_writes.execute_approved({"kind": "finance_write", "label": "x", "owner": "alice",
                                                            "payload": json.dumps({"op": "add_account", "owner": "alice"})}))
    assert not ok and "not enabled" in text
    monkeypatch.setenv("FINANCE_WRITES_USERS", " Alice , bob ")
    assert finance_writes.enabled_for("alice") and finance_writes.enabled_for("BOB") and not finance_writes.enabled_for("carol")
    assert client.post("/v1/finance/view/link/start", json=body, headers=A).status_code == 202


def test_without_the_allow_list_the_switch_keeps_its_old_meaning(monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "1")
    monkeypatch.delenv("FINANCE_WRITES_USERS", raising=False)
    assert finance_writes.enabled_for("anyone")
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    monkeypatch.setenv("FINANCE_WRITES_USERS", "alice")
    assert not finance_writes.enabled_for("alice")                      # the list narrows the switch, it never turns it on
