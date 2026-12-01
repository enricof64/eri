# SPDX-License-Identifier: AGPL-3.0-only
"""The wiki tools (SPEC §806.10): reads are free, creating in the own wiki is direct, every edit and every write to a
shared or work wiki is a draft that needs a later explicit yes, never a delete tool, the secret refusal is shown.
`wiki.call` is replaced by a tiny in-memory backend: no network."""
import asyncio

import pytest

from assist import orchestrator  # noqa: F401 — imports every tools module
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext, packs
from assist.tools import wiki as W

ID = "01JABCDEFGHJKMNPQRSTVWXYZ0"
SHARED_ID = "01JABCDEFGHJKMNPQRSTVWXYZ1"


def ctx(user="alice", text="", turn="t1"):
    return ToolContext(principal=Principal(user_id=user, scopes=(user,), token_name="t", declared_scope=user),
                       user_text=text, turn_id=turn)


class Backend:
    def __init__(self):
        self.calls = []
        self.pages = {ID: {"id": ID, "title": "Disk replacement", "body": "# Steps\n\nold\n", "rev": 1, "wiki": "notes",
                           "space": "personal:alice", "tags": [], "type": ""},
                      SHARED_ID: {"id": SHARED_ID, "title": "Boiler", "body": "x", "rev": 1, "wiki": "house",
                                  "space": "shared:family", "tags": [], "type": ""}}

    async def __call__(self, method, path, user, *, params=None, json=None):
        self.calls.append((method, path, user))
        if path == "/wikis":
            return 200, {"wikis": [
                {"space": "personal:alice", "slug": "notes", "title": "Notes", "kind": "custom", "pages": 1, "writable": True},
                {"space": "shared:family", "slug": "house", "title": "House", "kind": "home", "pages": 1, "writable": True}]}
        if path == "/search":
            q = params["q"].strip('"').lower()
            return 200, {"hits": [{"id": p["id"], "title": p["title"], "wiki": p["wiki"], "snippet": p["body"][:20]}
                                  for p in self.pages.values() if q in p["title"].lower()]}
        if path.startswith("/page/") and method == "GET" and path.endswith("/backlinks"):
            return 200, {"backlinks": []}
        if path.startswith("/page/") and method == "GET" and path.endswith("/mentions"):
            return 200, {"mentions": []}
        if path.startswith("/page/") and method == "GET":
            p = self.pages.get(path.split("/")[2])
            return (200, p) if p else (404, {"error": {"code": "wiki.not_found"}})
        if path.startswith("/wikis/") and method == "GET":
            return 200, {"slug": "x"}
        if path == "/pages":
            if "sbmcp_" in json.get("body", ""):
                return 422, {"error": {"code": "wiki.secret", "message": "no"}}
            return 201, {"id": "NEW", "title": json["title"], "wiki": json["wiki"]}
        if path.endswith("/edit"):
            p = self.pages[path.split("/")[2]]
            p["rev"] += 1
            return 200, {"id": p["id"], "title": p["title"], "rev": p["rev"]}
        raise AssertionError(path)


@pytest.fixture
def be(monkeypatch):
    b = Backend()
    monkeypatch.setattr(W, "call", b)
    return b


def run(coro):
    return asyncio.run(coro)


def test_registered_in_a_pack_and_never_canonical():
    from assist.tools import CANONICAL
    names = {"wiki_search", "wiki_read", "wiki_list", "wiki_link_suggest", "wiki_create", "wiki_update"}
    assert names <= set(REGISTRY) and not names & set(CANONICAL)
    assert set(packs.PACKS["wiki"].tools) == names
    assert not any("delete" in n or "trash" in n for n in names)            # a delete is a human act


def test_reads_need_no_confirmation(be):
    assert "Disk replacement" in run(REGISTRY["wiki_search"].handler(ctx(), {"query": "disk"}))
    assert "old" in run(REGISTRY["wiki_read"].handler(ctx(), {"page": ID}))
    assert "Notes" in run(REGISTRY["wiki_list"].handler(ctx(), {}))
    assert all(c[0] == "GET" for c in be.calls)
    assert all(c[2] == "alice" for c in be.calls)                              # always AS the person


def test_create_in_own_wiki_is_direct_and_shared_asks(be):
    out = run(REGISTRY["wiki_create"].handler(ctx(), {"title": "New runbook", "body": "x"}))
    assert out.startswith("Created page") and ("POST", "/pages", "alice") in be.calls
    be.calls.clear()
    c = ctx(text="make a page about the boiler")
    out = run(REGISTRY["wiki_create"].handler(c, {"title": "Boiler notes", "wiki": "house", "body": "x"}))
    assert "DRAFT" in out and c.confirm and not any(m == "POST" for m, *_ in be.calls)
    cid = c.confirm["id"]
    assert "Do not confirm" in run(REGISTRY["wiki_create"].handler(ctx(text="yes", turn="t1"), {"confirm_id": cid}))
    assert "not an explicit" in run(REGISTRY["wiki_create"].handler(ctx(text="wait", turn="t2"), {"confirm_id": cid}))
    assert run(REGISTRY["wiki_create"].handler(ctx(text="yes", turn="t2"), {"confirm_id": cid})).startswith("Created page")


def test_edit_always_asks_and_shows_the_change(be):
    c = ctx(text="add a step")
    out = run(REGISTRY["wiki_update"].handler(c, {"page": ID, "op": "append", "text": "new step"}))
    assert "DRAFT" in out and "new step" in out and not any(p.endswith("/edit") for _m, p, _u in be.calls)
    cid = c.confirm["id"]
    other = run(REGISTRY["wiki_update"].handler(ctx("bob", "yes", "t2"), {"confirm_id": cid}))
    assert "expired" in other                                                  # another person cannot confirm it
    done = run(REGISTRY["wiki_update"].handler(ctx(text="yes", turn="t2"), {"confirm_id": cid}))
    assert "Updated" in done and "version" in done and be.pages[ID]["rev"] == 2


def test_replace_section_preview_and_daily_append_is_direct(be):
    c = ctx()
    out = run(REGISTRY["wiki_update"].handler(c, {"page": ID, "op": "replace_section", "heading": "Steps", "text": "fresh"}))
    assert "Replace the section" in out and "DRAFT" in out
    did = ID[:-1] + "9"
    be.pages[did] = {"id": did, "title": "2026-12-01", "body": "", "rev": 1, "wiki": "notes", "space": "personal:alice",
                     "tags": [], "type": "daily"}
    out = run(REGISTRY["wiki_update"].handler(ctx(), {"page": did, "op": "append", "text": "done"}))
    assert out.startswith("Updated")


def test_secret_refusal_is_explained(be):
    out = run(REGISTRY["wiki_create"].handler(ctx(), {"title": "Keys", "body": "sbmcp_" + "a" * 24}))
    assert "secret" in out.lower()


def test_feature_flag_hides_the_tools(monkeypatch):
    monkeypatch.delenv("WIKI_ENABLED", raising=False)
    from assist.tools import enabled
    names = ["wiki_search", "wiki_create", "ask_brain"]
    got = run(enabled(names, Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")))
    assert got == ["ask_brain"]
    monkeypatch.setenv("WIKI_ENABLED", "1")
    got = run(enabled(names, Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")))
    assert got == names
