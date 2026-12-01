# SPDX-License-Identifier: AGPL-3.0-only
"""Pure rules of tracker sync (SPEC §68): state mapping, three-way merge,
labels as sets, repo identity, the mirror rule."""
from __future__ import annotations

import pytest

from brain_core.scopes import ticket_sync as ts
from brain_core.scopes import tickets as tk

WF = tk.DEFAULT_WORKFLOW


@pytest.mark.parametrize("state,reason,current,want", [
    ("open", None, None, "todo"),
    ("open", None, "in_review", "in_review"),    # «In revisione» stays there
    ("open", None, "done", "todo"),              # a reopened issue
    ("closed", "completed", "todo", "done"),
    ("closed", None, "todo", "done"),
    ("closed", "not_planned", "todo", "cancelled"),
    ("closed", "duplicate", None, "cancelled")])
def test_state_target(state, reason, current, want):
    assert ts.state_target(WF, state, reason, current).id == want


def test_remote_state():
    assert ts.remote_state("done") == ("closed", "completed")
    assert ts.remote_state("cancelled") == ("closed", "not_planned")
    assert ts.remote_state("started") == ("open", None)


def test_clean_remote_labels_skips_bad_and_duplicates():
    out = ts.clean_remote_labels(["bug", "BUG", "", "x" * 80, "needs triage"])
    assert out == ["bug", "needs triage"]


def _f(**kw):
    d = {"title": "T", "body": "B", "status_category": "unstarted", "labels": ["bug"], "assignee": None}
    d.update(kw)
    return d


def test_merge_new_ticket_takes_everything():
    ch, cf = ts.merge_inbound(None, None, _f())
    assert ch["title"] == "T" and cf == []


def test_merge_three_way():
    base = _f()
    # only the tracker changed the body; only we changed the title
    ch, cf = ts.merge_inbound(_f(title="Local"), base, _f(body="Remote"))
    assert ch == {"body": "Remote"} and cf == []
    # both changed the title: the tracker wins, reported
    ch, cf = ts.merge_inbound(_f(title="Local"), base, _f(title="Remote"))
    assert ch == {"title": "Remote"} and cf == ["title"]
    # both made the same change: nothing to do
    assert ts.merge_inbound(_f(title="Same"), base, _f(title="Same")) == ({}, [])


def test_merge_labels_as_sets():
    base = _f(labels=["bug", "ui"])
    local = _f(labels=["bug", "ui", "mobile"])            # we added «mobile»
    remote = _f(labels=["ui", "p1"])                      # they removed «bug», added «p1»
    ch, cf = ts.merge_inbound(local, base, remote)
    assert ch == {"labels": ["mobile", "p1", "ui"]} and cf == []


def test_content_hash_is_order_insensitive_for_labels():
    assert ts.content_hash(_f(labels=["a", "b"])) == ts.content_hash(_f(labels=["b", "a"]))
    assert ts.content_hash(_f(title="x")) != ts.content_hash(_f())


@pytest.mark.parametrize("url", [
    "https://github.com/Acme-Care/App.git", "git@github.com:acme-care/app.git",
    "ssh://git@github.com:22/acme-care/app", "https://user:secret@github.com/acme-care/app/",
    "github.com/acme-care/app"])
def test_repo_identity(url):
    assert ts.repo_identity(url) == "github.com/acme-care/app"


def test_tracker_problem_mirror():
    links = [{"kind": "repo", "role": "primary", "ref": "https://github.com/acme-care/app"},
             {"kind": "repo", "role": "mirror", "ref": "https://git.example.org/acme/app"}]
    assert ts.tracker_problem("https://github.com/acme-care/app", links) == ""
    assert ts.tracker_problem("git@git.example.org:acme/app.git", links) == "tracker_on_mirror"


TK = "tk_01JCCCCCCCCCCCCCCCCCCCCCCC"


def test_marker_round_trip():
    b = ts.with_marker("Corpo", TK)
    assert b.endswith(ts.marker(TK)) and ts.marker_of(b) == TK
    assert ts.strip_marker(b) == "Corpo" and ts.with_marker(b, TK) == b      # never twice
    assert ts.with_marker("", TK) == ts.marker(TK) and ts.marker_of("Corpo") is None
    # only OUR trailing marker goes: one quoted in the middle stays
    mid = "vedi <!-- second-brain:" + TK + " --> sopra"
    assert ts.strip_marker(mid) == mid


def test_outbound_fields_and_attribution():
    base = _f()
    assert ts.outbound_fields(_f(title="New", labels=["bug"]), base) == ["title"]
    assert ts.outbound_fields(_f(labels=["BUG"]), _f(labels=["BUG"])) == []
    assert ts.outbound_fields(_f(), None) == list(ts.MAPPED)
    assert ts.attribution("Ciao", "  Alice   **Rossi** ") == "**Alice Rossi** (via ERI Brain):\n\nCiao"
