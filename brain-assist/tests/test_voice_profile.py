# SPDX-License-Identifier: MPL-2.0
"""SPEC §850.6: one encrypted voice profile per person, shared by their devices."""
from __future__ import annotations

import sqlite3

import pytest

from conftest import bearer
from assist.voice import profile as vp

KEY = "0" * 64


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("VOICE_PROFILE_STORE", str(tmp_path / "voice-profile.sqlite"))
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    return tmp_path


def _c(lang, cond, t, v=1.0, n=4):
    return {"lang": lang, "condition": cond, "vector": [v] * n, "addedAt": t}


def _p(cs, model="wespeaker_en_voxceleb_CAM++", consent=10):
    return {"profile": {"modelId": model, "consentAt": consent, "dim": 4, "centroids": cs}}


def _h(fake, uid="erin", tok="sbmcp_v"):
    fake.add_token(tok, uid, [uid, "family"], name=f"app-{uid}")
    return bearer(tok)


def test_requires_auth(client):
    for m in ("get", "put", "delete"):
        r = getattr(client, m)("/v1/app/voice-profile")
        assert r.status_code in (401, 422)


def test_no_profile_is_404(client, fake):
    assert client.get("/v1/app/voice-profile", headers=_h(fake)).status_code == 404


def test_put_get_roundtrip_and_encrypted_at_rest(client, fake, _store):
    h = _h(fake)
    r = client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 100, 0.123456)]), headers=h)
    assert r.status_code == 200, r.text
    g = client.get("/v1/app/voice-profile", headers=h).json()
    assert g["profile"]["centroids"][0]["vector"] == [0.123456] * 4
    assert g["profile"]["modelId"] == "wespeaker_en_voxceleb_CAM++"
    raw = sqlite3.connect(str(_store / "voice-profile.sqlite")).execute("SELECT enc FROM voice_profile").fetchone()[0]
    assert raw.startswith("eri.v2.") and "0.123456" not in raw and "wespeaker" not in raw


def test_profile_is_per_user_and_never_crosses(client, fake):
    a, b = _h(fake, "erin", "sbmcp_a"), _h(fake, "casey", "sbmcp_b")
    client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 100)]), headers=a)
    assert client.get("/v1/app/voice-profile", headers=b).status_code == 404
    client.put("/v1/app/voice-profile", json=_p([_c("en", "loud", 50, 2.0)]), headers=b)
    assert [c["lang"] for c in client.get("/v1/app/voice-profile", headers=a).json()["profile"]["centroids"]] == ["it"]
    assert client.delete("/v1/app/voice-profile", headers=b).json() == {"deleted": True}
    assert client.get("/v1/app/voice-profile", headers=a).status_code == 200


def test_a_row_copied_to_another_user_does_not_open(client, fake, _store):
    h = _h(fake)
    client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 100)]), headers=h)
    db = sqlite3.connect(str(_store / "voice-profile.sqlite"))
    db.execute("UPDATE voice_profile SET user_id='mallory'")
    db.commit()
    with pytest.raises(Exception):
        vp.load("mallory")


def test_delete_removes_everything(client, fake, _store):
    h = _h(fake)
    client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 100)]), headers=h)
    assert client.delete("/v1/app/voice-profile", headers=h).json() == {"deleted": True}
    assert client.get("/v1/app/voice-profile", headers=h).status_code == 404
    assert client.delete("/v1/app/voice-profile", headers=h).json() == {"deleted": False}
    n = sqlite3.connect(str(_store / "voice-profile.sqlite")).execute("SELECT COUNT(*) FROM voice_profile").fetchone()[0]
    assert n == 0


def test_without_a_key_nothing_is_stored(client, fake, monkeypatch):
    monkeypatch.delenv("MCP_SECRET_KEY", raising=False)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    r = client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 100)]), headers=_h(fake))
    assert r.status_code == 503


def test_merge_by_language_latest_wins(client, fake):
    h = _h(fake)
    client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 100, 1.0), _c("it", "loud", 110, 1.0)]), headers=h)
    # a second device enrolls French and re-records Italian later: French is added, Italian replaced whole
    r = client.put("/v1/app/voice-profile", json=_p([_c("fr", "normal", 200, 3.0), _c("it", "normal", 300, 2.0)]),
                   headers=h).json()["profile"]["centroids"]
    got = {(c["lang"], c["condition"]): c for c in r}
    assert set(got) == {("fr", "normal"), ("it", "normal")}
    assert got[("it", "normal")]["vector"] == [2.0] * 4
    # a stale device pushing older Italian does not overwrite the newer one
    r = client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 50, 9.0)]), headers=h).json()["profile"]["centroids"]
    assert {c["vector"][0] for c in r if c["lang"] == "it"} == {2.0}


def test_replace_removes_a_language_everywhere(client, fake):
    h = _h(fake)
    client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 100), _c("fr", "normal", 120)]), headers=h)
    body = _p([_c("it", "normal", 100)])
    body["replace"] = True
    r = client.put("/v1/app/voice-profile", json=body, headers=h).json()["profile"]["centroids"]
    assert [c["lang"] for c in r] == ["it"]
    assert [c["lang"] for c in client.get("/v1/app/voice-profile", headers=h).json()["profile"]["centroids"]] == ["it"]


def test_other_model_cannot_be_merged_newer_replaces():
    old = vp.Profile(modelId="a", consentAt=1, dim=2, centroids=[vp.Centroid(lang="it", condition="normal", vector=[1, 1], addedAt=100)])
    new = vp.Profile(modelId="b", consentAt=2, dim=2, centroids=[vp.Centroid(lang="en", condition="normal", vector=[1, 1], addedAt=200)])
    assert vp.merge(old, new).modelId == "b" and vp.merge(old, new).centroids[0].lang == "en"
    stale = vp.Profile(modelId="b", consentAt=2, dim=2, centroids=[vp.Centroid(lang="en", condition="normal", vector=[1, 1], addedAt=50)])
    assert vp.merge(old, stale).modelId == "a"


@pytest.mark.parametrize("bad", [
    {"modelId": "m", "consentAt": 1, "centroids": [_c("it", "normal", 1, n=4), _c("it", "loud", 2, n=5)]},
    {"modelId": "m", "consentAt": 1, "centroids": [_c("it", "shouting", 1)]},
    {"modelId": "m", "consentAt": 1, "centroids": [{"lang": "it", "condition": "normal", "vector": [], "addedAt": 1}]},
    {"modelId": "m", "consentAt": 1, "centroids": [_c("it", "normal", 1)] * 65},
])
def test_invalid_profiles_are_refused(client, fake, bad):
    r = client.put("/v1/app/voice-profile", json={"profile": bad}, headers=_h(fake))
    assert r.status_code in (422, 400)


def test_a_work_space_principal_is_refused(client, fake):
    from assist.auth import Principal
    p = Principal(user_id="space-x", scopes=("space-x",), token_name="t", declared_scope="space-x", space=object())
    with pytest.raises(Exception) as e:
        vp._owner(p)
    assert "personal_only" in str(getattr(e.value, "code", e.value)) or getattr(e.value, "status", 403) == 403


def test_user_erasure_sweep_covers_the_table(client, fake, _store):
    h = _h(fake, "erin")
    client.put("/v1/app/voice-profile", json=_p([_c("it", "normal", 100)]), headers=h)
    cols = [r[1] for r in sqlite3.connect(str(_store / "voice-profile.sqlite")).execute("PRAGMA table_info(voice_profile)")]
    from assist import erase
    assert any(c in erase.USER_COLUMNS for c in cols)
