# SPDX-License-Identifier: MPL-2.0
"""ERI Mail audience (SPEC §941.5D) and discovery stubs (§941.2.5). Synthetic data only."""
import asyncio

import pytest

from assist import himalaya, mailboxes
from assist.auth import Principal
from assist.mailclient import audience as A
from assist.mailclient import discovery as D
from assist.tools import ToolContext


# ── discovery ────────────────────────────────────────────────────────────────

def test_the_mirrored_catalog_matches_brain_core():
    from brain_core import mail_providers as P
    for mine in D.CATALOG:
        theirs = P.get(mine["id"])
        for k in ("name", "domains", "auth", "available", "imap", "smtp"):
            assert mine[k] == theirs[k], (mine["id"], k)
    assert {p["id"] for p in D.CATALOG} == {p["id"] for p in P.PROVIDERS} - {"generic"}


def test_discovery_uses_the_catalog_by_domain_and_says_how_sure_it_is():
    d = D.discover("someone@icloud.com")
    assert d["provider"] == "icloud" and d["confidence"] == "catalog" and d["imap"]["security"] == "tls" and d["available"]
    assert D.discover("x@outlook.com")["note"] == "coming_later" and D.discover("x@outlook.com")["available"] is False
    g = D.discover("x@gmail.com")
    assert g["api"] == "gmail_api" and g["auth"] == ["app_password"]
    unknown = D.discover("x@own-domain.example")
    assert unknown["source"] == "manual" and unknown["imap"] is None and unknown["confidence"] == "none"
    assert D.discover("not an address")["source"] == "invalid_address"


def test_discovery_makes_no_request_of_its_own_and_drops_insecure_endpoints():
    calls = []
    got = D.discover("x@own-domain.example", autoconfig=lambda dom: calls.append(dom) or {"imap": {"host": "h", "port": 143, "security": "none"}})
    assert calls == ["own-domain.example"] and got["source"] == "manual"          # plaintext discarded
    ok = D.discover("x@own-domain.example", autoconfig=lambda dom: {"imap": {"host": "imap.own-domain.example", "port": 993, "security": "tls"}})
    assert ok["confidence"] == "autoconfig"


# ── audience ────────────────────────────────────────────────────────────────

def test_a_new_mailbox_starts_closed_and_an_old_row_reads_as_chat_read():
    assert A.default_new() == {"chat": "none", "agents": {}, "ai_cloud": False}
    old = A.effective(None)
    assert old["chat"] == "read" and old["legacy"] is True and old["ai_cloud"] is False
    assert A.level_for(None) == "read" and A.level_for(A.default_new()) == "none"


def test_a_malformed_audience_is_closed_never_open():
    for bad in ("read", 5, [], {"chat": "root"}, {"chat": None}, {"agents": "all"}):
        assert A.effective(bad)["chat"] == "none", bad
    assert A.normalize({"chat": "read_write", "agents": {"a1": "read", "a2": "banana", "a3": "none"}, "ai_cloud": "yes"}) == \
        {"chat": "read_write", "agents": {"a1": "read"}, "ai_cloud": False}


def test_the_audience_is_a_ceiling_not_a_grant():
    assert A.clamp("read_write", "read") == "read" and A.clamp("none", "read_write") == "none" and A.clamp("read", None) == "read"


def test_a_project_agent_is_judged_by_its_own_entry_not_by_chat():
    aud = {"chat": "read", "agents": {"agent-7": "read"}}

    class PA:
        agent_id = "agent-7"

    class Other:
        agent_id = "agent-9"
    base = dict(user_id="erin", scopes=("erin",), token_name="x", declared_scope="erin")
    assert A.allows_read(aud, Principal(**base))
    assert A.allows_read(aud, Principal(**base, project_agent=PA()))
    assert not A.allows_read(aud, Principal(**base, project_agent=Other()))
    assert not A.allows_read({"chat": "read", "agents": {}}, Principal(**base, project_agent=Other()))


def test_for_ctx_hides_a_closed_mailbox_from_the_tools_but_not_from_the_person(monkeypatch):
    boxes = [himalaya.Account(name="old", email="a@example.com", source="connector", owner="erin"),                       # no audience key
             himalaya.Account(name="open", email="b@example.com", source="connector", owner="erin", audience={"chat": "read"}),
             himalaya.Account(name="shut", email="c@example.com", source="connector", owner="erin", audience=A.default_new())]

    async def for_user(u, **_kw):
        return list(boxes)
    monkeypatch.setattr(mailboxes, "for_user", for_user)
    ctx = ToolContext(principal=Principal(user_id="erin", scopes=("erin",), token_name="web:erin", declared_scope="erin"))
    assert [b.name for b in asyncio.run(mailboxes.for_ctx(ctx))] == ["old", "open"]
    assert [b.name for b in asyncio.run(mailboxes.for_user("erin"))] == ["old", "open", "shut"]          # the web client sees all
