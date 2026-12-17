# SPDX-License-Identifier: MPL-2.0
"""The native-wiki switches of the SiYuan consumers: KNOWLEDGE_BACKEND, WIKI_SIYUAN_SOURCE, GRAPH_WIKI_SOURCE.

An in-memory wiki service and fictional people only (alice is the owner of the test deployment). No SiYuan, no network.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import CALLERS, srv
from brain_api import graph_wiki as gw
from brain_api import knowledge_wiki as kw
from wikilib.access import AllowAll
from wikilib.index import MemoryWikiIndex
from wikilib.service import WikiService
from wikilib.vault import MemVault

ALICE = SimpleNamespace(user_id="alice", scopes=["alice"], write_scopes=None, is_admin=False)
MAP = "Notes=personal:alice/notes,Projects=personal:alice/projects,Home=shared:family/home"
H = CALLERS["alice-token"]


@pytest.fixture
def svc(monkeypatch):
    s = WikiService(MemVault(), MemoryWikiIndex(), AllowAll({"alice": ["personal:alice", "shared:family"]}), lambda: 1_800_000_000)
    for sp, slug, kind in (("personal:alice", "notes", "custom"), ("personal:alice", "projects", "custom"),
                           ("shared:family", "home", "home")):
        s.create_wiki(ALICE, sp, slug, slug.title(), kind)
    s.create_wiki(ALICE, "shared:family", "manual", "Manual", "reference", graph="exclude")
    monkeypatch.setitem(kw._CTX, "svc", s)
    monkeypatch.setitem(kw._CTX, "act", ALICE)
    monkeypatch.setitem(kw._CTX, "project_id", lambda slug: "pr_" + "0" * 25 + "1" if slug == "acme" else None)
    monkeypatch.setenv("KNOWLEDGE_WIKI_MAP", MAP)
    monkeypatch.setenv("SIYUAN_DEFAULT_NOTEBOOK", "Notes")
    monkeypatch.setattr(srv.knowledge, "SIYUAN_DEFAULT_NOTEBOOK", "Notes", raising=False)
    return s


@pytest.fixture
def wiki_on(monkeypatch, svc):
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "wiki")
    return svc


def _pages(svc, space="personal:alice", wiki="notes"):
    return svc.list_pages(ALICE, space, wiki)


# ── switch parsing ───────────────────────────────────────────────────────────

def test_switch_defaults_keep_the_old_behaviour():
    assert kw.backend_is_wiki({}) is False and kw.siyuan_source_on({}) is True and gw.source_on({}) is False
    assert kw.siyuan_retired({}) is False
    assert kw.backend_is_wiki({"KNOWLEDGE_BACKEND": "Wiki"}) and not kw.siyuan_source_on({"WIKI_SIYUAN_SOURCE": "off"})
    assert kw.siyuan_retired({"KNOWLEDGE_BACKEND": "wiki", "WIKI_SIYUAN_SOURCE": "off"})
    assert not kw.siyuan_retired({"KNOWLEDGE_BACKEND": "wiki"})            # still read: not retired


def test_default_map_is_empty_and_the_env_names_the_notebooks(monkeypatch):
    monkeypatch.delenv("KNOWLEDGE_WIKI_MAP", raising=False)
    assert kw.parse_map() == {}                       # no people baked in
    monkeypatch.setenv("KNOWLEDGE_WIKI_MAP", "Notes=shared:household/notes,Projects=personal:alice/projects")
    assert kw.parse_map() == {"Notes": ("shared:household", "notes"), "Projects": ("personal:alice", "projects")}
    assert kw.parse_map("bad,X=nospace,Y=a:b/c") == {"Y": ("a:b", "c")}


# ── note: idempotent upsert, never a duplicate ───────────────────────────────

def test_note_upsert_is_idempotent(client, wiki_on):
    for md in ("first", "first", "second"):
        r = client.post("/v1/knowledge/note", json={"path": "/ideas/lab/upgrade", "markdown": md}, headers=H)
        assert r.status_code == 200, r.text
    rows = _pages(wiki_on)
    assert sorted(p["title"] for p in rows) == ["ideas", "lab", "upgrade"]          # 3 pages, not 3 per call
    leaf = next(p for p in rows if p["title"] == "upgrade")
    assert wiki_on.get_page(ALICE, leaf["id"])["body"].strip() == "second"
    assert r.json()["updated"] is True and r.json()["data"] == leaf["id"]


def test_note_finds_an_imported_page_by_its_source_hpath(client, wiki_on):
    p = wiki_on.create_page(ALICE, {"space": "personal:alice", "wiki": "notes", "title": "Renamed here", "body": "x",
                                    "props": {"source_hpath": "/old/place"}})
    r = client.post("/v1/knowledge/note", json={"path": "/old/place", "markdown": "y"}, headers=H)
    assert r.status_code == 200 and r.json()["data"] == p["id"]
    assert len(_pages(wiki_on)) == 1


def test_note_unknown_notebook_is_422_and_other_notebook_routes(client, wiki_on):
    r = client.post("/v1/knowledge/note", json={"path": "/a", "markdown": "x", "notebook": "Nope"}, headers=H)
    assert r.status_code == 422
    r = client.post("/v1/knowledge/note", json={"path": "/a", "markdown": "x", "notebook": "Home"}, headers=H)
    assert r.status_code == 200 and len(_pages(wiki_on, "shared:family", "home")) == 1


def test_append_get_put_doc_and_search(client, wiki_on):
    pid = client.post("/v1/knowledge/note", json={"path": "/runbook", "markdown": "disk replacement steps"},
                      headers=H).json()["data"]
    assert client.post("/v1/knowledge/append", json={"parent_id": pid, "markdown": "more"}, headers=H).status_code == 200
    d = client.get(f"/v1/knowledge/doc/{pid}", headers=H).json()["data"]
    assert "disk replacement steps" in d["kramdown"] and "more" in d["kramdown"] and d["id"] == pid
    assert client.put(f"/v1/knowledge/doc/{pid}", json={"markdown": "rewritten"}, headers=H).json()["updated"] is True
    assert client.get(f"/v1/knowledge/doc/{pid}", headers=H).json()["data"]["kramdown"].strip() == "rewritten"
    # the dashboard/MCP search reads data.blocks[{id,hPath,content}]
    client.post("/v1/knowledge/note", json={"path": "/runbook/disk", "markdown": "replace the disk quickly"}, headers=H)
    b = client.post("/v1/knowledge/search", json={"query": "disk", "limit": 5}, headers=H).json()["data"]["blocks"]
    assert b and {"id", "hPath", "content"} <= set(b[0]) and any(x["hPath"] == "/runbook/disk" for x in b)


def test_unknown_page_is_404(client, wiki_on):
    assert client.get("/v1/knowledge/doc/01JZZZZZZZZZZZZZZZZZZZZZZZ", headers=H).status_code == 404


def test_members_still_cannot_use_the_wiki_backend(client, wiki_on):
    assert client.post("/v1/knowledge/note", json={"path": "/a", "markdown": "x"},
                       headers=CALLERS["bob-token"]).status_code == 403


# ── tree and notebooks ───────────────────────────────────────────────────────

def test_tree_has_the_siyuan_shape_and_a_real_parent_chain(client, wiki_on):
    client.post("/v1/knowledge/note", json={"path": "/a/b", "markdown": "x"}, headers=H)
    j = client.get("/v1/knowledge/tree", headers=H).json()
    assert j["truncated"] is False and all(set(d) == {"id", "title", "hpath", "path", "box", "updated"} for d in j["docs"])
    by = {d["title"]: d for d in j["docs"]}
    assert by["b"]["hpath"] == "/a/b" and by["b"]["box"] == "personal:alice/notes"
    assert by["b"]["path"] == f"/{by['a']['id']}/{by['b']['id']}.sy" and by["a"]["path"] == f"/{by['a']['id']}.sy"
    nb = client.get("/v1/knowledge/notebooks", headers=H).json()
    assert {n["name"] for n in nb["notebooks"]} == {"Notes", "Projects", "Home"} and nb["default"] == "Notes"


# ── project doc: one page per project ────────────────────────────────────────

def test_project_doc_one_page_per_project_with_the_first_class_link(client, wiki_on):
    assert client.get("/v1/knowledge/project-doc/acme", headers=H).status_code == 404
    r = client.post("/v1/knowledge/project-doc/Acme", json={"markdown": "## Architecture"}, headers=H).json()
    assert r["status"] == "created"
    r2 = client.post("/v1/knowledge/project-doc/acme", json={"markdown": "## Decisions"}, headers=H).json()
    assert r2["status"] == "appended" and r2["doc_id"] == r["doc_id"]
    rows = _pages(wiki_on, "personal:alice", "projects")
    assert len(rows) == 1 and rows[0]["props"]["project_slug"] == "acme" and rows[0]["project_id"] == "pr_" + "0" * 25 + "1"
    d = client.get("/v1/knowledge/project-doc/acme", headers=H).json()["data"]
    assert "Architecture" in d["kramdown"] and "Decisions" in d["kramdown"]            # what get_project_doc reads


# ── WIKI_SIYUAN_SOURCE=off ───────────────────────────────────────────────────

def test_siyuan_source_off_returns_empty_without_calling_siyuan(client, monkeypatch):
    monkeypatch.setenv("WIKI_SIYUAN_SOURCE", "off")

    def boom(*a, **k):
        raise AssertionError("SiYuan must not be called")
    monkeypatch.setattr(srv.httpx, "AsyncClient", boom)
    monkeypatch.setattr(srv.httpx, "post", boom)
    t = client.get("/v1/knowledge/tree", headers=H).json()
    assert t == {"docs": [], "truncated": False, "siyuan_source": False}
    n = client.get("/v1/knowledge/notebooks", headers=H).json()
    assert n["notebooks"] == [] and n["siyuan_source"] is False


# ── ask layer ────────────────────────────────────────────────────────────────

def test_ask_knowledge_layer_from_the_wiki_respects_owners(wiki_on):
    from brain_api import ask
    wiki_on.create_page(ALICE, {"space": "personal:alice", "wiki": "notes", "title": "Router", "body": "the router password policy"})
    wiki_on.create_page(ALICE, {"space": "shared:family", "wiki": "home", "title": "Router home", "body": "router in the hall"})
    layers = {"knowledge": []}
    ask._collect_knowledge_wiki("router", layers, ["alice", "family"])
    assert {i["user_id"] for i in layers["knowledge"]} == {"alice", "family"}
    assert all(i["layer"] == "knowledge" and i["meta"]["source"] == "wiki" and i["text"] for i in layers["knowledge"])
    layers = {"knowledge": []}
    ask._collect_knowledge_wiki("router", layers, ["family"])                  # a scope the person cannot read is cut
    assert {i["user_id"] for i in layers["knowledge"]} == {"family"}


# ── graph source ─────────────────────────────────────────────────────────────

def test_graph_docs_skip_reference_and_other_people(svc):
    svc.create_page(ALICE, {"space": "personal:alice", "wiki": "notes", "title": "Plan", "body": "ship the thing"})
    svc.create_page(ALICE, {"space": "personal:alice", "wiki": "notes", "title": "Flagged", "body": "x", "graph": False})
    svc.create_page(ALICE, {"space": "shared:family", "wiki": "manual", "title": "Brake pads", "body": "part names"})
    svc.create_page(ALICE, {"space": "shared:family", "wiki": "home", "title": "Boiler", "body": "service in May"})
    skipped: list = []
    docs = gw.docs_for_graph(svc, ALICE, ["alice", "family"], excluded_out=skipped)
    assert sorted(d["title"] for d in docs) == ["Boiler", "Plan"]
    assert all(d["wiki_link"] == f"#wp/{d['doc_id']}" and d["text"].startswith(d["title"]) for d in docs)
    assert {d["owner"] for d in docs} == {"alice", "family"}
    assert sorted(x["title"] for x in skipped) == ["Brake pads", "Flagged"] and all("text" not in x for x in skipped)
    # reading as someone who only sees `family`: the personal pages are not in the graph
    assert [d["title"] for d in gw.docs_for_graph(svc, ALICE, ["family"])] == ["Boiler"]
    ids = [d["doc_id"] for d in docs]
    assert set(gw.doc_owners(svc, ALICE, ids, ["family"]).values()) == {"family"}


def test_graph_exclude_sources_rule_stops_wiki_docs_too(svc, monkeypatch):
    svc.create_page(ALICE, {"space": "personal:alice", "wiki": "notes", "title": "Plan", "body": "x"})
    monkeypatch.setenv("GRAPH_EXCLUDE_SOURCES", "wiki")
    assert gw.docs_for_graph(svc, ALICE, ["alice"]) == []


def test_health_marks_siyuan_retired_only_when_fully_replaced(client, monkeypatch):
    calls = []

    class _F:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *e): return False
        async def get(self, url, **k):
            calls.append(url)
            raise RuntimeError("down")
    monkeypatch.setattr(srv.httpx, "AsyncClient", _F)
    monkeypatch.setenv("SIYUAN_TOKEN", "t")             # siyuan is probed only when configured
    monkeypatch.setenv("KNOWLEDGE_BACKEND", "wiki")
    monkeypatch.setenv("WIKI_SIYUAN_SOURCE", "off")
    r = client.get("/v1/health/services", headers=H).json()
    s = next(x for x in r["services"] if x["name"] == "siyuan")
    assert s["ok"] is True and s["retired"] is True and not any("siyuan" in c for c in calls)
    monkeypatch.setenv("WIKI_SIYUAN_SOURCE", "on")
    s = next(x for x in client.get("/v1/health/services", headers=H).json()["services"] if x["name"] == "siyuan")
    assert s["ok"] is False and "retired" not in s


def test_health_list_has_no_brain_assist_in_a_memory_install(client, monkeypatch):
    """The memory profile has no brain-assist: it must not sit in the status pill as `down` for ever."""
    class _F:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *e): return False
        async def get(self, url, **k): raise RuntimeError("down")
    monkeypatch.setattr(srv.httpx, "AsyncClient", _F)
    assert "brain-assist" in [x["name"] for x in client.get("/v1/health/services", headers=H).json()["services"]]
    monkeypatch.setenv("ERI_MODULES", "memory")
    assert "brain-assist" not in [x["name"] for x in client.get("/v1/health/services", headers=H).json()["services"]]
