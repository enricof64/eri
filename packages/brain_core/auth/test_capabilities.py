# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §65: the capability a request needs, and bind_project."""
import pytest

from brain_core.auth import capabilities as c
from brain_core.scopes import spaces as sp

S = "/v1/spaces/ws_01JABCDEFGHJKMNPQRSTVWXYZ0"


@pytest.mark.parametrize("method,path,need", [
    ("GET", "/v1/me", ""), ("GET", "/v1/spaces", ""), ("GET", "/health", ""),
    ("GET", f"{S}/tickets", "tickets.read"), ("PATCH", f"{S}/tickets/ACME-1", "tickets.write"),
    ("POST", f"{S}/projects/pr_x/tickets", "tickets.write"),
    ("GET", f"{S}/projects/pr_x/docs/pd_1", "docs.read"), ("POST", f"{S}/projects/pr_x/docs", "docs.write"),
    ("GET", f"{S}/projects/pr_x/memories", "memory.read"), ("GET", f"{S}/projects", "tickets.read"),
    ("POST", f"{S}/projects", None), ("GET", "/v1/memories/", "memory.read"),
    ("POST", "/v1/memories/search/", "memory.read"), ("POST", "/v1/memories/", "memory.write"),
    ("DELETE", "/v1/memories/m1", "memory.write"), ("GET", "/v1/users/", None),
    ("GET", f"{S}/members", None), ("POST", "/v1/mcp-tokens/", None), ("GET", "/v1/me/work", "tickets.read"),
])
def test_needed(method, path, need):
    assert c.needed(method, path) == need


def test_allows_and_clean():
    assert c.allows(None, "DELETE", "/v1/users/x")                 # no narrowing: as before
    caps = c.clean(["tickets.read"])
    assert c.allows(caps, "GET", f"{S}/tickets") and not c.allows(caps, "POST", f"{S}/tickets/A-1/comments")
    assert not c.allows(caps, "GET", "/v1/users/") and c.allows(caps, "GET", "/v1/me")
    for bad in ([], ["nope"]):
        with pytest.raises(ValueError):
            c.clean(bad)


def test_bind_project():
    owner = sp.Membership("ws_x", "bob", "owner")
    b = sp.bind_project(owner, "pr_a")
    assert b.project_scoped and b.projects == {"pr_a": "admin"}
    assert sp.can(b, sp.C_TICKETS_DELETE, "pr_a") and not sp.can(b, sp.C_TICKETS_READ, "pr_b")
    assert not sp.can(b, sp.C_MEMBERS_WRITE)                       # no space administration
    member = sp.Membership("ws_x", "erin", "member", "selected", {"pr_a": "guest_readonly"})
    assert sp.bind_project(member, "pr_b") is None
    ro = sp.bind_project(member, "pr_a")
    assert sp.can(ro, sp.C_TICKETS_READ, "pr_a") and not sp.can(ro, sp.C_TICKETS_WRITE, "pr_a")
    assert sp.bind_project(None, "pr_a") is None and sp.bind_project(owner, "") is None
