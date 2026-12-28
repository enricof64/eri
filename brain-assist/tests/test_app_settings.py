# SPDX-License-Identifier: MPL-2.0
"""App settings (SPEC §182): web-first, the apps in parity through the same API."""
import json

import pytest

from conftest import bearer

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
URL = "/v1/app/settings"
DEV = "0f6c8a1e-3b2d-4c1e-9a7f-1234567890ab"


@pytest.fixture
def users(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("APP_SETTINGS_STORE", str(tmp_path / "app_settings.json"))
    fake.add_token("sbmcp_alice", "alice", ["alice"])
    fake.add_token("sbmcp_bob", "bob", ["bob"])
    yield fake


def test_defaults_and_nothing_stored(client, users):
    d = client.get(URL, headers=A).json()
    assert d["settings"] == {"wake_phrase": "eri", "earcon_volume": 0.35, "earcon_mute_in_dnd": True,
                             "calls_wifi_only": True, "screen_excluded_apps": [],
                             "theme": "system", "voice_offline_mode": "auto", "voice_offline_lang": "auto",
                             "voice_offline_wifi_only": True, "chat_focus_portrait": False,
                             "chat_focus_landscape": False, "chat_gallery_resume_last": False,
                             "notes_text_size": "normal", "notes_eri_reads": True, "notes_list_hidden": False,
                             "phone_contact_channels": {}, "phone_spam_lookup": False,
                             "phone_reply_templates": [], "urgent_call_enabled": False,
                             "assistant_calls_enabled": False, "assistant_contact_enabled": False}
    assert d["stored"] == [] and d["devices"] == []
    assert d["choices"]["wake_phrase"] == ["eri", "ehi-eri"]
    assert d["defaults"] == d["settings"]


def test_auth_required(client, users):
    assert client.get(URL).status_code == 401


def test_put_subset_keeps_the_rest_and_is_per_person(client, users):
    d = client.put(URL, json={"wake_phrase": "ehi-eri", "earcon_volume": 0.6}, headers=A).json()
    assert d["settings"]["wake_phrase"] == "ehi-eri" and d["settings"]["earcon_volume"] == 0.6
    assert sorted(d["stored"]) == ["earcon_volume", "wake_phrase"]
    d = client.put(URL, json={"calls_wifi_only": False, "wake_phrase": None}, headers=A).json()
    assert d["settings"]["wake_phrase"] == "ehi-eri" and d["settings"]["calls_wifi_only"] is False
    assert client.get(URL, headers=B).json()["stored"] == []


@pytest.mark.parametrize("body", [
    {"wake_phrase": "computer"},
    {"earcon_volume": 1.5},
    {"earcon_volume": -0.1},
    {"calls_wifi_only": "yes"},
    {"screen_excluded_apps": ["*"]},
    {"screen_excluded_apps": ["fr.lcl/../x"]},
    {"unknown": True},
    {"theme": "blue"},
    {"theme": "DARK"},
    {"voice_offline_mode": "server"},
    {"voice_offline_lang": "de"},
    {"voice_offline_wifi_only": 1},
    {"chat_focus_portrait": "true"},
    {"chat_gallery_resume_last": 0},
    {"notes_text_size": "huge"},
    {"notes_eri_reads": None, "notes_list_hidden": "no"},
])
def test_validation(client, users, body):
    assert client.put(URL, json=body, headers=A).status_code == 422


def test_excluded_apps_normalized(client, users):
    d = client.put(URL, json={"screen_excluded_apps": [" FR.LCL.* ", "*keepass*", "fr.lcl.*", ""]},
                   headers=A).json()
    assert d["settings"]["screen_excluded_apps"] == ["fr.lcl.*", "*keepass*"]
    # an empty list is a choice too (stored), not «unset»
    d = client.put(URL, json={"screen_excluded_apps": []}, headers=A).json()
    assert d["settings"]["screen_excluded_apps"] == [] and "screen_excluded_apps" in d["stored"]


def test_too_many_excluded_apps(client, users):
    many = [f"com.example.app{i}" for i in range(101)]
    assert client.put(URL, json={"screen_excluded_apps": many}, headers=A).status_code == 422


def test_device_report_listed_and_forgotten(client, users):
    body = {"label": "Pixel", "app": "brain", "local": {"wake_word_on": True, "calls_import": False}}
    d = client.put(f"{URL}/devices/{DEV}", json=body, headers=A).json()
    assert [x["id"] for x in d["devices"]] == [DEV]
    assert d["devices"][0]["local"] == {"wake_word_on": True, "calls_import": False}
    assert d["devices"][0]["label"] == "Pixel" and d["devices"][0]["updated_at"] > 0
    assert client.get(URL, headers=B).json()["devices"] == []
    assert client.delete(f"{URL}/devices/{DEV}", headers=A).json()["devices"] == []
    assert client.delete(f"{URL}/devices/{DEV}", headers=A).status_code == 404


@pytest.mark.parametrize("body", [
    {"local": {"Bad-Key": True}},
    {"local": {"k": "x" * 81}},
    {"local": {f"k{i}": True for i in range(31)}},
    {"local": {"k": [1, 2]}},
    {"label": "x" * 61},
])
def test_device_validation(client, users, body):
    assert client.put(f"{URL}/devices/{DEV}", json=body, headers=A).status_code == 422


def test_bad_device_id(client, users):
    assert client.put(f"{URL}/devices/short", json={}, headers=A).status_code == 422


def test_at_most_twenty_four_devices(client, users, monkeypatch):
    import assist.app_settings as mod
    clock = iter(range(1000, 2000))
    monkeypatch.setattr(mod.time, "time", lambda: next(clock))
    for i in range(26):
        client.put(f"{URL}/devices/device-{i:04d}", json={"label": str(i)}, headers=A)
    ids = [x["id"] for x in client.get(URL, headers=A).json()["devices"]]
    assert len(ids) == 24 and "device-0000" not in ids and "device-0001" not in ids
    assert ids[0] == "device-0025"      # newest first


def test_corrupt_store_falls_back_to_defaults(client, users, tmp_path):
    (tmp_path / "app_settings.json").write_text("{not json")
    assert client.get(URL, headers=A).json()["stored"] == []
    # a stored value of the wrong type is ignored, not served
    (tmp_path / "app_settings.json").write_text('{"users": {"alice": {"settings": {"wake_phrase": "x"}}}}')
    d = client.get(URL, headers=A).json()
    # the default is served and the value is not reported as stored (the apps push theirs)
    assert d["settings"]["wake_phrase"] == "eri" and d["stored"] == []


def test_retired_wake_phrase_is_migrated_once_at_startup_and_other_fields_kept(client, users, tmp_path):
    from assist import app_settings
    store = tmp_path / "app_settings.json"
    store.write_text(json.dumps({"users": {
        "alice": {"settings": {"wake_phrase": "retired-word", "earcon_volume": 0.5}},
        "bob": {"settings": {"wake_phrase": "ehi-eri"}}}}))
    assert app_settings.heal_store() is True
    assert app_settings.heal_store() is False            # one-shot: nothing left to do
    d = client.get(URL, headers=A).json()
    assert d["settings"]["wake_phrase"] == "eri" and d["settings"]["earcon_volume"] == 0.5
    assert sorted(d["stored"]) == ["earcon_volume", "wake_phrase"]
    assert client.get(URL, headers=B).json()["settings"]["wake_phrase"] == "ehi-eri"


def test_put_heals_the_store_under_the_lock(client, users, tmp_path):
    store = tmp_path / "app_settings.json"
    store.write_text(json.dumps({"users": {"alice": {"settings": {"wake_phrase": "retired-word"}}}}))
    client.put(URL, json={"calls_wifi_only": False}, headers=A)
    saved = json.loads(store.read_text())["users"]["alice"]["settings"]
    assert saved == {"wake_phrase": "eri", "calls_wifi_only": False}


def test_other_apps_settings_round_trip(client, users):
    """§182.5: theme, offline voice, ERI Chat and ERI Note preferences are the person's too."""
    body = {"theme": "dark", "voice_offline_mode": "private", "voice_offline_lang": "fr",
            "voice_offline_wifi_only": False, "chat_focus_portrait": True, "chat_focus_landscape": False,
            "chat_gallery_resume_last": True, "notes_text_size": "large", "notes_eri_reads": False,
            "notes_list_hidden": True}
    d = client.put(URL, json=body, headers=A).json()
    assert {k: d["settings"][k] for k in body} == body
    assert set(body) <= set(d["stored"])
    assert d["choices"]["theme"] == ["system", "light", "dark"]
    assert d["choices"]["voice_offline_lang"] == ["auto", "it", "fr", "en"]
    assert d["choices"]["notes_text_size"] == ["normal", "small", "large"]
    assert client.get(URL, headers=B).json()["settings"]["theme"] == "system"


def test_stored_value_of_a_new_field_validated_on_read(client, users, tmp_path):
    (tmp_path / "app_settings.json").write_text(
        '{"users": {"alice": {"settings": {"theme": "neon", "notes_eri_reads": "x", "notes_list_hidden": true}}}}')
    d = client.get(URL, headers=A).json()
    assert d["settings"]["theme"] == "system" and d["settings"]["notes_eri_reads"] is True
    assert d["stored"] == ["notes_list_hidden"]


def test_phone_contact_channels(client, users):
    """§189: ERI Telefono's per-contact channel, keyed by the number's last 9 digits."""
    body = {"phone_contact_channels": {"612345678": "whatsapp_business", "311234567": "whatsapp", "399980001": "whatsapp_clone"}}
    d = client.put(URL, json=body, headers=A).json()
    assert d["settings"]["phone_contact_channels"] == body["phone_contact_channels"]
    assert "phone_contact_channels" in d["stored"]
    assert d["limits"]["phone_contact_channels"] == 500
    # the map is replaced as a whole
    d = client.put(URL, json={"phone_contact_channels": {"612345678": "cell"}}, headers=A).json()
    assert d["settings"]["phone_contact_channels"] == {"612345678": "cell"}
    assert client.get(URL, headers=B).json()["settings"]["phone_contact_channels"] == {}


@pytest.mark.parametrize("value", [
    {"+33612345678": "whatsapp"},
    {"612345678": "telegram"},
    {"612345678": 1},
    ["612345678"],
    {f"{100000000 + i}": "cell" for i in range(501)},
])
def test_phone_contact_channels_validation(client, users, value):
    assert client.put(URL, json={"phone_contact_channels": value}, headers=A).status_code == 422


def test_phone_reply_templates(client, users):
    d = client.put(URL, json={"phone_reply_templates": [" Ti richiamo ", "Ti richiamo", "In riunione"]}, headers=A).json()
    assert d["settings"]["phone_reply_templates"] == ["Ti richiamo", "In riunione"]
    assert client.put(URL, json={"phone_reply_templates": ["x"] * 6}, headers=A).status_code == 422
    assert client.put(URL, json={"phone_reply_templates": ["y" * 161]}, headers=A).status_code == 422
    assert client.put(URL, json={"phone_reply_templates": [""]}, headers=A).status_code == 422
