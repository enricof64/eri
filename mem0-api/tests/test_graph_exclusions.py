# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC 808 G1: reference material (a manual) stays out of the graph; synthetic data only."""
from __future__ import annotations

from conftest import CALLERS, FAKE_DB, patch_server

from mem0api import graph_exclusions as gx

H = CALLERS["admin-token"]


def _doc(i, box="nb-notes", top="Notes"):
    return {"doc_id": f"d{i:06d}", "box": box, "hpath": f"/{top}/Page {i}"}


# ── the four rules, in order ──────────────────────────────────────────────────

def test_rule1_page_flag_and_force_in():
    d = _doc(1)
    assert gx.decide(d, {"custom-graph": "false"}, set(), {}, set()) == gx.REASON_PAGE
    assert gx.decide(d, {"custom-reference": "true"}, set(), {}, set()) == gx.REASON_PAGE
    # `graph: true` forces the page in over every later rule (the one-click flip)
    ex = {(gx.SRC_NOTEBOOK, "nb-notes")}
    assert gx.decide(d, {"custom-graph": "true"}, ex, {}, {"siyuan"}) is None


def test_rule2_collection_and_page_exclusion():
    d = _doc(2, box="nb-manual", top="Manual")
    assert gx.decide(d, {}, {(gx.SRC_NOTEBOOK, "nb-manual")}, {}, set()) == gx.REASON_COLLECTION
    assert gx.decide(d, {}, {(gx.SRC_PAGE, d["doc_id"])}, {}, set()) == gx.REASON_COLLECTION
    assert gx.decide(d, {}, {(gx.SRC_NOTEBOOK, "other")}, {}, set()) is None


def test_rule3_importer_by_declaration_pdf_size_and_tree_size(monkeypatch):
    monkeypatch.setenv("GRAPH_REFERENCE_PAGES", "100")
    monkeypatch.setenv("GRAPH_REFERENCE_PDF_PAGES", "40")
    d = _doc(3)
    assert gx.decide(d, {"custom-import-kind": "manual"}, set(), {}, set()) == gx.REASON_IMPORT
    assert gx.decide(d, {"custom-source-pages": "41"}, set(), {}, set()) == gx.REASON_IMPORT
    assert gx.decide(d, {"custom-source-pages": "40"}, set(), {}, set()) is None
    assert gx.decide(d, {"custom-source-pages": "x"}, set(), {}, set()) is None
    big = {("nb-notes", "Notes"): 101}
    assert gx.decide(d, {}, set(), big, set()) == gx.REASON_IMPORT
    assert gx.decide(d, {}, set(), {("nb-notes", "Notes"): 100}, set()) is None


def test_rule4_source_list(monkeypatch):
    monkeypatch.setenv("GRAPH_EXCLUDE_SOURCES", " SiYuan , other")
    assert gx.excluded_sources() == {"siyuan", "other"}
    assert gx.decide(_doc(4), {}, set(), {}) == gx.REASON_SOURCE
    monkeypatch.delenv("GRAPH_EXCLUDE_SOURCES")
    assert gx.decide(_doc(4), {}, set(), {}) is None


def test_node_kind():
    assert [gx.node_kind(t) for t in ("Person", "Project", "Document", "Place", "", "Technology")] == \
        ["person", "project", "document", "entity", "entity", "entity"]


# ── the listing: a synthetic 130-page manual next to two real notes ───────────

def _fake_siyuan(bodies_asked):
    pages = [{"id": f"m{i:06d}", "content": f"Part {i}", "hpath": f"/Vehicle manual/Part {i}", "box": "nb-manual"}
             for i in range(130)]
    notes = [{"id": "n000001", "content": "Trip plan", "hpath": "/Trip plan", "box": "nb-notes"},
             {"id": "n000002", "content": "Shopping", "hpath": "/Shopping", "box": "nb-notes"}]

    def fake(stmt):
        if "FROM blocks WHERE type='d'" in stmt:
            return notes + pages        # the notes are the newest
        if "FROM attributes" in stmt:
            return []
        if "WHERE root_id=" in stmt:
            bodies_asked.append(stmt)
            return [{"content": "synthetic body"}]
        return []
    return fake


def test_a_130_page_manual_is_neither_read_nor_listed(monkeypatch):
    from mem0api import graph as g
    asked = []
    patch_server(monkeypatch, "_siyuan_sql", _fake_siyuan(asked))
    FAKE_DB.handler = None
    skipped = []
    docs = g._siyuan_docs_for_graph(excluded_out=skipped)
    assert [d["title"] for d in docs] == ["Trip plan", "Shopping"]
    assert len(skipped) == 130 and {s["reason"] for s in skipped} == {gx.REASON_IMPORT}
    assert len(asked) == 2                      # bodies of the two notes only: nothing of the manual is read


def test_notebook_exclusion_row_excludes_a_small_manual(monkeypatch):
    from mem0api import graph as g
    asked = []
    fake = _fake_siyuan(asked)
    only_notes = lambda s: fake(s)[:2] if "type='d'" in s else fake(s)  # noqa: E731
    patch_server(monkeypatch, "_siyuan_sql", only_notes)
    FAKE_DB.handler = lambda sql, p: ([("siyuan_notebook", "nb-notes")] if "FROM graph_exclusions" in sql else None)
    skipped = []
    docs = g._siyuan_docs_for_graph(excluded_out=skipped)
    assert docs == [] and {s["reason"] for s in skipped} == {gx.REASON_COLLECTION}
    assert asked == []


# ── admin routes ─────────────────────────────────────────────────────────────

def test_put_and_delete_exclusion(client):
    seen = []
    FAKE_DB.handler = lambda sql, p: (seen.append((" ".join(sql.split()), p)) or None)
    ok = {"source": gx.SRC_NOTEBOOK, "ref": "nb-manual", "reason": "car manual"}
    assert client.put("/v1/graph/exclusions", headers=CALLERS["bob-token"], json=ok).status_code == 403
    assert client.put("/v1/graph/exclusions", headers=H, json={**ok, "source": "bogus"}).status_code == 400
    assert client.put("/v1/graph/exclusions", headers=H, json={**ok, "ref": "x'; --"}).status_code == 400
    assert client.put("/v1/graph/exclusions", headers=H, json=ok).status_code == 200
    ins = [p for s, p in seen if s.startswith("INSERT INTO graph_exclusions")]
    assert ins and ins[0][1:3] == (gx.SRC_NOTEBOOK, "nb-manual")
    assert client.delete("/v1/graph/exclusions?source=siyuan_notebook&ref=nb-manual", headers=H).status_code == 200
    assert any(s.startswith("DELETE FROM graph_exclusions") for s, _ in seen)


def test_reference_listing_sees_the_whole_import(client, monkeypatch):
    """The listing must scan far more than a handful of pages, or the importer rule could never fire and «Show
    reference material» would list almost nothing."""
    patch_server(monkeypatch, "_siyuan_sql", _fake_siyuan([]))
    patch_server(monkeypatch, "_siyuan_notebook_owner_map", lambda: {"nb-manual": "alice", "nb-notes": "alice"})
    FAKE_DB.handler = None
    r = client.get("/v1/graph/reference?user_id=alice", headers=CALLERS["oidc-alice"])
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert body["count"] == 130 and all(i["reference"] and i["box"] == "nb-manual" for i in body["items"])
    assert {i["reason"] for i in body["items"]} == {gx.REASON_IMPORT}


def test_front_matter_maps_to_the_same_rules():
    d = _doc(9)
    assert gx.decide(d, gx.attrs_from_front_matter({"graph": False}), set(), {}, set()) == gx.REASON_PAGE
    assert gx.decide(d, gx.attrs_from_front_matter({"reference": True}), set(), {}, set()) == gx.REASON_PAGE
    assert gx.decide(d, gx.attrs_from_front_matter({"import_kind": "manual"}), set(), {}, set()) == gx.REASON_IMPORT
    assert gx.decide(d, gx.attrs_from_front_matter({"graph": True, "reference": True}), set(), {}, set()) is None
    assert gx.attrs_from_front_matter({}) == {}
