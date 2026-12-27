# SPDX-License-Identifier: MPL-2.0
"""The opt-in semantic index (M6 4/4): off by default, per mailbox, sealed like bodies, local embeddings only, ids and scores out. Invented mail only."""
import logging

import pytest

from assist.errors import ApiError
from assist.mailclient.ai import core, flags, semindex as SI, vault
import test_mail_ai_draft as _D
from test_mail_ai_draft import box, run

world = _D.world

MAILS = [{"id": "a", "subject": "Dinner on Friday", "from": {"name": "Alice Example"}, "snippet": "are you free for dinner"},
         {"id": "b", "subject": "Invoice 2026-12", "from": {"name": "Shop"}, "snippet": "your invoice is attached"}]
VEC = {"dinner": [1.0, 0.0, 0.0], "invoice": [0.0, 1.0, 0.0]}


async def fake_embed(texts):
    return [VEC["dinner"] if "dinner" in t.lower() and "invoice" not in t.lower() else VEC["invoice"] for t in texts]


@pytest.fixture
def on(world, monkeypatch):
    monkeypatch.setenv("MAIL_AI_SEMANTIC", "1")
    vault.set_prefs("u1", "work", {"semantic_index": True})


def test_off_by_default(world, monkeypatch):
    monkeypatch.delenv("MAIL_AI_SEMANTIC", raising=False)
    assert flags.semantic() is False and vault.prefs("u1", "work")["semantic_index"] is False
    assert run(SI.index_items("u1", box(), MAILS, embedder=fake_embed)) == 0
    assert SI.Index().available("u1") is False
    monkeypatch.setenv("MAIL_AI_SEMANTIC", "1")                       # operator on, mailbox not opted in: still nothing
    assert run(SI.index_items("u1", box(), MAILS, embedder=fake_embed)) == 0 and vault.count("u1", "work", SI.KIND) == 0


def test_index_and_search_answer_ids_and_scores(on):
    assert run(SI.index_items("u1", box(), MAILS, embedder=fake_embed)) == 2
    r = run(SI.search("u1", box(), "dinner plans", embedder=fake_embed))
    assert r["hits"][0]["message_id"] == "a" and r["hits"][0]["score"] > r["hits"][1]["score"]
    assert set(r["hits"][0]) == {"message_id", "score"}


def test_vectors_are_sealed_and_per_person(on):
    run(SI.index_items("u1", box(), MAILS, embedder=fake_embed))
    raw = open(vault.path(), "rb").read()
    assert SI._pack(VEC["dinner"]).encode() not in raw and b"Dinner on Friday" not in raw
    assert vault.count("u2", "work", SI.KIND) == 0


def test_forget_and_switch_off(on):
    run(SI.index_items("u1", box(), MAILS, embedder=fake_embed))
    assert SI.status("u1", box())["indexed"] == 2
    assert SI.forget("u1", box()) == 2 and SI.status("u1", box())["indexed"] == 0


def test_cloud_embedding_model_is_refused(on, monkeypatch):
    monkeypatch.setenv("MAIL_AI_EMBED_MODEL", "text-embedding-3-large")
    monkeypatch.setattr(core.AI, "is_cloud", lambda m: True, raising=False)
    with pytest.raises(ApiError) as e:
        run(SI.embed(["x"]))
    assert e.value.code == "mail.ai_cloud_off"


def test_vectors_of_another_model_are_skipped(on, monkeypatch):
    run(SI.index_items("u1", box(), MAILS, embedder=fake_embed))
    monkeypatch.setenv("MAIL_AI_EMBED_MODEL", "other-local")
    assert run(SI.search("u1", box(), "dinner", embedder=fake_embed))["hits"] == []


def test_search_needs_opt_in(world, monkeypatch):
    monkeypatch.setenv("MAIL_AI_SEMANTIC", "1")
    with pytest.raises(ApiError) as e:
        run(SI.search("u1", box(), "dinner", embedder=fake_embed))
    assert e.value.code == "mail.semantic_off"


def test_no_mail_content_in_logs(on, caplog):
    caplog.set_level(logging.DEBUG)

    async def boom(texts):
        raise RuntimeError("Dinner on Friday Alice")

    run(SI.scan_new(type("B", (), {"user": "u1", "id": "work", "audience": {}})(), None, embedder=boom))
    run(SI.index_items("u1", box(), MAILS, embedder=fake_embed))
    assert "Dinner" not in caplog.text and "Alice" not in caplog.text and "invoice" not in caplog.text.lower()
