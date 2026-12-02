# SPDX-License-Identifier: AGPL-3.0-only
"""Input limits of the ticket API: body/description/prompt caps, anchored id regexes,
the SQL column whitelist of update_ticket. All data is invented."""
from __future__ import annotations

import pytest

import spaces_harness as shx
import tickets_harness as hx
from tickets_harness import H
from ticketing import models as m
from ticketing.store_tickets import _TicketRows


def _client():
    reg = shx.base_registry()
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol"):
        store.ensure_personal(u)
    c = hx.build_client(store, hx.MemoryTicketStore(store), lambda: reg)
    return c, hx.setup_world(c)


def test_update_ticket_whitelist_is_an_explicit_error_not_an_assert():
    with pytest.raises(ValueError):
        _TicketRows.update_ticket(object(), "t1", None, {"title=1; DROP TABLE x; --": "v"}, {})
    # and it must not depend on asserts being enabled
    import inspect
    assert "assert " not in inspect.getsource(_TicketRows.update_ticket)


@pytest.mark.parametrize("cls,kw", [
    (m.TicketCreate, {"title": "t", "body": "x" * (4 * 65536 + 1)}),
    (m.TicketPatch, {"body": "x" * (4 * 65536 + 1)}),
    (m.TicketPatch, {"agent_prompt": "x" * (4 * 8192 + 1)}),
    (m.GoalCreate, {"title": "t", "description": "x" * (4 * 4000 + 1)}),
    (m.GoalPatch, {"description": "x" * (4 * 4000 + 1)}),
    (m.CommentBody, {"body": "x" * (4 * 65536 + 1)}),
])
def test_oversize_text_is_rejected_by_the_model(cls, kw):
    with pytest.raises(Exception) as e:
        cls(**kw)
    assert "at most" in str(e.value) or "max_length" in str(e.value) or "too_long" in str(e.value)


def test_limits_accept_the_documented_maximum():
    m.TicketCreate(title="t", body="x" * 65536)
    m.TicketPatch(agent_prompt="x" * 8192)
    m.GoalCreate(title="t", description="x" * 4000)
    m.CommentBody(body="x" * 65536)


def test_oversize_ticket_body_over_http_is_422():
    c, w = _client()
    r = c.post(f"/v1/spaces/{w['ws']}/projects/{w['Acme Care']}/tickets", headers=H("bob"),
               json={"title": "t", "body": "x" * (4 * 65536 + 1)})
    assert r.status_code == 422


@pytest.mark.parametrize("rx,good,bad", [
    (m._ATT_ID_RE, "ta_" + "0" * 26, "ta_" + "0" * 26 + "\n"),
    (m._SHA_RE, "a" * 64, "a" * 64 + "\n"),
    (m._VIA_RE, "eri:planner", "eri\n"),
])
def test_regexes_are_anchored_even_with_match(rx, good, bad):
    assert rx.match(good) and rx.fullmatch(good)
    assert not rx.match(bad)                     # `$` alone would let the newline through
    assert not rx.match("!" + good) and not rx.match(good + "!")
