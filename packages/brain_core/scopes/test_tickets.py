# SPDX-License-Identifier: AGPL-3.0-only
"""Pure rules of native tickets (SPEC §58): ids, keys, workflow, fields."""
from __future__ import annotations

import pytest

from brain_core.scopes import tickets as tk


def test_ids_and_keys():
    tid, cid = tk.new_ticket_id(), tk.new_comment_id()
    assert tk.is_ticket_id(tid) and tk.is_comment_id(cid)
    assert not tk.is_ticket_id(cid) and not tk.is_ticket_id("tk_short")
    assert tk.ticket_key("ACME", 12) == "ACME-12" and tk.ticket_key(None, 3) == "#3"


@pytest.mark.parametrize("ref,kind,key,n", [
    ("ACME-12", "key", "ACME", 12), ("acme-7", "key", "ACME", 7), ("12", "number", "", 12),
    ("#4", "number", "", 4)])
def test_parse_ref(ref, kind, key, n):
    r = tk.parse_ref(ref)
    assert (r.kind, r.project_key, r.number) == (kind, key, n)


def test_parse_ref_id_and_garbage():
    tid = tk.new_ticket_id()
    assert tk.parse_ref(tid).value == tid
    for bad in ("", "0", "A-1", "ACME-", "../x", "ACME-1-2", "tk_x"):
        with pytest.raises(tk.TicketError) as e:
            tk.parse_ref(bad)
        assert e.value.code == "tickets.not_found" and e.value.status == 404


def test_default_workflow_is_valid_and_starts_unstarted():
    assert tk.validate_workflow([s.as_dict() for s in tk.DEFAULT_WORKFLOW]) == tk.DEFAULT_WORKFLOW
    assert tk.initial_status(tk.DEFAULT_WORKFLOW).id == "todo"
    assert tk.first_in(tk.DEFAULT_WORKFLOW, "done").id == "done"
    assert tk.find_status(tk.DEFAULT_WORKFLOW, "IN_PROGRESS").category == "started"
    with pytest.raises(tk.TicketError):
        tk.find_status(tk.DEFAULT_WORKFLOW, "nope")


@pytest.mark.parametrize("items", [
    [],
    [{"id": "todo", "name": "x", "category": "unstarted"}],                       # no done/cancelled
    [{"id": "todo", "name": "x", "category": "unstarted"}, {"id": "todo", "name": "y", "category": "done"},
     {"id": "c", "name": "z", "category": "cancelled"}],                          # repeated id
    [{"id": "T", "name": "x", "category": "unstarted"}],                          # bad id
    [{"id": "todo", "name": "", "category": "unstarted"}],                        # empty name
    [{"id": "todo", "name": "x", "category": "doing"}],                           # bad category
])
def test_bad_workflows(items):
    with pytest.raises(tk.TicketError) as e:
        tk.validate_workflow(items)
    assert e.value.code == "tickets.bad_workflow"


def test_fields():
    assert tk.clean_title("  Login   lento ") == "Login lento"
    for bad in ("", "   ", "x" * 201):
        with pytest.raises(tk.TicketError):
            tk.clean_title(bad)
    assert tk.clean_body("é" * 30000) and len(tk.clean_body("")) == 0
    with pytest.raises(tk.TicketError):
        tk.clean_body("é" * 40000)                 # 80 000 bytes
    with pytest.raises(tk.TicketError):
        tk.clean_body("  ", required=True)
    assert tk.clean_labels(["perf", " Perf ", "android", "PERF"]) == ["perf", "android"]
    for bad in (["a,b"], ["x" * 51], ["\x01"], [str(i) for i in range(21)]):
        with pytest.raises(tk.TicketError):
            tk.clean_labels(bad)
    assert tk.clean_color("#AABBCC") == "#aabbcc" and tk.clean_color(None) is None
    with pytest.raises(tk.TicketError):
        tk.clean_color("red")
    assert tk.clean_estimate("5") == 5 and tk.clean_estimate(None) is None
    with pytest.raises(tk.TicketError):
        tk.clean_estimate(1001)


def test_links():
    tid = tk.new_ticket_id()
    assert tk.validate_link("ticket", tid) == ("ticket", tid, "relates")
    assert tk.validate_link("PR", "https://github.com/a/b/pull/1") == ("pr", "https://github.com/a/b/pull/1", None)
    for bad in (("pr", "https://u:tok@github.com/a/b/pull/1", None), ("nope", "x", None),
                ("commit", "abc", "blocks"), ("ticket", "ACME-1", None), ("url", "", None),
                ("ticket", tid, "parent")):
        with pytest.raises(tk.TicketError) as e:
            tk.validate_link(*bad)
        assert e.value.code == "tickets.bad_link", bad


def test_event_diff_never_copies_text():
    d = tk.event_diff({"title": "segreto", "body": "segretissimo", "status": "done", "labels": ["a"]})
    assert d == {"fields": ["body", "labels", "status", "title"], "status": "done", "labels": ["a"]}
