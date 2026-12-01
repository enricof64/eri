# SPDX-License-Identifier: AGPL-3.0-only
"""The tool server end to end: wearables, labs, medicines, health card,
interactions, triage, knowledge — and who may see what."""
import re

from conftest import BOB, ALICE, NOBODY, OW_URL, bundle

from health_agent import app as appmod

LAB = {"data": "2026-10-01", "laboratorio": "Biogroup Paris",
       "risultati": [
           {"nome": "Glycémie à jeun", "valore": "5,2", "unita": "mmol/L", "rif_testo": "3,9 - 5,5"},
           {"nome": "Ferritine", "valore": 18, "unita": "µg/L", "rif_min": 30, "rif_max": 400},
           {"nome": "Cholestérol LDL", "valore": "1,45", "unita": "g/L"},
           {"nome": "TSH", "valore": "2,1", "unita": "mUI/L", "rif_testo": "0,4 - 4,0"},
           {"nome": "Esame strano XYZ", "valore": "negativo"}]}

WRITE_OPS = {"registra_esami", "elimina_esami", "aggiorna_farmaci_e_integratori", "aggiorna_scheda_salute"}
WEARABLE_OPS = {"stato_salute", "andamento", "allenamenti"}


def _ops(client):
    doc = client.get("/openapi.json").json()
    return doc, {op["operationId"]: (m, p) for p, item in doc["paths"].items() for m, op in item.items()}


def _save(client, body, h=ALICE):
    r = client.post("/esami/registra", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert "NIENTE È STATO SALVATO" in r.text
    code = re.search(r'codice="([0-9a-f]{8})"', r.text).group(1)
    r2 = client.post("/esami/registra", json=dict(body, conferma=True, codice=code), headers=h)
    assert r2.status_code == 200, r2.text
    return r, r2


# ── the OpenAPI document ─────────────────────────────────────────────────────

def test_document_declares_wearables_and_marks_optional_ops(client):
    doc, ops = _ops(client)
    assert doc["x-second-brain"] == {"connectors": ["wearables"]}
    for name, (method, _) in ops.items():
        op = doc["paths"][ops[name][1]][method]
        assert (op.get("x-second-brain") == {"connector": "optional"}) == (name not in WEARABLE_OPS), name
        assert (method == "post") == (name in WRITE_OPS), name
    assert {"cerca_manuale_salute", "sintomi_triage", "interazioni", "esami", "farmaci_e_integratori"} <= set(ops)
    text = client.get("/openapi.json").text.lower()
    assert "x-brain-user" not in text and "x-brain-connectors" not in text
    # no parameter anywhere can name another person
    assert not re.search(r'"(utente|user|user_id|persona)"', text)


def test_every_operation_refuses_a_call_without_a_person(client, fake):
    _, ops = _ops(client)
    for name, (method, path) in ops.items():
        r = client.request(method.upper(), path, headers={"X-Brain-User": "", "X-Brain-Connectors": ""},
                           json={} if method == "post" else None)
        assert r.status_code == 401, (name, r.status_code)
    assert fake.calls == []


# ── wearables ────────────────────────────────────────────────────────────────

def test_state_compares_with_personal_baseline_and_flags_illness(client, fake):
    r = client.get("/salute/stato?giorni=7")
    assert r.status_code == 200, r.text
    t = r.text
    assert "Confronto con la tua norma" in t and "HRV" in t and "FC a riposo" in t
    assert "da guardare" in t                                  # HRV down, RHR up
    assert "Giorni da notare" in t and "2026-10-13" in t
    assert "infezione in arrivo" in t and "Non è una diagnosi" in t
    assert "Recovery NOOP" in t and "Strain NOOP" in t        # NOOP fills what OW lacks
    assert "Allenamenti:" in t
    assert all(k == "tok-alice" for _, _, k in fake.calls)    # only his key


def test_trend_and_workouts(client):
    r = client.get("/salute/andamento", params={"metriche": "hrv, fc, sonno", "giorni": 42})
    assert r.status_code == 200 and "medie settimanali" in r.text and "HRV" in r.text
    r = client.get("/salute/allenamenti?giorni=14")
    assert r.status_code == 200 and "running" in r.text and "min/settimana" in r.text


def test_wearables_need_a_source(client, fake):
    r = client.get("/salute/stato", headers=NOBODY)
    assert r.status_code == 401 and "Moduli collegati" in r.json()["detail"] and fake.calls == []


def test_noop_only_person_gets_noop_data(client, fake, tmp_path):
    # Alice without the connector: his NOOP file (operator map) still answers
    r = client.get("/salute/stato?giorni=2", headers={"X-Brain-User": "alice", "X-Brain-Connectors": ""})
    assert r.status_code == 200 and "Recovery NOOP" in r.text and fake.calls == []


def test_bob_never_reads_alices_wearables(client, fake):
    r = client.get("/salute/stato?giorni=7", headers=BOB)
    assert r.status_code == 200, r.text
    assert "Recovery NOOP" not in r.text and "NOOP diretto" not in r.text   # Alice's NOOP file is not hers
    assert {k for _, _, k in fake.calls} == {"tok-bob"}
    assert all("/users/ow-bob/" in p for _, p, _ in fake.calls)
    # Bob pointing her connector at Alice's platform id: Open Wearables refuses
    h = {"X-Brain-User": "bob",
         "X-Brain-Connectors": bundle({"wearables": {"url": OW_URL, "token": "tok-bob", "user_id": "ow-alice"}})}
    assert client.get("/salute/stato", headers=h).status_code == 401


def test_connector_url_must_be_allowed(client, fake):
    h = {"X-Brain-User": "alice",
         "X-Brain-Connectors": bundle({"wearables": {"url": "http://169.254.169.254", "token": "t", "user_id": "u"}})}
    r = client.get("/salute/stato", headers=h)
    assert r.status_code == 400 and fake.calls == []


# ── labs ─────────────────────────────────────────────────────────────────────

def test_labs_preview_then_confirm_with_code(client):
    r, r2 = _save(client, LAB)
    t = r.text
    assert "Glicemia" in t and "93,7" in t                      # 5.2 mmol/L → mg/dL
    assert "Ferritina" in t and "↓ basso" in t
    assert "LDL" in t and "145" in t and "↑ alto" in t and "(indicativo)" in t
    assert "Esame strano XYZ" in t and "Non in catalogo" in t
    assert "Salvati 5 risultati" in r2.text
    # nothing was saved by the preview alone; the confirmation saved once
    assert client.get("/esami").text.count("Ferritina") == 1


def test_labs_confirmation_needs_the_same_data(client):
    r = client.post("/esami/registra", json=LAB)
    code = re.search(r'codice="([0-9a-f]{8})"', r.text).group(1)
    other = dict(LAB, data="2026-09-01", conferma=True, codice=code)
    assert client.post("/esami/registra", json=other).status_code == 409
    assert client.post("/esami/registra", json=dict(LAB, conferma=True)).status_code == 409
    assert "Nessun esame salvato" in client.get("/esami").text


def test_lab_history_trend_and_duplicates(client):
    _save(client, LAB)
    later = {"data": "2026-10-10", "laboratorio": "Biogroup Paris",
             "risultati": [{"nome": "Ferritina", "valore": 35, "unita": "ng/mL", "rif_min": 30, "rif_max": 400}]}
    _save(client, later)
    r = client.get("/esami", params={"analita": "ferritine"})
    assert "2 valori" in r.text and "↗" in r.text and "+94%" in r.text
    r = client.post("/esami/registra", json=LAB)
    assert "Già presenti, non li salvo di nuovo: 5" in r.text
    r = client.get("/esami", params={"solo_fuori_norma": True})
    assert "LDL" in r.text and "Glicemia" not in r.text


def test_future_date_refused(client):
    r = client.post("/esami/registra", json=dict(LAB, data="2027-01-01"))
    assert r.status_code == 422


def test_delete_labs_two_steps(client):
    _save(client, LAB)
    r = client.post("/esami/elimina", json={"data": "2026-10-01", "analita": "TSH"})
    code = re.search(r'codice="([0-9a-f]{8})"', r.text).group(1)
    assert "TSH" in r.text and "TSH" in client.get("/esami").text
    r = client.post("/esami/elimina", json={"data": "2026-10-01", "analita": "TSH", "conferma": True, "codice": code})
    assert "Eliminati 1" in r.text and "TSH" not in client.get("/esami").text


def test_bob_cannot_see_alices_labs_or_medicines(client):
    _save(client, LAB)
    r = client.post("/farmaci/aggiorna", json={"voci": [{"nome": "Eutirox 75", "dose": "75 mcg"}]})
    code = re.search(r'codice="([0-9a-f]{8})"', r.text).group(1)
    client.post("/farmaci/aggiorna", json={"voci": [{"nome": "Eutirox 75", "dose": "75 mcg"}], "conferma": True,
                                           "codice": code})
    assert "Eutirox" in client.get("/farmaci").text
    assert "Nessun esame salvato" in client.get("/esami", headers=BOB).text
    assert "Nessun farmaco" in client.get("/farmaci", headers=BOB).text
    assert "ferritina" not in client.get("/esami?analita=ferritina", headers=BOB).text.lower().split("«")[0]
    # a code computed for Alice is useless for Bob
    r = client.post("/esami/registra", json=LAB)
    code = re.search(r'codice="([0-9a-f]{8})"', r.text).group(1)
    assert client.post("/esami/registra", json=dict(LAB, conferma=True, codice=code),
                       headers=BOB).status_code == 409


def test_personal_data_fail_closed_without_master_key(client, monkeypatch):
    monkeypatch.delenv("HEALTH_MASTER_KEY_FILE")
    r = client.get("/esami")
    assert r.status_code == 503 and "HEALTH_MASTER_KEY_FILE" in r.json()["detail"]
    assert client.post("/esami/registra", json=LAB).status_code == 503
    # knowledge and triage still work
    assert client.get("/manuale/cerca", params={"q": "ferritina bassa"}).status_code == 200
    assert client.get("/triage", params={"sintomi": "mal di gola"}).status_code == 200


# ── medicines, card, interactions ────────────────────────────────────────────

def _confirm(client, path, body, h=ALICE):
    r = client.post(path, json=body, headers=h)
    assert r.status_code == 200, r.text
    code = re.search(r'codice="([0-9a-f]{8})"', r.text).group(1)
    r2 = client.post(path, json=dict(body, conferma=True, codice=code), headers=h)
    assert r2.status_code == 200, r2.text
    return r2


def test_medicines_add_stop_and_interactions(client):
    r = _confirm(client, "/farmaci/aggiorna", {"voci": [
        {"nome": "Coumadin 5 mg", "dose": "5 mg", "frequenza": "la sera", "prescritto": True},
        {"nome": "Omega 3", "tipo": "integratore", "dose": "1 g"}]})
    assert "Lista aggiornata" in r.text and "interazioni" in r.text
    t = client.get("/farmaci").text
    assert "warfarin" in t and "integratore" in t and "farmaco su prescrizione" in t
    r = client.get("/farmaci/interazioni", params={"anche": "Moment, iperico"})
    t = r.text
    assert "🔴 alta" in t and "iperico" in t.lower() and "Moment" in t
    assert "Non modificare né sospendere" in t
    _confirm(client, "/farmaci/aggiorna", {"azione": "rimuovi", "voci": [{"nome": "Omega 3"}]})
    t = client.get("/farmaci?storico=true").text
    assert "## Smessi" in t and "Omega 3" in t.split("## Smessi")[1]


def test_health_card(client):
    _confirm(client, "/scheda/aggiorna", {"campo": "allergie", "valori": ["penicillina"]})
    _confirm(client, "/scheda/aggiorna", {"campo": "sesso", "azione": "imposta", "valori": ["M"]})
    t = client.get("/scheda").text
    assert "penicillina" in t and "Sesso" in t
    assert "penicillina" not in client.get("/scheda", headers=BOB).text


def test_sex_from_card_picks_reference_range(client):
    _confirm(client, "/scheda/aggiorna", {"campo": "sesso", "azione": "imposta", "valori": ["F"]})
    r = client.post("/esami/registra", json={"data": "2026-10-01", "risultati": [
        {"nome": "Emoglobina", "valore": "12,8", "unita": "g/dL"}]})
    assert "| Emoglobina | 12,8 g/dL | 12–15,5 (indicativo) | nella norma |" in r.text, r.text


# ── triage and knowledge ─────────────────────────────────────────────────────

def test_triage_red_flags_first(client):
    r = client.get("/triage", params={"sintomi": "ho un dolore al petto che va al braccio e sudo freddo",
                                      "paese": "FR"})
    t = r.text
    assert "🚨 CHIAMA SUBITO" in t and "15 (SAMU) o 112" in t
    assert t.index("Segnali d'allarme") < t.index("Fonti")


def test_triage_sore_throat_gives_hypotheses_and_questions(client):
    r = client.get("/triage", params={"sintomi": "mal di gola e febbre", "giorni": 2, "febbre": 38.5})
    t = r.text
    assert "Area: gola" in t and "streptococc" in t and "Domande utili" in t
    assert "🚨" not in t


def test_knowledge_search_in_italian(client):
    r = client.get("/manuale/cerca", params={"q": "quanta vitamina D posso prendere al massimo?"})
    assert r.status_code == 200 and "4.000 UI" in r.text and "Fonte:" in r.text and "licenza" in r.text


def test_api_key_first(client, monkeypatch):
    monkeypatch.setenv("HEALTH_API_KEY", "s3cret")
    assert client.get("/esami").status_code == 401
    assert client.get("/esami", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_no_access_log_in_image():
    from pathlib import Path
    df = (Path(appmod.__file__).resolve().parents[1] / "Dockerfile").read_text()
    assert "--no-access-log" in df
