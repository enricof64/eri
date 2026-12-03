# SPDX-License-Identifier: AGPL-3.0-only
"""The gate flip (fence-removal plan, step 5): `SPACE_PERSONAL_TOOLS=read` lets the read-only personal tools run
in an UNSHARED project, as the person, in an attended turn. Everything else stays as it was. Fictional people only."""
import pytest

from assist import orchestrator  # noqa: F401
from assist import spaces
from assist.auth import Principal

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
READ = ["calendar_list", "contact_info", "home_state", "location", "mail_search", "mail_read"]
NEVER = ["mail_send", "home_control", "camera_look", "calendar_add", "calendar_move", "task_add", "task_update",
         "whatsapp_trust", "leave_message", "nextcloud_upload", "paperless_upload"]


def _p(**extra):
    spaces.reset_cache()
    base = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    d = {"personal": False, "role": "owner", "project_scope": "all", "projects": [], "project_ids": [],
         "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Orto", "instructions": "",
                   "status": "active"}, "readable": [SC, AG], "writable": [SC, AG]}
    d.update(extra)
    return spaces.space_principal(base, d)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")


@pytest.mark.parametrize("name", READ)
def test_flag_off_is_the_old_closed_list(name):
    assert spaces.tool_allowed(_p(shared=False), name) is False


@pytest.mark.parametrize("name", READ)
def test_read_tools_in_an_unshared_project(on, name):
    assert spaces.tool_allowed(_p(shared=False), name) is True


@pytest.mark.parametrize("name", NEVER)
def test_writes_sends_and_devices_stay_closed(on, name):
    assert spaces.tool_allowed(_p(shared=False), name) is False


@pytest.mark.parametrize("extra", [{"shared": True}, {}, {"shared": False, "project_scope": "selected",
                                                          "project_ids": ["pr_1"]}])
def test_shared_unknown_or_project_scoped_stays_closed(on, extra):
    for name in READ:
        assert spaces.tool_allowed(_p(**extra), name) is False


def test_unattended_work_stays_closed(on):
    p = _p(shared=False)
    assert spaces.tool_allowed(p, "calendar_list", unattended=True) is False
    assert spaces.tool_allowed(p, "calendar_list", device=True) is False
    assert spaces.tool_allowed(p, "calendar_list", extra=True) is True        # an MCP tool of the space: as before


def test_a_stored_principal_is_closed_until_rechecked(on):
    base = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    assert spaces.tool_allowed(spaces.stub(base, {"space_id": WS}), "calendar_list") is False


def test_member_added_after_the_context_was_read_closes_the_gate_on_the_next_context(on):
    assert spaces.tool_allowed(_p(shared=False), "calendar_list") is True
    assert spaces.tool_allowed(_p(shared=True), "calendar_list") is False


def test_personal_and_shared_account_turns_are_untouched(on):
    alice = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    assert spaces.tool_allowed(alice, "calendar_list") is True
    family = Principal(user_id="family", scopes=("family",), token_name="t", declared_scope="family", speaker="alice")
    assert spaces.tool_allowed(family, "calendar_list") is True      # shared accounts have their own rules elsewhere
