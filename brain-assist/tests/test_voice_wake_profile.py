# SPDX-License-Identifier: MPL-2.0
"""/v1/me/voice-profile and /v1/me/wake-word (docs/dev/voice-profile.md). Invented names, fake audio bytes."""
from __future__ import annotations

import base64
import json
import sqlite3

import pytest

from conftest import bearer
from assist import erase
from assist.voice import profile as sp

KEY = "0" * 64


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("VOICE_PROFILE_STORE", str(tmp_path / "voice-profile.sqlite"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ERI_RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    return tmp_path


def _h(fake, uid="erin", tok="sbmcp_v"):
    fake.add_token(tok, uid, [uid, "family"], name=f"app-{uid}")
    return bearer(tok)


def _sample(i="s1", blob=b"RIFFfake-audio-bytes" * 20, ct="audio/wav", ms=1200):
    return {"id": i, "contentType": ct, "durationMs": ms, "createdAt": 5, "data": base64.b64encode(blob).decode()}


def _wake(name="Nova", samples=None, **kw):
    return {"name": name, "consentAt": 99, "samples": samples if samples is not None else [_sample()], **kw}


def _speaker(t=100, v=0.5):
    return {"modelId": "m", "consentAt": 1, "dim": 4,
            "centroids": [{"lang": "it", "condition": "normal", "vector": [v] * 4, "addedAt": t}]}


def test_requires_auth(client):
    for m, u in (("get", "/v1/me/voice-profile"), ("put", "/v1/me/voice-profile"), ("delete", "/v1/me/voice-profile"),
                 ("get", "/v1/me/wake-word")):
        assert getattr(client, m)(u).status_code in (401, 422)


def test_empty_is_404_with_version_header(client, fake):
    r = client.get("/v1/me/voice-profile", headers=_h(fake))
    assert r.status_code == 404 and r.json()["error"]["code"] == "voice_profile.none"
    assert r.headers["x-voice-profile-version"] == "0"


def test_roundtrip_etag_versions_and_encrypted_at_rest(client, fake, _store):
    h = _h(fake)
    r = client.put("/v1/me/voice-profile", json={"wakeWord": _wake(tuning={"boost": 2.5, "threshold": 0.1})}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1 and r.headers["etag"] == '"v1"'
    g = client.get("/v1/me/voice-profile", headers=h)
    assert g.json()["wakeWord"]["samples"][0]["id"] == "s1" and g.json()["speaker"] is None
    raw = sqlite3.connect(str(_store / "voice-profile.sqlite")).execute("SELECT enc FROM wake_enrolment").fetchone()[0]
    assert raw.startswith("eri.v2.") and "Nova" not in raw and "RIFF" not in raw
    # both halves, one counter
    r2 = client.put("/v1/me/voice-profile", json={"speaker": _speaker()}, headers={**h, "If-Match": "*"})
    assert r2.json()["version"] == 2 and r2.json()["wakeWord"]["name"] == "Nova" and r2.json()["speaker"]
    # the legacy route moves the same counter
    client.put("/v1/app/voice-profile", json={"profile": _speaker(200, 0.9)}, headers=h)
    assert client.get("/v1/me/voice-profile", headers=h).headers["etag"] == '"v3"'


def test_devices_fetch_only_when_changed(client, fake):
    h = _h(fake)
    client.put("/v1/me/voice-profile", json={"wakeWord": _wake()}, headers=h)
    assert client.get("/v1/me/voice-profile", headers={**h, "If-None-Match": '"v1"'}).status_code == 304
    assert client.get("/v1/me/voice-profile?since=1", headers=h).status_code == 304
    assert client.get("/v1/me/voice-profile?since=0", headers=h).status_code == 200
    client.put("/v1/me/voice-profile", json={"wakeWord": _wake(name="Luna")}, headers={**h, "If-Match": "*"})
    g = client.get("/v1/me/voice-profile", headers={**h, "If-None-Match": '"v1"'})
    assert g.status_code == 200 and g.json()["version"] == 2


def test_if_match_conflict(client, fake):
    h = _h(fake)
    client.put("/v1/me/voice-profile", json={"wakeWord": _wake()}, headers=h)
    r = client.put("/v1/me/voice-profile", json={"wakeWord": _wake("Luna")}, headers={**h, "If-Match": '"v0"'})
    assert r.status_code == 412 and r.json()["error"]["code"] == "voice_profile.version"
    ok = client.put("/v1/me/voice-profile", json={"wakeWord": _wake("Luna")}, headers={**h, "If-Match": '"v1"'})
    assert ok.status_code == 200


def test_delete_is_final_idempotent_and_tells_other_devices(client, fake, _store):
    h = _h(fake)
    client.put("/v1/me/voice-profile", json={"speaker": _speaker(), "wakeWord": _wake()}, headers=h)
    d = client.delete("/v1/me/voice-profile", headers=h).json()
    assert d == {"deleted": True, "version": 2}
    g = client.get("/v1/me/voice-profile", headers=h)
    assert g.status_code == 404 and g.headers["x-voice-profile-version"] == "2"
    assert client.delete("/v1/me/voice-profile", headers=h).json() == {"deleted": False, "version": 2}
    assert b"RIFF" not in (_store / "voice-profile.sqlite").read_bytes()


def test_wake_word_null_removes_only_that_half(client, fake):
    h = _h(fake)
    client.put("/v1/me/voice-profile", json={"speaker": _speaker(), "wakeWord": _wake()}, headers=h)
    r = client.put("/v1/me/voice-profile", json={"wakeWord": None}, headers={**h, "If-Match": "*"}).json()
    assert r["wakeWord"] is None and r["speaker"] is not None


def test_per_user_isolation(client, fake):
    a, b = _h(fake, "erin", "sbmcp_a"), _h(fake, "casey", "sbmcp_b")
    client.put("/v1/me/voice-profile", json={"wakeWord": _wake()}, headers=a)
    assert client.get("/v1/me/voice-profile", headers=b).status_code == 404
    client.delete("/v1/me/voice-profile", headers=b)
    assert client.get("/v1/me/voice-profile", headers=a).status_code == 200


@pytest.mark.parametrize("patch,code,status", [
    ({"consentAt": 0}, "voice_profile.consent", 422),
    ({"name": "<b>x</b>"}, "voice_profile.name", 422),
    ({"samples": [_sample(ct="text/html")]}, "voice_profile.content_type", 422),
    ({"samples": [_sample(ms=50)]}, "voice_profile.samples", 422),
    ({"samples": [_sample(blob=b"x" * (192 * 1024 + 1))]}, "voice_profile.samples", 422),
    ({"samples": [_sample("a"), _sample("a")]}, "voice_profile.samples", 422),
    ({"samples": [{**_sample(), "data": "***not base64***"}]}, "voice_profile.samples", 422),
    ({"tuning": {"boost": 99, "threshold": 0.1}}, "voice_profile.tuning", 422),
    ({"extraLines": ["x\n@EVIL"]}, "voice_profile.lines", 422),
])
def test_caps_and_stable_codes(client, fake, patch, code, status):
    w = {**_wake(), **patch}
    r = client.put("/v1/me/voice-profile", json={"wakeWord": w}, headers=_h(fake))
    assert r.status_code == status and r.json()["error"]["code"] == code, r.text


def test_total_samples_cap_and_count_cap_and_body_cap(client, fake):
    h = _h(fake)
    big = [_sample(f"s{i}", blob=b"x" * (180 * 1024)) for i in range(6)]
    assert client.put("/v1/me/voice-profile", json={"wakeWord": _wake(samples=big)}, headers=h).status_code == 422
    nine = [_sample(f"s{i}") for i in range(9)]
    assert client.put("/v1/me/voice-profile", json={"wakeWord": _wake(samples=nine)}, headers=h).status_code == 422
    r = client.put("/v1/me/voice-profile", content=b"{" + b" " * (2 * 1024 * 1024) + b"}", headers=h)
    assert r.status_code == 413 and r.json()["error"]["code"] == "voice_profile.too_large"


def test_invalid_body_error_never_echoes_biometric_values(client, fake):
    r = client.put("/v1/me/voice-profile", json={"wakeWord": {"name": "Nova", "consentAt": "SECRETVALUE"}}, headers=_h(fake))
    assert r.status_code == 422 and "SECRETVALUE" not in r.text


def test_a_work_space_principal_is_refused(client, fake):
    from assist import voice
    from assist.auth import Principal
    from assist.errors import ApiError
    from assist.voice import wake_profile
    p = Principal(user_id="space-x", scopes=("space-x",), token_name="t", declared_scope="space-x", space=object())
    with pytest.raises(ApiError) as e:
        wake_profile._owner(p)
    assert e.value.status_code == 403 and e.value.code == "voice_profile.personal_only"
    assert voice.me_voice_router is wake_profile.router


# ── the wake word ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_wake_word_for_the_default_name_keeps_the_builtin(client, fake, monkeypatch):
    monkeypatch.setenv("ASSISTANT_NAME", "ERI")
    r = client.get("/v1/me/wake-word", headers=_h(fake))
    assert r.status_code == 200
    j = r.json()
    assert j["source"] == "default" and j["keywords"] is None and j["label"] == "Hey ERI" and j["enrolled"] is False


def test_wake_word_from_the_instance_name_then_enrolment(client, fake, monkeypatch):
    from assist import config
    monkeypatch.setenv("ASSISTANT_NAME", "Nova")
    config.reset()
    h = _h(fake)
    j = client.get("/v1/me/wake-word", headers=h).json()
    assert j["source"] == "custom" and j["label"] == "Hey Nova" and j["enrolled"] is False
    assert j["keywords"].split("\n")[0] == "▁HE Y ▁NO V A :2.5 #0.10 @NOVA"
    assert j["fallback"]["label"] == "Hey ERI" and len(j["pack"]["bpeSha256"]) == 64
    client.put("/v1/me/voice-profile", json={"wakeWord": _wake("Nova", tuning={"boost": 3.5, "threshold": 0.07},
                                                              extraLines=["▁HE Y ▁NO V E"])}, headers=h)
    k = client.get("/v1/me/wake-word", headers=h).json()
    assert k["enrolled"] is True and ":3.5 #0.07 @NOVA" in k["keywords"] and "▁NO V E" in k["keywords"]
    assert k["profileVersion"] == 1
    # an enrolment made for another name does not apply to the current one
    client.put("/v1/me/voice-profile", json={"wakeWord": _wake("Luna")}, headers={**h, "If-Match": "*"})
    assert client.get("/v1/me/wake-word", headers=h).json()["enrolled"] is False


def test_wake_word_preview_etag_and_bad_names(client, fake):
    h = _h(fake)
    r = client.get("/v1/me/wake-word", params={"name": "Aurora"}, headers=h)
    assert r.status_code == 200 and r.json()["label"] == "Hey Aurora"
    assert client.get("/v1/me/wake-word", params={"name": "Aurora"}, headers={**h, "If-None-Match": r.headers["etag"]}).status_code == 304
    assert client.get("/v1/me/wake-word", params={"name": "<script>"}, headers=h).json()["error"]["code"] == "wake_word.name"
    assert client.get("/v1/me/wake-word", params={"name": "R2D2"}, headers=h).json()["error"]["code"] == "wake_word.unspellable"


# ── privacy: erase, export, index ────────────────────────────────────────────────────────────────────────────────────

def _fill(client, fake, uid, tok):
    h = _h(fake, uid, tok)
    client.put("/v1/me/voice-profile", json={"speaker": _speaker(), "wakeWord": _wake()}, headers=h)


def test_erase_removes_every_voice_row_of_the_person_only(client, fake, _store):
    _fill(client, fake, "erin", "sbmcp_a")
    _fill(client, fake, "casey", "sbmcp_b")
    out = erase.erase(["erin"], dry_run=False)
    assert out["stores"]["voice-profile.sqlite"] == {"voice_profile": 1, "wake_enrolment": 1}
    c = sqlite3.connect(str(_store / "voice-profile.sqlite"))
    for t in ("voice_profile", "wake_enrolment"):
        assert c.execute(f"SELECT user_id FROM {t}").fetchall() == [("casey",)]
    # the version counter is NOT reset: it only moved forward, so the person's other devices learn it was deleted
    assert sp.version("erin") == 2 and sp.version("casey") == 1
    r = client.get("/v1/me/voice-profile", headers=_h(fake, "erin", "sbmcp_a"))
    assert r.status_code == 404 and r.headers["X-Voice-Profile-Version"] == "2"


def test_export_leaves_voice_out_unless_asked(client, fake):
    _fill(client, fake, "erin", "sbmcp_a")
    assert "voice-profile.sqlite" not in erase.export(["erin"])
    got = erase.export(["erin"], include_voice=True)["voice-profile.sqlite"]
    assert set(got) == {"voice_profile", "wake_enrolment", "voice_meta"}
    assert "RIFF" not in json.dumps(got) and "Nova" not in json.dumps(got)  # still the sealed blobs, nothing readable


def test_voice_profile_is_not_reachable_from_brain_or_search_code():
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1] / "assist"
    pat = re.compile(r"wake_profile|wake_enrolment|voice_meta|voice\.profile|voice_profile")
    allowed = {"voice/profile.py", "voice/wake_profile.py", "voice/__init__.py", "erase.py", "main.py"}
    hits = [str(p.relative_to(root)) for p in root.rglob("*.py")
            if p.relative_to(root).as_posix() not in allowed and pat.search(p.read_text(encoding="utf-8"))]
    assert hits == [], hits


def test_a_rename_marks_the_enrolment_stale_without_moving_the_version(client, fake, monkeypatch):
    from assist import config
    monkeypatch.setenv("ASSISTANT_NAME", "Nova")
    config.reset()
    h = _h(fake)
    d = client.put("/v1/me/voice-profile", json={"wakeWord": _wake("Nova")}, headers={**h, "If-Match": "*"}).json()
    assert d["wakeName"] == {"current": "Nova", "enrolled": "Nova", "stale": False}
    monkeypatch.setenv("ASSISTANT_NAME", "Luna")
    config.reset()
    g = client.get("/v1/me/voice-profile", headers=h)
    assert g.json()["wakeName"] == {"current": "Luna", "enrolled": "Nova", "stale": True}
    assert g.json()["version"] == d["version"]


# ── hardening: device-only downloads, consent, If-Match, body size ───────────

def _other_token(fake, uid="erin", tok="sbmcp_cli", name="cli-erin"):
    fake.add_token(tok, uid, [uid, "family"], name=name)
    return bearer(tok)


@pytest.mark.parametrize("name", ["cli-erin", "agent-erin", "web:erin"])
def test_a_non_device_token_cannot_download_or_write_the_voice_profile(client, fake, name):
    app = _h(fake)
    client.put("/v1/me/voice-profile", json={"speaker": _speaker(), "wakeWord": _wake()}, headers=app)
    other = _other_token(fake, name=name)
    for url in ("/v1/me/voice-profile", "/v1/app/voice-profile"):
        r = client.get(url, headers=other)
        assert r.status_code == 403 and r.json()["error"]["code"] == "voice_profile.device_only", url
    r = client.put("/v1/me/voice-profile", json={"wakeWord": _wake()}, headers={**other, "If-Match": "*"})
    assert r.status_code == 403
    assert client.get("/v1/me/voice-profile", headers=app).status_code == 200      # the app still can


def test_speaker_consent_is_required_on_write(client, fake):
    h = _h(fake)
    bad = _speaker()
    bad["consentAt"] = 0
    for url, body in (("/v1/me/voice-profile", {"speaker": bad}), ("/v1/app/voice-profile", {"profile": bad})):
        r = client.put(url, json=body, headers=h)
        assert r.status_code == 422 and r.json()["error"]["code"] == "voice_profile.consent", url


def test_a_write_over_an_existing_profile_must_send_if_match(client, fake):
    h = _h(fake)
    assert client.put("/v1/me/voice-profile", json={"speaker": _speaker()}, headers=h).status_code == 200   # first write: nothing to match
    r = client.put("/v1/me/voice-profile", json={"wakeWord": _wake()}, headers=h)
    assert r.status_code == 428 and r.json()["error"]["code"] == "voice_profile.if_match_required"
    ver = client.get("/v1/me/voice-profile", headers=h).headers["ETag"]
    assert client.put("/v1/me/voice-profile", json={"wakeWord": _wake()}, headers={**h, "If-Match": ver}).status_code == 200
    stale = client.put("/v1/me/voice-profile", json={"wakeWord": _wake()}, headers={**h, "If-Match": ver})
    assert stale.status_code == 412                       # the version moved on with the write above


def test_app_profile_put_honours_if_match_when_sent(client, fake):
    h = _h(fake)
    client.put("/v1/app/voice-profile", json={"profile": _speaker()}, headers=h)
    r = client.put("/v1/app/voice-profile", json={"profile": _speaker()}, headers={**h, "If-Match": '"v99"'})
    assert r.status_code == 412


def test_oversized_declared_body_is_refused_before_reading(client, fake):
    h = _h(fake)
    r = client.put("/v1/me/voice-profile", content=b"x" * (2 * 1024 * 1024 + 10), headers=h)
    assert r.status_code == 413 and r.json()["error"]["code"] == "voice_profile.too_large"
