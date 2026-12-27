# SPDX-License-Identifier: MPL-2.0
from datetime import date

from assist.router import route


def test_tasks_group_and_prefetch():
    r = route("Quali task ho aperti?")
    assert "tasks" in r.groups
    assert ("task_list", {}) in r.prefetch


def test_offers_all_server_and_device_tools():
    from assist.tools import CANONICAL, REGISTRY
    r = route("Mettimi un timer di 3 minuti", ["set_timer", "call"])
    # tutti gli strumenti server registrati, nell'ordine canonico (P9: + delegate_task;
    # mail_search solo con la posta configurata; camera_look e location in coda dal 2026-10-07,
    # poi stato_server (P9 ops, se configurato), paperless_upload e nextcloud_upload — Condividi con ERI)
    assert r.server_tools == [n for n in CANONICAL if n in REGISTRY]
    assert len(r.server_tools) >= 14 and "delegate_task" in r.server_tools
    # then ERI Agenda (SPEC §35), always registered, and nearby_places (SPEC §40)
    tail = [n for n in ["camera_look", "location", "stato_server", "paperless_upload", "nextcloud_upload",
                        "nextcloud_list", "nextcloud_read", "nextcloud_mkdir", "nextcloud_write_text", "nextcloud_move", "nextcloud_delete", "mail_save_attachments",  # SPEC §859
                        "drive_search", "drive_read", "attachment_view",  # SPEC §862: only for people with Drive (`allow`), so only when offered
                        "calendar_free", "calendar_add", "calendar_move", "task_update", "agenda_brief",
                        "booking_types", "booking_link", "booking_open", "booking_list", "booking_decide", "booking_block",  # SPEC 952
                        "nearby_places", "load_skill", "whatsapp_trust",
                        "cerca_wiki", "leggi_wiki",  # offline knowledge (Kiwix)
                        "percorso", "isocrona",  # offline routing (Valhalla, SPEC §102)
                        "piano_lavoro", "github_repo",  # long jobs (§109), repository reads (§110)
                        "elenca_documenti", "conta_documenti",  # document listing/count (RAG)
                        "estrai_da_documenti",  # structured extraction (SPEC §120)
                        "save_skill",  # procedural memory (SPEC §159)
                        "python",  # exact calculations (SPEC §158)
                        "leggi_documento",  # reading inside one document (SPEC §163)
                        "camera_privacy",  # camera privacy mode (SPEC §187)
                        "generate_image",  # picture generation (SPEC §711), off unless configured
                        "hub_search", "hub_describe", "hub_propose_install",  # the public Hub (SPEC §852)
                        "server_files",  # server folders without a project link
                        "send_whatsapp_to_contact"]  # WhatsApp to another person (off unless enabled)
            if n in REGISTRY and (n in r.server_tools or not n.startswith("drive_"))]
    assert r.server_tools[-len(tail):] == tail
    assert r.device_tools == ["set_timer", "call"]


def test_lights_on_prefetch():
    r = route("Quali luci sono accese?")
    assert ("home_state", {"only_on": True, "domain": "light"}) in r.prefetch


def test_light_command_prefetches_the_matching_devices():
    # SPEC §167: home_control needs an entity_id, so the devices the request
    # names are read before the model (never `only_on`: that is the read path)
    r = route("Accendi la luce in cucina")
    assert ("home_state", {"query": "Accendi la luce in cucina"}) in r.prefetch
    assert "home" in r.groups
    assert ("home_state", {"domain": "light"}) in route("Spegni tutte le luci").prefetch
    assert ("home_state", {"query": "Spegni la presa del bollitore"}) in route(
        "Spegni la presa del bollitore").prefetch


def test_home_word_without_a_device_prefetches_nothing():
    # «casa» alone routes to home, but «aggiungi alla lista casa» names no device
    assert not [p for p in route("Aggiungi il pane alla lista casa").prefetch if p[0] == "home_state"]


def test_day_plan_prefetches_the_overview_only():
    for q in ("Cosa ho da fare?", "Che devo fare oggi?", "Com'è la mia giornata?"):
        assert route(q).prefetch == [("agenda_brief", {}), ("task_list", {})], q
    # a specific question keeps its own read
    r = route("Cosa ho in agenda domani?", today=date(2026, 10, 6))
    assert ("calendar_list", {"start": "2026-10-07", "end": "2026-10-08"}) in r.prefetch
    # a write is never prefetched as the overview
    assert ("agenda_brief", {}) not in route("Segna cosa ho da fare domani").prefetch


def test_bare_casa_does_not_prefetch_home_state():
    # SPEC §163: a real document question fired home_state on «a casa» + «c'è»
    q = ("Ipotizziamo che a gennaio rimborso il mutuo. Quanto c'è di penale, quanto mi "
         "ritrova pure a casa qualcosa?")
    assert not [p for p in route(q).prefetch if p[0] == "home_state"]
    assert not [p for p in route("Qual è lo stato del mutuo della casa?").prefetch
                if p[0] == "home_state"]
    # a device word still prefetches
    assert [p for p in route("Ci sono luci accese in casa?").prefetch if p[0] == "home_state"]


def test_calendar_tomorrow_dates():
    r = route("Cosa ho in agenda domani?", today=date(2026, 10, 6))
    assert ("calendar_list", {"start": "2026-10-07", "end": "2026-10-08"}) in r.prefetch


def test_weather_city_extracted():
    r = route("Che tempo fa domani a Parigi?")
    assert ("weather", {"location": "Parigi"}) in r.prefetch


def test_deep_escalation():
    assert route("pensaci bene: conviene rinegoziare il mutuo?").deep
    assert not route("che ore sono").deep


def test_brain_intent():
    assert route("Chi è Cleo?").brain_intent
    assert not route("Che tempo fa a Roma?").brain_intent


def test_weather_city_without_trailing_punctuation():
    # trascrizione STT reale: il punto finale finiva nel nome della citta'
    r = route("E tempo fa domani a Parigi.")
    assert ("weather", {"location": "Parigi"}) in r.prefetch


def test_home_sensor_words_route_to_home():
    for q in ("Quanta umidità c'è in camera?", "Com'è la CO2 in cucina?", "Dati Netatmo",
              "Ci sono finestre aperte?"):
        assert "home" in route(q).groups, q
    assert ("home_state", {"only_on": False}) in route("Che temperatura c'è in casa?").prefetch


def test_think_words_and_commands():
    from assist.router import think_command
    assert route("pensaci: conviene?").deep and route("pensa bene a cosa dire").deep
    # plain «pensa» is not a trigger
    assert not route("pensa che domani piove").deep and not route("cosa ne pensa Bob?").deep
    for cmd in ("/pensa", "/rifletti", "/ragiona", "/think", "/PENSA"):
        assert think_command(f"{cmd} che tempo fa") == ("che tempo fa", True), cmd
        assert route(f"{cmd} che tempo fa").deep
    assert think_command("@eri /pensa che tempo fa") == ("@eri che tempo fa", True)
    assert think_command("/pensa") == ("/pensa", True)
    # only at the start, only the whole word
    assert think_command("che tempo fa /pensa") == ("che tempo fa /pensa", False)
    assert think_command("/pensare a tutto") == ("/pensare a tutto", False)
    assert think_command("/compatta") == ("/compatta", False)
