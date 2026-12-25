# SPDX-License-Identifier: MPL-2.0
"""The executor against a fake Files server that obeys the same rule as the real one: a service write never replaces a row with another tag."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from brain_core.scopes.project_reconcile import FilesGone, parse_ref, reconcile, roster  # noqa: E402
from brain_core.scopes.project_storage import granted_by  # noqa: E402

P = "pr_01ABCDEFGHJKMNPQRSTVWXYZ00"
MINE = granted_by(P)
F1 = "11111111-2222-3333-4444-555555555555"
F2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class Fake:
    def __init__(self, owner="olga", folders=(F1, F2), down=()):
        self.rows = {}      # (space, item, scope) -> {role, by}
        self.folders, self.owner, self.down, self.calls = set(folders), owner, set(down), []

    def _chk(self, item):
        if item in self.down:
            raise FilesGone("files_unreachable")

    def owner_of(self, space):
        return self.owner

    def grants_on(self, space, item):
        self._chk(item)
        if item not in self.folders:
            return None
        return [{"member": k[2], "role": v["role"], "granted_by": v["by"]} for k, v in sorted(self.rows.items()) if k[:2] == (space, item)]

    def put(self, space, item, scope, role, by):
        self.calls.append(("put", item, scope, role))
        if item not in self.folders:
            return "gone"
        cur = self.rows.get((space, item, scope))
        if cur and cur["by"] != by:
            return "held"
        self.rows[(space, item, scope)] = {"role": role, "by": by}
        return "written"

    def remove(self, space, item, scope, by):
        self.calls.append(("remove", item, scope))
        cur = self.rows.get((space, item, scope))
        if not cur:
            return "absent"
        if cur["by"] != by:
            return "held"
        del self.rows[(space, item, scope)]
        return "removed"

    def tagged(self, space, by):
        return [(k[1], k[2]) for k, v in sorted(self.rows.items()) if k[0] == space and v["by"] == by]


def scopes(user):
    return {"ann": "ann", "bob": "bob", "cy": "cy"}.get(user)


def links(*refs, kind="files_ref", by="ann"):
    return [{"kind": kind, "ref": r, "meta": {"linked_by": by}} for r in refs]


def yes(user, space):
    return True


def test_ref_grammar():
    assert parse_ref(f"docs:{F1}") == ("docs", F1)
    assert parse_ref("docs") == ("docs", None)
    assert parse_ref("Docs:x") is None and parse_ref("docs:../etc") is None and parse_ref("") is None


def test_adds_changes_and_removes_only_its_own_rows_and_is_idempotent():
    f = Fake()
    L = links(f"docs:{F1}", f"docs:{F1}", f"docs:{F2}")
    r = reconcile(P, {"ann": "member", "bob": "guest_readonly"}, L, f, scopes, authorize=yes)
    assert sorted(r.added) == [(f"docs:{F1}", "ann", "write"), (f"docs:{F1}", "bob", "read"),
                               (f"docs:{F2}", "ann", "write"), (f"docs:{F2}", "bob", "read")]
    assert reconcile(P, {"ann": "member", "bob": "guest_readonly"}, L, f, scopes, authorize=yes).changes == 0
    # bob is promoted, ann leaves
    r = reconcile(P, {"bob": "member"}, L, f, scopes, authorize=yes)
    assert len(r.changed) == 2 and len(r.removed) == 2 and r.clean
    assert {k[2] for k in f.rows} == {"bob"} and all(v["role"] == "write" and v["by"] == MINE for v in f.rows.values())


def test_a_manual_grant_is_never_touched_and_a_weaker_one_is_reported():
    f = Fake()
    f.rows[("docs", F1, "ann")] = {"role": "read", "by": "olga"}       # manual, weaker than the project's write
    f.rows[("docs", F1, "cy")] = {"role": "write", "by": "olga"}       # manual, cy is not a project member
    r = reconcile(P, {"ann": "member", "bob": "member"}, links(f"docs:{F1}"), f, scopes, authorize=yes)
    assert r.conflicts == [(f"docs:{F1}", "ann", "read", "write")] and not r.clean
    assert f.rows[("docs", F1, "ann")] == {"role": "read", "by": "olga"}
    assert f.rows[("docs", F1, "cy")]["by"] == "olga"
    assert ("put", F1, "ann", "write") not in f.calls and ("remove", F1, "cy") not in f.calls
    # the person leaves the project: the manual rows still stay
    reconcile(P, {}, links(f"docs:{F1}"), f, scopes, authorize=yes)
    assert set(f.rows) == {("docs", F1, "ann"), ("docs", F1, "cy")}


def test_owner_pending_gone_and_whole_space_refs():
    f = Fake(owner="ann", folders=(F1,))
    r = reconcile(P, {"ann": "admin", "dan": "member", "bob": "member"}, links(f"docs:{F1}", f"docs:{F2}", "wide"), f, scopes, authorize=yes)
    assert r.added == [(f"docs:{F1}", "bob", "write")]          # the owner gets no row
    assert r.pending == ["dan"] and r.gone == [f"docs:{F2}"] and r.skipped == ["wide"]


def test_unlink_removes_the_tagged_rows_of_the_folder_left_behind():
    f = Fake()
    reconcile(P, {"ann": "member"}, links(f"docs:{F1}", f"docs:{F2}"), f, scopes, authorize=yes)
    f.rows[("docs", F2, "bob")] = {"role": "read", "by": "olga"}
    r = reconcile(P, {"ann": "member"}, links(f"docs:{F1}"), f, scopes, authorize=yes)
    assert r.removed == [(f"docs:{F2}", "ann")]
    assert ("docs", F2, "ann") not in f.rows and ("docs", F2, "bob") in f.rows
    # a project with no link at all: nothing known to sweep unless the caller names the space
    assert reconcile(P, {"ann": "member"}, [], f, scopes, authorize=yes).changes == 0
    r = reconcile(P, {"ann": "member"}, [], f, scopes, authorize=yes, sweep_spaces=["docs"])
    assert r.removed == [(f"docs:{F1}", "ann")]


def test_a_files_error_is_reported_and_the_other_folder_is_still_done():
    f = Fake(down=(F1,))
    r = reconcile(P, {"ann": "member"}, links(f"docs:{F1}", f"docs:{F2}"), f, scopes, authorize=yes)
    assert r.errors == [(f"docs:{F1}", "files_unreachable")] and r.added == [(f"docs:{F2}", "ann", "write")]


def test_dry_run_writes_nothing():
    f = Fake()
    r = reconcile(P, {"ann": "member"}, links(f"docs:{F1}"), f, scopes, authorize=yes, dry_run=True)
    assert r.added and not f.rows and not f.calls


def test_only_storage_links_count():
    f = Fake()
    r = reconcile(P, {"ann": "member"}, links(f"docs:{F1}", kind="nextcloud_folder"), f, scopes, authorize=yes)
    assert r.changes == 0 and not f.rows


def test_roster_reads_space_and_project_roles():
    ms = [{"user_id": "o", "role": "owner", "project_scope": "all"}, {"user_id": "m", "role": "member", "project_scope": "all"},
          {"user_id": "g", "role": "guest", "project_scope": "all"}, {"user_id": "s", "role": "service", "project_scope": "all"},
          {"user_id": "x", "role": "member", "project_scope": "selected", "projects": {P: "guest_readonly", "other": "admin"}},
          {"user_id": "y", "role": "member", "project_scope": "selected", "projects": {"other": "admin"}}]
    assert roster(ms, P) == {"o": "admin", "m": "member", "g": "guest_readonly", "x": "guest_readonly"}


def test_a_link_without_authority_is_refused_and_a_lost_authority_revokes_the_rows():
    """Review H1: the service credential writes anywhere, so a linker must hold authority over the Files space NOW."""
    f = Fake()
    mine = lambda user, space: user == "ann" and space == "docs"           # noqa: E731  ann owns `docs`
    ms = {"bob": "member"}
    # no authorize at all, no linker, a linker without authority: nothing is written
    assert reconcile(P, ms, links(f"docs:{F1}"), f, scopes).refused == [f"docs:{F1}"]
    nolinker = [{"kind": "files_ref", "ref": f"docs:{F1}", "meta": {}}, {"kind": "files_ref", "ref": f"docs:{F2}"}]
    assert len(reconcile(P, ms, nolinker, f, scopes, authorize=mine).refused) == 2
    r = reconcile(P, ms, links(f"docs:{F1}", by="mallory"), f, scopes, authorize=mine)
    assert r.refused == [f"docs:{F1}"] and r.changes == 0 and not f.rows and not f.calls
    # the owner's link works; one authorised linker among several is enough
    both = links(f"docs:{F1}", by="mallory") + links(f"docs:{F1}", by="ann")
    assert reconcile(P, ms, both, f, scopes, authorize=mine).added == [(f"docs:{F1}", "bob", "write")]
    # ann loses authority: the folder is refused and the rows the project wrote are taken back, a manual row stays
    f.rows[("docs", F1, "cy")] = {"role": "read", "by": "olga"}
    r = reconcile(P, ms, links(f"docs:{F1}"), f, scopes, authorize=lambda u, s: False)
    assert r.refused == [f"docs:{F1}"] and r.removed == [(f"docs:{F1}", "bob")]
    assert set(f.rows) == {("docs", F1, "cy")}
    # an authority that cannot be checked is no authority
    def boom(u, s):
        raise RuntimeError("down")
    assert reconcile(P, ms, links(f"docs:{F1}"), f, scopes, authorize=boom).refused == [f"docs:{F1}"]
