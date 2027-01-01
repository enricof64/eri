# SPDX-License-Identifier: MPL-2.0
"""home_state in sola lettura: sensori Netatmo, rumore di sistema, stanze,
entita' di sicurezza. Il perimetro di home_control resta quello di prima."""
import asyncio

import httpx

from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext

P = Principal("erin", ("erin", "family"), "t", "erin+family")
NETATMO = {"attribution": "Data provided by Netatmo"}


def S(eid, state, name, dc=None, unit=None, changed="2026-10-06T22:17:39+00:00", **extra):
    a = {"friendly_name": name, **extra}
    if dc:
        a["device_class"] = dc
    if unit:
        a["unit_of_measurement"] = unit
    return {"entity_id": eid, "state": state, "attributes": a, "last_changed": changed}


STATES = [
    S("sensor.weather_station_main_temperature", "27.3", "Weather Station Main Temperature",
      "temperature", "°C", **NETATMO),
    S("sensor.weather_station_main_humidity", "45", "Weather Station Main Humidity", "humidity", "%",
      **NETATMO),
    S("sensor.weather_station_main_carbon_dioxide", "1169", "Weather Station Main Carbon dioxide",
      "carbon_dioxide", "ppm", **NETATMO),
    S("sensor.weather_station_main_noise", "38", "Weather Station Main Noise", "sound_pressure", "dB",
      **NETATMO),
    S("sensor.weather_station_outdoor_module_temperature", "21.7",
      "Weather Station Outdoor Module Temperature", "temperature", "°C", **NETATMO),
    S("sensor.weather_station_bedroom_module_temperature", "unavailable",
      "Weather Station Bedroom Module Temperature", "temperature", "°C",
      changed="2026-10-04T15:59:00+00:00", **NETATMO),
    S("sensor.weather_station_bedroom_module_battery", "3", "Weather Station Bedroom Module Battery",
      "battery", "%", **NETATMO),
    S("climate.living_room", "auto", "Living Room", current_temperature=25, temperature=7, **NETATMO),
    # rumore di sistema
    S("sensor.router_temperature_cpu_0", "60", "Router Temperatura della CPU 0",
      "temperature", "°C"),
    S("sensor.eri_cpu_temp", "49", "ERI · Temperatura CPU", "temperature", "°C"),
    S("sensor.system_monitor_processor_temperature", "59.4", "System Monitor Processor temperature",
      "temperature", "°C"),
    S("sensor.adguard_home_dns_queries_blocked_ratio", "10", "AdGuard Home DNS queries blocked ratio",
      unit="%"),
    # aperture, perdite, problemi
    S("binary_sensor.corridoio_finestra", "on", "Corridoio Finestra", "window"),
    S("binary_sensor.sensore_acqua_cucina_water_leak", "off", "Sensore acqua cucina Moisture", "moisture"),
    S("binary_sensor.finestra_cucina_battdefect", "off", "Finestra cucina battDefect", "problem"),
    S("binary_sensor.iphone_focus", "on", "iPhone Focus"),     # senza classe: fuori
    # sicurezza: mai visibile
    S("alarm_control_panel.casa", "disarmed", "Allarme casa"),
    S("binary_sensor.siren_hub_systbatterydefect", "on", "Siren Hub systBatteryDefect", "problem"),
    S("binary_sensor.doorbell_motion", "on", "Doorbell Motion", "motion"),
    S("camera.cam_kitchen_hd_stream_direct", "idle", "Cam_Kitchen HD Stream"),
    S("switch.cam_kitchen_privacy", "on", "Cam_Kitchen Privacy"),
    S("lock.porta", "locked", "Porta"),
    # comandabili
    S("light.cucina", "on", "Cucina", brightness=255),
    S("switch.cucina_presa_lampada", "on", "Cucina Presa Lampada"),
    S("switch.cucina_interruttore_device_mode", "on", "Cucina Interruttore Device mode"),
]
AREAS = ("sensor.weather_station_main_temperature\tKitchen\n"
         "sensor.weather_station_main_humidity\tKitchen\n"
         "sensor.weather_station_main_carbon_dioxide\tKitchen\n"
         "sensor.weather_station_main_noise\tKitchen\n"
         "sensor.weather_station_outdoor_module_temperature\tOutside\n"
         "sensor.weather_station_bedroom_module_temperature\tBedroom\n"
         "climate.living_room\tLiving Room\n"
         "light.cucina\tKitchen\n")


def run(name, args):
    return asyncio.run(REGISTRY[name].handler(ToolContext(principal=P), args))


def _mock(fake, areas=AREAS):
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=STATES)
    if areas is not None:
        fake.routes["POST ha/api/template"] = lambda req: httpx.Response(200, text=areas)


# Mai visibili, nemmeno dopo il 07/10: serrature, campanello, sensori della
# centrale (sirena), interruttori "attiva" delle telecamere.
HIDDEN = ("Siren Hub", "Doorbell", "lock.", "Porta", "systBattery")


def _no_hidden(out):
    for w in HIDDEN:
        assert w not in out, w


def test_overview_summarizes_rooms_and_hides_noise(fake):
    _mock(fake)
    out = run("home_state", {})
    assert "Kitchen: 27.3°C, humidity 45%, CO2 1169 ppm, rumore 38 dB" in out
    assert "Outside: 21.7°C" in out
    assert "Living Room: 25°C (termostato)" in out
    assert "Bedroom: alcuni sensori non disponibili" in out
    assert "Corridoio Finestra: open" in out                # da notare
    assert "Weather Station Bedroom Module 3%" in out     # batteria bassa
    assert "Cucina Presa Lampada" in out and "Device mode" not in out
    for w in ("Router", "ERI", "System Monitor", "AdGuard", "iPhone", "battDefect"):
        assert w not in out, w
    _no_hidden(out)
    # sicurezza in sola lettura: una riga sola nella panoramica
    assert "Sicurezza (sola lettura): allarme Allarme casa disinserito; telecamere 1, 1 in modalità privacy" in out
    assert len(out) < 1500


def test_query_temperatura_matches_italian_and_groups_by_room(fake, frozen_dates):
    _mock(fake)
    out = run("home_state", {"query": "temperatura"})
    assert "[Kitchen]" in out and "Weather Station Main Temperature: 27.3 °C" in out
    assert "[Outside]" in out and "21.7 °C" in out
    assert "Living Room [climate.living_room]" in out          # i termostati sono temperature
    # unavailable segnalato con la data, e il giorno della settimana lo scrive
    # il codice: il 4/10/2026 era domenica (il modello aveva detto «giovedì»)
    assert "unavailable since domenica 4 ottobre alle 17:59" in out
    assert "Router" not in out and "ERI" not in out           # rumore escluso
    assert "Humidity" not in out


def test_query_netatmo_and_room_names(fake):
    _mock(fake)
    out = run("home_state", {"query": "netatmo"})
    assert "Carbon dioxide: 1169 ppm" in out and "Noise: 38 dB" in out
    assert out.index("Battery") > out.index("Noise")          # batterie in fondo
    out = run("home_state", {"query": "che temperatura c'è in cucina"})
    assert "Weather Station Main Temperature" in out and "Outdoor" not in out
    out = run("home_state", {"query": "umidità"})
    assert "Humidity: 45%" in out
    out = run("home_state", {"query": "co2"})
    assert "1169 ppm" in out


def test_noise_visible_only_when_named(fake):
    _mock(fake)
    out = run("home_state", {"query": "router"})
    assert "Router Temperatura della CPU 0: 60 °C" in out
    out = run("home_state", {"query": "temperatura cpu"})
    assert "Router" in out


def test_binary_sensors_and_problems(fake):
    _mock(fake)
    out = run("home_state", {"query": "finestre"})
    assert "Corridoio Finestra: open" in out
    assert "battDefect" not in out                             # problema spento = rumore
    out = run("home_state", {"query": "perdite acqua"})
    assert "Sensore acqua cucina Moisture: dry" in out


def test_alarm_visible_read_only_translated(fake):
    _mock(fake)
    for q in ("allarme", "l'allarme è attivo?", "antifurto"):
        out = run("home_state", {"query": q})
        assert "Allarme (sola lettura):" in out, q
        assert "Allarme casa [alarm_control_panel.casa]: disinserito (at least since " in out
        assert "Home Assistant restart" in out
        _no_hidden(out)
    out = run("home_state", {"domain": "alarm_control_panel"})
    assert "disinserito" in out and "Telecamere" not in out


def test_alarm_states_in_italian(fake):
    from assist.tools import home
    for st, it in (("armed_away", "INSERITO (totale"), ("armed_home", "INSERITO (parziale"),
                   ("armed_night", "INSERITO (notte)"), ("triggered", "SCATTATO"),
                   ("arming", "in inserimento"), ("pending", "in attesa")):
        assert it in home._fmt(S("alarm_control_panel.casa", st, "Allarme casa"))


def test_cameras_status_and_privacy_visible(fake):
    _mock(fake)
    out = run("home_state", {"query": "telecamere"})
    assert "Telecamere (1, tutte in modalità privacy):" in out
    assert "Cam_Kitchen HD Stream [camera.cam_kitchen_hd_stream_direct]: accesa, in attesa" in out
    assert "modalità privacy ATTIVA (non inquadra)" in out
    _no_hidden(out)
    out = run("home_state", {"domain": "camera"})
    assert "camera.cam_kitchen_hd_stream_direct" in out and "Allarme" not in out


def test_still_hidden_security_entities(fake):
    _mock(fake)
    for q in ("porta", "doorbell", "siren hub", "serratura"):
        out = run("home_state", {"query": q})
        assert out.startswith("No entities"), (q, out)
    for d in ("sensor", "binary_sensor"):
        _no_hidden(run("home_state", {"domain": d}))
    out = run("home_state", {"domain": "switch"})
    assert "Privacy" not in out          # il dominio "switch" resta quello comandabile


def test_works_without_area_registry(fake):
    _mock(fake, areas=None)      # /api/template non risponde (404): niente stanze
    out = run("home_state", {"query": "temperatura"})
    assert "Weather Station Main Temperature: 27.3 °C" in out and "[" not in out.split("\n")[1]
    out = run("home_state", {})
    assert "Environment sensors" in out and "27.3" in out


def test_area_registry_is_cached(fake):
    _mock(fake)
    run("home_state", {"query": "co2"})
    run("home_state", {"query": "temperatura"})
    assert sum(1 for c in fake.calls if c.url.path == "/api/template") == 1


def test_only_on_keeps_the_old_contract(fake):
    _mock(fake)
    out = run("home_state", {"only_on": True})
    assert "Cucina [light.cucina]: on (100%)" in out
    assert "Weather Station" not in out and "Finestra" not in out
    out = run("home_state", {"only_on": True, "domain": "light"})
    assert out.startswith("1 entities")


def test_control_perimeter_unchanged(fake):
    _mock(fake)
    fake.routes["POST ha/api/services/sensor/turn_on"] = lambda req: httpx.Response(200, json=[])
    for eid, action in (("sensor.weather_station_main_temperature", "turn_on"),
                        ("binary_sensor.corridoio_finestra", "turn_off"),
                        ("alarm_control_panel.casa", "alarm_disarm"),
                        ("cover.tapparella", "open_cover"),
                        ("lock.porta", "unlock")):
        assert "not allowed" in run("home_control", {"entity_id": eid, "action": action})
    assert "outside allowed scope" in run("home_control", {"entity_id": "switch.cam_kitchen_privacy",
                                                         "action": "turn_off"})
    # l'allarme si vede ma non si comanda: nessun servizio, in nessuna forma
    for action in ("alarm_disarm", "alarm_arm_away", "alarm_arm_home", "alarm_trigger",
                   "turn_off", "turn_on", "toggle"):
        out = run("home_control", {"entity_id": "alarm_control_panel.casa", "action": action})
        assert "not allowed" in out, action
    for eid in ("camera.cam_kitchen_hd_stream_direct",):
        for action in ("turn_on", "turn_off", "toggle"):
            assert "not allowed" in run("home_control", {"entity_id": eid, "action": action})
    assert not [c for c in fake.calls if c.method == "POST" and "/api/services/" in c.url.path]


def test_state_cache_is_reset_between_tests_first(fake):
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=[
        S("light.sala", "on", "Sala")])
    assert "Sala" in run("home_state", {"only_on": True})


def test_state_cache_is_reset_between_tests_second(fake):
    fake.routes["GET ha/api/states"] = lambda req: httpx.Response(200, json=[
        S("light.bagno", "on", "Bagno")])
    out = run("home_state", {"only_on": True})
    assert "Bagno" in out and "Sala" not in out


def test_dates_have_weekday_computed_in_code(monkeypatch):
    """«04/10 17:59» non basta: il modello inventava il giorno della settimana."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from assist import config, dates
    monkeypatch.setenv("ASSIST_TZ", "Europe/Paris")
    config.reset()
    now = datetime(2026, 10, 7, 12, 0, tzinfo=ZoneInfo("Europe/Paris"))
    assert dates.quando_iso("2026-10-04T15:59:00+00:00", now) == "domenica 4 ottobre alle 17:59"
    assert dates.quando_iso("2026-10-06T22:30:00Z", now) == "oggi alle 00:30"   # UTC -> Parigi
    assert dates.quando_iso("2026-10-06T08:00:00Z", now) == "ieri alle 10:00"
    assert dates.quando_iso("2026-10-07T06:05:00+00:00", now) == "oggi alle 08:05"
    assert dates.quando_iso("2026-10-08T06:05:00+00:00", now) == "domani alle 08:05"
    assert dates.quando_iso("2025-12-31T10:00:00+00:00", now) == "mercoledì 31 dicembre 2025 alle 11:00"
    assert dates.quando_iso("2026-10-07T06:05:00+00:00", now, relative=False) == \
        "mercoledì 7 ottobre alle 08:05"
    assert dates.quando_iso("boh", now) == "" and dates.quando_iso(None, now) == ""
    config.reset()


def test_alarm_says_at_least_since(fake, frozen_dates):
    from assist.tools import home
    out = home._fmt(S("alarm_control_panel.casa", "armed_away", "Allarme casa",
                        changed="2026-10-04T15:59:00+00:00"))
    assert "at least since domenica 4 ottobre alle 17:59" in out
