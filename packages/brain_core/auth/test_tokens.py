# SPDX-License-Identifier: MPL-2.0
"""brain_core.auth.tokens: the one MCP token verdict (D0 of the data plane).

The vectors in shared/authz-golden/ are the contract; these tests replay them and pin the
corrections made when eri-rag-api's own copy of the verdict was retired (docs/dev/token-verdict.md)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from brain_core.auth import tokens

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "shared" / "authz-golden"
_spec = importlib.util.spec_from_file_location("_authz_golden_gen", GOLDEN / "gen.py")
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)


def _cases(name):
    return [json.loads(line) for line in (GOLDEN / name).read_text(encoding="utf-8").split("\n") if line]


def test_golden_files_are_current():
    for name, body in gen.files().items():
        assert (GOLDEN / name).read_text(encoding="utf-8") == body, \
            f"shared/authz-golden/{name} is stale: run python3 shared/authz-golden/gen.py"


@pytest.mark.parametrize("case", [c for c in _cases("verdicts.jsonl") if c["fn"] == "verdict"],
                         ids=lambda c: f"{c['registry']}-{c['spaces_enabled']}-{c['name']}")
def test_verdict_vectors(case):
    reg = gen.registry() if case["registry"] == "registry" else gen.no_primary(gen.registry())
    row = tuple(case["row"]) if case["row"] is not None else None
    got = tokens.verdict(row, reg, spaces_enabled=case["spaces_enabled"],
                         default_primary=case["default_primary"], now=gen.NOW)
    assert json.loads(json.dumps(got)) == case["out"]


def _v(name, enabled=False, reg=None):
    row = dict(gen.ROWS)[name]
    return tokens.verdict(row, reg or gen.registry(), spaces_enabled=enabled, default_primary="owner", now=gen.NOW)


# ── the corrections, one by one (eri-rag-api's old verdict said otherwise) ──────────────────

def test_a_personal_token_reaches_the_agents_its_person_owns():
    v = _v("bob")
    assert "bob-agents" in v["allowed_scopes"] and "bob-agents" in v["writable_scopes"]


def test_a_member_grant_on_a_work_scope_never_reaches_a_personal_token():
    assert gen.SC not in _v("bob")["allowed_scopes"]
    assert gen.SC not in _v("bob", enabled=True)["allowed_scopes"]


def test_a_reader_grant_on_a_work_agent_scope_never_opens_it():
    assert _v("dave")["allowed_scopes"] == ["dave", "helper"]


def test_an_agent_token_is_its_scope_only_not_its_groups():
    v = _v("agent_first")
    assert v["allowed_scopes"] == ["bob-agents"] and v["person"] == "bob"


def test_a_capture_token_on_a_work_scope_is_invalid():
    assert _v("capture_work_scope") == tokens.INVALID


def test_an_all_token_without_a_primary_speaks_for_the_default_user():
    assert _v("all_service", reg=gen.no_primary(gen.registry()))["primary"] == "owner"


# ── what did not change ──────────────────────────────────────────────────────────────────

def test_invalid_is_a_copy():
    a = _v("carol_deactivated")
    a["valid"] = True
    assert tokens.INVALID["valid"] is False


def test_hash_of_a_non_ascii_token_does_not_raise():
    assert len(tokens.hash_token("sbmcp_è")) == 64 and tokens.hash_token(None) == tokens.hash_token("")


class _Cur:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, args):
        self.conn.seen.append(sql)
        if len(self.conn.seen) <= self.conn.fail:
            raise RuntimeError("column does not exist")

    def fetchone(self):
        return ("t", "bob")

    def close(self):
        pass


class _Conn:
    def __init__(self, fail):
        self.fail, self.seen, self.rollbacks = fail, [], 0

    def cursor(self):
        return _Cur(self)

    def rollback(self):
        self.rollbacks += 1


@pytest.mark.parametrize("touch", [False, True])
def test_fetch_row_falls_back_to_the_older_schemas(touch):
    c = _Conn(fail=3)
    assert tokens.fetch_row(c, "h", touch=touch) == ("t", "bob")
    want = tokens.TOUCH_SQL if touch else tokens.READ_SQL
    assert c.seen == list(want) and c.rollbacks == 3
    assert all(s.startswith(("WITH", "UPDATE") if touch else "SELECT") for s in c.seen)


def test_the_idle_predicate_is_only_on_the_0037_rung_and_can_be_switched_off(monkeypatch):
    assert "idle_days" in tokens.TOUCH_SQL[0] and "idle_days" in tokens.READ_SQL[0]
    assert not any("idle_days" in s for s in tokens.TOUCH_SQL[1:] + tokens.READ_SQL[1:])
    for touch in (False, True):
        c = _Conn(fail=0)
        tokens.fetch_row(c, "h", touch=touch)
        assert "idle_days" in c.seen[0]
    monkeypatch.setenv("ERI_TOKEN_IDLE_CHECK", "0")
    for touch in (False, True):
        c = _Conn(fail=0)
        tokens.fetch_row(c, "h", touch=touch)
        assert "idle_days" not in c.seen[0]       # break-glass: the lookup ignores idleness
    assert "first_used_at" in tokens._ladder(True, False)[0]   # first use is still stamped


def test_the_first_use_column_does_not_change_the_verdict():
    reg = gen.registry()
    base = ("app-bob", "bob", None, "bob", None, None)
    assert tokens.verdict(base, reg, spaces_enabled=False) == tokens.verdict(base + (True,), reg, spaces_enabled=False)


def test_fetch_row_raises_when_even_the_oldest_statement_fails():
    with pytest.raises(RuntimeError):
        tokens.fetch_row(_Conn(fail=4), "h", touch=False)
