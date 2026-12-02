# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §190.4: `sensibile` fact notes never leave /v1/crm by default."""
import asyncio
import types

import pytest
from brain_core import crm_facts as cf
from mem0api import crm

SENS = cf.format_note("aaaaaaaaaaaa", "Mi ha detto il 2026-11-04 che x", ["salute"], "whatsapp-1:1", "2026-11-04")
PLAIN_FACT = cf.format_note("bbbbbbbbbbbb", "Mi ha detto il 2026-11-04 che y", [], "whatsapp-1:1", "2026-11-04")
NOTES = [{"id": 1, "body": SENS, "created_at": "2026-11-04"}, {"id": 2, "body": PLAIN_FACT, "created_at": "2026-11-03"},
         {"id": 3, "body": "ordinaria", "created_at": "2026-11-02"}]


def test_default_hides_sensitive():
    assert [n["id"] for n in crm.shape_notes(NOTES, False)] == [2, 3]
    assert [n["id"] for n in crm.shape_notes(NOTES, True)] == [1, 2, 3]
    assert crm.shape_notes(NOTES, True)[0]["fact"]["tags"] == ["sensibile", "salute"]


def test_sensitive_ok_only_owner_no_space_explicit(monkeypatch):
    monkeypatch.setattr(crm, "MONICA_OWNER", "alice")
    personal = types.SimpleNamespace(space=None)
    work = types.SimpleNamespace(space=object())
    assert crm.sensitive_ok(personal, "alice", True)
    assert not crm.sensitive_ok(personal, "alice", False)       # not asked
    assert not crm.sensitive_ok(personal, "bob", True)          # another user's CRM
    assert not crm.sensitive_ok(work, "alice", True)            # work space


class _Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http")


class _Client:
    notes_fail = False
    puts = []

    def __init__(self, *a, **k): ...
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False

    async def get(self, url, headers=None):
        if url.endswith("/notes?limit=100&page=1"):
            if _Client.notes_fail:
                raise RuntimeError("boom")
            return _Resp({"data": NOTES, "meta": {"last_page": 1}})
        if "/api/notes/" in url:
            return _Resp({"data": {"id": 1, "body": SENS, "contact": {"id": 9}}})
        if url.endswith("limit=100&page=1"):
            return _Resp({"data": [], "meta": {"last_page": 1}})
        return _Resp({"data": {"id": 9}})

    async def put(self, url, json=None, headers=None):
        _Client.puts.append(json)
        return _Resp({"data": {"id": 1}})


@pytest.fixture
def fake_monica(monkeypatch):
    monkeypatch.setattr(crm.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(crm, "_crm_ready", lambda u="": None)
    monkeypatch.setattr(crm, "MONICA_OWNER", "alice")
    monkeypatch.setattr(crm, "_guard_scope", lambda act, u: (u or "").strip().lower())
    _Client.notes_fail, _Client.puts = False, []


def test_endpoint_default_strips_and_flags_read_failure(fake_monica):
    act = types.SimpleNamespace(space=None)
    d = asyncio.run(crm.crm_get_contact(9, user_id="alice", include_sensitive=False, act=act))
    assert [n["id"] for n in d["notes"]] == [2, 3] and d["notes_error"] is False
    d = asyncio.run(crm.crm_get_contact(9, user_id="alice", include_sensitive=True, act=act))
    assert [n["id"] for n in d["notes"]] == [1, 2, 3]
    _Client.notes_fail = True
    d = asyncio.run(crm.crm_get_contact(9, user_id="alice", include_sensitive=True, act=act))
    assert d["notes"] == [] and d["notes_error"] is True


class _Act:
    space = None

    def ensure_scope(self, u): ...


def test_patch_rerenders_header_and_marks_manual(fake_monica):
    d = asyncio.run(crm.crm_patch_note(1, crm.CrmNotePatch(text="corretto", user_id="alice"), act=_Act()))
    p = cf.parse_note(d["body"])
    assert p["fid"] == "aaaaaaaaaaaa" and p["manual"] and p["text"] == "corretto"
    assert "sensibile" in p["tags"] and _Client.puts[0]["contact_id"] == 9


def test_patch_sensitive_refused_outside_owner(fake_monica):
    with pytest.raises(Exception) as e:
        asyncio.run(crm.crm_patch_note(1, crm.CrmNotePatch(text="x", user_id="bob"), act=_Act()))
    assert getattr(e.value, "status_code", 0) == 403
