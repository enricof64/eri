# SPDX-License-Identifier: MPL-2.0
"""SPEC §900: `/v1/finance/view/*` forwards the finance read contract with the caller's own identity.

finance-agent is mocked (`/app/view/v1/*`); alice has a Wealthfolio connector, bob does not. No network."""
import base64
import json

import httpx
import pytest

from conftest import bearer

A, B = (bearer(f"sbmcp_{u}") for u in ("alice", "bob"))
BASE = "http://finance:8000"


@pytest.fixture
def finance(fake, monkeypatch, tmp_path):
    from assist.mcp_client import crypto, userconn
    from assist.mcp_client import store as mcp_store
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    for u in ("alice", "bob"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.routes["GET mem0/v1/internal/connections/wealthfolio"] = lambda r: httpx.Response(200, json={
        "service": "wealthfolio", "scope": "per_user",
        "users": {"alice": {"url": "http://wf-alice:8088", "password": "pw-alice"}}})
    monkeypatch.setenv("MCP_USER_CONNECTORS", "")
    monkeypatch.setenv("MCP_BROKER_TRUSTED", BASE)
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_SECRET_KEY", "k" * 40)
    monkeypatch.setenv("FINANCE_VIEW_BASE", BASE)
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    userconn.reset()
    mcp_store.insert({"id": "fin0000000000001", "owner": "alice", "slug": "finance", "name": "ERI Finance", "kind": "openapi", "spec_url": None,
                      "url": BASE, "transport": "auto", "auth_header": "Authorization",
                      "auth_enc": crypto.encrypt("Bearer svc-key", "mcp-server|fin0000000000001|auth"), "enabled": True, "offer_to_eri": False,
                      "tool_allow": [], "tool_deny": [], "tool_settings": {}, "timeout_s": 15.0, "created_by": "alice",
                      "server_info": {"broker": {"connectors": ["wealthfolio"]}}})
    seen = []

    def route(path):
        def h(req):
            seen.append({"path": req.url.path, "user": req.headers.get("x-brain-user"),
                         "auth": req.headers.get("authorization"), "identity": req.headers.get("x-brain-identity"),
                         "bundle": req.headers.get("x-brain-connectors"), "query": dict(req.url.params),
                         "method": req.method})
            if "missing" in req.url.path:
                return httpx.Response(404, json={"detail": "unknown account"})
            if req.url.path.endswith("/net-worth") and req.headers.get("x-brain-user") == "bob":
                return httpx.Response(401, json={"detail": "Wealthfolio is not linked for this person: link it"})
            if req.url.path.endswith("/status"):
                return httpx.Response(200, json={"enabled": True, "contract_version": "1", "provider": "wealthfolio",
                                                 "capabilities": {"net_worth": True}, "reason": None})
            return httpx.Response(200, json={"meta": {"contract_version": "1"}, "ok": path})
        return h
    for p in ("status", "net-worth", "cashflow", "accounts/a1/bank", "accounts/missing/bank", "schema", "household"):
        fake.routes[f"GET finance/app/view/v1/{p}"] = route(p)
    fake.routes["PUT finance/app/view/v1/household/consent"] = route("household/consent")
    for p in ("cashflow/forecast", "cashflow/spendable", "cashflow/allocation", "cashflow/report"):
        fake.routes[f"GET finance/app/view/v1/{p}"] = route(p)
    for p in ("assets", "assets/p1", "liabilities"):                     # SPEC 922 slice 1
        fake.routes[f"GET finance/app/view/v1/{p}"] = route(p)

    def assets_off(req):
        return httpx.Response(404, json={"detail": "assets are off on this server (FINANCE_ASSETS_ENABLED)"})
    fake.routes["GET finance/app/view/v1/assets/off"] = assets_off
    fake.routes["GET finance/app/view/v1/assets/zzz"] = lambda req: httpx.Response(404, json={"detail": "finance.asset_not_found"})
    yield seen
    userconn.reset()


def claims(tok):
    return json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "=="))


def test_off_by_default(client, finance, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert client.get("/v1/finance/view/net-worth", headers=A).json()["error"]["code"] == "finance.view_disabled"
    assert client.get("/v1/finance/view/status", headers=A).json() == {"available": False, "enabled": False, "reason": "finance.view_disabled"}
    assert finance == []                                         # nothing was forwarded


def test_needs_a_signed_in_person(client, finance):
    assert client.get("/v1/finance/view/net-worth").status_code == 401
    assert finance == []


def test_status_reports_the_capabilities(client, finance):
    d = client.get("/v1/finance/view/status", headers=A).json()
    assert d["available"] and d["provider"] == "wealthfolio" and d["capabilities"] == {"net_worth": True, "app_writes": False}
    assert d["enabled"] is True, "the apps read `enabled`: without it every app shows «Finance is not active»"


def test_status_says_whether_the_apps_may_write(client, finance, monkeypatch):
    monkeypatch.setenv("FINANCE_WRITES_ENABLED", "1")                      # SPEC §919
    assert client.get("/v1/finance/view/status", headers=A).json()["capabilities"]["app_writes"] is True


def test_each_call_carries_the_callers_identity_and_service_key(client, finance):
    r = client.get("/v1/finance/view/net-worth?period=3M&junk=1", headers=A)
    assert r.status_code == 200 and r.json()["ok"] == "net-worth"
    s = finance[0]
    assert s["method"] == "GET" and s["user"] == "alice" and s["auth"] == "Bearer svc-key"
    assert s["query"] == {"period": "3M"}                        # only the contract's parameters pass
    c = claims(s["identity"])
    assert c["sub"] == "alice" and c["aud"] == BASE
    bundle = json.loads(base64.urlsafe_b64decode(s["bundle"] + "=" * (-len(s["bundle"]) % 4)))
    assert bundle == {"wealthfolio": {"url": "http://wf-alice:8088", "password": "pw-alice"}}   # HER connector


def test_a_person_without_wealthfolio_gets_the_identity_only(client, finance):
    client.get("/v1/finance/view/cashflow?dal=2026-01&al=2026-06", headers=B)
    s = finance[0]
    assert s["user"] == "bob" and claims(s["identity"])["sub"] == "bob" and s["bundle"] is None
    assert "alice" not in json.dumps(s) and "pw-alice" not in json.dumps(s)


def test_errors_are_mapped(client, finance):
    r = client.get("/v1/finance/view/net-worth", headers=B)
    assert r.status_code == 409 and r.json()["error"]["code"] == "finance.not_linked"
    r = client.get("/v1/finance/view/accounts/missing/bank", headers=A)
    assert r.status_code == 404 and r.json()["error"]["code"] == "finance.not_found"


def test_only_the_contract_paths_are_forwarded(client, finance):
    for bad in ("../../openapi.json", "operazioni/registra", "accounts/a1/delete", "net-worth/../x", "accounts/a b/bank"):
        assert client.get(f"/v1/finance/view/{bad}", headers=A).status_code == 404, bad
    assert client.post("/v1/finance/view/net-worth", headers=A).status_code in (404, 405)
    assert finance == []
    assert client.get("/v1/finance/view/accounts/a1/bank?q=x&limit=5", headers=A).status_code == 200
    assert finance[-1]["path"].endswith("/accounts/a1/bank") and finance[-1]["query"] == {"q": "x", "limit": "5"}


def test_no_finance_service_registered(client, finance, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_BASE", "http://other:8000")
    assert client.get("/v1/finance/view/net-worth", headers=A).json()["error"]["code"] == "finance.unavailable"
    assert client.get("/v1/finance/view/status", headers=A).json() == {"available": False, "enabled": False, "reason": "finance.unavailable"}


def test_household_is_a_contract_path_and_its_consent_is_the_one_write(client, finance):
    assert client.get("/v1/finance/view/household", headers=A).json()["ok"] == "household"
    r = client.put("/v1/finance/view/household/consent", headers=A, json={"include": True})
    assert r.status_code == 200
    s = finance[-1]
    assert s["method"] == "PUT" and s["user"] == "alice" and claims(s["identity"])["sub"] == "alice"
    assert s["path"].endswith("/household/consent")


@pytest.mark.parametrize("body", [{"include": "yes"}, {"include": True, "person": "bob"}, {}, [True], "x"])
def test_the_consent_body_is_exactly_one_boolean_and_names_nobody(client, finance, body):
    n = len(finance)
    r = client.put("/v1/finance/view/household/consent", headers=A, json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "finance.invalid"
    assert len(finance) == n


def test_no_other_write_is_forwarded(client, finance):
    for path in ("net-worth", "household", "household/other", "accounts/a1/bank"):
        assert client.put(f"/v1/finance/view/{path}", headers=A, json={"include": True}).status_code in (404, 405), path
    assert client.delete("/v1/finance/view/household/consent", headers=A).status_code in (404, 405)
    assert finance == []


def test_consent_is_off_with_the_switch_and_needs_a_person(client, finance, monkeypatch):
    assert client.put("/v1/finance/view/household/consent", json={"include": True}).status_code == 401
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    r = client.put("/v1/finance/view/household/consent", headers=A, json={"include": True})
    assert r.json()["error"]["code"] == "finance.view_disabled" and finance == []


# ── SPEC §920: the household's shared expenses ──────────────────────────────

SPLIT_WRITES = [("PUT", "household/split/settings", {"kind": "equal", "cadence": "monthly"}),
                ("POST", "household/split/settings/agree", {"rev": 1}), ("PUT", "household/split/income", {"monthly": 2000}),
                ("POST", "household/common", {"day": "2026-10-05", "amount": 5, "bucket": "groceries"}),
                ("DELETE", "household/common/12", None), ("POST", "household/split/settle", {"balance_id": "abc"}),
                ("DELETE", "household/split/settle/3", None)]


def test_the_split_read_and_its_seven_writes_are_forwarded_with_the_callers_identity(client, finance, fake):
    def rec(req):
        finance.append({"path": req.url.path, "user": req.headers.get("x-brain-user"), "identity": req.headers.get("x-brain-identity"),
                        "method": req.method})
        return httpx.Response(200, json={"ok": "split"})
    fake.routes["GET finance/app/view/v1/household/split"] = rec
    assert client.get("/v1/finance/view/household/split", headers=A).json() == {"ok": "split"}
    for method, path, body in SPLIT_WRITES:
        fake.routes[f"{method} finance/app/view/v1/{path}"] = rec
        r = client.request(method, f"/v1/finance/view/{path}", headers=A, json=body) if body is not None else \
            client.request(method, f"/v1/finance/view/{path}", headers=A)
        assert r.status_code == 200, (method, path, r.text)
        s = finance[-1]
        assert s["method"] == method and s["path"].endswith("/" + path) and s["user"] == "alice" and claims(s["identity"])["sub"] == "alice"


def test_nothing_else_of_the_household_is_writable_and_bodies_are_small_objects(client, finance, fake):
    for method, path in (("POST", "household/consent"), ("PUT", "household/split"), ("DELETE", "household/split/settings"),
                         ("POST", "household/common/1"), ("DELETE", "household/common/x"), ("PUT", "household/other"),
                         ("DELETE", "household/split/settle/../x")):
        assert client.request(method, f"/v1/finance/view/{path}", headers=A, json={"a": 1}).status_code in (404, 405), (method, path)
    for body in ([1], "x", 5):
        r = client.post("/v1/finance/view/household/common", headers=A, json=body)
        assert r.status_code == 422 and r.json()["error"]["code"] == "finance.invalid"
    assert client.post("/v1/finance/view/household/common", headers=A, content=b"{" + b" " * 9000 + b"}").status_code == 413
    assert finance == []


def test_the_split_writes_follow_the_screens_switch_and_need_a_person(client, finance, monkeypatch):
    assert client.post("/v1/finance/view/household/common", json={}).status_code == 401
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    r = client.post("/v1/finance/view/household/common", headers=A, json={"day": "2026-10-05"})
    assert r.json()["error"]["code"] == "finance.view_disabled" and finance == []


def test_assets_and_liabilities_are_forwarded_with_their_filters_and_errors_are_coded(client, finance):
    """SPEC 922 slice 1: three more read paths, one more query key, two stable error codes."""
    assert client.get("/v1/finance/view/assets?category=vehicle&status=held&x=1", headers=A).status_code == 200
    assert finance[-1]["path"].endswith("/assets") and finance[-1]["query"] == {"category": "vehicle", "status": "held"}
    assert client.get("/v1/finance/view/assets/p1", headers=A).status_code == 200
    assert client.get("/v1/finance/view/liabilities", headers=A).status_code == 200
    assert client.get("/v1/finance/view/assets/off", headers=A).json()["error"]["code"] == "finance.asset_disabled"
    assert client.get("/v1/finance/view/assets/zzz", headers=A).json()["error"]["code"] == "finance.asset_not_found"
    assert client.get("/v1/finance/view/assets/a/b", headers=A).status_code == 404       # one path segment only
    assert client.post("/v1/finance/view/assets", headers=A).status_code in (404, 405)


def test_the_cashflow_reads_are_forwarded_with_their_days_and_nothing_else_of_the_layer(client, finance):
    from assist.finance import view as finance_view
    for p in ("status", "period", "roles", "transfers", "recurring", "occurrences", "reserves", "spendable", "forecast", "allocation", "report"):
        assert finance_view.PATH_RX.match("cashflow/" + p), p
    for bad in ("cashflow/write", "cashflow/../x", "cashflow/spendable/x", "cashflow/roles/a1"):
        assert not finance_view.PATH_RX.match(bad), bad
    assert finance_view.PATH_RX.match("cashflow")          # the backward-looking flow read is unchanged
    assert client.get("/v1/finance/view/cashflow/forecast?days=60&x=1", headers=A).status_code == 200
    assert finance[-1]["path"].endswith("/cashflow/forecast") and finance[-1]["query"] == {"days": "60"}


def test_the_allocation_and_the_report_are_forwarded_with_their_own_query_and_the_two_edits_are_screen_ops(client, finance):
    from assist.finance import view as finance_view, writes as finance_writes
    assert client.get("/v1/finance/view/cashflow/report?months=6&x=1", headers=A).status_code == 200
    assert finance[-1]["path"].endswith("/cashflow/report") and finance[-1]["query"] == {"months": "6"}
    assert client.get("/v1/finance/view/cashflow/allocation?month=2026-12", headers=A).status_code == 200
    assert finance[-1]["path"].endswith("/cashflow/allocation") and finance[-1]["query"] == {"month": "2026-12"}
    assert {"allocation_set", "allocation_reduce"} <= set(finance_writes.SCREEN_PLAN_OPS)
    assert {"allocation_set", "allocation_reduce"}.isdisjoint(finance_writes.PLAN_OPS)      # screens only: no agent tool or card executor for them here


# ── /v1/internal/finance/brief: net worth and accounts for the ask layer of eri-brain-api ──
INTERNAL = {"Authorization": "Bearer int-tok"}


@pytest.fixture
def internal(monkeypatch):
    monkeypatch.setenv("INTERNAL_TOKEN", "int-tok")


def _serve_brief(fake, users):
    def nw(r):
        users.append(r.headers.get("x-brain-user"))
        return httpx.Response(200, json={
        "meta": {"as_of": "2026-10-12", "currency": "EUR", "warnings": ["1 account(s) have no value yet"]},
        "totals": [{"view": "total", "value": 40500.0}, {"view": "net", "value": 31500.5}]})
    fake.routes["GET finance/app/view/v1/net-worth"] = nw
    fake.routes["GET finance/app/view/v1/accounts"] = lambda r: httpx.Response(200, json={
        "meta": {}, "accounts": [{"id": "a1", "name": "Main account", "kind": "bank", "value": 2000.0, "as_of": "2026-10-12"},
                                 {"id": "a2", "name": "Old", "kind": "bank", "value": 0, "active": False}]})


def test_needs_the_internal_token(internal, client, finance):
    assert client.get("/v1/internal/finance/brief?user_id=alice").status_code == 401


def test_brief_is_slim_and_for_that_person(internal, client, finance, fake):
    users = []
    _serve_brief(fake, users)
    d = client.get("/v1/internal/finance/brief?user_id=alice", headers=INTERNAL).json()
    assert d["configured"] is True and d["net"] == 31500.5 and d["total"] == 40500.0 and d["as_of"] == "2026-10-12"
    assert [a["name"] for a in d["accounts"]] == ["Main account"]
    assert d["warnings"] == ["1 account(s) have no value yet"]
    assert users == ["alice"]                    # her identity, nobody else's


def test_a_finance_service_that_is_off_is_not_configured_not_an_error(internal, client, finance, monkeypatch):
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "")
    assert client.get("/v1/internal/finance/brief?user_id=alice", headers=INTERNAL).json() == {"configured": False, "reason": "view_disabled"}
    assert finance == []


def test_an_unlinked_person_is_not_configured(internal, client, finance, fake):
    fake.routes["GET finance/app/view/v1/net-worth"] = lambda r: httpx.Response(401, json={"detail": "Wealthfolio is not linked for this person: link it"})
    d = client.get("/v1/internal/finance/brief?user_id=bob", headers=INTERNAL).json()
    assert d["configured"] is False and d["reason"] == "finance.not_linked"


def test_bad_user_id(internal, client, finance):
    assert client.get("/v1/internal/finance/brief?user_id=Bad%20Name", headers=INTERNAL).status_code == 422
