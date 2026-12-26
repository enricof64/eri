# SPDX-License-Identifier: MPL-2.0
"""TOKEN_POLICY_STRICT: off changes nothing; on, an `all` token needs an active owner and idling applies to old tokens."""
from datetime import datetime, timedelta, timezone

import pytest

from brain_core.auth import token_policy as tp
from brain_core.auth import tokens as T

NOW = datetime(2026, 12, 26, tzinfo=timezone.utc)
REG = {"users": {"nova": {"user_id": "nova", "active": True, "kind": "human"},
                 "luna": {"user_id": "luna", "active": False, "kind": "human"}}, "primary": "nova", "grants": []}
ON = {"TOKEN_POLICY_STRICT": "1"}


def _row(name, scope, owner):
    return (name, scope, "", owner, "", None)


def test_off_by_default_and_no_sql_change(monkeypatch):
    monkeypatch.delenv("TOKEN_POLICY_STRICT", raising=False)
    assert tp.strict() is False and tp.sql_fragment() == ""
    assert T.TOUCH_SQL[0].endswith("(first_used_at = last_used_at)") and "created_by = 'system'" not in T.TOUCH_SQL[0]
    # an ownerless `all` token stays valid
    assert T.verdict(_row("old-agent", "all", ""), REG, spaces_enabled=False)["valid"] is True


def test_strict_sql_fragment_covers_idle_and_owner_and_exempts_services():
    f = tp.sql_fragment(ON)
    assert "COALESCE(idle_days, 90)" in f and "user_scope <> 'all'" in f
    assert "'internal-services'" in f and "'internal-services-ro'" in f and "created_by = 'system'" in f
    assert tp.sql_fragment({"TOKEN_POLICY_STRICT": "0"}) == ""
    assert "idle_days IS NULL OR" in tp.sql_fragment({**ON, "ERI_TOKEN_IDLE_DAYS": "0"})   # 0 = no default idle
    # names are written into SQL: only plain ones survive
    assert "'x'; DROP" not in tp.sql_fragment({**ON, "BRAIN_SERVICE_TOKEN_NAMES": "x'; DROP,ok-name"})


def test_the_ladder_uses_the_fragment_only_when_strict(monkeypatch):
    monkeypatch.setenv("TOKEN_POLICY_STRICT", "1")
    top = T._ladder(True, True)[0]
    assert "COALESCE(idle_days, 90)" in top and top.startswith("UPDATE mcp_tokens SET last_used_at=now(), first_used_at")
    assert "COALESCE(idle_days, 90)" not in T._ladder(True, False)[0]       # break-glass switch wins
    assert "COALESCE(idle_days, 90)" not in T._ladder(True, True)[1]       # older schema rungs are untouched


def test_strict_refuses_ownerless_and_orphaned_all_tokens(monkeypatch):
    monkeypatch.setenv("TOKEN_POLICY_STRICT", "1")
    assert T.verdict(_row("old-agent", "all", ""), REG, spaces_enabled=False)["valid"] is False
    assert T.verdict(_row("laptop", "all", "luna"), REG, spaces_enabled=False)["valid"] is False   # owner deactivated
    assert T.verdict(_row("laptop", "all", "nova"), REG, spaces_enabled=False)["valid"] is True
    # the stack's own credentials and system-minted rows are never touched
    assert T.verdict(_row("internal-services", "all", ""), REG, spaces_enabled=False)["valid"] is True
    assert T.verdict(_row("mcp-brain", "all", "system"), REG, spaces_enabled=False)["valid"] is True
    # a personal token is not an `all` token
    assert T.verdict(_row("phone", "nova", ""), REG, spaces_enabled=False)["valid"] is True


@pytest.mark.parametrize("name,scope,owner,want", [
    ("a", "all", "", "no_owner"), ("a", "all", "luna", "owner_inactive"), ("a", "all", "nova", ""),
    ("a", "nova", "", ""), ("internal-services", "all", "", ""), ("a", "all", "system", "")])
def test_owner_problem(name, scope, owner, want):
    assert tp.owner_problem(name, scope, owner, REG) == want


def test_report_lists_names_and_dates_never_values():
    rows = [
        {"name": "old-agent", "user_scope": "all", "created_by": "", "created_at": NOW - timedelta(days=400),
         "last_used_at": NOW - timedelta(days=200), "expires_at": None, "idle_days": None},
        {"name": "fresh", "user_scope": "nova", "created_by": "nova", "created_at": NOW - timedelta(days=5),
         "last_used_at": NOW - timedelta(days=1), "expires_at": NOW + timedelta(days=80), "idle_days": 90},
        {"name": "internal-services", "user_scope": "all", "created_by": "", "created_at": NOW, "last_used_at": NOW,
         "expires_at": None, "idle_days": None, "token_hash": "h", "token_prefix": "p"},
    ]
    rep = tp.report(rows, REG, now=NOW, environ=ON)
    assert rep["strict"] is True and rep["would_be_refused"] == ["old-agent"] and rep["count"] == 1
    t = rep["tokens"][0]
    assert t["name"] == "old-agent" and t["last_used_at"] == (NOW - timedelta(days=200)).isoformat()
    assert {"never_expires", "no_idle_timeout", "would_idle_out", "no_owner", "scope_all"} <= set(t["problems"])
    assert set(t) == {"name", "user_scope", "created_by", "last_used_at", "created_at", "problems"}   # no hash, no prefix


def test_rest_auth_fragment_equals_the_package_one(monkeypatch):
    import rest_auth
    for env in ({"TOKEN_POLICY_STRICT": "1"}, {"TOKEN_POLICY_STRICT": "1", "ERI_TOKEN_IDLE_DAYS": "30"},
                {"TOKEN_POLICY_STRICT": "1", "ERI_TOKEN_IDLE_DAYS": "0"}, {}):
        for k in ("TOKEN_POLICY_STRICT", "ERI_TOKEN_IDLE_DAYS", "BRAIN_SERVICE_TOKEN_NAMES"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        assert rest_auth._strict_fragment() == tp.sql_fragment(), env
