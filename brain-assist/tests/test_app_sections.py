# SPDX-License-Identifier: MPL-2.0
"""Sezioni dell'app (app_routes_brain): scope, inoltro e forma delle risposte."""
import base64
import json

import httpx
import pytest

from conftest import bearer
from assist import brain_app


@pytest.fixture(autouse=True)
def _reset_sections_cache(fake):
    brain_app.reset_cache()
    yield
    brain_app.reset_cache()


def _tok(fake, scope="erin+family", allowed=("erin", "family")):
    fake.add_token("sbmcp_e", scope, list(allowed))
    return bearer("sbmcp_e")


# ── Memorie ─────────────────────────────────────────────────────────────────
def _mem(fake, owner):
    fake.routes["GET mem0/v1/memories/m1"] = lambda r: httpx.Response(
        200, json={"id": "m1", "memory": "x", "user_id": owner, "metadata": {}})
    seen = []

    def act(r):
        seen.append(r)
        return httpx.Response(200, json={"status": "ok", "id": "m1"})
    fake.routes["PATCH mem0/v1/memories/m1"] = act
    fake.routes["DELETE mem0/v1/memories/m1"] = act
    return seen


def test_memory_delete_out_of_scope_is_404_and_not_forwarded(client, fake):
    h = _tok(fake)
    seen = _mem(fake, "cleo")
    r = client.delete("/v1/app/memories/m1", headers=h)
    assert r.status_code == 404
    assert seen == []


def test_memory_patch_in_scope_forwarded(client, fake):
    h = _tok(fake)
    seen = _mem(fake, "family")
    r = client.patch("/v1/app/memories/m1", headers=h, json={"text": " nuovo testo "})
    assert r.status_code == 200
    assert json.loads(seen[0].content) == {"memory": "nuovo testo"}


def test_memory_list_filters_type_and_tag_locally(client, fake):
    h = _tok(fake)
    got = []

    def lst(r):
        got.append(dict(r.url.params))
        return httpx.Response(200, json={"results": [
            {"id": "a", "memory": "fatto", "metadata": {"tags": ["casa"]}, "created_at": "2026-01-01"},
            {"id": "b", "memory": "diario", "metadata": {"type": "journal", "tags": ["casa"]}},
            {"id": "c", "memory": "altro", "metadata": {"tags": ["lavoro"]}, "created_at": "2026-02-01"},
        ]})
    fake.routes["GET mem0/v1/memories/"] = lst
    r = client.get("/v1/app/memory-list?tag=casa", headers=h)
    assert [m["id"] for m in r.json()["results"]] == ["a"]
    # il tipo NON va a eri-brain-api: lassu' scarterebbe le memorie senza `type`
    assert "type" not in got[0]
    r = client.get("/v1/app/memory-list", headers=h)
    assert [m["id"] for m in r.json()["results"]] == ["c", "a"]


def test_memory_facets_counts(client, fake):
    h = _tok(fake)
    fake.routes["GET mem0/v1/memories/"] = lambda r: httpx.Response(200, json={"results": [
        {"metadata": {"category": "finance", "tags": ["a", "b"]}},
        {"metadata": {"category": "finance", "tags": ["a"]}},
        {"metadata": {"type": "journal", "category": "x", "tags": ["z"]}}]})
    d = client.get("/v1/app/memory-facets", headers=h).json()
    assert d["categories"] == [{"name": "finance", "count": 2}]
    assert d["tags"][0] == {"name": "a", "count": 2}


# ── Diario vocale ───────────────────────────────────────────────────────────
def test_journal_audio_forwards_base64_and_user(client, fake):
    h = _tok(fake)
    seen = []

    def j(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json={"transcript": "ciao", "entry": {}})
    fake.routes["POST mem0/v1/journal/audio"] = j
    r = client.post("/v1/app/journal/audio", headers=h,
                    files={"audio": ("d.m4a", b"AUDIO", "audio/mp4")},
                    data={"date": "2026-10-06", "analyze": "false"})
    assert r.status_code == 200 and r.json()["transcript"] == "ciao"
    b = seen[0]
    assert base64.b64decode(b["audio_b64"]) == b"AUDIO"
    assert b["user_id"] == "erin" and b["date"] == "2026-10-06" and b["analyze"] is False


def test_journal_audio_out_of_scope(client, fake):
    h = _tok(fake)
    r = client.post("/v1/app/journal/audio", headers=h,
                    files={"audio": ("d.m4a", b"A", "audio/mp4")}, data={"user_id": "cleo"})
    assert r.status_code == 403
    assert not any(c.url.path == "/v1/journal/audio" for c in fake.calls)



# ── Dettatura ───────────────────────────────────────────────────────────────
def test_transcribe_dictation(client, fake):
    h = _tok(fake)
    fake.stt_text = "Scrivi una mail a Bianca"
    r = client.post("/v1/app/transcribe", headers=h,
                    files={"audio": ("d.wav", b"RIFF" + b"\0" * 100, "audio/wav")})
    assert r.status_code == 200 and r.json() == {"text": "Scrivi una mail a Bianca"}
    stt = [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"][-1]
    assert b'name="language"\r\n\r\nen' in stt.content


def test_transcribe_auto_language_and_errors(client, fake):
    h = _tok(fake)
    r = client.post("/v1/app/transcribe", headers=h,
                    files={"audio": ("d.wav", b"RIFF", "audio/wav")}, data={"lang": "auto"})
    assert r.status_code == 200
    stt = [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"][-1]
    assert b'name="language"' not in stt.content
    r = client.post("/v1/app/transcribe", headers=h, files={"audio": ("d.wav", b"", "audio/wav")})
    assert r.status_code == 422
    r = client.post("/v1/app/transcribe", files={"audio": ("d.wav", b"RIFF", "audio/wav")})
    assert r.status_code == 401


def test_stt_language_env_override(client, fake, monkeypatch):
    h = _tok(fake)
    def sent():
        r = client.post("/v1/app/transcribe", headers=h, files={"audio": ("d.wav", b"RIFF" + b"\0" * 100, "audio/wav")})
        assert r.status_code == 200
        return [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"][-1].content
    monkeypatch.setenv("STT_LANGUAGE", "auto")
    assert b'name="language"' not in sent()              # no hint: Whisper detects, French words stay French
    monkeypatch.setenv("STT_LANGUAGE", "fr")
    assert b'name="language"\r\n\r\nfr' in sent()      # a pinned language wins over the caller's
    monkeypatch.setenv("STT_LANGUAGE", "")
    assert b'name="language"' in sent()                  # unset: the caller's hint as before


# ── Documenti ───────────────────────────────────────────────────────────────
def test_files_search_whole_scope_dedup_and_links(client, fake, monkeypatch):
    monkeypatch.setenv("PUBLIC_PAPERLESS_URL", "https://paper.example/")
    h = _tok(fake)
    seen = []

    def s(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json={"results": [
            {"doc_id": "paperless:41", "title": "Contratto", "source": "paperless",
             "user_id": "erin", "score": 0.9, "text": "a" * 900},
            {"doc_id": "paperless:41", "title": "Contratto", "source": "paperless",
             "user_id": "erin", "score": 0.8, "text": "b"},
            {"doc_id": "/remote.php/dav/files/admin/Docs/Mutuo%20casa.pdf", "title": "Mutuo%20casa.pdf",
             "source": "nextcloud", "user_id": "family", "score": 0.7, "text": "c"}]})
    fake.routes["POST rag/v1/search"] = s
    d = client.get("/v1/app/files/search?q=mutuo", headers=h).json()
    assert seen[0]["user_ids"] == ["erin", "family"]
    assert len(d["results"]) == 2
    assert d["results"][0]["link"] == "https://paper.example/documents/41/details"
    assert len(d["results"][0]["snippet"]) == 400
    assert d["results"][1]["title"] == "Mutuo casa.pdf"
    assert d["results"][1]["link"] is None          # PUBLIC_NEXTCLOUD_URL assente


def test_source_link_nextcloud_and_siyuan(monkeypatch):
    monkeypatch.setenv("PUBLIC_NEXTCLOUD_URL", "https://cloud.example")
    link = brain_app.source_link("nextcloud", "/remote.php/dav/files/admin/A%20B/c.pdf")
    assert link == "https://cloud.example/index.php/apps/files/?dir=/A%20B&scrollto=c.pdf"
    assert brain_app.source_link("siyuan", "20260817054328-kmsgxvp") == "siyuan://blocks/20260817054328-kmsgxvp"
    assert brain_app.source_link("siyuan", "../etc") is None


def test_file_doc_joins_chunks(client, fake):
    h = _tok(fake)
    fake.routes["GET rag/v1/document"] = lambda r: httpx.Response(200, json={
        "doc_id": "paperless:1", "title": "T", "source": "paperless",
        "chunks": [{"index": 0, "text": "uno"}, {"index": 1, "text": "due"}]})
    d = client.get("/v1/app/files/doc?doc_id=paperless:1", headers=h).json()
    assert d["text"] == "uno\n\ndue" and d["chunks"] == 2 and d["truncated"] is False


# ── Foto (Immich: le chiavi restano sul server) ─────────────────────────────
def _immich(fake):
    fake.routes["GET mem0/v1/internal/connections/immich"] = lambda r: httpx.Response(
        200, json={"users": {"erin": {"url": "http://immich:2283", "token": "IMMKEY"}}})
    calls = []

    def thumb(r):
        calls.append(r)
        return httpx.Response(200, content=b"\xff\xd8JPEG", headers={"content-type": "image/jpeg"})
    fake.routes["GET immich/api/assets/0f0e5c3e-1111-2222-3333-444455556666/thumbnail"] = thumb
    fake.routes["POST immich/api/search/metadata"] = lambda r: (calls.append(r) or httpx.Response(
        200, json={"assets": {"items": [
            {"id": "b", "type": "VIDEO", "localDateTime": "2026-10-05T18:00:00",
             "exifInfo": {"city": "Paris"}, "people": [{"name": "Cleo"}]},
            {"id": "a", "type": "IMAGE", "localDateTime": "2026-10-05T09:00:00", "exifInfo": {}}]}}))
    return calls


def test_photo_thumb_proxied_with_server_key(client, fake):
    h = _tok(fake)
    calls = _immich(fake)
    r = client.get("/v1/app/photos/thumb/0f0e5c3e-1111-2222-3333-444455556666", headers=h)
    assert r.status_code == 200 and r.content == b"\xff\xd8JPEG"
    assert r.headers["cache-control"].startswith("private")
    assert calls[0].headers["x-api-key"] == "IMMKEY"
    assert "IMMKEY" not in r.text


def test_photo_thumb_rejects_bad_id_and_unconfigured_user(client, fake):
    h = _tok(fake)
    _immich(fake)
    assert client.get("/v1/app/photos/thumb/..%2F..%2Fadmin", headers=h).status_code in (404, 422)
    r = client.get("/v1/app/photos/thumb/0f0e5c3e-1111-2222-3333-444455556666?user_id=family", headers=h)
    # V2-C3: a shared group has no personal Immich; live routes are own-user only
    assert r.status_code == 403 and r.json()["error"]["code"] == "scope.own_service"


def test_photos_of_day_sorted_with_local_day_bounds(client, fake):
    h = _tok(fake)
    calls = _immich(fake)
    d = client.get("/v1/app/photos/day/2026-10-05", headers=h).json()
    assert [p["id"] for p in d["photos"]] == ["a", "b"]
    assert d["photos"][1]["people"] == ["Cleo"] and d["photos"][1]["type"] == "video"
    body = json.loads(calls[0].content)
    # Europe/Paris in ottobre = UTC+2: il giorno locale inizia alle 22:00 UTC del giorno prima
    assert body["takenAfter"] == "2026-10-04T22:00:00.000Z"


# ── Grafo ───────────────────────────────────────────────────────────────────
SNAP = {"generated_at": "2026-10-06T02:00:00", "nodes": [
    {"id": "Cleo Esempio", "type": "Person", "count": 277, "user_id": "erin"},
    {"id": "Erin", "type": "Person", "count": 4000, "user_id": "erin"},
    {"id": "Casa", "type": "Place", "count": 5, "user_id": "family"},
    {"id": "Segreto", "type": "Topic", "count": 9, "user_id": "cleo"},
    {"id": "Manuale", "type": "Document", "count": 3, "user_id": "family", "doc_id": "d1"}],
    "links": [
        {"source": "Erin", "target": "Cleo Esempio", "label": "friend of", "weight": 64},
        {"source": "Cleo Esempio", "target": "Casa", "label": "lives in", "weight": 3},
        {"source": "Cleo Esempio", "target": "Segreto", "label": "x", "weight": 99},
        {"source": "Cleo Esempio", "target": "Manuale", "label": "mentioned in", "weight": 1}]}


def test_graph_search_and_entity_respect_scope(client, fake):
    h = _tok(fake)
    fake.routes["GET mem0/v1/graph/snapshot"] = lambda r: httpx.Response(200, json=SNAP)
    d = client.get("/v1/app/graph/search?q=cle", headers=h).json()
    assert [x["name"] for x in d["results"]] == ["Cleo Esempio"]
    e = client.get("/v1/app/graph/entity?name=cleo", headers=h).json()
    assert e["entity"]["name"] == "Cleo Esempio"
    assert [x["name"] for x in e["related"]] == ["Erin", "Casa"]     # "Segreto" e' di cleo
    assert e["related"][0]["outgoing"] is False
    assert [x["doc_id"] for x in e["documents"]] == ["d1"]
    assert client.get("/v1/app/graph/entity?name=Segreto", headers=h).status_code == 404
    # una sola lettura dello snapshot: il resto dalla cache
    assert sum(1 for c in fake.calls if c.url.path == "/v1/graph/snapshot") == 1


# ── Contatti, sistema ───────────────────────────────────────────────────────
def test_contact_note_forwards_scoped_user(client, fake):
    h = _tok(fake)
    seen = []
    fake.routes["POST mem0/v1/crm/notes"] = lambda r: (seen.append(json.loads(r.content))
                                                       or httpx.Response(200, json={"id": 5}))
    assert client.post("/v1/app/contacts/12/notes", headers=h, json={"body": "ciao"}).status_code == 200
    assert seen == [{"contact_id": 12, "body": "ciao", "user_id": "erin"}]
    assert client.post("/v1/app/contacts/12/notes", headers=h,
                       json={"body": "x", "user_id": "cleo"}).status_code == 403


def test_system_hides_other_users_counts(client, fake):
    h = _tok(fake)
    fake.routes["GET mem0/v1/health/services"] = lambda r: httpx.Response(
        200, json={"services": [{"name": "monica", "ok": True}], "ok_count": 1, "total": 1})
    fake.routes["GET mem0/v1/ingest/overview"] = lambda r: httpx.Response(200, json={
        "sources": [{"key": "paperless", "label": "Paperless", "kind": "doc", "status": "complete",
                     "configured": True, "by_user": {"erin": {"docs": 3, "chunks": 9},
                                                     "cleo": {"docs": 100, "chunks": 900}}},
                    {"key": "llm", "kind": "ai"}],
        "memories_by_user": {"erin": {"total": 1}, "cleo": {"total": 2}}})
    d = client.get("/v1/app/system", headers=h).json()
    src = d["ingest"]["sources"]
    assert [s["key"] for s in src] == ["paperless"] and src[0]["docs"] == 3
    assert "cleo" not in d["ingest"]["memories_by_user"]
    assert d["services"]["ok_count"] == 1


def test_system_survives_ingest_failure(client, fake):
    h = _tok(fake)
    fake.routes["GET mem0/v1/health/services"] = lambda r: httpx.Response(200, json={"services": []})
    fake.routes["GET mem0/v1/ingest/overview"] = lambda r: httpx.Response(500)
    d = client.get("/v1/app/system", headers=h).json()
    assert "error" in d["ingest"] and d["services"] == {"services": []}


def test_memory_search_limit_capped_for_mem0(client, fake):
    """eri-brain-api accetta limit <= 100: con il sovra-campionamento (x3) si
    rischiava un 422 a monte (visto sull'emulatore cercando "crossfit")."""
    h = _tok(fake)
    seen = []
    fake.routes["POST mem0/v1/memories/search/"] = lambda r: (seen.append(json.loads(r.content))
                                                              or httpx.Response(200, json={"results": []}))
    assert client.get("/v1/app/memory-list?q=crossfit&limit=60", headers=h).status_code == 200
    assert seen[0]["limit"] == 100


def test_source_link_native_wiki(monkeypatch):
    from assist import brain_app
    monkeypatch.setenv("WEB_PUBLIC_URL", "https://eri.example.org")
    pid = "01JABCDEFGHJKMNPQRSTVWXYZ0"
    assert brain_app.source_link("wiki", pid) == f"https://eri.example.org/#wp/{pid}"
    assert brain_app.source_link("wiki", "not-an-id") is None
    monkeypatch.delenv("WEB_PUBLIC_URL")
    assert brain_app.source_link("wiki", pid) is None
