# SPDX-License-Identifier: AGPL-3.0-only
"""V3-H1: a model- or app-supplied id never becomes a path segment of the
upstream call (`../users/self` would be sent with the caller's Mealie token)."""
import httpx
import pytest

from chef_agent.mealie import Mealie, MealieError

EVIL = ["../users/self", "..", "../../admin/users", "a/b", "a?x=1", "%2e%2e/users", "a#b", "a b"]
UUID = "7d6ad7a5-0a21-4f0b-9d3e-6d2f1c1b9a11"


def escaped(fake):
    """Upstream calls that left /recipes/* or /households/shopping/lists/* ."""
    ok = ("/recipes", "/households/shopping", "/organizers", "/households/mealplans", "/users/self",
          "/parser", "/comments")
    return [(m, p) for m, p, _ in fake.calls if not p.startswith(ok)]


@pytest.mark.parametrize("ref", ["../users/self", "../../admin/users", "..", "a/b", "a?x=1"])
def test_recipe_reference_cannot_walk_out_of_recipes(client, fake, ref):
    # `/recipes/../users/self` is normalised by httpx to `/users/self`: it must never be requested
    r = client.get("/ricette/leggi", params={"ricetta": ref})
    assert r.status_code in (404, 409, 422), r.text
    assert [p for _, p, _ in fake.calls if p == "/users/self"] == []
    assert escaped(fake) == []


def test_a_name_with_spaces_or_capitals_still_resolves(client, fake):
    fake.add_recipe("Pasta alla Carbonara")
    r = client.get("/ricette/leggi", params={"ricetta": "Pasta alla Carbonara"})
    assert r.status_code == 200 and "Carbonara" in r.text
    r = client.get("/ricette/leggi", params={"ricetta": "pasta-alla-carbonara"})
    assert r.status_code == 200


@pytest.mark.parametrize("lista", EVIL)
def test_shopping_list_id_from_the_app_is_validated(client, fake, lista):
    for r in (client.get("/app/spesa", params={"lista": lista}),
              client.post("/app/spesa/spunta", json={"lista": lista, "ids": ["x"], "checked": True}),
              client.post("/app/spesa/elimina", json={"lista": lista, "ids": ["x"]}),
              client.post("/app/spesa/svuota", json={"lista": lista}),
              client.post("/app/spesa/voci", json={"lista": lista, "voci": ["latte"]})):
        assert r.status_code in (404, 422), (lista, r.status_code, r.text)
    assert [c for c in fake.calls if c[1] != "/users/self"] == []
    assert escaped(fake) == []


def test_a_real_list_id_still_works(client, fake):
    lst = {"id": UUID, "name": "Spesa", "hh": "family"}
    fake.lists.append(lst)
    r = client.get("/app/spesa", params={"lista": UUID})
    assert r.status_code == 200 and r.json()["list"]["id"] == UUID


def _sync(fn):
    """Run an async test with asyncio.run (the CI lock has no pytest-asyncio plugin)."""
    import asyncio
    import functools

    @functools.wraps(fn)
    def run(*a, **kw):
        return asyncio.run(fn(*a, **kw))
    return run


@_sync
@pytest.mark.parametrize("bad", EVIL)
async def test_the_mealie_client_refuses_unsafe_segments(bad):
    seen = []

    def handler(req):
        seen.append(req.url.path)
        return httpx.Response(200, json={})
    m = Mealie("http://mealie.test", "tok", transport=httpx.MockTransport(handler))
    try:
        for call in (m.recipe, m.shopping_list, m.mealplan, m.delete_mealplan):
            with pytest.raises(MealieError) as e:
                await call(bad)
            assert e.value.status == 422
        with pytest.raises(MealieError):
            await m.patch_recipe(bad, {})
        with pytest.raises(MealieError):
            await m.add_recipe_to_list(bad, UUID, 1)
        with pytest.raises(MealieError):
            await m.add_recipe_to_list(UUID, bad, 1)
        with pytest.raises(MealieError):
            await m.update_tool({"id": bad, "name": "x"}, [])
    finally:
        await m.aclose()
    assert seen == []


@_sync
async def test_the_mealie_client_accepts_real_ids():
    seen = []

    def handler(req):
        seen.append(str(req.url.path))
        return httpx.Response(200, json={})
    m = Mealie("http://mealie.test", "tok", transport=httpx.MockTransport(handler))
    await m.recipe("pasta-alla-carbonara")
    await m.shopping_list(UUID)
    await m.mealplan(12)
    await m.add_recipe_to_list(UUID, UUID, 2)
    await m.aclose()
    assert seen == ["/api/recipes/pasta-alla-carbonara", f"/api/households/shopping/lists/{UUID}",
                    "/api/households/mealplans/12", f"/api/households/shopping/lists/{UUID}/recipe/{UUID}"]
