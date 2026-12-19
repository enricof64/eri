# SPDX-License-Identifier: MPL-2.0
# ruff: noqa: F811  (the `world` fixture is imported from test_finance_writes and used as an argument)
"""SPEC §936: the Finance agent's bank and split tools. Each one validates, then shows a `finance_write` card and stops; only the
approved card's executor reaches the finance service (mocked). Invented people, banks and files; nothing here reaches a bank."""
import asyncio
import hashlib
import json
import os
import time
from types import SimpleNamespace

import httpx
import pytest
from test_finance_writes import CSV, SHA, cards, world  # noqa: F401  (the fixture: finance service mocked, cards captured)

from assist import attachments, llm, tools
from assist.finance import agent_tools as fat, writes as finance_writes
from assist.auth import Principal
from assist.tools import ToolContext

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice")
SVC = Principal(user_id="all", scopes=("all",), token_name="internal-services", declared_scope="all", unrestricted=True)
NATIVE = "finance/app/view/v1/native"
HH = "finance/app/view/v1/household"


def att(name="october.csv", data=CSV, kind="text", aid="a1b2c3d4e5f6"):
    return attachments.Attachment(id=aid, name=name, mime="text/csv", data=data, kind=kind)


def ctx(p=ALICE, atts=(), channel=None):
    sess = SimpleNamespace(id="s1", ephemeral=False, client="chat", token_name=p.token_name, attachments=list(atts),
                           attachments_at=time.time())
    return ToolContext(principal=p, session=sess, turn_id="t1", channel=channel or {})


def run(name, args, p=ALICE, atts=()):
    return asyncio.run(tools.REGISTRY[name].handler(ctx(p, atts), args))


def approve(card, owner="alice"):
    return asyncio.run(fat.execute_approved({**card, "owner": owner, "id": "ap0"}))


def routes(fake, **kw):
    for k, v in kw.items():
        fake.routes[k] = v


def js(body, status=200):
    return lambda r: httpx.Response(status, json=body)


def jr(seen, body, status=200):
    """Like `js`, and records the request the way the `world` fixture's own routes do."""
    def h(r):
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "query": dict(r.url.params), "method": r.method, "body": r.content})
        return httpx.Response(status, json=body)
    return h


# ── the gate ───────────────────────────────────────────────────────────────

def test_the_tools_exist_and_declare_themselves(world, monkeypatch):
    monkeypatch.setenv("CLOUD_MODELS", "cloud-big")
    for n in ("finance_link_start", "finance_link_complete", "finance_adopt_session", "finance_add_account",
              "finance_import_statement", "finance_sync_now", "finance_split_write"):
        t = tools.REGISTRY[n]
        assert t.idempotency == "natural" and t.owner_only is False
        assert llm.sensitive_tool(n) and llm.tool_blocked_for_model(n, "cloud-big") and not llm.tool_blocked_for_model(n, "local-small")        # SPEC 73.9: finance stays local


def test_off_by_default_and_for_spaces_and_unrestricted_tokens(world, monkeypatch):
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    assert "not enabled" in run("finance_add_account", {"name": "x"}) and not cards
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "1")
    assert "own session" in run("finance_add_account", {"name": "x"}, p=SVC) and not cards
    sec = Principal(user_id="secretary", scopes=("alice",), token_name="channel:wa", declared_scope="alice")
    assert "own session" in run("finance_add_account", {"name": "x"}, p=sec) and not cards


def test_the_hourly_limit_holds_across_tools(world, monkeypatch):
    monkeypatch.setenv("FINANCE_WRITES_PER_HOUR", "2")
    out = [run("finance_add_account", {"name": f"n{i}"}) for i in range(3)]
    assert "needs the person's approval" in out[0] and "needs the person's approval" in out[1] and "too many" in out[2]
    assert len(cards) == 2


# ── link, adopt, account ───────────────────────────────────────────────────

def test_link_start_asks_a_card_and_the_address_never_reaches_the_model(world):
    seen, _ = world
    out = run("finance_link_start", {"institution_id": "XX:Example Bank", "country": "fr", "provider": "powens"})
    assert "needs the person's approval" in out and "NOTHING has been done" in out and not seen
    c = cards[0]
    assert c["kind"] == "finance_write"
    assert json.loads(c["payload"]) == {"op": "start_link", "owner": "alice", "institution_id": "XX:Example Bank", "country": "FR",
                                         "provider": "powens"}
    ok, _t, text = approve(c)
    assert ok and "bank.example" not in text and "bank.example" not in out
    assert seen[-1]["path"] == "/app/view/v1/native/link/start" and seen[-1]["user"] == "alice"
    assert json.loads(seen[-1]["body"])["provider"] == "powens"
    assert finance_writes._LINKS["ap0"][2]["url"].startswith("https://bank.example")           # only for the person's own client
    assert "Not done" in run("finance_link_start", {"institution_id": "../x", "country": "FR"})
    assert "Not done" in run("finance_link_start", {"institution_id": "XX:Bank", "country": "FRA"})


def test_link_complete_reads_the_callback_address_and_keeps_the_code_out_of_the_answer(world):
    seen, _ = world
    out = run("finance_link_complete", {"callback_url": "https://eri.example/return?state=st-abcdefgh&code=SECRET-CODE-1"})
    assert "needs the person's approval" in out and "SECRET-CODE-1" not in out and "st-abcdefgh" not in out
    pl = json.loads(cards[0]["payload"])
    assert pl["state"] == "st-abcdefgh" and pl["code"] == "SECRET-CODE-1" and pl["op"] == "complete_link"
    ok, title, text = approve(cards[0])
    assert ok and "Example Bank" in title and json.loads(seen[-1]["body"]) == {"state": "st-abcdefgh", "code": "SECRET-CODE-1"}
    run("finance_link_complete", {"connection_id": "12345"})                                  # Powens: the connection id alone
    assert json.loads(cards[1]["payload"]) == {"op": "complete_link", "owner": "alice", "connection_id": "12345"}
    assert "Not done" in run("finance_link_complete", {"state": "st-abcdefgh"})               # nothing to finish with
    assert len(cards) == 2


def test_adopt_and_add_account_wait_for_the_card(world, fake):
    seen, _ = world
    fake.routes["POST finance/app/view/v1/native/connections/sess-1/adopt"] = lambda r: httpx.Response(
        seen.append({"path": r.url.path, "user": r.headers.get("x-brain-user"), "query": {}, "method": "POST", "body": r.content}) or 200,
        json={"institution": "Example Bank", "accounts": [{"id": "a1"}, {"id": "a2"}]})
    assert "needs the person's approval" in run("finance_adopt_session", {"session_id": "sess-1", "institution_id": "XX:Example Bank"})
    assert not seen
    ok, title, text = approve(cards[0])
    assert ok and "Adopted" in title and "2 account" in text
    assert "Not done" in run("finance_adopt_session", {"session_id": "../x"})
    run("finance_add_account", {"name": "Cash\nbox", "kind": "cash", "currency": "eur", "balance": 40})
    pl = json.loads(cards[1]["payload"])
    assert pl["name"] == "Cash box" and pl["currency"] == "EUR" and pl["balance"] == 40.0
    ok, _t, _x = approve(cards[1])
    assert ok and seen[-1]["path"].endswith("/native/accounts")
    assert "Not done" in run("finance_add_account", {"name": "x", "kind": "crypto"})
    assert "Not done" in run("finance_add_account", {"name": "x", "balance": "lots"})


def test_works_for_a_person_in_wrapper_mode_too(world):
    """The tools never ask which mode the person is in: they need the native store of the finance service, nothing else."""
    seen, _ = world
    run("finance_add_account", {"name": "Old bank"})
    run("finance_import_statement", {"account": "acc-1"}, atts=[att()])
    assert [c["payload"] and json.loads(c["payload"])["op"] for c in cards] == ["add_account", "import_statement"]
    assert not any(s["path"].endswith("/status") for s in seen)


# ── a statement from a chat attachment ─────────────────────────────────────

def test_a_chat_attachment_becomes_a_staged_statement_behind_a_card(world):
    seen, tmp = world
    out = run("finance_import_statement", {"account": "acc-1"}, atts=[att()])
    assert "needs the person's approval" in out and "1 movement" in out and "COFFEE" not in out and SHA not in out
    assert [s["path"] for s in seen] == ["/app/view/v1/native/statement/check"]                # read-only check, no import yet
    pl = json.loads(cards[0]["payload"])
    assert pl["sha256"] == SHA and pl["op"] == "import_statement" and pl["owner"] == "alice" and pl["filename"] == "october.csv"
    path = os.path.join(str(tmp), "stage", pl["staged"] + ".bin")
    assert open(path, "rb").read() == CSV and oct(os.stat(path).st_mode)[-3:] == "600"
    ok, _t, text = approve(cards[0])                                                           # B's executor, reached through ours
    assert ok and "1 new movement" in text and seen[-1]["body"] == CSV and seen[-1]["query"]["sha256"] == SHA


def test_the_bridge_refuses_what_is_not_a_statement_and_asks_which_file(world):
    seen, _ = world
    assert "PDF" in run("finance_import_statement", {"account": "acc-1"}, atts=[att("scan.pdf", b"%PDF", "pdf")])
    assert "screenshot" in run("finance_import_statement", {"account": "acc-1"}, atts=[att("shot.png", b"x", "image")])
    assert "say which one" in run("finance_import_statement", {"account": "acc-1"}, atts=[att(aid="aaaaaa111111"), att("b.csv", aid="bbbbbb222222")])
    ok = run("finance_import_statement", {"account": "acc-1", "attachment": "b.csv"}, atts=[att(aid="aaaaaa111111"), att("b.csv", aid="bbbbbb222222")])
    assert "needs the person's approval" in ok
    assert "No file is attached" in run("finance_import_statement", {"account": "acc-1"})
    big = att(data=b"x" * (finance_writes.MAX_FILE + 1))
    assert "limit" in run("finance_import_statement", {"account": "acc-1"}, atts=[big])
    assert "Not done" in run("finance_import_statement", {"account": "../x"}, atts=[att()])
    assert len(cards) == 1 and not [s for s in seen if s["path"].endswith("/statement")]


def test_a_file_the_service_read_differently_is_refused(world, fake):
    fake.routes["POST finance/app/view/v1/native/statement/check"] = js(
        {"account": "acc-1", "account_name": "Main", "format": "csv", "rows": 1, "sha256": hashlib.sha256(b"other").hexdigest()})
    assert "different file" in run("finance_import_statement", {"account": "acc-1"}, atts=[att()]) and not cards


def test_an_unknown_account_is_said_plainly(world, fake):
    fake.routes["POST finance/app/view/v1/native/statement/check"] = js({"detail": "unknown account"}, 404)
    out = run("finance_import_statement", {"account": "acc-9"}, atts=[att()])
    assert out.startswith("Not done") and "unknown account" in out and not cards


# ── sync now, through the guard ────────────────────────────────────────────

def test_sync_asks_a_card_only_when_the_guard_would_allow_a_run(world, fake):
    seen, _ = world
    fake.routes[f"POST {NATIVE}/sync/check"] = jr(seen, {"planned_calls": 2, "scope": "every bank connection of yours", "deferred": []})
    fake.routes[f"POST {NATIVE}/sync"] = jr(seen, {"inserted": 3, "calls": 2, "deferred": [], "errors": [], "expired": []})
    out = run("finance_sync_now", {})
    assert "needs the person's approval" in out and [s["path"] for s in seen][-1].endswith("/sync/check")
    assert json.loads(cards[0]["payload"]) == {"op": "sync_now", "owner": "alice", "account": ""}
    ok, title, text = approve(cards[0])
    assert ok and title.startswith("Synced") and "3 new movement(s), 2 bank request(s)" in text
    assert seen[-1]["path"].endswith("/native/sync")


def test_sync_says_why_and_when_and_asks_no_card(world, fake):
    deferred = [{"where": "Example Bank / Main", "code": "already_synced_today", "message": "this account was already synced today",
                 "next_allowed": "2026-10-13 00:00 UTC"}]
    fake.routes[f"POST {NATIVE}/sync/check"] = js({"planned_calls": 0, "deferred": deferred})
    out = run("finance_sync_now", {"account": "acc-1"})
    assert "no approval was asked" in out and "already synced today" in out and "again after 2026-10-13 00:00 UTC" in out and not cards


def test_sync_when_the_server_has_no_native_store_or_the_account_is_manual(world, fake):
    fake.routes[f"POST {NATIVE}/sync/check"] = js({"detail": "the native mode is not enabled on this server (FINANCE_NATIVE_ENABLED)"}, 404)
    out = run("finance_sync_now", {})
    assert "external workflow" in out and "cannot trigger" in out and not cards
    fake.routes[f"POST {NATIVE}/sync/check"] = js({"detail": "this account has no bank feed: its movements come from statement files"}, 422)
    assert "no bank feed" in run("finance_sync_now", {"account": "acc-1"}) and not cards


def test_a_deferred_run_the_guard_decided_after_the_card_is_reported(world, fake):
    fake.routes[f"POST {NATIVE}/sync"] = js({"inserted": 0, "calls": 0, "errors": [], "expired": [], "deferred": [
        {"where": "Example Bank", "code": "blocked", "message": "the bank refused with a rate limit", "next_allowed": "2026-10-12 14:00 UTC"}]})
    ok, _t, text = approve({"label": "Sync bank now", "arg": "all", "payload": json.dumps({"op": "sync_now", "owner": "alice", "account": ""})})
    assert ok and "Left for later" in text and "again after 2026-10-12 14:00 UTC" in text


# ── the household split ────────────────────────────────────────────────────

VIEW = {"rule": {"kind": "equal", "cadence": "monthly", "rev": 3, "agreed": False, "proposed_by": "bob", "is_default": False},
        "balance": {"id": "bal-77", "computed": True, "transfers": [{"from_person": "alice", "to_person": "bob", "amount": 42.5}]}}


def test_split_agree_and_settle_freeze_what_the_server_read_not_what_the_model_said(world, fake):
    seen, _ = world
    fake.routes[f"GET {HH}/split"] = jr(seen, VIEW)
    run("finance_split_write", {"action": "agree", "rev": 99})
    assert json.loads(cards[0]["payload"])["body"] == {"rev": 3} and "revision 3" in cards[0]["body"]
    run("finance_split_write", {"action": "settle", "balance_id": "forged"})
    pl = json.loads(cards[1]["payload"])
    assert pl["body"] == {"balance_id": "bal-77"} and "alice pays bob 42.50" in cards[1]["body"]
    fake.routes[f"POST {HH}/split/settings/agree"] = jr(seen, {})
    fake.routes[f"POST {HH}/split/settle"] = jr(seen, {})
    assert approve(cards[0])[0] and approve(cards[1])[0]
    posts = [(s["method"], s["path"], json.loads(s["body"])) for s in seen if "/household/" in s["path"] and s["method"] != "GET"]
    assert posts == [("POST", "/app/view/v1/household/split/settings/agree", {"rev": 3}),
                     ("POST", "/app/view/v1/household/split/settle", {"balance_id": "bal-77"})]


def test_split_agree_when_there_is_nothing_to_agree_to(world, fake):
    fake.routes[f"GET {HH}/split"] = js({"rule": {**VIEW["rule"], "agreed": True}, "balance": {"computed": False}})
    assert "Nothing to do" in run("finance_split_write", {"action": "agree"})
    assert "Nothing to settle" in run("finance_split_write", {"action": "settle"}) and not cards


def test_split_writes_each_use_their_own_method_and_route(world, fake):
    seen, _ = world
    for m, p in (("PUT", "split/settings"), ("PUT", "split/income"), ("POST", "common"), ("DELETE", "common/7"), ("DELETE", "split/settle/4")):
        fake.routes[f"{m} {HH}/{p}"] = jr(seen, {})
    run("finance_split_write", {"action": "propose_rule", "kind": "income-proportional", "cadence": "monthly", "buckets": ["Home", "Leisure"]})
    run("finance_split_write", {"action": "set_income", "monthly": 2500})
    run("finance_split_write", {"action": "add_expense", "day": "2026-10-05", "amount": 61.2, "bucket": "Groceries", "note": "market"})
    run("finance_split_write", {"action": "remove_expense", "expense_id": 7})
    run("finance_split_write", {"action": "reopen", "settlement_id": 4})
    assert len(cards) == 5 and not [s for s in seen if "/household/" in s["path"]]               # nothing before the approvals
    for c in cards:
        assert approve(c)[0]
    got = [(s["method"], s["path"].replace("/app/view/v1/household/", ""), json.loads(s["body"]) if s["body"] else None)
           for s in seen if "/household/" in s["path"]]
    assert got == [("PUT", "split/settings", {"kind": "income-proportional", "cadence": "monthly", "buckets": ["home", "leisure"]}),
                   ("PUT", "split/income", {"monthly": 2500.0}),
                   ("POST", "common", {"day": "2026-10-05", "amount": 61.2, "bucket": "groceries", "note": "market", "ref": ""}),
                   ("DELETE", "common/7", None), ("DELETE", "split/settle/4", None)]


def test_split_input_is_checked_and_a_refusal_is_reported_after_the_card(world, fake):
    for bad in ({"action": "nope"}, {"action": "propose_rule", "kind": "weird"}, {"action": "add_expense", "day": "yesterday", "amount": 5, "bucket": "x"},
                {"action": "add_expense", "day": "2026-10-05", "amount": -5, "bucket": "x"}, {"action": "remove_expense", "expense_id": "7"},
                {"action": "set_income", "monthly": "rich"}):
        assert run("finance_split_write", bad).startswith("Not done"), bad
    assert not cards
    fake.routes[f"POST {HH}/common"] = js({"detail": "bucket: not one of the household's"}, 422)
    ok, title, text = approve({"label": "Share an expense", "arg": "x", "payload": json.dumps(
        {"op": "split_write", "owner": "alice", "action": "add_expense", "body": {"day": "2026-10-05", "amount": 1.0, "bucket": "x"}})})
    assert not ok and "bucket" in text


# ── the executor ───────────────────────────────────────────────────────────

def test_a_forged_or_foreign_card_runs_nothing_and_unknown_ops_fall_back_to_the_apps_executor(world):
    seen, _ = world
    pl = json.dumps({"op": "sync_now", "owner": "alice", "account": ""})
    n = len(seen)
    for row in ({"label": "x", "payload": pl, "owner": "bob"}, {"label": "x", "payload": json.dumps({"op": "sync_now", "owner": "bob"}), "owner": "alice"},
                {"label": "x", "payload": json.dumps({"op": "format_disk", "owner": "alice"}), "owner": "alice"}, {"label": "x", "payload": "not json", "owner": "alice"}):
        assert not asyncio.run(fat.execute_approved(row))[0]
    assert len(seen) == n


def test_the_executor_refuses_when_writes_were_switched_off_after_the_card(world, monkeypatch):
    seen, _ = world
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    ok, _t, text = asyncio.run(fat.execute_approved({"label": "Sync", "owner": "alice", "payload": json.dumps({"op": "sync_now", "owner": "alice"})}))
    assert not ok and "not enabled" in text and not seen


def test_no_result_carries_an_address_a_code_or_an_id_of_the_card(world, fake):
    outs = [run("finance_link_start", {"institution_id": "XX:Example Bank", "country": "FR"}),
            run("finance_link_complete", {"state": "st-abcdefgh", "code": "THE-CODE-123"}),
            run("finance_import_statement", {"account": "acc-1"}, atts=[att()])]
    for o in outs:
        assert "https://" not in o and "THE-CODE-123" not in o and "ap0" not in o and "nonce" not in o.lower()


def test_a_statement_attached_earlier_is_found_in_the_stored_copy_of_the_conversation(world, monkeypatch):
    from assist import attachment_bridge as ab
    monkeypatch.setattr(ab, "_stored_rows", lambda c: [{"id": "ffff0000aaaa", "name": "september.csv", "kind": "text"},
                                                        {"id": "eeee1111bbbb", "name": "photo.png", "kind": "image"}])
    monkeypatch.setattr(ab.af, "read_bytes", lambda aid: CSV if aid == "ffff0000aaaa" else None)
    c = ctx()
    c.session.attachments = []                                   # the ten-minute copy has expired
    c.conversation = {"id": "conv1"}
    out = asyncio.run(tools.REGISTRY["finance_import_statement"].handler(c, {"account": "acc-1", "attachment": "september.csv"}))
    assert "needs the person's approval" in out and json.loads(cards[0]["payload"])["filename"] == "september.csv"
    assert "screenshot" in asyncio.run(tools.REGISTRY["finance_import_statement"].handler(c, {"account": "acc-1", "attachment": "photo.png"}))


def test_every_value_the_model_filled_in_is_on_the_card_the_person_approves(world, fake):
    seen, _ = world
    fake.routes[f"GET {HH}/split"] = jr(seen, VIEW)
    run("finance_link_start", {"institution_id": "XX:Example Bank", "country": "FR", "provider": "powens"})
    run("finance_adopt_session", {"session_id": "sess-12345678", "institution_id": "XX:Example Bank", "provider": "enable_banking"})
    run("finance_add_account", {"name": "Cash box", "kind": "cash", "currency": "chf", "balance": 40.5})
    run("finance_split_write", {"action": "set_income", "monthly": 2500})
    run("finance_split_write", {"action": "propose_rule", "kind": "by-category", "cadence": "weekly", "buckets": ["Home", "Leisure"],
                                "shares": {"alice": {"home": 60, "leisure": 50}, "bob": {"home": 40, "leisure": 50}}})
    run("finance_split_write", {"action": "add_expense", "day": "2026-10-05", "amount": 61.2, "bucket": "Groceries", "note": "market", "ref": "r-77"})
    shown = [c["title"] + " " + c["body"] for c in cards]
    for card_text, needed in zip(shown, (("powens",), ("enable_banking", "sess-123", "Example Bank"), ("cash", "CHF", "40.50"), ("2500.00",),
                                         ("by-category", "weekly", "home, leisure", "alice: home 60", "bob: home 40"),
                                         ("2026-10-05", "61.20", "groceries", "market", "r-77"))):
        for n in needed:
            assert n in card_text, (n, card_text)
    # what is frozen is what is shown: the same numbers
    assert json.loads(cards[3]["payload"])["body"] == {"monthly": 2500.0}


def test_shares_are_bounded(world):
    big = {f"p{i}": {"a": 1} for i in range(11)}
    assert run("finance_split_write", {"action": "propose_rule", "kind": "equal", "shares": big}).startswith("Not done")
    assert run("finance_split_write", {"action": "propose_rule", "kind": "equal", "shares": {"a": {"x": "lots"}}}).startswith("Not done")
    assert run("finance_split_write", {"action": "propose_rule", "kind": "equal", "shares": {"a": {"x": float("inf")}}}).startswith("Not done")
    assert not cards


def test_the_link_tool_does_not_promise_a_page_the_chat_cannot_open(world):
    out = run("finance_link_start", {"institution_id": "XX:Example Bank", "country": "FR"})
    assert "cannot open the bank's page" in out and "Data tab" in out and "Never promise" in out
    assert "external workflow" in tools.REGISTRY["finance_link_start"].description and "finance_adopt_session" in tools.REGISTRY["finance_link_start"].description


def test_a_wrapper_person_is_told_the_workflow_feeds_them(world, fake):
    fake.routes[f"POST {NATIVE}/sync/check"] = js({"detail": "the native mode is not used for you: your bank data comes from the external workflow "
                                                           "(wrapper), which ERI cannot trigger"}, 404)
    out = run("finance_sync_now", {})
    assert "external workflow" in out and "cannot trigger" in out and not cards
