# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for brain_core.scopes.spaces and the «work is never merged» rule.

    cd packages && python -m pytest brain_core/scopes/test_spaces.py -q

No network, no database: registries are literal dicts with the shape of
mem0-api ``registry()``. Design: docs/design/spaces-and-work.md (§2.2, §2.7,
§3.1, §3.3), Phase 1 PR 1.
"""
import copy
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from brain_core.auth.actor import Registry  # noqa: E402
from brain_core.scopes import ownership as own  # noqa: E402
from brain_core.scopes import spaces as sp  # noqa: E402
from brain_core.scopes.resolver import ScopeError, ScopeResolver  # noqa: E402


# ── A registry shaped like today's reference install ────────────────────────
# 2 humans (1 admin, primary), 1 household group, 1 agent scope; 3 member and
# 2 reader grants (one member row is the legacy agent→group membership).

def U(kind="human", active=True, admin=False, primary=False, owner=None, name=""):
    return {"kind": kind, "active": active, "is_admin": admin, "is_primary": primary,
            "owner_id": owner, "display_name": name, "emails": []}


TODAY = {
    "primary": "alice",
    "users": {
        "alice": U(admin=True, primary=True, name="Alice"),
        "bob": U(name="Bob"),
        "family": U("shared", name="Household"),
        "assistant": U("agent", owner="alice", name="Assistant"),
    },
    "groups": {"alice": ["family"], "bob": ["family"], "assistant": ["family"]},
    "grants": [
        ("alice", "family", "member", "t"),
        ("bob", "family", "member", "t"),
        ("assistant", "family", "member", "legacy"),
        ("alice", "assistant", "reader", "t"),
        ("bob", "assistant", "reader", "t"),
    ],
}

WS = "w-7k2m9q4z"           # a work scope
WS_AGENTS = WS + "-agents"   # its agent scope


def with_work(reg, sneaky_grants=True):
    """TODAY plus a work space's registry rows — and, to prove they are
    ignored, the grants and groups a careless writer might add."""
    r = copy.deepcopy(reg)
    r["users"][WS] = U("work", name="Lavoro")
    r["users"][WS_AGENTS] = U("agent", owner=WS)
    if sneaky_grants:
        r["grants"] += [(u, WS, "member", "x") for u in ("alice", "bob")]
        r["grants"] += [("bob", WS_AGENTS, "reader", "x"), ("alice", WS, "reader", "x")]
        r["groups"]["bob"] = ["family", WS]
    return r


def resolver(reg):
    return ScopeResolver(lambda: reg, lambda: reg["grants"])


def everything(reg):
    """Every person-facing scope answer, for every account."""
    r = resolver(reg)
    out = {}
    for u in TODAY["users"]:
        out[u] = {
            "merge": r.merge_scopes(u), "scopes_of": sorted(r.scopes_of(u)),
            "expand": r.expand_scopes(u), "readable": r.readable_of(u),
            "writable": r.writable_of(u), "memberships": r.memberships(u),
            "visible": [v["user_id"] for v in r.visible_users(u)],
            "registry_merge": Registry(lambda: reg).merge_scopes(u),
            "registry_expand": Registry(lambda: reg).expand_scopes(u),
        }
    return out


# Golden values: what main answers today for TODAY (computed before this PR's
# changes and frozen here — a change in any of them is a behaviour change).
GOLDEN = {
    "alice": {"merge": ["alice", "family"],
              "scopes_of": ["alice", "assistant", "bob", "family"],
              "expand": ["alice", "family", "assistant", "bob"],
              "readable": ["alice", "family", "assistant"],
              "writable": ["alice", "family", "assistant"],
              "memberships": ["family"],
              "visible": ["alice", "bob", "family", "assistant"],
              "registry_merge": ["alice", "family"],
              "registry_expand": ["alice", "family", "assistant"]},
    "bob": {"merge": ["bob", "family"],
            "scopes_of": ["assistant", "bob", "family"],
            "expand": ["bob", "family", "assistant"],
            "readable": ["bob", "family", "assistant"],
            "writable": ["bob", "family"],
            "memberships": ["family"],
            "visible": ["bob", "family", "assistant"],
            "registry_merge": ["bob", "family"],
            "registry_expand": ["bob", "family", "assistant"]},
}


def test_today_registry_matches_golden():
    got = everything(TODAY)
    for u, exp in GOLDEN.items():
        assert got[u] == exp, u


def test_work_rows_change_nothing_for_anybody():
    """The acceptance criterion of PR 1: merge_scopes and friends unchanged."""
    assert everything(with_work(TODAY)) == everything(TODAY)


def test_work_never_merged_even_with_hand_written_grants():
    reg = with_work(TODAY)
    r = resolver(reg)
    for u in ("alice", "bob", "family", "assistant"):
        for fn in (r.merge_scopes, r.expand_scopes, r.readable_of, r.writable_of,
                   r.memberships):
            assert WS not in fn(u) and WS_AGENTS not in fn(u), (u, fn.__name__)
        assert not r.can_read(u, WS) and not r.can_read(u, WS_AGENTS)
    # The admin shortcut does not reach work scopes either (§3.3).
    assert r.relation("alice", WS) == "" and r.relation("bob", WS_AGENTS) == ""
    assert WS not in Registry(lambda: reg).merge_scopes("bob")


def test_grant_to_or_from_a_work_scope_is_refused():
    r = resolver(with_work(TODAY, sneaky_grants=False))
    with pytest.raises(ScopeError):
        r.grant("alice", WS_AGENTS, "reader")
    with pytest.raises(ScopeError):
        r.grant("bob", WS, "member")
    with pytest.raises(ScopeError):
        r.grant(WS_AGENTS, "family", "member")


def test_ownership_helpers():
    reg = with_work(TODAY, sneaky_grants=False)
    assert own.is_work(reg, WS) and not own.is_work(reg, "family")
    assert own.is_space_scope(reg, WS) and own.is_space_scope(reg, WS_AGENTS)
    assert not own.is_space_scope(reg, "assistant") and not own.is_space_scope(reg, "zed")
    assert own.work_agent_scope(WS) == WS_AGENTS
    assert own.writable_scopes(reg, WS) == [WS] and own.readable_scopes(reg, WS) == [WS]
    # A person cannot mint an agent token into a work space's namespace.
    with pytest.raises(own.AgentScopeError) as e:
        own.plan_agent_scope(reg, "alice", WS_AGENTS)
    assert e.value.code == "agent.not_owner"


# ── IDs ─────────────────────────────────────────────────────────────────────

def test_ids():
    assert sp.personal_space_id("Alice") == "personal:alice"
    assert sp.owner_of_personal_space("personal:alice") == "alice"
    assert sp.owner_of_personal_space("ws_x") == ""
    with pytest.raises(sp.SpaceError):
        sp.personal_space_id("  ")
    ws = sp.new_work_space_id()
    assert ws.startswith("ws_") and len(ws) == 29 and sp.is_work_space_id(ws)
    assert not sp.is_work_space_id("ws_short") and not sp.is_personal_space_id("personal:")
    pr = sp.new_project_id()
    assert pr.startswith("pr_") and len(pr) == 29
    # ULIDs sort by time.
    assert sp.new_ulid(1_000) < sp.new_ulid(2_000)
    for _ in range(50):
        sc = sp.new_work_scope_id()
        assert sp.is_work_scope_id(sc) and own.valid_scope_id(sc)
        assert own.valid_scope_id(own.work_agent_scope(sc))
    assert sp.valid_project_slug("acme-care.v2") and not sp.valid_project_slug("Acme")
    assert sp.valid_project_key("ACME") and not sp.valid_project_key("acme")


# ── Memberships and the permission matrix (§3.1) ────────────────────────────

SPACE = sp.Space(id="ws_01JABCDEFGHJKMNPQRSTVWXYZ0", kind="work", scope_id=WS, name="Lavoro")


def M(role, scope="all", projects=None, **kw):
    if role == "guest":
        scope = "selected"
    return sp.Membership(space_id=SPACE.id, user_id=kw.pop("user", "bob"), role=role,
                         project_scope=scope, projects=projects or {}, **kw)


def test_membership_validation():
    with pytest.raises(sp.SpaceError):
        sp.Membership(SPACE.id, "bob", "superuser")
    with pytest.raises(sp.SpaceError):
        sp.Membership(SPACE.id, "bob", "guest", project_scope="all")
    with pytest.raises(sp.SpaceError):
        sp.Membership(SPACE.id, "bob", "member", project_scope="some")


@pytest.mark.parametrize("cap,owner,admin,member,guest", [
    (sp.C_SPACE_READ, 1, 1, 1, 0),
    (sp.C_SPACE_WRITE, 1, 1, 0, 0),
    (sp.C_SPACE_DELETE, 1, 0, 0, 0),
    (sp.C_MEMBERS_WRITE, 1, 1, 0, 0),
    (sp.C_MEMBERS_OWNERS, 1, 0, 0, 0),
    (sp.C_PROJECTS_DELETE, 1, 1, 0, 0),
    (sp.C_TICKETS_DELETE, 1, 1, 0, 0),
    (sp.C_TICKETS_MOVE, 1, 1, 1, 0),
    (sp.C_COMMENTS_DELETE, 1, 1, 0, 0),
    (sp.C_COMMENTS_DELETE_OWN, 1, 1, 1, 1),
    (sp.C_MEMORY_WRITE, 1, 1, 1, 0),
    (sp.C_AGENT_MEMORY_READ, 1, 1, 1, 0),
    (sp.C_CONNECTORS_READ, 1, 1, 0, 0),
    (sp.C_APPROVALS_ANY, 1, 1, 0, 0),
    (sp.C_APPROVALS_OWN, 1, 1, 1, 1),
    (sp.C_AUTOMATIONS_WRITE, 1, 1, 0, 0),
    (sp.C_AUDIT_READ, 1, 1, 0, 0),
    (sp.C_FEDERATION_WRITE, 1, 0, 0, 0),
])
def test_matrix(cap, owner, admin, member, guest):
    p = {"pr_1": "guest"}
    assert sp.can(M("owner"), cap, "pr_1") is bool(owner)
    assert sp.can(M("admin"), cap, "pr_1") is bool(admin)
    assert sp.can(M("member"), cap, "pr_1") is bool(member)
    assert sp.can(M("guest", projects=p), cap, "pr_1") is bool(guest)


def test_code_needs_the_member_permission():
    assert sp.can(M("owner"), sp.C_CODE) and sp.can(M("admin"), sp.C_CODE)
    assert not sp.can(M("member"), sp.C_CODE)
    assert sp.can(M("member"), sp.C_CODE, code_permission=True)
    assert not sp.can(M("guest", projects={"pr_1": "guest"}), sp.C_CODE, "pr_1",
                      code_permission=True)


def test_selected_member_sees_only_invited_projects():
    """A household member invited to two projects of «Lavoro» (§3.1)."""
    m = M("member", "selected", {"pr_a": "member", "pr_b": "member"})
    assert sp.can(m, sp.C_TICKETS_WRITE, "pr_a") and sp.can(m, sp.C_CHATS_WRITE, "pr_b")
    assert not sp.can(m, sp.C_TICKETS_READ, "pr_c")          # the third project
    assert not sp.can(m, sp.C_MEMORY_READ)                    # space-wide memory
    assert not sp.can(m, sp.C_SPACE_READ)                     # space settings
    assert not sp.can(m, sp.C_AGENT_MEMORY_READ)
    assert sp.can(m, sp.C_MCP_USE) and sp.can(m, sp.C_APPROVALS_OWN)
    ro = M("member", "selected", {"pr_a": "guest_readonly"})
    assert sp.can(ro, sp.C_TICKETS_READ, "pr_a") and not sp.can(ro, sp.C_TICKETS_WRITE, "pr_a")
    padm = M("member", "selected", {"pr_a": "admin"})
    assert sp.can(padm, sp.C_TICKETS_DELETE, "pr_a") and not sp.can(padm, sp.C_TICKETS_DELETE, "pr_b")


def test_guest_project_role_cannot_lift_a_guest():
    g = M("guest", projects={"pr_a": "admin"})
    assert not sp.can(g, sp.C_TICKETS_DELETE, "pr_a")
    assert sp.can(g, sp.C_TICKETS_WRITE, "pr_a")
    assert not sp.can(g, sp.C_APPROVALS_ANY)


def test_service_declares_within_limits():
    s = M("service", caps=frozenset({sp.C_COMMENTS_WRITE, sp.C_APPROVALS_ANY,
                                     sp.C_TICKETS_DELETE, sp.C_MEMBERS_WRITE}))
    assert sp.can(s, sp.C_COMMENTS_WRITE) and sp.can(s, sp.C_TICKETS_READ)
    for never in (sp.C_APPROVALS_ANY, sp.C_APPROVALS_OWN, sp.C_TICKETS_DELETE,
                  sp.C_MEMBERS_WRITE, sp.C_TICKETS_CLOSE, sp.C_MEMORY_WRITE):
        assert not sp.can(s, never), never


def test_expired_and_missing_membership_fail_closed():
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    g = M("guest", projects={"pr_a": "guest"}, expires_at=past)
    assert not sp.can(g, sp.C_TICKETS_READ, "pr_a")
    assert not sp.can(None, sp.C_SPACE_READ)
    assert not sp.can(M("owner"), "no.such.capability")
    with pytest.raises(sp.SpaceError) as e:
        sp.ensure(None, sp.C_SPACE_READ)
    assert (e.value.status, e.value.code) == (404, "space.not_found")
    with pytest.raises(sp.SpaceError) as e:
        sp.ensure(M("member"), sp.C_SPACE_DELETE)
    assert (e.value.status, e.value.code) == (403, "space.forbidden")
    naive_future = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
    assert sp.can(M("member", expires_at=naive_future), sp.C_SPACE_READ)


# ── Scopes of a request in a space (§2.7) ───────────────────────────────────

def test_personal_space_is_today_unchanged():
    r = resolver(TODAY)
    space = sp.Space.personal("alice")
    got = sp.space_scopes(space, sp.personal_membership("alice"),
                          personal_readable=r.readable_of("alice"),
                          personal_writable=r.writable_of("alice"))
    assert got == sp.SpaceScopes(tuple(r.readable_of("alice")),
                                 tuple(r.writable_of("alice")), None)


def test_second_person_gets_nothing_from_someone_elses_space():
    """Hard rule 1: bob is refused in alice's personal space and in a work
    space he is not a member of."""
    space = sp.Space.personal("alice")
    assert sp.space_scopes(space, sp.personal_membership("bob"),
                           personal_readable=["bob"]) == sp.SpaceScopes((), ())
    alice_m = M("owner", user="alice")
    bob_elsewhere = sp.Membership("ws_01JOTHERSPACE0000000000000", "bob", "owner")
    assert sp.space_scopes(SPACE, bob_elsewhere) == sp.SpaceScopes((), ())
    assert sp.space_scopes(SPACE, None) == sp.SpaceScopes((), ())
    assert sp.space_scopes(SPACE, alice_m).readable == (WS, WS_AGENTS)


def test_work_space_scopes_never_contain_personal_ones():
    for role in ("owner", "admin", "member"):
        got = sp.space_scopes(SPACE, M(role), personal_readable=["bob", "family"],
                              personal_writable=["bob"])
        assert got.readable == (WS, WS_AGENTS) and got.writable == (WS, WS_AGENTS)
        assert got.project_filter is None
    g = sp.space_scopes(SPACE, M("guest", projects={"pr_a": "guest"}))
    assert g.readable == (WS,) and g.writable == () and g.project_filter == {"pr_a"}
    sel = sp.space_scopes(SPACE, M("member", "selected", {"pr_a": "member"}))
    assert sel.readable == (WS,) and sel.writable == (WS,) and sel.project_filter == {"pr_a"}
    svc = sp.space_scopes(SPACE, M("service", caps=frozenset({sp.C_AGENT_MEMORY_WRITE,
                                                              sp.C_AGENT_MEMORY_READ})))
    assert svc.readable == (WS, WS_AGENTS) and svc.writable == (WS_AGENTS,)


# ── Feature flag ────────────────────────────────────────────────────────────

def test_flag_default_off_and_hides_work_spaces():
    assert not sp.spaces_enabled({}) and not sp.spaces_enabled({"SPACES_ENABLED": "maybe"})
    assert sp.spaces_enabled({"SPACES_ENABLED": "1"}) and sp.spaces_enabled({"SPACES_ENABLED": "On"})
    personal = sp.Space.personal("alice")
    archived = sp.Space(id="ws_01JARCHIVED00000000000000", kind="work", scope_id="w-aaaaaaaa",
                        status="archived")
    spaces = [personal, SPACE, archived]
    assert sp.visible_spaces(spaces, enabled=False) == [personal]
    assert sp.visible_spaces(spaces, enabled=True) == [personal, SPACE]


# ── Server administrator (§3.3) ─────────────────────────────────────────────

def test_default_admin_read_all():
    assert sp.default_admin_read_all(TODAY) is True                 # single owner
    two = copy.deepcopy(TODAY)
    two["users"]["bob"]["is_admin"] = True
    assert sp.default_admin_read_all(two) is False                  # multi-tenant
    none = copy.deepcopy(TODAY)
    none["users"]["alice"]["is_admin"] = False
    assert sp.default_admin_read_all(none) is False
    agent_admin = copy.deepcopy(TODAY)
    agent_admin["users"]["alice"]["is_admin"] = False
    agent_admin["users"]["assistant"]["is_admin"] = True
    assert sp.default_admin_read_all(agent_admin) is False
    inactive = copy.deepcopy(two)
    inactive["users"]["bob"]["active"] = False
    assert sp.default_admin_read_all(inactive) is True


def test_resolve_admin_read_all():
    assert sp.resolve_admin_read_all({"value": False, "source": "x"}, TODAY) is False
    assert sp.resolve_admin_read_all(True, {}) is True
    assert sp.resolve_admin_read_all(None, TODAY) is True
    assert sp.resolve_admin_read_all({"value": "yes"}, {}) is False


def test_admin_access():
    on = sp.admin_access(SPACE, is_server_admin=True, admin_read_all=True)
    assert on == sp.AdminAccess(metadata=True, read=True, write=False, audit=True)
    off = sp.admin_access(SPACE, is_server_admin=True, admin_read_all=False)
    assert off.metadata and not off.read and not off.write
    # Not an admin: nothing, whatever the setting.
    assert sp.admin_access(SPACE, is_server_admin=False, admin_read_all=True) == sp.AdminAccess()
    # Another person's personal space is not opened by this setting.
    assert sp.admin_access(sp.Space.personal("bob"), is_server_admin=True,
                           admin_read_all=True) == sp.AdminAccess()
    # An admin who is a member uses can(), not the admin path (no audit row).
    mem = sp.admin_access(SPACE, is_server_admin=True, admin_read_all=True,
                          membership=M("member", user="alice"))
    assert mem.metadata and not mem.read and not mem.audit


# ── Projects: links and the legacy registry (SPEC §51) ──────────────────────

def test_folder_links():
    """SPEC §62: ERI Note and Nextcloud folders, normalised, never the root."""
    assert sp.validate_link("nextcloud_folder", " Lavoro//Acme Care/ ")[1] == "/Lavoro/Acme Care"
    assert sp.validate_link("note_folder", "/Lavoro/Acme Care/")[1] == "Lavoro/Acme Care"
    assert sp.validate_link("NOTE_FOLDER", "Lavoro\\Acme")[:2] == ("note_folder", "Lavoro/Acme")
    for kind in sp.FOLDER_KINDS:
        for bad in ("/", "a/../b", "./a", "a/" + "x" * 256):
            with pytest.raises(sp.SpaceError):
                sp.validate_link(kind, bad)


def test_validate_link():
    assert sp.validate_link("REPO", " https://github.com/o/r ", "Primary") == \
        ("repo", "https://github.com/o/r", "primary", None)
    assert sp.validate_link("repo", "https://forge.example/o/r", "mirror",
                            "https://github.com/o/r")[3] == "https://github.com/o/r"
    for bad in (("nope", "x", None, None), ("repo", "", None, None),
                ("repo", "https://u:p@github.com/o/r", None, None),
                ("siyuan_doc", "d", "primary", None), ("repo", "x", None, "y"),
                ("repo", "x" * 501, None, None), ("repo", "a\nb", None, None)):
        with pytest.raises(sp.SpaceError) as e:
            sp.validate_link(*bad)
        assert e.value.code == "project.bad_link", bad


def test_legacy_links_and_back():
    links = sp.legacy_project_links("acme", github_url="https://github.com/o/a",
                                    forgejo_url="https://forge.example/o/a", siyuan_doc_id="d1",
                                    graph_exists=True, code_exists=True)
    assert [(lk["kind"], lk["meta"].get("provider")) for lk in links] == [
        ("repo", "github"), ("repo", "forgejo"), ("siyuan_doc", None), ("journal_slug", None),
        ("graph_repo", None), ("code_path", None)]
    assert all(lk["role"] is None for lk in links)
    # a "forgejo_url" that is really GitHub is recognised by host
    assert sp.legacy_project_links("x", forgejo_url="https://github.com/o/x")[0]["meta"] == \
        {"provider": "github"}
    assert [lk["kind"] for lk in sp.legacy_project_links("x", github_url="https://a:b@github.com/x")] \
        == ["journal_slug"]
    assert sp.legacy_fields_from_links(links) == {"github_url": "https://github.com/o/a",
                                                  "forgejo_url": "https://forge.example/o/a",
                                                  "siyuan_doc_id": "d1"}
    assert sp.legacy_fields_from_links([]) == {"github_url": None, "forgejo_url": None,
                                               "siyuan_doc_id": None}


def test_legacy_status():
    assert [sp.legacy_status(s) for s in ("active", "Paused", "archived", "done", "weird", None)] \
        == ["active", "paused", "archived", "archived", "active", "active"]


# ── other_readers: the sharing gate (fence-removal plan) ─────────────────────

P1, P2 = "pr_01JAAAAAAAAAAAAAAAAAAAAAA1", "pr_01JAAAAAAAAAAAAAAAAAAAAAA2"


def test_other_readers_alone_is_nobody():
    assert sp.other_readers([M("owner", user="alice")], "alice") == []
    assert sp.other_readers([M("owner", user="alice")], "alice", P1) == []


def test_other_readers_whole_space_member_reads_every_project():
    ms = [M("owner", user="alice"), M("member", user="bob")]
    assert sp.other_readers(ms, "alice") == ["bob"]
    assert sp.other_readers(ms, "alice", P2) == ["bob"]


def test_other_readers_project_scoped_member_reads_only_theirs():
    ms = [M("owner", user="alice"), M("member", scope="selected", projects={P1: "member"}, user="bob")]
    assert sp.other_readers(ms, "alice") == ["bob"]            # somewhere in the space
    assert sp.other_readers(ms, "alice", P1) == ["bob"]
    assert sp.other_readers(ms, "alice", P2) == []


def test_other_readers_guest_counts_and_expired_does_not():
    past = datetime.now(timezone.utc) - timedelta(days=1)
    ms = [M("owner", user="alice"), M("guest", projects={P1: "guest"}, user="gus"),
          M("member", user="old", expires_at=past)]
    assert sp.other_readers(ms, "alice", P1) == ["gus"]
    assert sp.other_readers(ms, "alice", P2) == []
