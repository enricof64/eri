# SPDX-License-Identifier: MPL-2.0
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from brain_core.scopes.project_storage import plan, files_role, granted_by  # noqa: E402

P = "pr_01ABCDEFGHJKMNPQRSTVWXYZ00"
MINE = granted_by(P)


def test_role_map_and_fail_closed():
    assert [files_role(r) for r in ("admin", "member", "guest", "guest_readonly")] == ["write", "write", "write", "read"]
    assert files_role("owner?") == "" and files_role("") == ""
    assert plan(P, {"alice": "wizard"}, []).empty


def test_add_change_remove_only_own_rows():
    ex = [{"member": "bob", "role": "read", "granted_by": MINE},
          {"member": "carol", "role": "write", "granted_by": MINE},
          {"member": "dave", "role": "write", "granted_by": "owner"}]
    p = plan(P, {"bob": "member", "erin": "guest_readonly", "dave": "member"}, ex)
    assert p.add == [("erin", "read")] and p.change == [("bob", "write")] and p.remove == ["carol"]
    assert p.conflicts == []                       # dave's manual write already covers the project's write


def test_manual_weaker_grant_is_a_conflict_not_overwritten():
    ex = [{"member": "dave", "role": "read", "granted_by": "owner"}]
    p = plan(P, {"dave": "member"}, ex)
    assert p.empty and p.conflicts == [("dave", "read", "write")]


def test_owner_gets_no_row_and_second_run_is_idempotent():
    p = plan(P, {"alice": "admin", "bob": "member"}, [], owner_scopes=["alice"])
    assert p.add == [("bob", "write")]
    again = plan(P, {"alice": "admin", "bob": "member"}, [{"member": "bob", "role": "write", "granted_by": MINE}], ["alice"])
    assert again.empty
