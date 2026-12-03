# SPDX-License-Identifier: AGPL-3.0-only
"""Privacy tests for the sharing gate (fence-removal plan, step 1).

The work/personal wall is being replaced by «is this project shared with
somebody else?». These tests are written FIRST and pin both halves:

* what must stay true whatever the gate says: no personal-data tool ever runs
  in a turn that somebody else can read (a shared work space, a shared
  account, a shared folder);
* the predicate itself, fail-closed: when in doubt, shared.

Nothing here changes behaviour: `SPACE_TOOLS` still applies to every
work-space turn, shared or not. Fictional people only (alice, bob)."""
import pytest

from assist import spaces
from assist.auth import Principal
from assist.tools import REGISTRY

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
P1, P2 = "pr_01JAAAAAAAAAAAAAAAAAAAAAA1", "pr_01JAAAAAAAAAAAAAAAAAAAAAA2"

#: tools that read or act on the PERSON's own data: they may never run where
#: somebody else reads the output
PERSONAL_DATA_TOOLS = ["mail_search", "calendar_list", "contact_info", "home_state", "home_control",
                       "location"]


def _doc(**extra):
    d = {"personal": False, "role": "owner", "project_scope": "all", "projects": [], "project_ids": [],
         "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Acme",
                   "instructions": "", "status": "active"},
         "readable": [SC, AG], "writable": [SC, AG]}
    d.update(extra)
    return d


def _p(**extra):
    spaces.reset_cache()
    base = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    return spaces.space_principal(base, _doc(**extra))


@pytest.mark.parametrize("shared", [True, False, None])
@pytest.mark.parametrize("name", PERSONAL_DATA_TOOLS)
def test_personal_tool_never_runs_in_a_work_turn(name, shared):
    extra = {} if shared is None else {"shared": shared}
    assert spaces.tool_allowed(_p(**extra), name) is False


def test_closed_list_holds_no_personal_data_tool():
    known = set(PERSONAL_DATA_TOOLS) & set(REGISTRY)
    assert known, "the personal tools this test names must exist in the registry"
    assert not (known & spaces.SPACE_TOOLS)


def test_missing_answer_from_an_older_mem0_api_means_shared():
    assert spaces.is_shared(_p()) is True


def test_alone_in_the_space_is_not_shared():
    assert spaces.is_shared(_p(shared=False)) is False


def test_shared_space_with_a_private_project():
    p = _p(shared=True, private_project_ids=[P1])
    assert spaces.is_shared(p) is True
    assert spaces.is_shared(p, P1) is False
    assert spaces.is_shared(p, P2) is True            # not known to be private
    assert spaces.is_shared(p, "pr_unknown") is True


def test_unshared_space_covers_a_project_created_since():
    assert spaces.is_shared(_p(shared=False), "pr_new") is False


def test_a_stored_principal_is_shared_until_rechecked():
    base = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    assert spaces.is_shared(spaces.stub(base, {"space_id": WS})) is True


def test_personal_turn_is_not_shared_but_a_shared_account_is():
    alice = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    assert spaces.is_shared(alice) is False
    family = Principal(user_id="family", scopes=("family",), token_name="t", declared_scope="family",
                       speaker="alice")
    assert spaces.is_shared(family) is True
