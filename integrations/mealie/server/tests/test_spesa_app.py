# SPDX-License-Identifier: AGPL-3.0-only
"""`/app/spesa/*`: the shopping list as JSON for ERI Task (SPEC §36.10).

Hidden from the OpenAPI document (not tools), same `caller` rule as every
Mealie operation: the person's own token, never anybody else's.
"""
from conftest import ACCOUNTS  # noqa: F401  (documents the fake's accounts)

FRUTTA = {"id": "lab-frutta", "name": "Frutta e verdura", "color": "#43A047"}
LATTE = {"id": "lab-latte", "name": "Latticini", "color": "#1E88E5"}


def _setup(fake):
    fake.foods = [{"id": "f-patate", "name": "patate", "labelId": FRUTTA["id"], "label": FRUTTA},
                  {"id": "f-burro", "name": "burro", "labelId": LATTE["id"], "label": LATTE}]


def test_hidden_from_the_tools(client):
    doc = client.get("/openapi.json").json()
    assert not [p for p in doc["paths"] if p.startswith("/app/")]


def test_needs_the_callers_token(client):
    r = client.get("/app/spesa", headers={"X-Connector-Token": ""})
    assert r.status_code == 401
    r = client.get("/app/spesa", headers={"X-Connector-Token": "wrong"})
    assert r.status_code == 502 and "ricollegato" in r.json()["detail"]


def test_empty_then_add_creates_the_default_list(client, fake):
    _setup(fake)
    assert client.get("/app/spesa").json() == {"list": None, "items": [], "unchecked": 0}
    r = client.post("/app/spesa/voci", json={"voci": ["2 kg patate", "200 g burro", "3 limoni", "basilico"]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["list"]["name"] == "Spesa" and d["unchecked"] == 4
    by = {i["text"]: i for i in d["items"]}
    # food recognised by Mealie's parser: linked (label = aisle), quantity and unit parsed
    pat = next(i for i in d["items"] if i["food"] == "patate")
    assert pat["label"]["name"] == "Frutta e verdura" and pat["quantity"] == 2
    sent = next(i for i in fake.items if i.get("foodId") == "f-patate")
    assert sent["unitId"] == "u-kg" and sent["labelId"] == FRUTTA["id"]
    # unknown food: the chef's own parse, free text with its quantity
    assert by["3 limoni"]["label"] is None and by["3 limoni"]["quantity"] == 3
    assert "basilico" in by
    # a second «2 limoni» sums the open free-text voce, «basilico» again is not duplicated
    d = client.post("/app/spesa/voci", json={"voci": ["2 limoni", "basilico"]}).json()
    assert {i["text"] for i in d["items"]} >= {"5 limoni", "basilico"} and len(d["items"]) == 4


def test_parser_down_falls_back(client, fake):
    _setup(fake)
    fake.parser_down = True
    d = client.post("/app/spesa/voci", json={"voci": ["2 kg patate"]}).json()
    assert d["items"][0]["food"] is None and d["items"][0]["text"] == "2 kg patate"


def test_loose_parser_match_is_refused(client, fake):
    fake.foods = [{"id": "f-x", "name": "zucchero", "labelId": None}]
    fake.lists.append({"id": "L", "name": "Spesa"})
    orig = fake.handler

    def loose(req):                    # a parser that matches a food not in the text
        if req.url.path == "/api/parser/ingredient":
            import httpx
            return httpx.Response(200, json={"ingredient": {"quantity": 1, "food": fake.foods[0], "note": ""}})
        return orig(req)
    fake.handler = loose
    d = client.post("/app/spesa/voci", json={"voci": ["1 sale"]}).json()
    assert d["items"][0]["food"] is None and not fake.items[0].get("foodId")


def test_check_delete_clear_and_unknown_ids(client, fake):
    d = client.post("/app/spesa/voci", json={"voci": ["latte", "pane", "uova"]}).json()
    lid = d["list"]["id"]
    ids = {i["text"]: i["id"] for i in d["items"]}
    d = client.post("/app/spesa/spunta", json={"lista": lid, "ids": [ids["latte"], ids["pane"], "gone"]}).json()
    assert d["unchecked"] == 1 and {i["text"] for i in d["items"] if i["checked"]} == {"latte", "pane"}
    d = client.post("/app/spesa/spunta", json={"lista": lid, "ids": [ids["pane"]], "checked": False}).json()
    assert d["unchecked"] == 2
    d = client.post("/app/spesa/elimina", json={"lista": lid, "ids": [ids["uova"], "gone"]}).json()
    assert {i["text"] for i in d["items"]} == {"latte", "pane"}
    d = client.post("/app/spesa/svuota", json={"lista": lid}).json()
    assert [i["text"] for i in d["items"]] == ["pane"]


LA, LB, LC = ("00000000-0000-4000-8000-00000000000%d" % i for i in (1, 2, 3))   # Mealie ids are UUIDs


def test_lists_default_and_other_households(client, fake):
    fake.lists += [{"id": LA, "name": "Brico"}, {"id": LB, "name": "Spesa"},
                   {"id": LC, "name": "Di Bob", "hh": "bob"}]
    d = client.get("/app/spesa/liste").json()
    assert [x["name"] for x in d["lists"]] == ["Brico", "Spesa"] and d["default_id"] == LB
    assert client.get("/app/spesa").json()["list"]["id"] == LB
    assert client.get("/app/spesa", params={"lista": LA}).json()["list"]["name"] == "Brico"
    # a list of another household is not reachable with this person's token
    assert client.get("/app/spesa", params={"lista": LC}).status_code == 404
    assert client.post("/app/spesa/svuota", json={"lista": LC}).status_code == 404


def test_labels_order_and_recipe_links(client, fake):
    fake.lists.append({"id": "L", "name": "Spesa",
                       "labelSettings": [{"labelId": LATTE["id"], "position": 0},
                                         {"labelId": FRUTTA["id"], "position": 1}],
                       "recipeReferences": [{"recipeId": "r1", "recipe": {"id": "r1", "name": "Carbonara",
                                                                          "slug": "carbonara"}}]})
    fake.items += [
        {"id": "i1", "shoppingListId": "L", "checked": False, "quantity": 150, "note": "",
         "food": {"name": "guanciale"}, "unit": {"name": "g"}, "label": {"id": FRUTTA["id"], "name": "Frutta e verdura"},
         "recipeReferences": [{"recipeId": "r1", "recipeQuantity": 1}]},
        {"id": "i2", "shoppingListId": "L", "checked": False, "quantity": 1, "note": "",
         "food": {"name": "latte"}, "label": LATTE, "position": 3},
    ]
    d = client.get("/app/spesa").json()
    by = {i["id"]: i for i in d["items"]}
    assert by["i1"]["recipes"] == [{"id": "r1", "name": "Carbonara", "slug": "carbonara",
                                    "url": "https://mealie.example/g/home/r/carbonara"}]
    assert by["i1"]["label"]["position"] == 1 and by["i2"]["label"]["position"] == 0
    assert by["i1"]["text"] == "150 g guanciale" and by["i2"]["recipes"] == []
