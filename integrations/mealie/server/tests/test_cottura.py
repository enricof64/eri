# SPDX-License-Identifier: AGPL-3.0-only
"""Calcolatore di cottura (cottura.py) e i suoi endpoint."""
import pytest

from chef_agent import cottura as c
from conftest import HH


# ── fisica ──────────────────────────────────────────────────────────────────

def test_sous_vide_heating_times_match_published_orders_of_magnitude():
    # Lastra di manzo dal frigo a 0,5 °C da un bagno a 55 °C: ~1 h 15 per 2,5 cm, ~3 h 45 per 5 cm.
    t25 = c.minuti_al_cuore("lastra", 2.5, c.H["sottovuoto"], 55, 5, 54.5)
    t50 = c.minuti_al_cuore("lastra", 5.0, c.H["sottovuoto"], 55, 5, 54.5)
    assert 60 <= t25 <= 90
    assert 180 <= t50 <= 270
    assert 2.5 < t50 / t25 < 4.1                   # ~ spessore²


@pytest.mark.parametrize("forma", ["lastra", "cilindro", "sfera"])
def test_thicker_and_colder_take_longer(forma):
    h = c.H["forno_statico"]
    assert c.minuti_al_cuore(forma, 6, h, 180, 5, 60) > c.minuti_al_cuore(forma, 4, h, 180, 5, 60)
    assert c.minuti_al_cuore(forma, 4, h, 180, 5, 60) > c.minuti_al_cuore(forma, 4, h, 180, 18, 60)
    assert c.minuti_al_cuore(forma, 4, h, 180, 5, 60) > c.minuti_al_cuore(forma, 4, h, 220, 5, 60)


def test_impossible_target_is_an_error():
    with pytest.raises(ValueError):
        c.minuti_al_cuore("lastra", 3, 20, 50, 5, 60)


# ── il caso guida: T-bone da 1 kg al forno ──────────────────────────────────

def test_tbone_1kg_in_the_oven_is_a_reverse_sear():
    p = c.calcola("T-bone", peso_g=1000, cottura="media al sangue", metodo="forno")
    assert p.metodo == "cottura_inversa"
    assert p.cuore_finale == (54, 57)
    assert 47 <= p.estrai_a <= 51                  # si esce dal forno ~6 °C prima del finale
    assert "120 °C" in p.temperatura
    lo, hi = p.tempo
    assert 35 <= lo <= 55 and 60 <= hi <= 100 and hi > lo
    txt = p.testo()
    assert "reverse sear" in txt and "45-60 s per lato" in txt and "sonda" in txt.lower()
    assert len(txt) < 3800


def test_tbone_default_method_is_reverse_sear_when_thick():
    assert c.calcola("fiorentina", spessore_cm=4.5).metodo == "cottura_inversa"
    assert c.calcola("bistecca", spessore_cm=2.5).metodo == "padella"


def test_tbone_thickness_and_start_temperature():
    thin = c.calcola("T-bone", spessore_cm=3.5, metodo="cottura inversa")
    thick = c.calcola("T-bone", spessore_cm=5.5, metodo="cottura inversa")
    warm = c.calcola("T-bone", spessore_cm=4.5, metodo="cottura inversa", partenza="ambiente")
    cold = c.calcola("T-bone", spessore_cm=4.5, metodo="cottura inversa", partenza="frigo")
    assert thick.tempo[0] > thin.tempo[0] and thick.tempo[1] > thin.tempo[1]
    assert cold.tempo[0] > warm.tempo[0] and cold.tempo[1] >= warm.tempo[1]
    assert any("2 h" in s for s in warm.sicurezza)  # carne cruda fuori dal frigo


@pytest.mark.parametrize("livello,lo,hi", [("al sangue", 50, 52), ("medium rare", 54, 57), ("media", 60, 63),
                                           ("ben cotta", 68, 72)])
def test_beef_doneness_levels(livello, lo, hi):
    p = c.calcola("costata", spessore_cm=3, cottura=livello, metodo="padella")
    assert p.cuore_finale == (lo, hi)
    assert p.estrai_a < lo + 1                      # il riposo fa salire il cuore


def test_ranges_never_collapse_to_a_fake_precise_number():
    for args in (dict(alimento="filetto", peso_g=200), dict(alimento="salmone", spessore_cm=2.5),
                 dict(alimento="pollo intero", peso_g=1500), dict(alimento="lonza", peso_g=1200)):
        p = c.calcola(**args)
        assert p.tempo[1] > p.tempo[0], args


# ── sicurezza alimentare ────────────────────────────────────────────────────

@pytest.mark.parametrize("alimento,metodo", [("petto di pollo", "forno"), ("petto di pollo", "padella"),
                                             ("coscia di pollo", "forno"), ("pollo intero", "forno ventilato"),
                                             ("pollo intero", "friggitrice"), ("tacchino", "forno"),
                                             ("petto di pollo", "friggitrice ad aria")])
def test_poultry_never_below_74_outside_sous_vide(alimento, metodo):
    for tc in (None, 60, 65, 70):
        p = c.calcola(alimento, peso_g=600 if "pollo intero" not in alimento else 1600, metodo=metodo,
                      temperatura_cuore=tc)
        assert p.estrai_a >= 74, (alimento, metodo, tc)
        assert p.cuore_finale[0] >= 74
        if tc is not None:
            assert any("74" in a for a in p.avvisi)


def test_pork_and_ground_meat_minimums():
    assert c.calcola("lonza", peso_g=1000, temperatura_cuore=58).estrai_a >= 63
    assert c.calcola("braciola di maiale", spessore_cm=3, metodo="padella").estrai_a >= 63
    assert c.calcola("hamburger", peso_g=180, metodo="padella").estrai_a >= 71
    assert c.calcola("salsiccia", peso_g=100, metodo="griglia").estrai_a >= 71


def test_chicken_sous_vide_needs_pasteurisation_time():
    p = c.calcola("petto di pollo", spessore_cm=3, metodo="sottovuoto")
    assert p.temperatura == "bagno a 60 °C"
    assert p.pastorizzazione == 36                 # FSIS, 60 °C
    assert "pastorizzazione" in p.testo().lower()
    # più caldo = meno tempo di mantenimento; sotto i 58 °C si rifiuta
    hot = c.calcola("petto di pollo", spessore_cm=3, metodo="sottovuoto", temperatura_cuore=64)
    assert hot.pastorizzazione < p.pastorizzazione
    low = c.calcola("petto di pollo", spessore_cm=3, metodo="sottovuoto", temperatura_cuore=52)
    assert low.cuore_finale == (58.0, 58.0) and any("58" in a for a in low.avvisi)


def test_pasteurisation_tables_are_monotonic_and_conservative():
    for tab in (c.PAST_POLLAME, c.PAST_CARNE):
        prev = None
        for t in [x / 10 for x in range(int(tab[0][0] * 10), int(tab[-1][0] * 10) + 1)]:
            m = c.pastorizzazione_min(tab, t)
            assert m is not None and m >= 0
            if prev is not None:
                assert m <= prev + 1e-9
            prev = m
    assert c.pastorizzazione_min(c.PAST_POLLAME, 55) is None     # sotto la tabella: niente
    assert c.pastorizzazione_min(c.PAST_POLLAME, 74) == 0
    assert 30 <= c.pastorizzazione_min(c.PAST_POLLAME, 60) <= 40
    assert 10 <= c.pastorizzazione_min(c.PAST_CARNE, 60) <= 14


def test_low_temperature_beef_sous_vide_has_a_time_cap():
    p = c.calcola("costata", spessore_cm=3, metodo="sottovuoto", temperatura_cuore=52)
    assert "4 h" in p.testo()


def test_fish_mentions_anisakis_freezing():
    p = c.calcola("salmone", spessore_cm=3, cottura="mi-cuit")
    assert any("−20 °C" in s for s in p.sicurezza)


# ── altri alimenti ──────────────────────────────────────────────────────────

def test_long_cooks_are_by_tenderness():
    p = c.calcola("spalla di maiale", peso_g=2000)
    assert p.metodo == "brasato" and p.tempo[0] >= 240
    assert "93-96" in p.testo()
    assert c.calcola("polpo", peso_g=2000).tempo[0] > c.calcola("polpo", peso_g=1000).tempo[0]


def test_eggs_and_vegetables():
    assert c.calcola("uova", cottura="sodo").tempo == (8.0, 10.0)
    assert "5,5-6,5 min" in c.calcola("uovo", cottura="bazzotto").testo()
    assert c.calcola("uova", cottura="63").metodo == "sottovuoto"
    p = c.calcola("patate", metodo="friggitrice ad aria")
    assert p.metodo == "friggitrice_aria" and p.tempo == (18, 25)
    with pytest.raises(ValueError):
        c.calcola("asparagi", metodo="sottovuoto")


def test_food_matching_prefers_the_specific_name():
    assert c.trova("filetto di maiale") == ("a", "filetto di maiale")
    assert c.trova("filetto di tonno") == ("a", "tonno")
    assert c.trova("Filetto") == ("a", "filetto")
    assert c.trova("petto di pollo") == ("a", "petto di pollo")
    assert c.trova("pollo") == ("a", "pollo intero")
    assert c.trova("cosciotto d'agnello") == ("a", "agnello cosciotto")
    assert c.trova("branzino") == ("a", "orata")


def test_unknown_food_lists_what_is_supported():
    with pytest.raises(ValueError) as e:
        c.calcola("unicorno alla piastra")
    msg = str(e.value)
    assert "unicorno" in msg and "manzo:" in msg and "pollame:" in msg and "verdure:" in msg


def test_bad_inputs():
    with pytest.raises(ValueError):
        c.calcola("costata", peso_g=1000, metodo="microonde")
    with pytest.raises(ValueError):
        c.calcola("pollo intero", metodo="padella")
    with pytest.raises(ValueError):
        c.calcola("costata", cottura="croccante")
    with pytest.raises(ValueError):
        c.calcola("costata", partenza="congelato")


def test_missing_tools_propose_an_alternative():
    p = c.calcola("costata", spessore_cm=4, metodo="sottovuoto", utensili=["Forno", "Padella in ghisa"])
    assert any("roner" in a and "Alternativa" in a for a in p.avvisi)
    assert any("termometro" in a.lower() for a in p.avvisi)
    ok = c.calcola("costata", spessore_cm=4, metodo="sottovuoto", utensili=["Roner Anova", "Termometro a sonda"])
    assert ok.avvisi == []
    unknown = c.calcola("costata", spessore_cm=4, metodo="sottovuoto", utensili=None)
    assert unknown.avvisi == []


def test_tabella():
    t = c.tabella("costata")
    assert "media al sangue: 54-57 °C" in t and "Sottovuoto" in t and "Pastorizzazione" in t
    t = c.tabella("petto di pollo")
    assert "74" in t and "60 °C 36 min" in t
    assert "manzo:" in c.tabella("")
    with pytest.raises(ValueError):
        c.tabella("unicorno")


def test_converti_forno():
    assert c.converti_forno(180, None, "statico", "ventilato").startswith("180 °C statico ≈ 160 °C ventilato")
    out = c.converti_forno(180, 40, "statico", "friggitrice ad aria")
    assert "friggitrice" in out and "min" in out
    with pytest.raises(ValueError):
        c.converti_forno(180, None, "statico", "microonde")


# ── endpoint ────────────────────────────────────────────────────────────────

def test_endpoint_calcola_cottura(client):
    r = client.post("/cucina/cottura", json={"alimento": "T-bone", "peso_g": 1000, "cottura": "media al sangue",
                                             "metodo": "forno"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/plain")
    assert "cottura inversa" in r.text and "togli dal calore a" in r.text


def test_endpoint_reads_my_kitchen_tools(client, fake):
    fake._tool("Forno", [HH])
    fake._tool("Roner", [])                         # nel catalogo ma non in cucina
    r = client.post("/cucina/cottura", json={"alimento": "costata", "spessore_cm": 4, "metodo": "sottovuoto"})
    assert r.status_code == 200 and "roner" in r.text.lower() and "Alternativa" in r.text
    r = client.post("/cucina/cottura", json={"alimento": "costata", "spessore_cm": 4, "metodo": "sottovuoto",
                                             "utensili": ["roner", "termometro a sonda"]})
    assert "Alternativa" not in r.text


def test_endpoint_errors_are_readable(client):
    r = client.post("/cucina/cottura", json={"alimento": "unicorno"})
    assert r.status_code == 422 and "Supportati" in r.json()["detail"]
    r = client.get("/cucina/cottura/tabella", params={"alimento": "unicorno"})
    assert r.status_code == 422


def test_endpoint_tabella_and_forno(client):
    r = client.get("/cucina/cottura/tabella", params={"alimento": "pollo"})
    assert r.status_code == 200 and "74" in r.text
    r = client.get("/cucina/cottura/forno", params={"temperatura": 200, "da": "statico", "a": "ventilato",
                                                     "tempo_min": 30})
    assert r.status_code == 200 and "180 °C ventilato" in r.text


def test_endpoint_auth(client, monkeypatch):
    monkeypatch.setenv("CHEF_API_KEY", "s3cret")
    body = {"alimento": "T-bone", "peso_g": 1000}
    assert client.post("/cucina/cottura", json=body).status_code == 401
    assert client.post("/cucina/cottura", json=body, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/cucina/cottura", json=body,
                       headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert client.get("/cucina/cottura/tabella", params={"alimento": "costata"}).status_code == 401
    monkeypatch.delenv("CHEF_API_KEY")
    bare = {"X-Brain-User": "", "X-Connector-Token": ""}
    assert client.post("/cucina/cottura", json=body, headers=bare).status_code == 401
