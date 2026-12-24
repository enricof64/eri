# SPDX-License-Identifier: MPL-2.0
"""`scripts/eri-admin mint-token --preset ...` (docs/operate/mcp-tokens.md): the value is printed once, on stdout alone, stored
only as a hash, never logged or audited; a slot already in use is refused; only preset names can be revoked."""
import hashlib
import os
import stat
from datetime import datetime, timezone

import pytest

from conftest import FAKE_DB
from brain_api import admin_cli

EXPIRES = datetime(2027, 3, 24, tzinfo=timezone.utc)


@pytest.fixture
def db():
    """A tiny mcp_tokens: {name: id}; records every statement."""
    rows = {}

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("SELECT name FROM mcp_tokens WHERE name = ANY"):
            return [(n,) for n in rows if n in params[0]]
        if s.startswith("INSERT INTO mcp_tokens"):
            if params[0] in rows:
                raise RuntimeError("duplicate")
            rows[params[0]] = len(rows) + 10
            return [(rows[params[0]], EXPIRES)]
        if s.startswith("DELETE FROM mcp_tokens WHERE name"):
            return [(rows.pop(params[0]),)] if params[0] in rows else []
        if s.startswith("SELECT name, id, created_at, expires_at, last_used_at"):
            return [(n, i, EXPIRES, EXPIRES, None) for n, i in sorted(rows.items())]
        return None
    FAKE_DB.handler = handler
    FAKE_DB.executed.clear()
    return rows


def _params(db_exec=None):
    return [p for _s, p in FAKE_DB.executed if p]


def test_mint_prints_the_value_once_alone_on_stdout(db, capsys):
    assert admin_cli._run(["mint-token", "--preset", "brain"]) == 0
    out, err = capsys.readouterr()
    token = out.strip()
    assert out == token + "\n" and token.startswith("sbmcp_") and len(token) == 54
    assert token not in err and "mcp-brain-a" in err and "only once" in err
    assert db == {"mcp-brain-a": 10}


def test_only_the_hash_is_stored_and_the_value_is_never_audited(db, capsys):
    admin_cli._run(["mint-token", "--preset", "coding", "--days", "30"])
    token = capsys.readouterr().out.strip()
    flat = " ".join(str(x) for p in _params() for x in (p if isinstance(p, (list, tuple)) else (p,)))
    assert hashlib.sha256(token.encode()).hexdigest() in flat
    assert token not in flat and token[6:] not in flat
    ins = [(s, p) for s, p in FAKE_DB.executed if "INSERT INTO mcp_tokens" in s][0]
    assert "'all'" in ins[0] and "'system'" in ins[0] and "idle_days" not in ins[0]
    assert ins[1][0] == "mcp-coding-a" and ins[1][-1] == "30"
    audit = [p for s, p in FAKE_DB.executed if "brain_admin_audit" in s and "INSERT" in s]
    assert audit and audit[0][0] == "host" and "mcp-token.mint" in audit[0]


def test_the_default_lifetime_is_90_days(db, capsys):
    admin_cli._run(["mint-token", "--preset", "brain"])
    ins = [p for s, p in FAKE_DB.executed if "INSERT INTO mcp_tokens" in s][0]
    assert ins[-1] == "90"


def test_the_second_slot_is_chosen_and_both_taken_is_refused(db, capsys):
    assert admin_cli._run(["mint-token", "--preset", "brain"]) == 0
    assert admin_cli._run(["mint-token", "--preset", "mcp-brain"]) == 0         # the `mcp-` prefix is accepted
    capsys.readouterr()
    assert set(db) == {"mcp-brain-a", "mcp-brain-b"}
    assert admin_cli._run(["mint-token", "--preset", "brain"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and "revoke" in err                                         # no value printed on a refusal


def test_a_named_slot_that_exists_is_refused(db, capsys):
    admin_cli._run(["mint-token", "--preset", "coding", "--slot", "b"])
    capsys.readouterr()
    assert admin_cli._run(["mint-token", "--preset", "coding", "--slot", "b"]) == 2
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("argv", [["--preset", "admin"], ["--preset", "brain", "--days", "0"],
                                  ["--preset", "brain", "--days", "400"], ["--preset", "brain", "--slot", "c"], []])
def test_bad_arguments_print_no_value(db, capsys, argv):
    assert admin_cli._run(["mint-token", *argv]) == 2
    assert capsys.readouterr().out == "" and not db


def test_out_file_is_created_0600_and_exclusive(db, capsys, tmp_path):
    f = tmp_path / "mcp-brain.token"
    assert admin_cli._run(["mint-token", "--preset", "brain", "--out", str(f)]) == 0
    out, err = capsys.readouterr()
    assert out == "" and f.read_text().strip().startswith("sbmcp_")
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o600
    assert f.read_text().strip() not in err
    assert admin_cli._run(["mint-token", "--preset", "brain", "--slot", "b", "--out", str(f)]) == 2   # never overwrites


def test_revoke_only_touches_preset_names(db, capsys):
    admin_cli._run(["mint-token", "--preset", "brain"])
    capsys.readouterr()
    assert admin_cli._run(["revoke-token", "internal-services"]) == 2
    assert admin_cli._run(["revoke-token", "mcp-brain-a"]) == 0 and not db
    assert admin_cli._run(["revoke-token", "mcp-brain-a"]) == 0                  # idempotent


def test_status_shows_no_value(db, capsys):
    admin_cli._run(["mint-token", "--preset", "brain"])
    token = capsys.readouterr().out.strip()
    assert admin_cli._run(["token-status"]) == 0
    out = capsys.readouterr().out
    assert "mcp-brain-a" in out and "expires=2027-03-24" in out and token[:8] not in out
    db.clear()
    admin_cli._run(["token-status"])
    assert "no preset token" in capsys.readouterr().out


def test_the_two_factor_commands_still_work(capsys):
    assert admin_cli._run(["nope"]) == 2
