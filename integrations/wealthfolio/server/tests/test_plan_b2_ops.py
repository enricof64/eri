# SPDX-License-Identifier: MPL-2.0
"""B2 approved writes: validation, prepare/execute with the frozen revision, idempotence, stale refusal, audit, scoping."""
import asyncio

import pytest

from finance_agent.plan import ops_plan  # noqa: F401
from finance_agent.plan.opsbase import Ctx, OpError, StaleRequest
from finance_agent.plan.registry import OPS
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_env import MemoryEnvelopeStore


def run(c):
    return asyncio.run(c)


@pytest.fixture
def ctx():
    return Ctx({"env": MemoryEnvelopeStore(), "settings": MemorySettings()}, actor="agent_card")


def card(ctx, person, op, args):
    """What brain-assist does: validate, prepare (freeze rev), then (after approval) execute the frozen arguments."""
    o = OPS[op]
    a = o.validate(args)
    p = run(o.prepare(ctx, person, a))
    return {**a, "rev": p.rev}, p.preview


def do(ctx, person, op, args):
    a, _ = card(ctx, person, op, args)
    return run(OPS[op].execute(ctx, person, a))


def test_the_five_names_are_registered():
    assert {"limit_set", "limit_archive", "rollover_set", "limits_apply_suggested", "plan_setting_set"} <= set(OPS)


def test_create_then_change_with_preview_of_old_and_new(ctx):
    do(ctx, "alice", "limit_set", {"name": "Food", "category_ids": ["food"], "target": "400"})
    (e,) = run(ctx._stores["env"].list("alice"))
    _, prev = card(ctx, "alice", "limit_set", {"id": e.id, "target": "450.50"})
    assert "400.00 -> 450.50" in prev and "+50.50" in prev


def test_idempotent_same_frozen_card_twice(ctx):
    a, _ = card(ctx, "alice", "limit_set", {"name": "Food", "category_ids": ["food"], "target": "400"})
    assert run(OPS["limit_set"].execute(ctx, "alice", a)) == "The limit is saved."
    assert run(OPS["limit_set"].execute(ctx, "alice", a)) == "Already in place."
    assert len(run(ctx._stores["env"].list("alice"))) == 1


def test_a_moved_revision_is_refused_not_applied_blind(ctx):
    do(ctx, "alice", "limit_set", {"name": "Food", "category_ids": ["food"], "target": "400"})
    (e,) = run(ctx._stores["env"].list("alice"))
    a, _ = card(ctx, "alice", "limit_set", {"id": e.id, "target": "500"})
    do(ctx, "alice", "limit_set", {"id": e.id, "target": "600"})              # somebody changed it meanwhile
    with pytest.raises(StaleRequest):
        run(OPS["limit_set"].execute(ctx, "alice", a))
    assert run(ctx._stores["env"].list("alice"))[0].target_cents == 60000


def test_missing_rev_is_stale(ctx):
    a = OPS["limit_set"].validate({"name": "Food", "category_ids": ["food"], "target": "1"})
    with pytest.raises(StaleRequest):
        run(OPS["limit_set"].execute(ctx, "alice", a))


def test_validation_is_strict(ctx):
    v = OPS["limit_set"].validate
    for bad in ({"target": "1"}, {"name": "x", "target": "-1"}, {"name": "x", "target": "1.234"}, {"name": "x", "target": "1", "oops": 1},
                {"name": "x", "target": "1", "kind": "weird"}, {"name": "x", "target": "1", "month": "2026-13"}):
        with pytest.raises(OpError):
            v(bad)
    with pytest.raises(OpError):
        OPS["plan_setting_set"].validate({"enabled": True})                     # the switch is not an agent write
    with pytest.raises(OpError):
        OPS["rollover_set"].validate({"id": "1", "rollover": "cap"})            # cap needs cap_amount


def test_duplicate_category_refused_and_month_override(ctx):
    do(ctx, "alice", "limit_set", {"name": "Food", "category_ids": ["food"], "target": "400"})
    with pytest.raises(OpError):
        card(ctx, "alice", "limit_set", {"name": "Eat", "category_ids": ["food"], "target": "1"})
    (e,) = run(ctx._stores["env"].list("alice"))
    do(ctx, "alice", "limit_set", {"id": e.id, "target": "300", "month": "2026-02"})
    assert run(ctx._stores["env"].overrides("alice")) == {e.id: {"2026-02": 30000}}
    assert run(ctx._stores["env"].list("alice"))[0].target_cents == 40000


def test_archive_restore_rollover_and_apply_suggested(ctx):
    do(ctx, "alice", "limit_set", {"name": "Food", "category_ids": ["food"], "target": "400"})
    (e,) = run(ctx._stores["env"].list("alice"))
    do(ctx, "alice", "rollover_set", {"id": e.id, "rollover": "cap", "cap_amount": "50"})
    assert run(ctx._stores["env"].list("alice"))[0].cap_cents == 5000
    do(ctx, "alice", "limits_apply_suggested", {"items": [{"category": "food", "target": "420"}, {"category": "fun", "target": "80"}]})
    got = {x.name: x.target_cents for x in run(ctx._stores["env"].list("alice"))}
    assert got == {"Food": 42000, "fun": 8000}
    assert do(ctx, "alice", "limits_apply_suggested", {"items": [{"category": "food", "target": "420"}, {"category": "fun", "target": "80"}]}) == "Already in place."
    do(ctx, "alice", "limit_archive", {"id": e.id})
    assert [x.name for x in run(ctx._stores["env"].list("alice"))] == ["fun"]
    do(ctx, "alice", "limit_archive", {"id": e.id, "archived": False})
    assert len(run(ctx._stores["env"].list("alice"))) == 2


def test_settings_write_audit_and_scoping(ctx):
    assert do(ctx, "alice", "plan_setting_set", {"buffer_mode": "amount", "buffer_value": 300}) == "The settings are saved."
    ss = ctx._stores["settings"]
    assert run(ss.get("alice")).buffer_value == 300 and run(ss.get("bob")).buffer_value == 1.0
    assert do(ctx, "alice", "plan_setting_set", {"buffer_mode": "amount", "buffer_value": 300}) == "Already in place."
    assert ss.audits and ss.audits[-1][0] == "agent_card" and "300" not in ss.audits[-1][2]


def test_another_persons_limit_is_unknown(ctx):
    do(ctx, "alice", "limit_set", {"name": "Food", "category_ids": ["food"], "target": "400"})
    (e,) = run(ctx._stores["env"].list("alice"))
    with pytest.raises(OpError):
        card(ctx, "bob", "limit_archive", {"id": e.id})
