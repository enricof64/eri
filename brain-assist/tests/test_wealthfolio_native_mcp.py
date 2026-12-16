# SPDX-License-Identifier: MPL-2.0
"""Wealthfolio's NATIVE MCP server as a first-class connector of ERI Finance (SPEC §878).

Run against a fake Wealthfolio 3.13 MCP server (tests/fake_wealthfolio_mcp.py: tools, scopes and annotations from the
verified catalogue, invented data) through brain-assist's OWN code: the template, the registry's risk policy, the
packaged preset, the approval path and the conformance script. No network, no real portfolio.
"""
import asyncio
import fnmatch
import importlib.util
import json
import re
import sys
import time
from pathlib import Path

import fake_wealthfolio_mcp as wf
import pytest
from conftest import bearer

from assist import approvals, brain, notify
from assist.agents import service as agents
from assist.auth import Principal
from assist.errors import ApiError
from assist.mcp_client import netguard, openapi, protocol, registry, store, templates
from assist.tools import ToolContext

FIN = Path(__file__).resolve().parents[2] / "integrations" / "wealthfolio"
sys.path.insert(0, str(FIN / "server"))
from finance_agent.app import lean_openapi  # noqa: E402
PRESET = json.loads((FIN / "agent" / "eri-finance.json").read_text(encoding="utf-8"))
CATALOG = json.loads((FIN / "mcp" / "catalog.json").read_text(encoding="utf-8"))
DECISIONS = json.loads((FIN / "mcp" / "decisions.json").read_text(encoding="utf-8"))
BY = {t["tool"]: t for t in CATALOG["tools"]}
NATIVE = "mcp__wealthfolio__"
KEY = "k" * 40


@pytest.fixture(scope="module")
def wf_url():
    return wf.start()


@pytest.fixture
def env(fake, monkeypatch, tmp_path, wf_url):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    brain.reset_cache()
    protocol.reset()
    wf.STATE.reset()
    wf.ALLOWED_HOSTS = None
    yield {"url": wf_url}
    protocol.reset()


H = bearer("sbmcp_alice")
P = Principal("alice", ("alice",), "app-alice", "alice")


def add_native(client, base, token):
    body = templates.build(templates.get("wealthfolio-native"), {"base": base, "token": token})
    r = client.post("/v1/mcp/servers", json=body, headers=H)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    asyncio.run(registry.refresh(sid))
    return sid


def entries(sid):
    return {e["name"]: e for e in registry.entries(store.get(sid))}


# ── the template ────────────────────────────────────────────────────────────

def test_template_is_a_plain_mcp_server_never_per_person():
    tp = templates.get("wealthfolio-native")
    body = templates.build(tp, {"base": "http://wealthfolio:8088/", "token": "wf-read-token"})
    assert body["type"] == "mcp" and body["transport"] == "streamable_http"
    assert body["url"] == "http://wealthfolio:8088/mcp" and body["slug"] == "wealthfolio"
    assert body["auth"] == {"header": "Authorization", "value": "Bearer wf-read-token"}
    assert body["offer_to_eri"] is False                                         # agent-only, never offered to ERI itself
    assert tp.get("per_person") is not True                                      # one token = one person's portfolio
    assert not tp.get("oauth") and tp["agent"] == {"preset": "eri-finance"}
    shown = json.dumps(templates.public(tp, "en"))
    assert "wf-read-token" not in shown and templates.public(tp, "it")["auth_type"] == "header"
    with pytest.raises(ApiError):
        templates.build(tp, {"base": "http://wealthfolio:8088"})                 # the token is required
    assert templates.of_server({"slug": "wealthfolio", "kind": "mcp"}) == "wealthfolio-native"
    assert not templates.per_person({"slug": "wealthfolio", "kind": "mcp"})


# ── the risk policy over the whole verified catalogue ───────────────────────

def test_read_token_lists_the_46_read_and_preview_tools_and_nothing_asks(client, fake, env):
    sid = add_native(client, env["url"], "wf-read-token")
    got = entries(sid)
    assert set(got) == {n for n, t in BY.items() if t["in_read_token"]} and len(got) == 46
    for name, e in got.items():
        assert e["risk"] == "read" and not e["needs_approval"] and e["available"], name
        assert BY[name]["kind"] in ("read", "preview"), name


def test_full_token_every_commit_asks_and_every_preview_runs(client, fake, env):
    sid = add_native(client, env["url"], "wf-full-token")
    got = entries(sid)
    assert set(got) == set(BY) and len(got) == CATALOG["tool_count"] == 83
    for name, e in got.items():
        kind = BY[name]["kind"]
        assert e["needs_approval"] == (kind == "write"), name       # previews and reads run; writes ask
        assert e["risk"] == ("write" if kind == "write" else "read"), name
        assert not e["trusted"], name                                # nothing is trusted by default
        assert len(e["exposed_name"]) <= 64, name
        assert e["annotations"].get("readOnlyHint") is BY[name]["readOnlyHint"], name
    # the destructive ones carry the hint ERI's approval card keys on
    assert got["commit_activity_deletions"]["annotations"]["destructiveHint"] is True
    assert got["refresh_market_data"]["needs_approval"] and got["link_transfer_activities"]["needs_approval"]
    assert not got["prepare_activity_deletions"]["needs_approval"] and not got["record_activity"]["needs_approval"]


def test_advisor_token_can_draft_but_has_no_commit(client, fake, env):
    sid = add_native(client, env["url"], "wf-advisor-token")
    got = entries(sid)
    assert {"record_activity", "prepare_activity_updates", "prepare_asset_classification"} <= set(got)
    assert not [n for n in got if n.startswith("commit_") or n in ("link_transfer_activities", "refresh_market_data")]
    assert not any(e["needs_approval"] for e in got.values())


# ── the preset ──────────────────────────────────────────────────────────────

# SPEC §879: the preset also offers the generic native writes. Each one is a pair: the preview runs at once, the commit
# asks on the phone. These are the previews each commit of the preset needs next to it.
RESERVED_NATIVE_READS = 7        # native_status, native_institutions, native_parity (SPEC §936) + native_budget_status, native_can_i_afford, native_subscriptions, native_merchant_lookup (SPEC 943): what `oapi__finance__native_*` admits
PARTNER = {"commit_asset_classification_draft": "prepare_asset_classification",
           "commit_categorization_rule": "create_categorization_rule",
           "commit_transaction_categories": "propose_transaction_categories"}


def preset_native():
    """The native tools the preset allows: its names and the `*_family` globs of the prepare/commit pairs (SPEC §937 made room
    for the native finance tools), expanded against the verified catalogue."""
    pats = [t[len(NATIVE):] for t in PRESET["tools"] if t.startswith(NATIVE)]
    return sorted(n for n in BY if any(fnmatch.fnmatchcase(n, p) for p in pats))


def preset_oapi():
    """The finance operations the preset allows (it names them and three globs: simula_*, *_calendar, spese_*), as op names.
    The `native_*` reads (SPEC §936/§937, the native status of the bank feed) are counted apart, see RESERVED_NATIVE_READS."""
    pats = [t for t in PRESET["tools"] if t.startswith("oapi__finance__") and t != "oapi__finance__native_*"]
    ops = [op["name"] for op in openapi.operations(lean_openapi()) if not op["name"].startswith("native_")]
    return sorted(o for o in ops if any(fnmatch.fnmatchcase("oapi__finance__" + o, p) for p in pats))


def test_preset_names_only_catalogued_tools_and_every_commit_has_its_preview():
    native = preset_native()
    assert native and len(native) == len(set(native)) == 54
    assert set(native) == {n for n, t in BY.items() if t["in_preset"]}
    for n in native:
        assert n in BY, n
        assert BY[n]["kind"] in ("read", "preview") or n.startswith("commit_") or n == "rerun_categorization_rules", n
    for n in native:
        if BY[n]["kind"] == "write":
            assert PARTNER.get(n, n.replace("commit_", "prepare_", 1)) in native or n == "rerun_categorization_rules", n
    # nothing the preset keeps for ours: the generic activity drafts, the transfer links, the previews we do not use
    for n in ("commit_activity_draft", "commit_activity_drafts", "record_activity", "link_transfer_activities",
              "unlink_transfer_activities", "refresh_market_data", "commit_categorization_preset"):
        assert n not in native, n
    assert {n for n, t in BY.items() if t["preset_phase1"]} <= set(native)


def test_preset_instructions_fit_say_which_to_use_and_route_the_native_edits():
    for ins in (PRESET["instructions"], PRESET["i18n"]["it"]["instructions"]):
        assert len(ins) < 8000
        assert "mcp__wealthfolio__*" in ins and "Never both versions of one read" in ins
        assert "(no approval, changes nothing" in ins and "SAME arguments" in ins          # the pair, and the one approval
        assert "*_activity_updates" in ins and "bypass that guard" in ins               # native edits skip the ERI-ownership guard
        for op in ("registra_operazione", "imposta_fonte_prezzo", "aggiorna_prezzo_manuale", "modifica_operazione",
                   "elimina_operazione", "riclassifica_trasferimento"):
            assert op in ins, op
        # every native tool of the preset is named, or covered by the family pattern the text names (`*_account_change`)
        stems = re.findall(r"\*_([a-z_]+)", ins)
        for n in preset_native():
            assert n in ins or any(st in n for st in stems), n
    assert PRESET["version"] == "2.5.0"


# The two reads of the native surface (SPEC §936) are the agent's own tools, not Wealthfolio operations:
# the decision table and the oapi preset cover the 47 Wealthfolio-era operations only.
NATIVE_SURFACE = {"native_status", "native_institutions", "native_budget_status", "native_can_i_afford", "native_subscriptions", "native_merchant_lookup"}


def test_preset_prunes_exactly_the_replaced_reads_and_keeps_the_rest_of_ours():
    ops = {op["name"] for op in openapi.operations(lean_openapi())} - NATIVE_SURFACE
    pruned = {r["op"] for r in DECISIONS["operations"] if r["decision"] == "replace"}
    assert pruned == {"storico_patrimonio", "obiettivi", "cerca_operazioni"}
    assert set(preset_oapi()) == ops - pruned and "oapi__finance__*" not in PRESET["tools"]
    for op in pruned:
        assert f"{op}" in PRESET["instructions"]                                 # named, with the rule "without native, use ours"


def test_tool_budget_fits_the_production_cap():
    """MCP_MAX_TOOLS counts every MCP tool of the turn, `finance` before `wealthfolio`: 44 + 54 = 98. An agent's list is
    capped at 200 NAMES (agents.service.MAX_TOOLS, AGENT_MAX_TOOLS), so three globs stand for seven read-only finance operations."""
    assert len(preset_oapi()) + len(preset_native()) == 98 <= 200
    # with the native reads of SPEC §936 and 943 the production MCP_MAX_TOOLS must be 105 (it is 100 today): a host setting, in the
    # PR of SPEC §937 and docs/operate/finance-native.md, so the cap never silently drops a Wealthfolio tool
    assert 98 + RESERVED_NATIVE_READS == 105          # SPEC 943 adds four reads: the host's MCP_MAX_TOOLS must be 105 when the plan is on
    assert len(PRESET["tools"]) <= 200 and sum(t.startswith("oapi__finance__") and "*" in t and "native" not in t for t in PRESET["tools"]) == 3
    assert "oapi__finance__native_*" in PRESET["tools"] and "finance_*" in PRESET["tools"]          # the native tools of SPEC §936/§937


def test_preset_exposes_exactly_its_tools_even_with_a_full_token(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")               # without an approver no write tool is offered at all
    monkeypatch.setenv("MCP_MAX_TOOLS", "100")                           # the documented setting: the default 40 would cut tools
    add_native(client, env["url"], "wf-full-token")
    exposed = {t.name for t in registry.tools_for(P, agent=PRESET["tools"])}
    want = {NATIVE + n for n in preset_native()}
    assert exposed == want                                                   # nothing outside the allowlist leaks in
    assert not [n for n in exposed if n.startswith(NATIVE + "link_") or "draft" in n and n != NATIVE + "commit_asset_classification_draft"]
    # without the connector the preset is simply inert
    assert not registry.tools_for(P, agent=["mcp__nothing__x"])


def test_preset_with_a_read_token_offers_only_reads_and_previews(client, fake, env):
    sid = add_native(client, env["url"], "wf-read-token")
    got = {n: e for n, e in entries(sid).items()}
    offered = [NATIVE + n for n in preset_native() if n in got]
    assert offered and all(not got[n[len(NATIVE):]]["needs_approval"] for n in offered)
    assert not [n for n in preset_native() if n.startswith("commit_") and n in got]


def test_agent_with_the_preset_can_be_created_before_the_connector_exists(client, fake, env):
    agents.store()._rows("DELETE FROM agents")
    r = client.post("/v1/agents", json=PRESET, headers=H)
    assert r.status_code == 201, r.text
    turn = agents.AgentTurn(r.json()["id"], "ERI Finance", tools=r.json()["tools"])
    assert turn.allows(NATIVE + "get_net_worth") and turn.allows("oapi__finance__patrimonio")
    assert turn.allows(NATIVE + "commit_account_change") and turn.allows(NATIVE + "prepare_account_change")
    assert not turn.allows(NATIVE + "commit_activity_draft") and not turn.allows(NATIVE + "link_transfer_activities")
    assert not turn.allows("oapi__finance__storico_patrimonio")                # pruned: the native read replaces it


# ── calls: reads run, writes wait for the phone ─────────────────────────────

def test_read_call_runs_and_sends_the_token(client, fake, env):
    add_native(client, env["url"], "wf-read-token")
    tools = {t.name: t for t in registry.tools_for(P, agent=PRESET["tools"])}
    out = asyncio.run(tools[NATIVE + "get_net_worth"].handler(ToolContext(principal=P), {}))
    assert "1000" in out and wf.STATE.calls[-1] == {"name": "get_net_worth", "args": {}}
    assert 'fonte="Wealthfolio (native MCP) · get_net_worth"' in out and "wf-read-token" not in out   # fenced as data


class FakeNotify:
    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, *, category=None, source=None, app=None):
        self.sent.append({"user_id": user_id, "payload": payload, "category": category})
        return notify.DeliveryResult(user_id=user_id, category=category or "job", requested="push",
                                     delivered=True, notification_id="n1")


def test_commit_waits_for_approval_with_frozen_arguments(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    add_native(client, env["url"], "wf-full-token")
    name = NATIVE + "commit_account_change"
    tools = {t.name: t for t in registry.tools_for(P, allowed=[name])}
    args = {"name": "Test Savings", "accountType": "CASH", "currency": "EUR", "trackingMode": "TRANSACTIONS"}
    out = asyncio.run(tools[name].handler(ToolContext(principal=P), dict(args)))
    assert "NOTHING has been executed" in out and not wf.STATE.committed     # the server was not called
    req = fn.sent[-1]["payload"]["approval"]
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=H, json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 200, r.text
    deadline = time.time() + 5.0
    while not [s for s in fn.sent if s["payload"].get("type") == "approval_result"] and time.time() < deadline:
        time.sleep(0.02)
    assert approvals.get(req["id"])["status"] == "executed"
    assert wf.STATE.committed == [{"name": "commit_account_change", "args": args}]    # the frozen call


def test_every_commit_of_the_preset_asks_and_is_never_trusted_and_every_preview_runs(client, fake, env):
    sid = add_native(client, env["url"], "wf-full-token")
    got = entries(sid)
    for n in preset_native():
        e = got[n]
        if BY[n]["kind"] == "write":
            assert e["needs_approval"] and e["risk"] == "write" and not e["trusted"], n          # a phone card, frozen
        else:
            assert not e["needs_approval"] and e["risk"] == "read", n                           # reads and previews run at once
    # the destructive ones (deletion, rerun, snapshots that replace a day) are flagged for the card
    for n in ("commit_activity_deletions", "commit_holdings_snapshot", "rerun_categorization_rules", "commit_categorization_rule_change"):
        assert got[n]["annotations"].get("destructiveHint") is True and got[n]["needs_approval"], n


# ── the generic native writes (SPEC §879): each commit executes the FROZEN arguments after the card; refusals are not «done» ──

def _stream(client, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    monkeypatch.setenv("MCP_MAX_TOOLS", "100")
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    add_native(client, env["url"], "wf-full-token")
    return fn


def approve(client, fn, name, args):
    """Ask the tool (a card), approve it on the phone, wait for the result; (approval row, result payload)."""
    full = NATIVE + name
    tools = {t.name: t for t in registry.tools_for(P, allowed=[full])}
    out = asyncio.run(tools[full].handler(ToolContext(principal=P), json.loads(json.dumps(args))))
    assert "NOTHING has been executed" in out, out
    req = [x for x in fn.sent if x["payload"].get("approval")][-1]["payload"]["approval"]
    before = len([x for x in fn.sent if x["payload"].get("type") == "approval_result"])
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=H, json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 200, r.text
    deadline = time.time() + 5.0
    while len([x for x in fn.sent if x["payload"].get("type") == "approval_result"]) == before and time.time() < deadline:
        time.sleep(0.02)
    return approvals.get(req["id"])


def preview(name, args):
    tools = {t.name: t for t in registry.tools_for(P, allowed=[NATIVE + name])}
    return asyncio.run(tools[NATIVE + name].handler(ToolContext(principal=P), dict(args)))


SAMPLES = {      # invented arguments, the shapes recorded in the catalogue
    "commit_account_change": {"name": "Savings", "accountType": "CASH", "currency": "EUR", "trackingMode": "TRANSACTIONS"},
    "commit_holdings_snapshot": {"accountId": "acc-h", "date": "2026-02-15", "positions": [{"assetId": "ast-1", "quantity": 7}],
                                 "cash": [{"currency": "EUR", "amount": 250}]},
    "commit_alternative_asset": {"kind": "PROPERTY", "name": "Flat", "currency": "EUR", "currentValue": 100000, "valueDate": "2026-02-01"},
    "commit_asset_classification_draft": {"assetId": "ast-1", "taxonomyId": "asset_classes",
                                          "assignments": [{"categoryId": "EQUITY", "weightBasisPoints": 10000}]},
    "commit_transaction_category": {"category": {"id": "cat-1", "taxonomyId": "spending_categories", "name": "Pets", "key": "pets",
                                                 "color": "#112233"}},
    "commit_categorization_rule": {"rule": {"id": "r1", "name": "Cafe", "pattern": "CAFE", "matchType": "contains"}},
    "rerun_categorization_rules": {"onlyUncategorized": True},
    "commit_transaction_categories": {"assignments": [{"activityId": "act-1", "taxonomyId": "spending_categories", "categoryId": "cat_x"}]},
    "commit_quote_import": {"quotes": [{"assetId": "ast-1", "date": "2026-03-02", "price": 0.9944, "currency": "EUR"}]},
    "commit_asset_update": {"assetId": "ast-1", "quoteMode": "MARKET", "preferredProvider": "CUSTOM:bf-isin-frac"},
    "commit_activity_import": {"activities": [{"date": "2026-01-10", "activityType": "DEPOSIT", "currency": "EUR", "amount": 5, "accountId": "a"}]},
    "commit_activity_updates": {"updates": [{"activityId": "act-1", "notes": "edited"}]},
    "commit_activity_deletions": {"activityIds": ["act-1"]},
}
REVIEWED = {     # commit -> (its preview, the preview's arguments); the preview hands the commit its arguments in `change`
    "commit_spending_splits": ("prepare_spending_splits", {"activityId": "act-1", "splits": [{"taxonomyId": "spending_categories", "categoryId": "c", "amount": "5"}]}),
    "commit_budget_change": ("prepare_budget_change", {"change": {"operation": "set_target", "target": {"periodKey": "default", "targetType": "category", "amount": "300"}}}),
    "commit_categorization_rule_change": ("prepare_categorization_rule_change", {"ruleId": "r1", "changes": {"pattern": "CAFE 2"}}),
    "commit_spending_event": ("prepare_spending_event", {"event": {"name": "Trip", "eventTypeId": "t", "startDate": "2026-02-01", "endDate": "2026-02-09"}}),
    "commit_spending_event_tag": ("prepare_spending_event_tag", {"activityId": "act-1", "eventId": "e1"}),
}


def test_the_preset_commits_are_all_covered_below():
    commits = {n for n in preset_native() if BY[n]["kind"] == "write"}
    assert commits == set(SAMPLES) | set(REVIEWED) and len(commits) == 18


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_each_generic_commit_waits_for_the_card_then_runs_the_frozen_arguments(client, fake, env, monkeypatch, name):
    fn = _stream(client, env, monkeypatch)
    row = approve(client, fn, name, SAMPLES[name])
    assert row["status"] == "executed", row
    assert wf.STATE.committed == [{"name": name, "args": SAMPLES[name]}]


@pytest.mark.parametrize("commit", sorted(REVIEWED))
def test_a_review_pair_hands_the_commit_its_arguments_and_a_replay_is_stale(client, fake, env, monkeypatch, commit):
    fn = _stream(client, env, monkeypatch)
    prep, pargs = REVIEWED[commit]
    out = preview(prep, pargs)                                              # runs at once, no card, nothing committed
    assert '"change"' in out and not wf.STATE.committed
    change = wf.behave(prep, pargs)[0]["change"]                            # what the server returned (the fake is deterministic)
    first = approve(client, fn, commit, change)
    assert first["status"] == "executed" and wf.STATE.committed[-1] == {"name": commit, "args": change}
    again = approve(client, fn, commit, change)                             # the same frozen change a second time: stale
    assert again["status"] == "failed"


REFUSED = [      # (commit, arguments, a word of the refusal): the server answers WITHOUT isError and has saved nothing
    ("commit_asset_update", {"assetId": "ast-1", "preferredProvider": "CUSTOM:nobody"}, "returned no quote"),
    ("commit_activity_deletions", {"activityIds": ["missing"]}, "Not found"),
    ("commit_activity_updates", {"updates": [{"activityId": "missing", "notes": "x"}]}, "Not found"),
    ("commit_activity_import", {"activities": [{"date": "2026-01-10", "activityType": "DEPOSIT", "currency": "EUR", "amount": 5,
                                                "accountId": "a", "comment": "dup"}]}, "duplicate_skipped"),
]


@pytest.mark.parametrize("name,args,word", REFUSED, ids=[r[0] for r in REFUSED])
def test_a_refusal_without_iserror_is_a_failed_approval_with_the_servers_words(client, fake, env, monkeypatch, name, args, word):
    fn = _stream(client, env, monkeypatch)
    row = approve(client, fn, name, args)
    assert row["status"] == "failed" and word in json.dumps(row) + json.dumps([x["payload"] for x in fn.sent])


def test_quote_conflict_is_not_done_and_overwrite_is_(client, fake, env, monkeypatch):
    fn = _stream(client, env, monkeypatch)
    q = {"quotes": [{"assetId": "ast-9", "date": "2026-03-02", "price": 0.99, "currency": "EUR"}]}
    assert approve(client, fn, "commit_quote_import", q)["status"] == "executed"
    other = {"quotes": [dict(q["quotes"][0], price=0.98)]}
    assert approve(client, fn, "commit_quote_import", other)["status"] == "failed"                        # conflict, saved nothing
    assert approve(client, fn, "commit_quote_import", {"quotes": [dict(other["quotes"][0], overwrite=True)]})["status"] == "executed"


def test_a_linked_pair_is_one_deleted_entry_and_a_partial_success_is_done(client, fake, env, monkeypatch):
    fn = _stream(client, env, monkeypatch)
    assert approve(client, fn, "commit_activity_deletions", {"activityIds": ["leg-a", "leg-b"]})["status"] == "executed"
    row = approve(client, fn, "commit_activity_deletions", {"activityIds": ["act-1", "missing"]})            # one deleted, one error
    assert row["status"] == "executed"


def test_nothing_saved_reads_only_the_shapes_it_knows():
    ns = registry.nothing_saved
    assert ns({"structuredContent": {"committed": False}}) and not ns({"structuredContent": {"committed": True}})
    assert ns({"structuredContent": {"deleted": [], "errors": [{"m": 1}]}}) and not ns({"structuredContent": {"deleted": [{}], "errors": [{"m": 1}]}})
    assert ns({"structuredContent": {"financialRows": [{"financialStatus": "duplicate_skipped"}]}})
    assert not ns({"structuredContent": {"financialRows": [{"financialStatus": "imported"}]}})
    # another server that merely returns an `errors` list, or text only, is never affected
    assert not ns({"structuredContent": {"id": 5, "errors": ["a warning"]}}) and not ns({"content": [{"type": "text", "text": "{}"}]})
    assert not ns({"structuredContent": ["errors"]})


def test_preview_runs_without_a_card_and_changes_nothing(client, fake, env):
    add_native(client, env["url"], "wf-full-token")
    name = NATIVE + "prepare_activity_deletions"
    tools = {t.name: t for t in registry.tools_for(P, allowed=[name])}
    out = asyncio.run(tools[name].handler(ToolContext(principal=P), {"activityIds": "x"}))
    assert '"ready": true' in out and not wf.STATE.committed


def test_a_server_cannot_talk_a_write_into_a_read(client, fake, env):
    """The pins (SPEC §19.3) apply: a commit that later claims readOnlyHint stays a write. The fake serves its own copy
    of the catalogue (`wf.CATALOG`), so the change is made there, which is what the server advertises."""
    sid = add_native(client, env["url"], "wf-full-token")
    entry = next(t for t in wf.CATALOG["tools"] if t["tool"] == "commit_activity_deletions")
    assert entry["readOnlyHint"] is False and entries(sid)["commit_activity_deletions"]["needs_approval"]
    entry["readOnlyHint"] = True
    try:
        asyncio.run(registry.refresh(sid))
        assert next(t for t in store.get(sid)["tools_cache"]
                    if t["name"] == "commit_activity_deletions")["annotations"]["readOnlyHint"] is True   # it DID claim it
        e = entries(sid)["commit_activity_deletions"]
        assert e["needs_approval"] and e["risk"] == "write" and e["risk_source"] == "pinned"
    finally:
        entry["readOnlyHint"] = False
        asyncio.run(registry.refresh(sid))


def test_both_servers_fit_the_per_turn_cap_only_when_it_is_raised(client, fake, env, monkeypatch):
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    """ERI Finance with the native connector offers 44 finance operations plus 54 native tools (98; `finance` sorts before
    `wealthfolio`): the default MCP_MAX_TOOLS of 40 would cut the native ones first. The documented setting (100) keeps all."""
    add_native(client, env["url"], "wf-full-token")
    body = templates.build(templates.get("wealthfolio-native"), {"base": env["url"], "token": "wf-read-token"})
    body.update({"name": "Finance stand-in", "slug": "finance"})
    sid = client.post("/v1/mcp/servers", json=body, headers=H).json()["id"]          # 46 tools, sorts before wealthfolio
    asyncio.run(registry.refresh(sid))
    agent = ["mcp__finance__*"] + [t for t in PRESET["tools"] if t.startswith(NATIVE)]
    want = {NATIVE + n for n in preset_native()}
    monkeypatch.setenv("MCP_MAX_TOOLS", "100")
    assert want <= {t.name for t in registry.tools_for(P, agent=agent)}               # 46 stand-in + 54 = 100: exactly the cap
    monkeypatch.setenv("MCP_MAX_TOOLS", "40")
    assert not want & {t.name for t in registry.tools_for(P, agent=agent)}              # the trap the guide documents


def test_the_cap_counts_the_servers_offered_to_eri_only_in_legacy_mode(client, fake, env, monkeypatch):
    """`AGENT_TOOLS_MODE=scoped` (production, SPEC §692): only the agent's listed tools count, so 44 + 54 = 98 fits MCP_MAX_TOOLS=100.
    In `legacy` mode every tool of a server offered to ERI is in the block too and counts toward the same cap."""
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice")
    add_native(client, env["url"], "wf-full-token")
    body = templates.build(templates.get("wealthfolio-native"), {"base": env["url"], "token": "wf-read-token"})
    body.update({"name": "Offered", "slug": "aaa-offered", "offer_to_eri": True})     # sorts before `wealthfolio`
    sid = client.post("/v1/mcp/servers", json=body, headers=H).json()["id"]
    asyncio.run(registry.refresh(sid))
    want = {NATIVE + n for n in preset_native()}
    monkeypatch.setenv("MCP_MAX_TOOLS", "60")
    scoped = {t.name for t in registry.tools_for(P, allowed=list(PRESET["tools"]))}
    assert want <= scoped                                                         # the offered server's tools are not in the block
    legacy = {t.name for t in registry.tools_for(P, agent=list(PRESET["tools"]))}
    assert len(legacy) == 60 and not want <= legacy                              # 46 offered tools came first: native ones were cut


def test_the_real_container_name_passes_the_ssrf_guard(monkeypatch):
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "wealthfolio_enrico")
    monkeypatch.setattr(netguard, "RESOLVER", lambda h, p: ["172.31.0.12"])
    t = asyncio.run(netguard.vet("http://wealthfolio_enrico:8088/mcp"))              # an underscore in the host name
    assert t.ip == "172.31.0.12"


# ── the catalogue and the decision table ────────────────────────────────────

def test_catalogue_is_consistent():
    assert CATALOG["wealthfolio"] == "3.13.1" and CATALOG["tool_count"] == len(CATALOG["tools"]) == 83
    assert len(BY) == 83 and len(CATALOG["scopes"]) == 17
    for t in CATALOG["tools"]:
        assert set(t["scopes"]) <= set(CATALOG["scopes"]), t["tool"]
        assert t["kind"] in ("read", "preview", "write") and t["risk"] in ("read", "preview", "write", "write-destructive")
        assert (t["kind"] == "write") == (not t["readOnlyHint"]), t["tool"]
        assert t["in_read_token"] == (set(t["scopes"]) <= set(wf.READ_SCOPES)), t["tool"]
        assert t["verified"] and "tools/list throwaway" in t["verified"]
        assert isinstance(t["write_observed"], bool) and isinstance(t["preview_observed"], bool)
        assert not (t["write_observed"] and t["kind"] != "write") and not (t["preview_observed"] and t["kind"] == "write")
        # SPEC §879: every write tool and every preview was run with valid arguments on a throwaway; the column says what happened
        assert t["write_observed"] == (t["kind"] == "write") and t["preview_observed"] == (t["kind"] == "preview"), t["tool"]
        assert t["observed"] and isinstance(t["in_preset"], bool), t["tool"]
        if t["kind"] == "write":
            assert not t["preview_observed"]
        if t["tool"].startswith("commit_"):
            assert t["kind"] == "write" and t["scopes"][0].endswith(":write")
        if t["tool"].startswith(("prepare_", "record_")):
            assert t["readOnlyHint"] is True


def test_decision_table_covers_exactly_the_47_finance_operations():
    ops = {op["name"] for op in openapi.operations(lean_openapi())} - NATIVE_SURFACE
    rows = DECISIONS["operations"]
    assert len(rows) == len(ops) == 47 and {r["op"] for r in rows} == ops
    for r in rows:
        assert r["decision"] in ("keep", "replace", "wrap") and r["phase"] in (0, 1, 2), r["op"]
        for n in r["native"]:
            assert n in BY, (r["op"], n)
        if r["decision"] == "replace":
            assert r["native"] and r["phase"] == 1, r["op"]
            assert all(BY[n]["kind"] == "read" for n in r["native"]), r["op"]       # a replacement is a read, phase 1
        if r["decision"] == "wrap":
            assert r["native"], r["op"]
        assert r["why"], r["op"]
    # what the preset prefers natively is exactly what the table calls phase 1
    ph1 = {n for r in rows if r["phase"] == 1 for n in r["native"] if BY[n]["kind"] == "read"}
    assert ph1 <= set(preset_native())
    # phase 2 = our wrapper calls the native pair inside the same approval card: every such op is a wrap with native tools
    for r in rows:
        if r["phase"] == 2:
            assert r["decision"] == "wrap" and r["native"], r["op"]


# ── the conformance script ──────────────────────────────────────────────────

def load_script(name):
    spec = importlib.util.spec_from_file_location(name, FIN / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def run_conformance(monkeypatch, capsys, url, token, *args):
    mod = load_script("mcp_conformance")
    monkeypatch.setenv("WF_MCP_URL", url + "/mcp")
    monkeypatch.setenv("WF_MCP_TOKEN", token)
    code = mod.main(list(args))
    return code, capsys.readouterr()


def test_conformance_clean_read_only_and_never_calls_a_tool(env, monkeypatch, capsys):
    code, out = run_conformance(monkeypatch, capsys, env["url"], "wf-read-token", "--expect", "read")
    assert code == 0 and "conformant" in out.out and "46 tools listed, 37" in out.out
    assert not wf.STATE.calls and "wf-read-token" not in out.out + out.err


def test_conformance_flags_a_token_stronger_than_expected(env, monkeypatch, capsys):
    code, out = run_conformance(monkeypatch, capsys, env["url"], "wf-full-token", "--expect", "read")
    assert code == 1 and "FAIL" in out.out and "commit_activity_draft" in out.out
    assert run_conformance(monkeypatch, capsys, env["url"], "wf-advisor-token", "--expect", "advisor")[0] == 0
    assert run_conformance(monkeypatch, capsys, env["url"], "wf-full-token")[0] == 0           # `any`: no expectation


def test_conformance_flags_annotation_drift_and_unknown_tools(env, monkeypatch, capsys, tmp_path):
    cat = json.loads(json.dumps(CATALOG))
    next(t for t in cat["tools"] if t["tool"] == "get_net_worth")["readOnlyHint"] = False       # drift
    cat["tools"] = [t for t in cat["tools"] if t["tool"] != "get_goals"]                         # "new" tool
    path = tmp_path / "cat.json"
    path.write_text(json.dumps(cat), encoding="utf-8")
    code, out = run_conformance(monkeypatch, capsys, env["url"], "wf-read-token", "--catalog", str(path))
    assert code == 1
    assert "get_net_worth: readOnlyHint is True" in out.out and "unknown tool get_goals" in out.out


def test_conformance_unreachable_and_bad_token(env, monkeypatch, capsys):
    assert run_conformance(monkeypatch, capsys, env["url"], "nope")[0] == 2
    assert run_conformance(monkeypatch, capsys, "http://127.0.0.1:9", "wf-read-token")[0] == 2
    monkeypatch.delenv("WF_MCP_TOKEN")
    monkeypatch.delenv("WF_MCP_URL")
    assert load_script("mcp_conformance").main([]) == 2


def test_host_allowlist_is_the_servers_and_brain_assists_to_fix(client, fake, env):
    """WF_MCP_ALLOWED_HOSTS refuses a Host it does not list: the connector reports it instead of failing silently."""
    wf.ALLOWED_HOSTS = ["wealthfolio:8088"]
    body = templates.build(templates.get("wealthfolio-native"), {"base": env["url"], "token": "wf-read-token"})
    sid = client.post("/v1/mcp/servers", json=body, headers=H).json()["id"]
    r = client.post(f"/v1/mcp/servers/{sid}/test", headers=H).json()
    assert r["ok"] is False and r["error"]["message"]


# ── the guide stays true to the catalogue ───────────────────────────────────

def test_guide_lists_every_tool_every_operation_and_the_real_preset_sizes():
    doc = (FIN / "docs" / "NATIVE_MCP.md").read_text(encoding="utf-8")
    for name in BY:
        assert f"`{name}`" in doc, name
    for r in DECISIONS["operations"]:
        assert f"`{r['op']}`" in doc, r["op"]
    tok = load_script("mcp_token")
    for preset, size in (("read", 46), ("advisor", 52), ("bookkeeper", 77), ("full", 83)):
        assert len(wf.tools_for(tok.PRESETS[preset]["scopes"])) == size, preset
        assert f"{size} tools" in doc, preset
    assert "SPEC §878" in doc and "SPEC §879" in doc and "FINANCE_WF_MCP_TOKEN_FILE" in doc
