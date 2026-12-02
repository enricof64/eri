# SPDX-License-Identifier: AGPL-3.0-only
"""Thin async client for the Mealie API (v2/v3, households).

Only the calls ERI Chef needs. Every request carries the API token of ONE
Mealie user — the person talking to ERI, whose token brain-assist forwards on
each call (SPEC §30.6): recipes, tools, meal plan and shopping lists are that
user's household's. One client per request, never shared between people. Verified against mealie:nightly on 2026-10-11 (throwaway
instance): tool `householdsWithTool` holds household SLUGS; PATCH /recipes/{slug}
takes a partial recipe and creates tags given by name+slug; adding a recipe to
a shopping list scales by `recipeIncrementQuantity`.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx


class MealieError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


_SEG_RX = re.compile(r"^[A-Za-z0-9_-]{1,200}$")


def seg(value: Any) -> str:
    """A slug or id as ONE path segment, or MealieError(422). httpx removes dot
    segments, so `../users/self` would otherwise leave `/recipes/` and be sent,
    with the person's token, to another Mealie endpoint (V3-H1)."""
    v = str(value)
    if not _SEG_RX.match(v):
        raise MealieError(422, "identificativo non valido (solo lettere, cifre, - e _)")
    return quote(v, safe="")


class Mealie:
    def __init__(self, base_url: str, token: str, public_url: str = "",
                 transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 45.0):
        self.base_url = base_url.rstrip("/")
        self.public_url = (public_url or base_url).rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url + "/api", transport=transport, timeout=timeout,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                     "Accept-Language": "it-IT"})
        self._self: Optional[Dict[str, Any]] = None

    async def aclose(self) -> None:
        await self._client.aclose()

    # ── plumbing ────────────────────────────────────────────────────────────

    async def _req(self, method: str, path: str, **kw: Any) -> Any:
        try:
            r = await self._client.request(method, path, **kw)
        except httpx.TimeoutException:
            raise MealieError(504, "Mealie non ha risposto in tempo")
        except httpx.HTTPError as e:
            raise MealieError(502, f"Mealie non raggiungibile: {type(e).__name__}")
        if r.status_code in (401, 403):
            raise MealieError(r.status_code, "Mealie ha rifiutato il token di questa persona: "
                             "va ricollegato in Impostazioni → Moduli collegati → Mealie")
        if r.status_code == 404:
            raise MealieError(404, "non trovato in Mealie")
        if r.status_code >= 400:
            detail = r.text[:400]
            try:
                d = r.json().get("detail")
                if d:
                    detail = str(d)[:400]
            except ValueError:
                pass
            raise MealieError(r.status_code, f"Mealie: HTTP {r.status_code}: {detail}")
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return r.text

    async def me(self) -> Dict[str, Any]:
        if self._self is None:
            self._self = await self._req("GET", "/users/self")
        return self._self

    async def household_slug(self) -> str:
        return str((await self.me()).get("householdSlug") or "")

    async def recipe_link(self, slug: str) -> str:
        group = (await self.me()).get("groupSlug") or "home"
        return f"{self.public_url}/g/{group}/r/{slug}"

    # ── recipes ─────────────────────────────────────────────────────────────

    async def search_recipes(self, search: str = "", tags: Optional[List[str]] = None,
                             tools: Optional[List[str]] = None, per_page: int = 10) -> Dict[str, Any]:
        params: Dict[str, Any] = {"perPage": per_page, "page": 1, "orderBy": "updated_at",
                                  "orderDirection": "desc"}
        if search:
            params["search"] = search
        if tags:
            params["tags"] = tags
        if tools:
            params["tools"] = tools
        return await self._req("GET", "/recipes", params=params)

    async def recipe(self, slug: str) -> Dict[str, Any]:
        return await self._req("GET", f"/recipes/{seg(slug)}")

    async def create_recipe(self, name: str) -> str:
        return str(await self._req("POST", "/recipes", json={"name": name}))

    async def patch_recipe(self, slug: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return await self._req("PATCH", f"/recipes/{seg(slug)}", json=data)

    async def add_comment(self, recipe_id: str, text: str) -> Dict[str, Any]:
        # A comment lives in its own table: the recipe itself (ingredients,
        # steps, their ids, dateUpdated) is not rewritten — verified on
        # mealie:nightly 2026-10-12, unlike a PATCH, which regenerates the
        # ingredients' referenceIds and the steps' ids.
        return await self._req("POST", "/comments", json={"recipeId": recipe_id, "text": text})

    async def import_html(self, data: str, include_tags: bool = True) -> str:
        """Create a recipe from CONTENT (a schema.org Recipe as a JSON string, or
        HTML): `POST /recipes/create/html-or-json` (verified on mealie v3.31.0).
        Mealie is never handed a URL to fetch: it would re-resolve the name and
        follow redirects from inside the Docker network (V3-C2). No `url` either:
        the page's address is set afterwards with a PATCH of `orgURL`."""
        return str(await self._req("POST", "/recipes/create/html-or-json",
                                   json={"data": data, "includeTags": include_tags}))

    async def upload_image(self, slug: str, content: bytes, ext: str) -> None:
        """`PUT /recipes/{slug}/image` (multipart: image, extension)."""
        await self._req("PUT", f"/recipes/{seg(slug)}/image", files={"image": (f"image.{ext}", content)},
                        data={"extension": ext})

    async def suggestions(self, limit: int = 10) -> Dict[str, Any]:
        return await self._req("GET", "/recipes/suggestions",
                               params={"limit": limit, "includeToolsOnHand": True,
                                       "includeFoodsOnHand": True})

    # ── tools (kitchen equipment) ───────────────────────────────────────────

    async def tools(self) -> List[Dict[str, Any]]:
        d = await self._req("GET", "/organizers/tools", params={"perPage": -1, "orderBy": "name",
                                                                  "orderDirection": "asc"})
        return list((d or {}).get("items") or [])

    async def create_tool(self, name: str, households: List[str]) -> Dict[str, Any]:
        return await self._req("POST", "/organizers/tools",
                               json={"name": name, "householdsWithTool": households})

    async def update_tool(self, tool: Dict[str, Any], households: List[str]) -> Dict[str, Any]:
        return await self._req("PUT", f"/organizers/tools/{seg(tool['id'])}",
                               json={"name": tool["name"], "householdsWithTool": households})

    # ── meal plan ───────────────────────────────────────────────────────────

    async def mealplans(self, start: str, end: str) -> List[Dict[str, Any]]:
        d = await self._req("GET", "/households/mealplans",
                            params={"start_date": start, "end_date": end, "perPage": -1,
                                    "orderBy": "date", "orderDirection": "asc"})
        return list((d or {}).get("items") or [])

    async def add_mealplan(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return await self._req("POST", "/households/mealplans", json=data)

    async def mealplan(self, entry_id: int) -> Dict[str, Any]:
        return await self._req("GET", f"/households/mealplans/{seg(entry_id)}")

    async def delete_mealplan(self, entry_id: int) -> None:
        await self._req("DELETE", f"/households/mealplans/{seg(entry_id)}")

    # ── shopping lists ──────────────────────────────────────────────────────

    async def shopping_lists(self) -> List[Dict[str, Any]]:
        d = await self._req("GET", "/households/shopping/lists", params={"perPage": -1})
        return list((d or {}).get("items") or [])

    async def shopping_list(self, list_id: str) -> Dict[str, Any]:
        return await self._req("GET", f"/households/shopping/lists/{seg(list_id)}")

    async def create_shopping_list(self, name: str) -> Dict[str, Any]:
        return await self._req("POST", "/households/shopping/lists", json={"name": name})

    async def add_items(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        return await self._req("POST", "/households/shopping/items/create-bulk", json=items)

    async def update_items(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        return await self._req("PUT", "/households/shopping/items", json=items)

    async def delete_items(self, ids: List[str]) -> None:
        await self._req("DELETE", "/households/shopping/items", params={"ids": ids})

    async def add_recipe_to_list(self, list_id: str, recipe_id: str, scale: float) -> Dict[str, Any]:
        return await self._req("POST", f"/households/shopping/lists/{seg(list_id)}/recipe/{seg(recipe_id)}",
                               json={"recipeIncrementQuantity": scale})

    # ── ingredient parser ───────────────────────────────────────────────────

    async def parse_ingredient(self, text: str, parser: str = "brute") -> Dict[str, Any]:
        """Mealie's own parser (`POST /parser/ingredient`): quantity, unit
        and food matched against THIS household's foods and units (an
        unknown food comes back without an `id`)."""
        return await self._req("POST", "/parser/ingredient", json={"parser": parser, "ingredient": text})
