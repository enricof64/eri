# SPDX-License-Identifier: AGPL-3.0-only
"""Schede alimenti (`info_alimento`) e abbinamenti (`abbinamenti`): USDA FDC e
Open Food Facts sono finti (MockTransport), la cache è su una cartella tmp."""
import httpx
import pytest

from chef_agent import alimenti, build_manuale, sapere

FDC_PUMPKIN = {"foods": [
    {"fdcId": 999, "description": "Pumpkin, cooked", "dataType": "SR Legacy", "foodNutrients": []},
    {"fdcId": 168448, "description": "Pumpkin, raw", "dataType": "SR Legacy", "foodNutrients": [
        {"nutrientNumber": "208", "nutrientName": "Energy", "unitName": "KCAL", "value": 26},
        {"nutrientNumber": "268", "nutrientName": "Energy", "unitName": "kJ", "value": 109},
        {"nutrientNumber": "203", "nutrientName": "Protein", "unitName": "G", "value": 1.0},
        {"nutrientNumber": "204", "nutrientName": "Total lipid (fat)", "unitName": "G", "value": 0.1},
        {"nutrientNumber": "205", "nutrientName": "Carbohydrate", "unitName": "G", "value": 6.5},
        {"nutrientNumber": "269", "nutrientName": "Sugars", "unitName": "G", "value": 2.76},
        {"nutrientNumber": "291", "nutrientName": "Fiber", "unitName": "G", "value": 0.5},
        {"nutrientNumber": "307", "nutrientName": "Sodium, Na", "unitName": "MG", "value": 1},
        {"nutrientNumber": "255", "nutrientName": "Water", "unitName": "G", "value": 91.6}]}]}

OFF_PRODUCT = {"code": "3017620422003", "product_name_it": "Crema alle nocciole", "brands": "Acme Foods",
               "allergens_tags": ["en:milk", "en:nuts", "en:soybeans"], "traces_tags": [],
               "nutriments": {"energy-kcal_100g": 539, "fat_100g": 30.9, "sugars_100g": 56.3, "salt_100g": 0.107},
               "nutriscore_grade": "e"}


class FakeWeb:
    def __init__(self):
        self.calls = []
        self.fdc_down = False

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if req.url.host == "api.nal.usda.gov":
            if self.fdc_down:
                raise httpx.ConnectError("down", request=req)
            assert req.url.params["api_key"] in ("DEMO_KEY", "k-test")
            assert req.url.params["dataType"] == "Foundation,SR Legacy"
            return httpx.Response(200, json=FDC_PUMPKIN if "Pumpkin" in req.url.params["query"]
                                  else {"foods": []})
        if req.url.host == "world.openfoodfacts.org":
            assert req.headers["user-agent"].startswith("ERI-Chef/")
            if req.url.path == "/cgi/search.pl":
                return httpx.Response(200, json={"products": [OFF_PRODUCT]})
            if req.url.path == "/api/v2/product/3017620422003.json":
                return httpx.Response(200, json={"status": 1, "product": OFF_PRODUCT})
            return httpx.Response(404, json={"status": 0})
        raise AssertionError(f"rete non prevista: {req.url}")


@pytest.fixture(autouse=True)
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("CHEF_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("FDC_API_KEY", raising=False)
    sapere.reset()
    w = FakeWeb()
    alimenti.TRANSPORT = httpx.MockTransport(w.handler)
    yield w
    alimenti.TRANSPORT = None
    sapere.reset()


def fdc_calls(w):
    return [c for c in w.calls if c.url.host == "api.nal.usda.gov"]


# ── tabelle curate ───────────────────────────────────────────────────────────

def test_months_text():
    assert alimenti.months_text([9, 10, 11, 12, 1]) == "settembre–gennaio"
    assert alimenti.months_text([3, 4, 5, 6]) == "marzo–giugno"
    assert alimenti.months_text(list(range(1, 13))) == "tutto l'anno"
    assert alimenti.months_text([1, 2, 3, 4, 9, 10, 11, 12]) == "settembre–aprile"
    assert alimenti.months_text([3, 4, 12]) == "dicembre, marzo–aprile" or \
        alimenti.months_text([3, 4, 12]) == "marzo–aprile, dicembre"


@pytest.mark.parametrize("nome, key", [
    ("zucca", "zucca"), ("Pomodorini", "pomodori"), ("costata di manzo", "manzo"), ("acciughe", "alici"),
    ("burrata", "mozzarella"), ("burro", "burro"), ("petto di pollo", "pollo"), ("Spigola", "branzino"),
    ("nutella", None)])
def test_resolve(nome, key):
    assert alimenti.resolve(nome) == key


def test_table_is_consistent():
    meta = alimenti.foods_meta()
    for k, e in alimenti.foods().items():
        assert e["cat"] in meta["categorie"], k
        assert all(1 <= m <= 12 for m in e.get("mesi", [])), k
        for code in alimenti.foods_meta()["categorie"][e["cat"]].get("all", []) + e.get("all", []):
            assert code in meta["allergeni_ue"], (k, code)
    for ing, lst in alimenti.pairings()["abbinamenti"].items():
        for partner, tipo, why in lst:
            assert tipo in alimenti.TIPI and why, (ing, partner)


# ── info_alimento ────────────────────────────────────────────────────────────

def test_info_alimento_curated_plus_usda(client, web):
    r = client.get("/alimenti/info", params={"nome": "zucca"})
    assert r.status_code == 200, r.text
    t = r.text
    assert t.startswith("# Zucca (verdura)")
    assert "Stagione in Italia: settembre–gennaio" in t
    assert "nessuno dei 14 allergeni" in t
    assert "Conservazione:" in t and "tortelli" in t.lower()
    assert "26 kcal" in t and "proteine 1 g" in t and "zuccheri 2,8 g" in t
    assert "Pumpkin, raw" in t                                    # il descrittore esatto, non il primo
    assert "fdc.nal.usda.gov/food-details/168448" in t and "pubblico dominio" in t
    assert len(fdc_calls(web)) == 1
    client.get("/alimenti/info", params={"nome": "zucca"})
    assert len(fdc_calls(web)) == 1                               # dalla cache su disco


def test_info_alimento_allergens_from_category(client):
    t = client.get("/alimenti/info", params={"nome": "vongole"}).text
    assert "Allergeni UE: molluschi" in t
    t = client.get("/alimenti/info", params={"nome": "pecorino"}).text
    assert "Allergeni UE: latte e lattosio" in t


def test_info_alimento_usda_down_is_not_cached(client, web):
    web.fdc_down = True
    t = client.get("/alimenti/info", params={"nome": "zucca"}).text
    assert "non disponibile" in t and "Stagione in Italia" in t
    web.fdc_down = False
    t = client.get("/alimenti/info", params={"nome": "zucca"}).text
    assert "26 kcal" in t


def test_info_alimento_uses_fdc_api_key(client, web, monkeypatch):
    monkeypatch.setenv("FDC_API_KEY", "k-test")
    client.get("/alimenti/info", params={"nome": "zucca"})
    assert fdc_calls(web)[0].url.params["api_key"] == "k-test"


def test_info_alimento_packaged_product_via_open_food_facts(client, web):
    t = client.get("/alimenti/info", params={"nome": "crema acme"}).text
    assert "non è nella tabella" in t
    assert "Crema alle nocciole (Acme Foods) [3017620422003]" in t
    assert "allergeni: latte, frutta a guscio, soia" in t
    assert "539 kcal" in t and "Nutri-Score E" in t
    assert "ODbL" in t and "Open Food Facts" in t
    assert not fdc_calls(web)


def test_info_alimento_barcode(client, web):
    t = client.get("/alimenti/info", params={"nome": "3017620422003"}).text
    assert "Crema alle nocciole" in t
    assert any(c.url.path == "/api/v2/product/3017620422003.json" for c in web.calls)


def test_info_alimento_stagione(client, web):
    t = client.get("/alimenti/info", params={"nome": "stagione", "mese": 10}).text
    assert t.startswith("Di stagione in Italia a ottobre")
    assert "zucca" in t and "castagne" in t and "fragole" not in t
    assert not web.calls


def test_info_alimento_needs_person(client):
    assert client.get("/alimenti/info", params={"nome": "zucca"},
                      headers={"X-Brain-User": "", "X-Connector-Token": ""}).status_code == 401


# ── abbinamenti ──────────────────────────────────────────────────────────────

def test_abbinamenti_curated(client):
    t = client.get("/alimenti/abbinamenti", params={"ingrediente": "zucca"}).text
    assert t.startswith("Abbinamenti per «zucca»")
    assert "salvia — classico" in t and "amaretti" in t
    assert "Tortelli di zucca" in t
    assert "Fonti: tabella curata ERI Chef" in t


def test_abbinamenti_synonym_and_reasons(client):
    t = client.get("/alimenti/abbinamenti", params={"ingrediente": "pomodorini", "limite": 20}).text
    assert "Abbinamenti per «pomodoro»" in t
    assert "acciughe — sinergia umami" in t
    assert "fragole — aromi in comune" in t
    assert "Caprese" in t


def test_abbinamenti_unknown(client):
    t = client.get("/alimenti/abbinamenti", params={"ingrediente": "kumquat"}).text
    assert "Non ho abbinamenti" in t and "cerca_manuale" in t


def test_abbinamenti_with_flavorgraph(client):
    nodes = ("node_id,name,id,node_type,is_hub\n1,pumpkin,,ingredient,hub\n2,sage,,ingredient,hub\n"
             "3,ginger,,ingredient,hub\n10,\"2,3-butanedione\",123.0,compound,no_hub\n"
             "11,linalool,456.0,compound,no_hub\n")
    edges = ("id_1,id_2,score,edge_type\n1,2,0.40,ingr-ingr\n1,3,0.20,ingr-ingr\n"
             "1,10,1,ingr-fcomp\n2,10,1,ingr-fcomp\n1,11,1,ingr-fcomp\n2,11,1,ingr-fcomp\n")
    pairs = build_manuale.flavorgraph_pairs(nodes, edges)
    assert ("pumpkin", "sage", 0.40, 2) in pairs
    build_manuale.store_flavorgraph(sapere.get(), pairs)
    build_manuale.store_flavorgraph(sapere.get(), pairs)          # idempotente
    t = client.get("/alimenti/abbinamenti", params={"ingrediente": "zucca"}).text
    assert "FlavorGraph" in t and "salvia (2 composti aromatici in comune)" in t and "ginger" in t
    assert "Apache-2.0" in t
    assert t.index("salvia (2") < t.index("ginger")
