# SPDX-License-Identifier: AGPL-3.0-only
"""Wealthfolio's NATIVE MCP server as a first-class connector of ERI Finance (SPEC §878).

Run against a fake Wealthfolio 3.13 MCP server (tests/fake_wealthfolio_mcp.py: tools, scopes and annotations from the
verified catalogue, invented data) through brain-assist's OWN code: the template, the registry's risk policy, the
packaged preset, the approval path and the conformance script. No network, no real portfolio.
"""
import asyncio
import importlib.util
import json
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

def test_preset_names_only_catalogued_read_tools_and_explains_each():
    native = [t[len(NATIVE):] for t in PRESET["tools"] if t.startswith(NATIVE)]
    assert native and len(native) == len(set(native)) <= 20
    for n in native:
        assert n in BY, n
        assert BY[n]["kind"] == "read" and BY[n]["in_read_token"], n          # phase 1: reads only
        assert BY[n]["preset_phase1"] is True and n in PRESET["instructions"], n
    assert {n for n, t in BY.items() if t["preset_phase1"]} == set(native)
    assert not [t for t in PRESET["tools"] if t.startswith(NATIVE) and BY[t[len(NATIVE):]]["kind"] != "read"]
    for ins in (PRESET["instructions"], PRESET["i18n"]["it"]["instructions"]):
        assert len(ins) < 8000
        assert "mcp__wealthfolio__*" in ins and "never both versions of one read" in ins
        assert "ALL writes" in ins                                           # phase 1: every write stays on oapi__finance__
    assert "oapi__finance__*" in PRESET["tools"]                             # the existing tools are untouched


def test_preset_exposes_only_its_reads_even_with_a_full_token(client, fake, env):
    add_native(client, env["url"], "wf-full-token")
    exposed = {t.name for t in registry.tools_for(P, agent=PRESET["tools"])}
    want = {t for t in PRESET["tools"] if t.startswith(NATIVE)}
    assert exposed == want                                                   # no write tool leaks in through the preset
    # without the connector the preset is simply inert
    assert not registry.tools_for(P, agent=["mcp__nothing__x"])


def test_agent_with_the_preset_can_be_created_before_the_connector_exists(client, fake, env):
    agents.store()._rows("DELETE FROM agents")
    r = client.post("/v1/agents", json=PRESET, headers=H)
    assert r.status_code == 201, r.text
    turn = agents.AgentTurn(r.json()["id"], "ERI Finance", tools=r.json()["tools"])
    assert turn.allows(NATIVE + "get_net_worth") and turn.allows("oapi__finance__patrimonio")
    assert not turn.allows(NATIVE + "commit_activity_draft")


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
    name = NATIVE + "commit_activity_draft"
    tools = {t.name: t for t in registry.tools_for(P, allowed=[name])}
    draft = {"activityType": "DEPOSIT", "activityDate": "2026-01-05", "amount": 100.0, "accountId": "acc-1"}
    out = asyncio.run(tools[name].handler(ToolContext(principal=P), {"draft": draft}))
    assert "NOTHING has been executed" in out and not wf.STATE.committed     # the server was not called
    req = fn.sent[-1]["payload"]["approval"]
    r = client.post(f"/v1/app/approvals/{req['id']}", headers=H, json={"decision": "approve", "nonce": req["nonce"]})
    assert r.status_code == 200, r.text
    deadline = time.time() + 5.0
    while not [s for s in fn.sent if s["payload"].get("type") == "approval_result"] and time.time() < deadline:
        time.sleep(0.02)
    assert approvals.get(req["id"])["status"] == "executed"
    assert wf.STATE.committed == [{"name": "commit_activity_draft", "args": {"draft": draft}}]    # the frozen call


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
    """ERI Finance with the native connector offers 47 finance operations plus 15 native reads (62 tools, `finance`
    sorts before `wealthfolio`): the default MCP_MAX_TOOLS of 40 would cut the native ones first. The documented
    setting (>= 70) keeps all 15."""
    add_native(client, env["url"], "wf-read-token")
    body = templates.build(templates.get("wealthfolio-native"), {"base": env["url"], "token": "wf-read-token"})
    body.update({"name": "Finance stand-in", "slug": "finance"})
    sid = client.post("/v1/mcp/servers", json=body, headers=H).json()["id"]          # 46 tools, sorts before wealthfolio
    asyncio.run(registry.refresh(sid))
    agent = ["mcp__finance__*"] + [t for t in PRESET["tools"] if t.startswith(NATIVE)]
    want = {t for t in PRESET["tools"] if t.startswith(NATIVE)}
    monkeypatch.setenv("MCP_MAX_TOOLS", "100")
    assert want <= {t.name for t in registry.tools_for(P, agent=agent)}
    monkeypatch.setenv("MCP_MAX_TOOLS", "40")
    assert not want & {t.name for t in registry.tools_for(P, agent=agent)}              # the trap the guide documents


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
        if t["kind"] == "write":
            assert not t["preview_observed"]
        if t["tool"].startswith("commit_"):
            assert t["kind"] == "write" and t["scopes"][0].endswith(":write")
        if t["tool"].startswith(("prepare_", "record_")):
            assert t["readOnlyHint"] is True


def test_decision_table_covers_exactly_the_47_finance_operations():
    ops = {op["name"] for op in openapi.operations(lean_openapi())}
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
    assert ph1 <= {t[len(NATIVE):] for t in PRESET["tools"] if t.startswith(NATIVE)}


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
    assert "SPEC §878" in doc and "Not for an agent" in doc
