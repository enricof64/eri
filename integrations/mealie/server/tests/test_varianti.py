# SPDX-License-Identifier: AGPL-3.0-only
"""Recipe variants («rendila gourmet»): a new recipe linked to the original,
which is never written to."""
import copy

from conftest import HH

CARBONARA = dict(ingredients=[{"quantity": 200, "note": "g spaghetti"}, {"quantity": 3, "note": "tuorli"},
                              {"quantity": 100, "note": "g guanciale"}],
                 steps=["Rosola il guanciale.", "Manteca fuori dal fuoco."])
GOURMET = {"ricetta": "carbonara", "cosa_cambia": "Tuorli a 63 °C e guanciale croccante: crema stabile, più contrasto.",
           "ingredienti": ["# Crema", "160 g spaghettoni", "4 tuorli", "120 g guanciale", "40 g pecorino romano"],
           "passaggi": ["Cuoci i tuorli a 63 °C per 45 min.", "Guanciale in padella fredda fino a croccante."],
           "note": ["Vino: Frascati Superiore", "Impiattamento: nido alto, guanciale sopra"],
           "tag": ["Primi"]}


def _orig(fake):
    r = fake.add_recipe("Carbonara", 2, **CARBONARA)
    r["tags"] = [{"id": "t1", "name": "Romana", "slug": "romana"}]
    r["tools"] = [fake._tool("Padella", [HH])]
    return r


def test_crea_variante_leaves_the_original_untouched(client, fake):
    orig = _orig(fake)
    before = copy.deepcopy(orig)
    r = client.post("/ricette/variante", json=GOURMET)
    assert r.status_code == 200, r.text
    assert fake.recipes["carbonara"] == before
    # no write of any kind reached the original's URL
    assert not [c for c in fake.calls if c[1] == "/recipes/carbonara" and c[0] != "GET"]
    slug = "carbonara-versione-gourmet"
    assert f"(slug: {slug})" in r.text and f"https://mealie.example/g/home/r/{slug}" in r.text
    v = fake.recipes[slug]
    assert v["name"] == "Carbonara — versione gourmet"
    assert v["extras"]["variante_di"] == "carbonara" and v["extras"]["variante_di_nome"] == "Carbonara"
    assert v["extras"]["cosa_cambia"].startswith("Tuorli a 63")
    assert [t["slug"] for t in v["tags"]] == ["romana", "primi", "variante", "gourmet"]
    assert v["notes"][0]["title"] == "Variante di" and "slug: carbonara" in v["notes"][0]["text"]
    assert "https://mealie.example/g/home/r/carbonara" in v["notes"][0]["text"]
    assert v["notes"][1] == {"title": "Cosa cambia", "text": GOURMET["cosa_cambia"]}
    assert v["notes"][2] == {"title": "Vino", "text": "Frascati Superiore"}
    assert v["recipeIngredient"][0]["title"] == "Crema" and v["recipeIngredient"][0]["quantity"] == 160
    assert len(v["recipeInstructions"]) == 2
    assert v["recipeServings"] == 2                       # the original's, none given
    assert [t["name"] for t in v["tools"]] == ["Padella"]  # the original's, none given
    # the original points to the variant only through a comment
    assert len(fake.comments) == 1 and fake.comments[0]["recipeId"] == orig["id"]
    assert slug in fake.comments[0]["text"]


def test_crea_variante_custom_label_and_no_gourmet_tag(client, fake):
    _orig(fake)
    r = client.post("/ricette/variante", json=dict(GOURMET, etichetta="versione light", gourmet=False,
                                                   porzioni=4, strumenti=["Roner"]))
    assert r.status_code == 200, r.text
    v = fake.recipes["carbonara-versione-light"]
    assert "gourmet" not in [t["slug"] for t in v["tags"]] and v["recipeServings"] == 4
    assert [t["name"] for t in v["tools"]] == ["Roner"]


def test_crea_variante_survives_a_refused_comment(client, fake):
    orig = _orig(fake)
    before = copy.deepcopy(orig)
    fake.comments_fail = True
    r = client.post("/ricette/variante", json=GOURMET)
    assert r.status_code == 200, r.text
    assert "solo nella variante" in r.text
    assert fake.recipes["carbonara-versione-gourmet"]["extras"]["variante_di"] == "carbonara"
    assert fake.recipes["carbonara"] == before


def test_crea_variante_refuses_incomplete_or_same_name(client, fake):
    _orig(fake)
    n = len(fake.recipes)
    assert client.post("/ricette/variante", json=dict(GOURMET, passaggi=[])).status_code == 422
    assert client.post("/ricette/variante", json=dict(GOURMET, cosa_cambia=" ")).status_code == 422
    assert client.post("/ricette/variante", json=dict(GOURMET, nome="carbonara")).status_code == 422
    assert client.post("/ricette/variante", json=dict(GOURMET, ricetta="lasagne")).status_code == 404
    assert len(fake.recipes) == n


def test_varianti_ricetta_both_ways(client, fake):
    _orig(fake)
    fake.add_recipe("Amatriciana", 2)
    assert "non ha varianti" in client.get("/ricette/varianti", params={"ricetta": "carbonara"}).text
    client.post("/ricette/variante", json=GOURMET)
    client.post("/ricette/variante", json=dict(GOURMET, etichetta="da chef", cosa_cambia="Spuma di pecorino."))
    client.post("/ricette/variante", json=dict(GOURMET, ricetta="amatriciana", cosa_cambia="Altro."))
    t = client.get("/ricette/varianti", params={"ricetta": "carbonara"}).text
    assert "Varianti di «Carbonara» (2)" in t
    assert "carbonara-versione-gourmet" in t and "carbonara-da-chef" in t and "Spuma di pecorino" in t
    assert "amatriciana" not in t
    t = client.get("/ricette/varianti", params={"ricetta": "carbonara-da-chef"}).text
    assert "è una variante di «Carbonara» (slug: carbonara)" in t and "Spuma di pecorino" in t
    assert "Altre varianti dell'originale (1)" in t and "carbonara-versione-gourmet" in t


def test_variants_act_as_the_caller(client, fake, made, monkeypatch):
    _orig(fake)
    bob = {"X-Brain-User": "bob", "X-Connector-Token": "tok-bob"}
    assert client.post("/ricette/variante", json=GOURMET, headers=bob).status_code == 200
    assert client.get("/ricette/varianti", params={"ricetta": "carbonara"}, headers=bob).status_code == 200
    assert {m._client.headers["authorization"] for _, _, m in made} == {"Bearer tok-bob"}
    # without the person, or without the key once set, nothing reaches Mealie
    fake.calls.clear()
    for h in ({"X-Brain-User": ""}, {"X-Connector-Token": ""}):
        assert client.post("/ricette/variante", json=GOURMET, headers=h).status_code == 401
        assert client.get("/ricette/varianti", params={"ricetta": "carbonara"}, headers=h).status_code == 401
    monkeypatch.setenv("CHEF_API_KEY", "s3cret")
    assert client.post("/ricette/variante", json=GOURMET).status_code == 401
    assert client.get("/ricette/varianti", params={"ricetta": "carbonara"}).status_code == 401
    assert fake.calls == []
    r = client.post("/ricette/variante", json=dict(GOURMET, etichetta="bis"),
                    headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 200, r.text
