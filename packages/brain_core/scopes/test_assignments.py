# SPDX-License-Identifier: AGPL-3.0-only
"""Pure model of hand-off records (SPEC §427)."""
from __future__ import annotations

import pytest

from brain_core.scopes import assignments as a


def row(i, parent=None, depth=1, root=None, assignee="seo", status="running", origin="routine", **kw):
    return {"id": i, "parent_id": parent, "depth": depth, "root_id": root or i, "assignee": assignee,
            "status": status, "origin": origin, "requester": "ops", "ticket_id": "tk_1", **kw}


def test_ids():
    i = a.new_id()
    assert a.is_id(i) and not a.is_id("tk_x") and not a.is_id("as_short")


def test_origin_inherited_and_not_claimable_by_agent():
    parent = row("as_1", origin="outside")
    assert a.resolve_origin("person", parent, True) == "outside"           # laundering is impossible
    assert a.resolve_origin(None, None, True) == "routine"
    assert a.resolve_origin(None, None, False) == "person"
    with pytest.raises(a.AssignmentError) as e:
        a.resolve_origin("person", None, True)
    assert e.value.code == "handoff.origin_forbidden" and e.value.status == 403
    with pytest.raises(a.AssignmentError):
        a.resolve_origin("robot", None, False)


def test_outside_cannot_start_work_by_default():
    a.check_mode("outside", "consult")
    a.check_mode("outside", "notify")
    a.check_mode("person", "work")
    with pytest.raises(a.AssignmentError) as e:
        a.check_mode("outside", "work")
    assert e.value.code == "handoff.outside_no_work"
    a.check_mode("outside", "work", outside_work=True)


def test_plan_child_caps_and_cycles():
    assert a.plan_child(None, 0, "seo") == (1, "", None)
    p1 = row("as_1")
    assert a.plan_child(p1, 0, "writer", ["seo"], requester="seo") == (2, "as_1", "as_1")
    p3 = row("as_3", parent="as_2", depth=3, root="as_1", assignee="c")
    with pytest.raises(a.AssignmentError) as e:
        a.plan_child(p3, 0, "d", requester="c")
    assert e.value.code == "handoff.too_deep"
    with pytest.raises(a.AssignmentError) as e:
        a.plan_child(p1, a.MAX_FANOUT, "writer", requester="seo")
    assert e.value.code == "handoff.too_wide"
    with pytest.raises(a.AssignmentError) as e:
        a.plan_child(p1, 0, "seo", requester="seo")                         # back to itself
    assert e.value.code == "handoff.cycle"
    with pytest.raises(a.AssignmentError) as e:
        a.plan_child(row("as_2", assignee="writer"), 0, "seo", ["seo"], requester="writer")   # A -> B -> A
    assert e.value.code == "handoff.cycle"
    with pytest.raises(a.AssignmentError) as e:
        a.plan_child(p1, 0, "writer", requester="intruder")
    assert e.value.code == "handoff.not_yours"
    with pytest.raises(a.AssignmentError) as e:
        a.plan_child(row("as_9", status="done"), 0, "writer", requester="seo")
    assert e.value.code == "handoff.parent_closed"


def test_validate_tree_sound_and_broken():
    ok = [row("as_1"), row("as_2", "as_1", 2, "as_1"), row("as_3", "as_2", 3, "as_1")]
    assert a.validate_tree(ok) == []
    cyc = [row("as_1", "as_2", 2, "as_1"), row("as_2", "as_1", 3, "as_1")]
    assert any("cycle" in p for p in a.validate_tree(cyc))
    assert any("missing" in p for p in a.validate_tree([row("as_2", "as_x", 2, "as_x")]))
    assert any("depth" in p for p in a.validate_tree([row("as_1"), row("as_2", "as_1", 5, "as_1")]))
    assert any("root" in p for p in a.validate_tree([row("as_1"), row("as_2", "as_1", 2, "as_zzz")]))
    wide = [row("as_1")] + [row(f"as_{i}", "as_1", 2, "as_1") for i in range(2, 9)]
    assert any("children" in p for p in a.validate_tree(wide))


def test_nest_and_ancestors():
    rows = [row("as_1"), row("as_2", "as_1", 2, "as_1"), row("as_3", "as_2", 3, "as_1")]
    f = a.nest(rows)
    assert len(f) == 1 and f[0]["children"][0]["children"][0]["id"] == "as_3"
    assert [x["id"] for x in a.ancestors(rows, "as_2")] == ["as_2", "as_1"]


def test_restart_rule_once_then_fail_never_thrice():
    assert a.restart_decision("running", 0) == "rerun"
    assert a.restart_decision("running", 1) == "fail"
    assert a.restart_decision("queued", 0) == "ignore"
    assert a.restart_decision("done", 0) == "ignore" and a.restart_decision("failed", 1) == "ignore"
    assert "some steps may have taken effect" in a.FAIL_WARNING
    assert "check what you already did" in a.RESTART_NOTE


def test_moves():
    a.check_move("queued", "running")
    a.check_move("running", "done")
    a.check_move("blocked", "running")
    for cur, new in (("done", "running"), ("failed", "running"), ("queued", "done"), ("cancelled", "queued"),
                     ("running", "queued"), ("running", "nope")):
        with pytest.raises(a.AssignmentError) as e:
            a.check_move(cur, new)
        assert e.value.code == "handoff.bad_move"
    assert a.event_kind("running") == "handoff.started" and a.event_kind("blocked") == "handoff.blocked"


def test_authorization():
    mine = row("as_1", assignee="seo")
    assert a.agent_of("mcp:SEO") == "seo" and a.agent_of("eri:seo") == "seo" and a.agent_of("eri") == ""
    assert a.may_report("mcp:seo", mine) and a.may_report("eri:seo", mine)
    assert not a.may_report("mcp:writer", mine) and not a.may_report("eri", mine) and not a.may_report("", mine)
    assert a.may_cancel("ops", "eri", mine, False) and not a.may_cancel("bob", "oidc", mine, False)
    assert a.may_cancel("bob", "oidc", mine, True)
    assert not a.may_cancel("ops", "mcp:writer", mine, True)                 # an agent never cancels another's


def test_board_done_only_when_a_person_closed_the_ticket():
    rows = [row("as_1", status="queued"), row("as_2", status="running"), row("as_3", status="done"),
            row("as_4", status="done", ticket_id="tk_2"), row("as_5", status="blocked"),
            row("as_6", status="failed"), row("as_7", status="cancelled"),
            row("as_8", status="running", ticket_id="tk_3")]
    b = a.board(rows, {"tk_1": "started", "tk_2": "done", "tk_3": "review"})
    ids = {c: [x["id"] for x in v] for c, v in b.items()}
    assert ids == {"todo": ["as_1"], "in_progress": ["as_2"], "in_review": ["as_3", "as_8"],
                   "blocked": ["as_5", "as_6"], "done": ["as_4"]}
    assert a.board([row("as_1", status="done")], {"tk_1": "done"}, None)["done"]
