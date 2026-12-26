# SPDX-License-Identifier: MPL-2.0
"""Diary audio facts wait in «Da rivedere»: spoken audio can hold other voices (SPEC §166)."""
from __future__ import annotations

from brain_api import journal
from brain_api import provenance as prov


class _Mem:
    def __init__(self):
        self.added = []

    def add(self, messages, user_id=None, metadata=None, infer=True):
        self.added.append({"messages": messages, "user_id": user_id, "metadata": metadata, "infer": infer})
        return {"results": [{"id": "m1"}]}


def test_diary_facts_are_not_said_by_the_person(monkeypatch):
    mem = _Mem()
    monkeypatch.setattr(journal, "memory", mem)
    n = journal.store_diary_facts("alice", "2026-12-01", "e1", ["Nova likes green tea", "  ", "Luna visits on Friday"])
    assert n == 2 and len(mem.added) == 2
    for a in mem.added:
        assert a["infer"] is False and a["metadata"]["source"] == "audio-diary"
        p = prov.of({"memory": a["messages"][0]["content"], "metadata": a["metadata"]})
        assert p["kind"] == "conversation" and p.get("said_by") is None
        assert p["needs_review"] is True and p["inferred"] is False
