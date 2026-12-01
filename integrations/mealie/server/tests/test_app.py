# SPDX-License-Identifier: AGPL-3.0-only
import json

import pytest

from conftest import HH

READ_OPS = {"cerca_ricette", "leggi_ricetta", "suggerisci_ricette", "anteprima_ricetta_url",
            "scala_porzioni", "converti_unita", "strumenti_cucina", "menu", "lista_spesa",
            "varianti_ricetta", "tabella_cotture", "converti_forno",
            "cerca_manuale", "info_alimento", "abbinamenti"}
WRITE_OPS = {"importa_ricetta_url", "crea_ricetta", "aggiorna_ricetta", "aggiungi_strumento",
             "rimuovi_strumento", "pianifica_pasto", "rimuovi_dal_menu", "aggiungi_alla_spesa",
             "aggiungi_ricetta_alla_spesa", "spunta_spesa", "svuota_spesa", "crea_variante"}
# POST for a structured body, but nothing is written in Mealie (trusted in register.py):
# the cooking calculator and the reading of a recipe video
CALC_OPS = {"calcola_cottura", "leggi_ricetta_video"}
# Need the person but not their Mealie token (x-second-brain connector optional)
NO_MEALIE_OPS = {"scala_porzioni", "converti_unita", "tabella_cotture", "converti_forno", "calcola_cottura",
                 "cerca_manuale", "info_alimento", "abbinamenti", "leggi_ricetta_video"}


# ── the OpenAPI document ERI reads (SPEC §19.7) ─────────────────────────────

def test_openapi_operations_and_risk_split(client):
    doc = client.get("/openapi.json").json()
    assert doc["openapi"].startswith("3")
    ops = {}
    for path, item in doc["paths"].items():
        for method, op in item.items():
            ops[op["operationId"]] = method
    assert set(ops) == READ_OPS | WRITE_OPS | CALC_OPS
    # ERI: GET = read (runs at once), anything else = write (approval unless trusted)
    assert {o for o, m in ops.items() if m == "get"} == READ_OPS
    assert {o for o, m in ops.items() if m == "post"} == WRITE_OPS | CALC_OPS
    assert "/health" not in doc["paths"]
    for name in ops:
        assert len(f"oapi__chef__{name}") <= 64


def test_openapi_is_lean(client):
    doc = client.get("/openapi.json").json()
    text = json.dumps(doc)
    assert '"title": "Nome"' not in text and "HTTPValidationError" not in text
    # each request body stays well under ERI's per-tool schema cap (MCP_SCHEMA_MAX_CHARS 4000)
    for name, schema in doc["components"]["schemas"].items():
        assert len(json.dumps(schema, ensure_ascii=False)) < 3000, name


def test_auth_when_key_set(client, monkeypatch):
    monkeypatch.setenv("CHEF_API_KEY", "s3cret")
    assert client.get("/strumenti").status_code == 401
    assert client.get("/strumenti", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/strumenti", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert client.get("/health").status_code == 200


# ── recipes ─────────────────────────────────────────────────────────────────

def test_crea_ricetta_structures_lines(client, fake):
    fake._tool("Forno", [HH])
    r = client.post("/ricette/crea", json={
        "nome": "Risotto allo zafferano", "porzioni": 4, "tempo_cottura": "18 min",
        "ingredienti": ["# Risotto", "320 g di riso Carnaroli", "1 cucchiaio d'olio", "sale q.b.",
                        "2-3 pistilli di zafferano"],
        "passaggi": ["# Tostatura", "1. Tostare il riso a secco.", "Sfumare col vino."],
        "note": ["Vino: Lugana", "Si può mantecare con burro acido."],
        "tag": ["Primi", "Gourmet"], "strumenti": ["Forno", "Pentola in rame"],
        "fonte": "https://example.org/risotto"})
    assert r.status_code == 200, r.text
    assert "risotto-allo-zafferano" in r.text and "https://mealie.example/g/home/r/" in r.text
    rec = fake.recipes["risotto-allo-zafferano"]
    ing = rec["recipeIngredient"]
    assert ing[0] == {"quantity": 320, "unit": None, "food": None, "note": "g riso Carnaroli",
                      "originalText": "320 g di riso Carnaroli", "title": "Risotto"}
    assert ing[1]["quantity"] == 1 and ing[1]["note"] == "cucchiaio olio"
    assert ing[2]["quantity"] is None and ing[2]["note"] == "sale q.b."
    assert ing[3]["quantity"] is None              # a range stays text
    assert rec["recipeInstructions"][0] == {"text": "Tostare il riso a secco.", "title": "Tostatura",
                                            "ingredientReferences": []}
    assert rec["notes"][0] == {"title": "Vino", "text": "Lugana"}
    assert rec["notes"][1]["title"] == "Nota"
    assert [t["slug"] for t in rec["tags"]] == ["primi", "gourmet"]
    assert rec["recipeServings"] == 4 and rec["performTime"] == "18 min"
    assert rec["orgURL"] == "https://example.org/risotto"
    # a tool the recipe needs is catalogued, but NOT marked as owned
    copper = next(t for t in fake.tools if t["name"] == "Pentola in rame")
    assert copper["householdsWithTool"] == []
    assert sum(1 for t in fake.tools if t["name"] == "Forno") == 1


def test_leggi_ricetta_scaled_and_parts(client, fake):
    fake.add_recipe("Tiramisù", 4, [{"quantity": 500, "note": "g mascarpone"},
                                    {"quantity": 4, "note": "uova"},
                                    {"quantity": 0.5, "note": "cucchiaino di cannella"},
                                    {"quantity": None, "note": "cacao amaro q.b."}],
                    ["Montare i tuorli."], tools=[fake._tool("Fruste elettriche", [HH])])
    r = client.get("/ricette/leggi", params={"ricetta": "Tiramisù", "porzioni": 6})
    assert r.status_code == 200
    t = r.text
    assert "Porzioni: 4 → scalata a 6" in t
    assert "- 750 g mascarpone" in t and "- 6 uova" in t and "cacao amaro q.b." in t
    assert "- ¾ cucchiaino cannella" in t
    assert "Fruste elettriche ✓" in t
    plain = client.get("/ricette/leggi", params={"ricetta": "tiramisu", "parte": "ingredienti"}).text
    assert "- 0,5 cucchiaino di cannella" in plain and "Porzioni: 4" in plain and "Procedimento" not in plain
    only = client.get("/ricette/leggi", params={"ricetta": "tiramisu", "parte": "passaggi"}).text
    assert "Montare" in only and "mascarpone" not in only


def test_resolve_recipe_ambiguous_and_missing(client, fake):
    fake.add_recipe("Pesto alla genovese")
    fake.add_recipe("Pesto di pistacchi")
    r = client.get("/ricette/leggi", params={"ricetta": "pesto"})
    assert r.status_code == 409 and "pesto-di-pistacchi" in r.text
    r = client.get("/ricette/leggi", params={"ricetta": "carbonara"})
    assert r.status_code == 404


def test_cerca_and_suggerisci(client, fake):
    assert "vuoto" in client.get("/ricette").text
    fake.add_recipe("Ossobuco", 4, tools=[fake._tool("Pentola a pressione")])
    assert "ossobuco" in client.get("/ricette", params={"q": "osso"}).text
    s = client.get("/ricette/suggerimenti").text
    assert "Ossobuco" in s and "mancano: Pentola a pressione" in s


def test_aggiorna_ricetta_only_given_fields(client, fake):
    fake.add_recipe("Vitello tonnato", 4, [{"quantity": 1, "note": "kg girello"}])
    r = client.post("/ricette/aggiorna", json={"ricetta": "vitello-tonnato", "porzioni": 6,
                                                 "note": ["Vino: Arneis"]})
    assert r.status_code == 200 and "porzioni" in r.text and "note" in r.text
    patch = [c for c in fake.calls if c[0] == "PATCH"][-1][2]
    assert set(patch) == {"recipeServings", "recipeYield", "notes"}
    assert client.post("/ricette/aggiorna", json={"ricetta": "vitello-tonnato"}).status_code == 422


def test_importa_and_anteprima(client, fake):
    r = client.post("/ricette/importa", json={"url": "https://www.seriouseats.com/x", "tag": ["Da provare"]})
    assert r.status_code == 200 and "Importata" in r.text
    rec = fake.recipes["ricetta-importata"]
    assert [t["slug"] for t in rec["tags"]] == ["da-provare"]
    assert client.post("/ricette/importa", json={"url": "file:///etc/passwd"}).status_code == 422
    # test-scrape answers with the page's schema.org Recipe (verified on mealie:nightly)
    fake.scrape = {"@type": "Recipe", "name": "Boeuf bourguignon", "recipeYield": ["6", "6 personnes"],
                   "totalTime": "PT3H30M", "recipeIngredient": ["1,5 kg de paleron", "75 cl de vin rouge"],
                   "recipeInstructions": [{"@type": "HowToSection", "name": "Marinade",
                                           "itemListElement": [{"@type": "HowToStep", "text": "Mariner"}]},
                                          "Cuire\nServir"]}
    a = client.get("/ricette/anteprima", params={"url": "https://www.marmiton.org/b"}).text
    assert "# Boeuf bourguignon" in a and "Resa: 6 personnes" in a and "Totale 3 h 30 min" in a
    assert "- 1,5 kg de paleron" in a and "[Marinade]" in a and "1. Mariner" in a and "3. Servir" in a
    assert "non salvata" in a
    assert not [c for c in fake.calls if c[1] == "/recipes" and c[0] == "POST"]
    fake.scrape = "recipe_scrapers was unable to scrape this URL"
    a = client.get("/ricette/anteprima", params={"url": "https://www.giallozafferano.it/x"}).text
    assert "read_url" in a and "crea_ricetta" in a
    fake.import_fails = True
    r = client.post("/ricette/importa", json={"url": "https://www.seriouseats.com/y"})
    assert r.status_code == 422 and "read_url" in r.text


# ── arithmetic ──────────────────────────────────────────────────────────────

def test_scala_porzioni_free_lines_and_recipe(client, fake):
    r = client.get("/cucina/scala", params={"ingredienti": "200 g farina; 2 uova", "da": 4, "a": 2})
    assert r.status_code == 200 and "- 100 g farina" in r.text and "- 1 uova" in r.text
    assert client.get("/cucina/scala", params={"ingredienti": "200 g farina", "a": 2}).status_code == 422
    fake.add_recipe("Crêpes", 4, [{"quantity": 250, "note": "ml latte"}])
    assert "500 ml latte" in client.get("/cucina/scala", params={"ricetta": "crepes", "a": 8}).text


def test_converti(client):
    assert client.get("/cucina/converti", params={"quantita": 1, "da": "cup", "a": "g",
                                                  "ingrediente": "zucchero"}).text.startswith("1 tazza = 205 g")
    r = client.get("/cucina/converti", params={"quantita": 1, "da": "cup", "a": "g"})
    assert r.status_code == 422


# ── kitchen tools ───────────────────────────────────────────────────────────

def test_strumenti_add_remove(client, fake):
    fake._tool("Forno")                         # in the catalogue, not owned
    assert "nessuno registrato" in client.get("/strumenti").text
    r = client.post("/strumenti/aggiungi", json={"nomi": ["forno", "Termometro a sonda", "Forno"]})
    assert "Aggiunti alla cucina: Forno, Termometro a sonda" in r.text and "Già presenti: Forno" in r.text
    assert all(HH in t["householdsWithTool"] for t in fake.tools)
    assert "In cucina (2): Forno, Termometro a sonda" in client.get("/strumenti").text
    r = client.post("/strumenti/rimuovi", json={"nomi": ["Forno", "Abbattitore"]})
    assert "Tolti dalla cucina: Forno" in r.text and "Abbattitore" in r.text
    assert len(fake.tools) == 2                 # removing never deletes from the catalogue
    assert "Forno" in client.get("/strumenti", params={"tutti": True}).text


# ── meal plan ───────────────────────────────────────────────────────────────

def test_menu_flow(client, fake):
    fake.add_recipe("Risotto alla milanese")
    r = client.post("/menu/aggiungi", json={"data": "2026-10-12", "tipo": "cena", "ricetta": "Risotto alla milanese"})
    assert r.status_code == 200 and "lunedì 2026-10-12, cena: Risotto alla milanese [id 1]" in r.text
    r = client.post("/menu/aggiungi", json={"data": "2026-10-12", "tipo": "pranzo", "titolo": "Insalata",
                                            "nota": "veloce"})
    assert "[id 2]" in r.text
    assert client.post("/menu/aggiungi", json={"data": "2026-10-12", "tipo": "brunch",
                                               "titolo": "x"}).status_code == 422
    m = client.get("/menu", params={"dal": "2026-10-12", "al": "2026-10-13"}).text
    assert m.index("pranzo: Insalata — veloce") < m.index("cena: Risotto alla milanese")
    r = client.post("/menu/rimuovi", json={"id": 2})
    assert "Tolto dal menu" in r.text and len(fake.plans) == 1
    assert client.post("/menu/rimuovi", json={"id": 99}).status_code == 404


# ── shopping list ───────────────────────────────────────────────────────────

def test_spesa_flow(client, fake):
    assert "la creo alla prima aggiunta" in client.get("/spesa").text
    r = client.post("/spesa/aggiungi", json={"voci": ["3 limoni", "200 g burro", "basilico"]})
    assert r.status_code == 200 and "Lista «Spesa»" in r.text
    assert [x["name"] for x in fake.lists] == ["Spesa"]
    r = client.post("/spesa/aggiungi", json={"voci": ["2 limoni", "basilico"]})
    assert "quantità aggiornate: 5 limoni" in r.text
    assert len(fake.items) == 3
    lst = client.get("/spesa").text
    assert "3 da prendere" in lst and "200 g burro" in lst
    r = client.post("/spesa/spunta", json={"voci": ["limoni", "burro"]})
    assert "Spuntate: 5 limoni, 200 g burro" in r.text
    code = next(i["id"][:8] for i in fake.items if i["note"] == "basilico")
    r = client.post("/spesa/spunta", json={"voci": [f"[{code}]", "zucchine"]})
    assert "basilico" in r.text and "Non trovate: zucchine" in r.text
    r = client.post("/spesa/spunta", json={"voci": ["limoni"], "spuntato": False})
    assert "Rimesse in lista: 5 limoni" in r.text
    r = client.post("/spesa/svuota", json={})
    assert "eliminate 2 voci, ne restano 1" in r.text
    r = client.post("/spesa/svuota", json={"solo_spuntati": False})
    assert "eliminate 1 voci" in r.text and fake.items == []


def test_spesa_ambiguous_and_lists(client, fake):
    client.post("/spesa/aggiungi", json={"voci": ["pomodori ciliegini", "pomodori San Marzano"]})
    r = client.post("/spesa/spunta", json={"voci": ["pomodori"]})
    assert "Ambigue" in r.text and not any(i["checked"] for i in fake.items)
    fake.lists.append({"id": "other", "name": "Brico"})
    assert client.get("/spesa").status_code == 200          # «Spesa» is still the default
    assert client.get("/spesa", params={"lista": "Mercato"}).status_code == 404


def test_ricetta_alla_spesa_scaled(client, fake):
    fake.add_recipe("Carbonara", 4, [{"quantity": 320, "note": "g spaghetti"},
                                     {"quantity": 150, "note": "g guanciale"}])
    r = client.post("/spesa/ricetta", json={"ricetta": "carbonara", "porzioni": 2})
    assert r.status_code == 200 and "(×0,5)" in r.text
    assert sorted(i["quantity"] for i in fake.items) == [75, 160]


def test_mealie_errors_are_readable(client, fake):
    fake.recipes.clear()
    r = client.post("/spesa/ricetta", json={"ricetta": "nessuna"})
    assert r.status_code == 404 and "nessuna ricetta" in r.text


@pytest.mark.parametrize("path", ["/ricette", "/strumenti", "/spesa", "/menu"])
def test_bad_token_is_a_clear_error(client, path):
    r = client.get(path, headers={"X-Connector-Token": "wrong"})
    assert r.status_code == 502 and "Moduli collegati" in r.text


# Code review 2026-10-23 #8: the recipe URL was checked with a regex only, so
# http://127.0.0.1/… or a name resolving to a LAN address went to Mealie's
# scraper, which fetches it from inside the server network.
@pytest.mark.parametrize("url", ["http://127.0.0.1/ricetta", "http://169.254.169.254/latest/meta-data",
                                 "http://192.168.0.20:8080/x", "https://intranet.lan/r"])
def test_recipe_urls_to_private_hosts_are_refused(client, fake, monkeypatch, url):
    from chef_agent import video

    async def resolve(host, port):
        return {"10.0.0.5"} if host.endswith(".lan") else {"93.184.216.34"}
    monkeypatch.setattr(video, "_resolve", resolve)
    n = len(fake.calls)
    assert client.get("/ricette/anteprima", params={"url": url}).status_code == 422
    assert client.post("/ricette/importa", json={"url": url}).status_code == 422
    assert len(fake.calls) == n, "the URL reached Mealie"
