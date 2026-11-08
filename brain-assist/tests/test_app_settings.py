"""App settings (SPEC §182): web-first, the apps in parity through the same API."""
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
    assert d["settings"] == {"wake_phrase": "jarvis", "earcon_volume": 0.35, "earcon_mute_in_dnd": True,
                             "calls_wifi_only": True, "screen_excluded_apps": []}
    assert d["stored"] == [] and d["devices"] == []
    assert d["choices"]["wake_phrase"] == ["jarvis", "ehi-eri"]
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


def test_at_most_ten_devices(client, users, monkeypatch):
    import assist.app_settings as mod
    clock = iter(range(1000, 2000))
    monkeypatch.setattr(mod.time, "time", lambda: next(clock))
    for i in range(12):
        client.put(f"{URL}/devices/device-{i:04d}", json={"label": str(i)}, headers=A)
    ids = [x["id"] for x in client.get(URL, headers=A).json()["devices"]]
    assert len(ids) == 10 and "device-0000" not in ids and "device-0001" not in ids
    assert ids[0] == "device-0011"      # newest first


def test_corrupt_store_falls_back_to_defaults(client, users, tmp_path):
    (tmp_path / "app_settings.json").write_text("{not json")
    assert client.get(URL, headers=A).json()["stored"] == []
    # a stored value of the wrong type is ignored, not served
    (tmp_path / "app_settings.json").write_text('{"users": {"alice": {"settings": {"wake_phrase": "x"}}}}')
    d = client.get(URL, headers=A).json()
    assert d["settings"]["wake_phrase"] == "jarvis" and d["stored"] == []
