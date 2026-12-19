# SPDX-License-Identifier: MPL-2.0
"""PATCH /v1/documents/tags on a real Postgres (and on a running server with RAG_TARGET=spawn):
tags land on the chunks of ONE document version, nothing else moves."""
from __future__ import annotations

import pytest

import rag_harness as h
from rag_harness import T_ALICE, T_SERVICE, bearer


@pytest.fixture
def world(migrated_db, monkeypatch, fake_embedder):
    srv = h.load_server()
    migrated_db = h.target_db(migrated_db)
    h.seed_world(migrated_db)
    with h.client_for(srv, monkeypatch, migrated_db, fake_embedder) as client:
        for chunk in (0, 1, 2):
            h.add_doc(migrated_db, "alice", "/files/a.pdf", f"chunk {chunk} of a", chunk=chunk,
                      extra={"content_hash": "hA", "tags": ["old"], "category": "misc"})
        h.add_doc(migrated_db, "bob", "/files/a.pdf", "bob has a file with the same doc_id",
                  extra={"content_hash": "hA"})
        h.forget_caches(srv)
        yield client, migrated_db


def _tags(client, items, tok=T_SERVICE):
    return client.patch("/v1/documents/tags", json={"items": items}, headers=bearer(tok))


def _payloads(dsn, user="alice"):
    return h.run(dsn, "SELECT payload->'tags', payload->>'category', payload->>'text', embedding::text "
                      "FROM eri_rag WHERE payload->>'user_id' = %s ORDER BY (payload->>'chunk_index')::int",
                 (user,), fetch=True)


ITEM = {"user_id": "alice", "source": "nextcloud", "doc_id": "/files/a.pdf", "content_hash": "hA",
        "tags": ["invoice", "acme"], "category": "finance"}


def test_tags_land_on_every_chunk_of_the_version_and_nothing_else(world):
    client, dsn = world
    before = _payloads(dsn)
    r = _tags(client, [ITEM])
    assert r.status_code == 200, r.text
    assert r.json() == {"results": [{"matched": 3, "updated": 3}]}
    after = _payloads(dsn)
    assert [(t, c) for t, c, _x, _e in after] == [(["invoice", "acme"], "finance")] * 3
    assert [(x, e) for _t, _c, x, e in after] == [(x, e) for _t, _c, x, e in before]     # text and vectors untouched
    assert _payloads(dsn, "bob")[0][0] is None                                           # another owner's same doc_id


def test_repeating_is_matched_but_rewrites_nothing(world):
    client, _dsn = world
    _tags(client, [ITEM])
    assert _tags(client, [ITEM]).json() == {"results": [{"matched": 3, "updated": 0}]}


def test_a_shorter_tag_list_replaces_the_longer_one(world):
    """`payload @> {"tags": ["invoice"]}` is TRUE for ["invoice", "acme"]: a containment guard would skip it."""
    client, dsn = world
    _tags(client, [ITEM])
    assert _tags(client, [dict(ITEM, tags=["invoice"])]).json()["results"] == [{"matched": 3, "updated": 3}]
    assert {str(t) for t, _c, _x, _e in _payloads(dsn)} == {"['invoice']"}


def test_another_version_is_not_touched(world):
    client, dsn = world
    assert _tags(client, [dict(ITEM, content_hash="hB")]).json()["results"] == [{"matched": 0, "updated": 0}]
    assert {str(t) for t, _c, _x, _e in _payloads(dsn)} == {"['old']"}


def test_category_alone_keeps_the_tags(world):
    client, dsn = world
    assert _tags(client, [dict(ITEM, tags=[], category="health")]).json()["results"] == [{"matched": 3, "updated": 3}]
    assert {(str(t), c) for t, c, _x, _e in _payloads(dsn)} == {("['old']", "health")}


def test_a_person_cannot_call_it(world):
    client, dsn = world
    assert _tags(client, [ITEM], tok=T_ALICE).status_code == 403
    assert {str(t) for t, _c, _x, _e in _payloads(dsn)} == {"['old']"}
