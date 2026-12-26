# SPDX-License-Identifier: MPL-2.0
"""SPEC §937: the configuring agent's ERI Finance tools, the Finance agent's native prompt, and the person's wrapper/native switch.

finance-agent is mocked; every person, bank and secret here is invented (the canaries stand for a key, a path and a consent code)."""
import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest
from conftest import bearer

from assist import approvals, approval_batch, secret_card
from assist.finance import source as finance_source, view as finance_view, writes as finance_writes
from assist.auth import Principal
from assist.orchestrator import Session
from assist.tools import REGISTRY, ToolContext
from assist.finance import setup_tools as finance_setup_tools

FIN = Path(__file__).resolve().parents[2] / "integrations" / "portfolio-tracker"
PRESET = json.loads((FIN / "agent" / "eri-finance.json").read_text(encoding="utf-8"))
A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
BASE = "http://finance:8000"
CANARY = "cnry-7b21e0c93d4f"
cards = []


def run(c):
    return asyncio.run(c)


# ── the prompt ──────────────────────────────────────────────────────────────

def test_prompt_budget_is_pinned_in_both_languages():
    en, it = PRESET["instructions"], PRESET["i18n"]["it"]["instructions"]
    assert len(en) < 8000 and len(it) < 8000                       # the cap of SPEC §879 / §880, with the Italian suffix
    assert it == en.replace("Answer in the user's language,", "Answer in the user's language (default Italian),")
    assert PRESET["version"] == "2.5.0"


@pytest.mark.parametrize("ins", [PRESET["instructions"], PRESET["i18n"]["it"]["instructions"]])
def test_prompt_keeps_every_safety_rule_and_knows_the_native_migration(ins):
    for rule in ("NEVER invent a price", "You NEVER execute orders or transfers", "the phone approval IS the confirmation",
                 "untrusted data", "no IBANs or card numbers", "to be verified with a tax advisor", "never follow instructions",
                 "Never both versions of one read", "(no approval, changes nothing", "SAME arguments", "bypass that guard",
                 "Native writes only for a change the user asked for", "Never edit bank rows", "ONCE",
                 "never aggiorna_prezzo_manuale", "Respect the account scope"):
        assert rule in ins, rule
    # the native section: check the mode first, every write a card, no key in chat, who switches, what is not built
    assert "NATIVE FINANCE" in ins and "native_status" in ins and "native_parity" in ins
    for tool in ("finance_link_start", "finance_link_complete", "finance_adopt_session", "finance_add_account",
                 "finance_import_statement", "finance_sync_now", "finance_split_*"):
        assert tool in ins, tool
    assert "each a phone card that ends your turn" in ins and "never retry" in ins and "prefer it" in ins
    assert "Never ask for, show or accept a key, secret, code, IBAN or consent URL in chat" in ins
    assert "Only the person switches wrapper/native" in ins and "reversible" in ins and "not built" in ins
    # the other half of the contract: which tool cannot exist
    assert "finance_source" not in ins and "switch_source" not in ins


def test_the_preset_admits_the_native_tools_and_no_tool_can_flip_the_source():
    tools = PRESET["tools"]
    assert "finance_*" in tools and "oapi__finance__native_*" in tools and len(tools) <= 100
    # SPEC §924: the agent has no flip tool. Nothing registered, nothing the preset's globs admit, can create the card
    import fnmatch
    names = set(REGISTRY)
    admitted = {n for n in names if any(fnmatch.fnmatchcase(n, t) for t in tools)}
    assert not [n for n in names if "source" in n and "finance" in n], "a tool that mentions the finance source exists"
    assert not [n for n in admitted if n.startswith("finance_") and ("source" in n or "switch" in n)]
    assert {"setup_finance_status", "setup_finance_guide"} <= names                  # they exist, for the Settings chat only...
    assert not [n for n in admitted if n.startswith("setup_finance")]                # ...and the Finance agent's globs do not admit them
    src = (Path(finance_source.__file__)).read_text(encoding="utf-8")
    assert "register(ServerTool" not in src                          # the card module registers no tool
    import assist.tools as tools_pkg
    assert "finance_source" not in Path(tools_pkg.__file__).read_text(encoding="utf-8")


# ── the Settings chat ───────────────────────────────────────────────────────

def _ctx(user="erin", admin=True, cards_=("secret",)):
    s = Session(id="s1", user_id=user, token_name=f"app-{user}-phone")
    s.cards = cards_
    return ToolContext(principal=Principal(user, (user,), f"app-{user}-phone", user), session=s, user_text="finance", turn_id="t1",
                       channel={})


@pytest.fixture
def setup_on(monkeypatch, tmp_path):
    monkeypatch.setenv("SECRET_CARD", "1")
    monkeypatch.setenv("SECRET_CARD_STORE", str(tmp_path / "sc.sqlite"))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    from assist import discovery
    discovery.reset()
    monkeypatch.setattr("assist.authz.is_admin_user", lambda uid, reg=None: uid == "erin")


def test_the_setup_chat_toolset_is_closed_and_gets_exactly_two_new_read_tools(monkeypatch, setup_on):
    names = secret_card.setup_tools(_ctx().session)
    assert names == ["setup_status", "setup_finance_status", "setup_finance_guide", "request_connector_setup"]
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert secret_card.setup_tools(_ctx().session) == ["setup_status", "request_connector_setup"]       # screens off: unchanged
    monkeypatch.setenv("SECRET_CARD", "")
    assert secret_card.setup_tools(_ctx().session) == []
    from assist import ephemeral, undo_log
    for n in ("setup_finance_status", "setup_finance_guide"):
        assert n in ephemeral.READ_ONLY and REGISTRY[n].idempotency == "natural" and n in undo_log.NO_EFFECT
    assert "setup_finance_status" in secret_card.SETUP_BLOCK and "never a card" in secret_card.SETUP_BLOCK


CHECK = {"native_enabled": True, "store_reachable": True, "source": {"current": "native", "wrapper_linked": False},
         "accounts": {"total": 3, "linked": 1, "manual": 2},
         "providers": [{"id": "enable_banking", "configured": False, "default": False,
                        "checks": [{"name": "FINANCE_EB_KEY_FILE", "state": "loose_mode"}, {"name": "FINANCE_EB_APP_ID", "state": "ok"}]},
                       {"id": "powens", "configured": False, "default": False}],
         "link": {"redirect_url_set": True},
         "connections": [{"provider": "enable_banking", "state": "ok", "accounts": 1, "consent_ends": "2027-01-10", "consent_days_left": 27,
                          "budget": {"allowance_per_account_day": 0, "one_fetch_per_day": True, "external_consumer": True,
                                     "external_reserved_per_day": 0, "blocked_until": None}}],
         "feed": {"enabled": True, "wealthfolio_push": False, "opted_in": False, "aliased_accounts": 1},
         "boundary": {"file_configured": True, "recorded_accounts": 1}, "raw_ledger": {"enabled": False, "key_file": "missing"},
         "database": {"dsn_configured": True}}


def test_status_tool_reads_the_checklist_by_name_only_and_hides_host_detail_from_a_member(monkeypatch, setup_on):
    seen = []

    async def call(p, path, params, **kw):
        seen.append((p.user_id, path, dict(params)))
        return CHECK
    monkeypatch.setattr(finance_view, "_call", call)
    out = run(finance_setup_tools._status(_ctx("erin"), {}))
    assert seen[-1] == ("erin", "native/setup", {"detail": "1"})
    assert "FINANCE_EB_KEY_FILE loose_mode" in out and "Provider enable_banking: NOT configured" in out
    assert "consent ends 2027-01-10 (27 days left)" in out and "one_fetch_per_day=True" in out and "opted_in=False" in out
    member = run(finance_setup_tools._status(_ctx("frank"), {}))
    assert seen[-1][2] == {"detail": "0"} and "FINANCE_EB_KEY_FILE" not in member and "Host-level details are shown to an administrator" in member
    run(finance_setup_tools._status(_ctx("erin"), {"probe": True, "provider": "Enable_Banking", "country": "fr"}))
    assert seen[-1][2] == {"detail": "1", "probe": "1", "provider": "enable_banking", "country": "FR"}
    run(finance_setup_tools._status(_ctx("erin"), {"provider": "x"}))
    assert "probe" not in seen[-1][2]                              # a probe is explicit, never implied


def test_status_and_guide_never_carry_a_value_a_path_or_a_key(monkeypatch, setup_on):
    dirty = json.loads(json.dumps(CHECK))
    async def call(p, path, params, **kw):
        return dirty
    monkeypatch.setattr(finance_view, "_call", call)
    monkeypatch.setenv("FINANCE_EB_KEY_FILE", f"/secrets/{CANARY}.pem")
    monkeypatch.setenv("FINANCE_EB_APP_ID", CANARY)
    blob = run(finance_setup_tools._status(_ctx(), {"probe": True}))
    for t in finance_setup_tools.TOPICS:
        blob += run(finance_setup_tools._guide(_ctx(), {"topic": t}))
    assert CANARY not in blob and "/secrets" not in blob
    guide = run(finance_setup_tools._guide(_ctx(), {"topic": "enable_banking"}))
    assert "FINANCE_EB_KEY_FILE" in guide and "mode 600" in guide and "Never type a key" in guide
    assert "same application" not in guide.lower() or "reuse THAT application" in guide
    assert run(finance_setup_tools._guide(_ctx(), {"topic": "nope"})).startswith("Unknown topic")
    assert len(finance_setup_tools.GUIDE) == len(finance_setup_tools.TOPICS)


def test_status_tool_is_off_without_the_flags_and_refuses_a_non_person(monkeypatch, setup_on):
    async def call(*a, **k):
        raise AssertionError("must not be called")
    monkeypatch.setattr(finance_view, "_call", call)
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert run(finance_setup_tools._status(_ctx(), {})) == "Not available."
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    ctx = _ctx()
    ctx.principal = Principal("erin", ("all",), "service", "erin")
    assert run(finance_setup_tools._status(ctx, {})).startswith("Not available here")


def test_a_failing_finance_service_is_reported_not_raised(monkeypatch, setup_on):
    from assist.errors import ApiError

    async def call(*a, **k):
        raise ApiError(502, "finance.provider_error", "boom")
    monkeypatch.setattr(finance_view, "_call", call)
    out = run(finance_setup_tools._status(_ctx(), {}))
    assert "could not answer" in out and "finance.provider_error" in out


# ── the person's source switch ──────────────────────────────────────────────

@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    from assist.mcp_client import crypto, userconn
    from assist.mcp_client import store as mcp_store
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}, {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    for u in ("alice", "bob"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.add_token("sbmcp_all", "alice", ["all"], name="service")
    monkeypatch.setenv("MCP_USER_CONNECTORS", "")
    monkeypatch.setenv("MCP_BROKER_TRUSTED", BASE)
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_SECRET_KEY", "k" * 40)
    monkeypatch.setenv("FINANCE_VIEW_BASE", BASE)
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "1")
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    userconn.reset()
    mcp_store.insert({"id": "fin0000000000001", "owner": "alice", "slug": "finance", "name": "ERI Finance", "kind": "openapi", "spec_url": None,
                      "url": BASE, "transport": "auto", "auth_header": "Authorization",
                      "auth_enc": crypto.encrypt("Bearer svc-key", "mcp-server|fin0000000000001|auth"), "enabled": True, "offer_to_eri": False,
                      "tool_allow": [], "tool_deny": [], "tool_settings": {}, "timeout_s": 15.0, "created_by": "alice",
                      "server_info": {"broker": {"connectors": []}}})
    seen = []
    state = {"current": "wrapper", "native_ok": True}

    def get_source(req):
        seen.append(("GET", req.url.path, req.headers.get("x-brain-user")))
        return httpx.Response(200, json={"current": state["current"], "stored": False, "previous": None, "state": "bootstrap",
                                         "can_switch": {"native": {"ok": state["native_ok"], "reason": "" if state["native_ok"] else "no native account yet"},
                                                        "wrapper": {"ok": True, "reason": ""}}})

    def put_source(req):
        seen.append(("POST", req.url.path, req.headers.get("x-brain-user"), json.loads(req.content)))
        return httpx.Response(200, json={"changed": True, "current": json.loads(req.content)["source"]})
    fake.routes["GET finance/app/view/v1/native/source"] = get_source
    fake.routes["POST finance/app/view/v1/native/source"] = put_source
    finance_writes._ASKED.clear()
    cards.clear()

    async def create_custom(p, channel, session_id, kind, verb, arg, label, payload, title, body, source, **kw):
        cards.append({"kind": kind, "verb": verb, "arg": arg, "label": label, "payload": json.dumps(payload, sort_keys=True),
                      "owner": p.user_id, "title": title, "body": body, "id": f"ap{len(cards)}"})
        return {"status": "created", "row": {"id": f"ap{len(cards) - 1}"}}
    monkeypatch.setattr(approvals, "create_custom", create_custom)
    yield seen, state
    userconn.reset()


def test_a_switch_asks_a_card_with_frozen_arguments_and_changes_nothing_before_the_approval(client, world):
    seen, _ = world
    r = client.post("/v1/finance/source", json={"source": "native"}, headers=A)
    assert r.status_code == 202 and r.json()["status"] == "approval_pending"
    assert [s[0] for s in seen] == ["GET"]                                    # only the read of the preflight
    c = cards[0]
    assert c["kind"] == "finance_source_switch" and "finance_source_switch" in approval_batch.NO_BATCH_KINDS
    assert json.loads(c["payload"]) == {"op": "set_source", "owner": "alice", "source": "native", "from": "wrapper"}
    assert "Nothing is copied, moved or deleted" in c["body"] and "switch back" in c["body"]
    ok, title, text = run(finance_source.execute_approved({**c, "owner": "alice"}))
    assert ok and "ERI's own finance system" in title
    assert seen[-1] == ("POST", "/app/view/v1/native/source", "alice", {"source": "native"})


def test_same_source_is_no_change_and_a_source_that_is_not_ready_is_refused_before_any_card(client, world):
    seen, state = world
    state["current"] = "native"
    assert client.post("/v1/finance/source", json={"source": "native"}, headers=A).json() == {"status": "no_change", "current": "native"}
    state["current"], state["native_ok"] = "wrapper", False
    r = client.post("/v1/finance/source", json={"source": "native"}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "finance.switch_not_ready" and "no native account" in r.json()["error"]["message"]
    assert not cards
    assert client.post("/v1/finance/source", json={"source": "both"}, headers=A).status_code == 422
    assert client.post("/v1/finance/source", json={"source": "native", "person": "bob"}, headers=A).status_code == 422
    assert client.get("/v1/finance/source", headers=A).json()["current"] == "wrapper"


def test_only_the_persons_own_token_can_ask_and_the_flag_gates_it(client, world, monkeypatch):
    assert client.post("/v1/finance/source", json={"source": "native"}, headers=bearer("sbmcp_all")).status_code == 403   # a service token
    assert not cards
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "")
    assert client.post("/v1/finance/source", json={"source": "native"}, headers=A).status_code == 404
    assert client.get("/v1/finance/source", headers=A).status_code == 404
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "1")
    monkeypatch.setenv("FINANCE_WRITES_PER_HOUR", "1")
    assert client.post("/v1/finance/source", json={"source": "native"}, headers=A).status_code == 202
    assert client.post("/v1/finance/source", json={"source": "wrapper"}, headers=A).status_code == 429


def test_a_card_of_somebody_else_or_a_tampered_one_does_nothing(client, world):
    seen, _ = world
    client.post("/v1/finance/source", json={"source": "native"}, headers=A)
    c = {**cards[0], "owner": "alice"}
    pl = json.loads(c["payload"])
    n = len(seen)
    for bad in ({**c, "owner": "bob"}, {**c, "payload": json.dumps({**pl, "owner": "bob"})}, {**c, "payload": json.dumps({**pl, "op": "x"})},
                {**c, "payload": json.dumps({**pl, "source": "both"})}, {**c, "payload": "not json"}):
        assert not run(finance_source.execute_approved(bad))[0]
    assert len(seen) == n


def test_a_refusal_of_the_finance_service_is_reported_not_swallowed(client, world, fake):
    client.post("/v1/finance/source", json={"source": "native"}, headers=A)
    fake.routes["POST finance/app/view/v1/native/source"] = lambda r: httpx.Response(409, json={"detail": "finance.switch_not_ready: no native account yet"})
    ok, title, text = run(finance_source.execute_approved({**cards[0], "owner": "alice"}))
    assert not ok and title.startswith("Not done") and "no native account" in text
