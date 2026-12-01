# SPDX-License-Identifier: AGPL-3.0-only
"""A person must never be learnt as a work scope (regression, 2026-11-14).

`spaces.for_person(who, sid, ...)` (an approval's continuation) builds a Principal whose
`user_id` is the PERSON and runs it through `stub`, whose placeholder context carried that
person as its `scope_id`. `_learn` then remembered «enrico -> ws_Lavoro» in a process-wide
map, and from then on every service call naming `user_id=enrico` (Oggi, Agenda, the widget
watch, phone-index...) went to mem0-api with `X-Brain-Space: ws_Lavoro`: 403 on the
person's own data until brain-assist restarted. Fictional people only."""
import pytest

from assist import spaces
from assist.auth import Principal

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    spaces.reset_cache()
    yield
    spaces.reset_cache()


def _person(who="alice"):
    return Principal(user_id=who, scopes=(who,), token_name="t", declared_scope=who, display_name=who)


def test_stub_of_a_person_does_not_poison_the_header():
    spaces.stub(_person("alice"), {"space_id": WS, "speaker": "alice"})
    assert spaces.header_for("alice") == {}
    assert spaces.header_for(["alice", "bob"]) == {}


def test_person_never_gets_a_header_even_if_the_map_is_wrong():
    # defence in depth: whatever got into the map, a person id carries no header
    spaces._scope_space["alice"] = WS
    assert spaces.header_for("alice") == {}


def test_work_scope_still_carries_its_space():
    ctx = spaces.SpaceContext(id=WS, scope_id=SC, agent_scope=AG)
    spaces._learn(ctx)
    assert spaces.header_for(SC) == {"X-Brain-Space": WS}
    assert spaces.header_for([AG]) == {"X-Brain-Space": WS}
    assert spaces.header_for("alice") == {}


def test_stored_work_principal_keeps_working():
    # a stored principal of a work run has the work scope as its user_id: still learnt
    p = Principal(user_id=SC, scopes=(SC,), token_name="t", declared_scope=SC, display_name="Work")
    spaces.stub(p, {"space_id": WS, "speaker": "alice"})
    assert spaces.header_for(SC) == {"X-Brain-Space": WS}


@pytest.mark.parametrize("scope,ok", [(SC, True), (AG, True), ("alice", False), ("enrico", False),
                                      ("", False), (None, False), ("w-", False), ("family", False)])
def test_is_work_scope(scope, ok):
    assert spaces.is_work_scope(scope) is ok
