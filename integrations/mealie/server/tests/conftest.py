# SPDX-License-Identifier: AGPL-3.0-only
"""A fake Mealie behind httpx.MockTransport: no network, no Docker.

It mirrors the behaviour verified on mealie:nightly on 2026-10-11 (throwaway
instance): household slugs in `householdsWithTool`, PATCH of a partial recipe
creating tags by name+slug, scaled ingredients when a recipe goes to a list.
"""
import json
import os
import re
import sys
import unicodedata
import uuid
from urllib.parse import parse_qs

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from chef_agent.mealie import Mealie  # noqa: E402

HH = "family"
# Every token is one Mealie user in one household (Mealie's own model): the
# fake answers with the data of the household whose token is used.
ACCOUNTS = {"tok": {"username": "alice", "groupSlug": "home", "householdSlug": HH},
            "tok-bob": {"username": "bob", "groupSlug": "home", "householdSlug": "bob"}}
CALLER = {"X-Brain-User": "alice", "X-Connector-Token": "tok"}


def slugify(name):
    s = "".join(c for c in unicodedata.normalize("NFKD", name.lower()) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


class FakeMealie:
    def __init__(self):
        self.recipes = {}
        self.tools = []
        self.tags = []
        self.lists = []
        self.items = []
        self.plans = []
        self.calls = []
        self.scrape = {}
        self.import_fails = False
        self.comments = []
        self.comments_fail = False
        self.foods = []            # [{"id", "name", "labelId", "label"}]: what the parser matches
        self.parser_down = False

    # helpers
    def _tool(self, name, hh=None):
        t = {"id": str(uuid.uuid4()), "groupId": "g", "name": name,
             "slug": slugify(name),
             "recipeCount": 0, "householdsWithTool": list(hh or [])}
        self.tools.append(t)
        return t

    def add_recipe(self, name, servings=4, ingredients=(), steps=(), **extra):
        slug = slugify(name)
        r = {"id": str(uuid.uuid4()), "name": name, "slug": slug, "recipeServings": servings,
             "recipeYield": None, "description": "", "tags": [], "tools": [], "notes": [],
             "prepTime": None, "performTime": None, "totalTime": None, "orgURL": None,
             "recipeIngredient": [dict(i) for i in ingredients],
             "recipeInstructions": [{"text": s} for s in steps]}
        r.update(extra)
        self.recipes[slug] = r
        return r

    def _page(self, items):
        return {"page": 1, "per_page": len(items), "total": len(items), "items": items}

    def _list_out(self, lst):
        return dict(lst, listItems=[i for i in self.items if i["shoppingListId"] == lst["id"]])

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        q = parse_qs(request.url.query.decode())
        body = json.loads(request.content) if request.content else None
        m = request.method
        self.calls.append((m, path, body))
        who = ACCOUNTS.get(request.headers.get("authorization", "").removeprefix("Bearer "))
        if who is None:
            return httpx.Response(401, json={"detail": "nope"})
        hh = who["householdSlug"]

        def ok(data, status=200):
            return httpx.Response(status, json=data)

        if path == "/users/self":
            return ok(dict(who))
        if path == "/recipes" and m == "GET":
            items = list(self.recipes.values())
            s = (q.get("search") or [""])[0].lower()
            if s:
                items = [r for r in items if s in r["name"].lower()]
            if q.get("tools"):
                items = [r for r in items if any(t["slug"] in q["tools"] for t in r["tools"])]
            if q.get("tags"):
                items = [r for r in items if any(t["slug"] in q["tags"] for t in r["tags"])]
            return ok(self._page(items))
        if path == "/recipes" and m == "POST":
            return ok(self.add_recipe(body["name"], servings=0)["slug"], 201)
        if path == "/recipes/suggestions":
            out = []
            for r in self.recipes.values():
                miss = [t for t in r["tools"] if HH not in t.get("householdsWithTool", [])]
                out.append({"recipe": r, "missingTools": miss, "missingFoods": []})
            return ok({"items": out})
        if path == "/recipes/create/url" and self.import_fails:
            return httpx.Response(400, json={"detail": {"message": "BAD_RECIPE_DATA", "error": True}})
        if path == "/recipes/create/url":
            r = self.add_recipe("Ricetta importata", 2, [{"quantity": 1, "note": "cosa"}], ["fai"])
            r["orgURL"] = body["url"]
            return ok(r["slug"], 201)
        if path == "/comments" and m == "POST":
            if self.comments_fail:
                return httpx.Response(500, json={"detail": "boom"})
            c = dict(body, id=str(uuid.uuid4()))
            self.comments.append(c)
            return ok(c, 201)
        if path == "/recipes/test-scrape-url":
            return ok(self.scrape)
        mo = re.fullmatch(r"/recipes/([^/]+)", path)
        if mo:
            r = self.recipes.get(mo.group(1))
            if r is None:
                return httpx.Response(404, json={"detail": "not found"})
            if m == "PATCH":
                body = dict(body)
                if "tags" in body:
                    body["tags"] = [dict(t, id=t.get("id") or str(uuid.uuid4())) for t in body["tags"]]
                if "tools" in body:
                    body["tools"] = [next(x for x in self.tools if x["id"] == t["id"]) for t in body["tools"]]
                r.update(body)
            return ok(r)
        if path == "/organizers/tools" and m == "GET":
            return ok(self._page(sorted(self.tools, key=lambda t: t["name"])))
        if path == "/organizers/tools" and m == "POST":
            return ok(self._tool(body["name"], body.get("householdsWithTool")), 201)
        mo = re.fullmatch(r"/organizers/tools/([^/]+)", path)
        if mo and m == "PUT":
            t = next(x for x in self.tools if x["id"] == mo.group(1))
            t.update(name=body["name"], householdsWithTool=list(body.get("householdsWithTool") or []))
            return ok(t)
        if path == "/households/mealplans" and m == "GET":
            a, b = q["start_date"][0], q["end_date"][0]
            return ok(self._page([p for p in self.plans if a <= p["date"] <= b]))
        if path == "/households/mealplans" and m == "POST":
            e = dict(body, id=len(self.plans) + 1)
            e["recipe"] = next((r for r in self.recipes.values() if r["id"] == body.get("recipeId")), None)
            self.plans.append(e)
            return ok(e, 201)
        mo = re.fullmatch(r"/households/mealplans/(\d+)", path)
        if mo:
            e = next((p for p in self.plans if p["id"] == int(mo.group(1))), None)
            if e is None:
                return httpx.Response(404, json={"detail": "not found"})
            if m == "DELETE":
                self.plans.remove(e)
            return ok(e)
        if path == "/households/shopping/lists" and m == "GET":
            return ok(self._page([self._list_out(x) for x in self.lists if x.get("hh", HH) == hh]))
        if path == "/households/shopping/lists" and m == "POST":
            lst = {"id": str(uuid.uuid4()), "name": body["name"], "hh": hh}
            self.lists.append(lst)
            return ok(self._list_out(lst), 201)
        mo = re.fullmatch(r"/households/shopping/lists/([^/]+)", path)
        if mo:
            lst = next((x for x in self.lists if x["id"] == mo.group(1) and x.get("hh", HH) == hh), None)
            if lst is None:
                return httpx.Response(404, json={"detail": "not found"})
            return ok(self._list_out(lst))
        mo = re.fullmatch(r"/households/shopping/lists/([^/]+)/recipe/([^/]+)", path)
        if mo:
            r = next(x for x in self.recipes.values() if x["id"] == mo.group(2))
            k = body.get("recipeIncrementQuantity", 1)
            for i in r["recipeIngredient"]:
                self.items.append({"id": uuid.uuid4().hex, "shoppingListId": mo.group(1), "checked": False,
                                   "quantity": (i.get("quantity") or 0) * k, "note": i.get("note")})
            return ok({})
        if path == "/parser/ingredient" and m == "POST":
            if self.parser_down:
                return httpx.Response(500, json={"detail": "parser"})
            text = body["ingredient"]
            mo = re.match(r"\s*(\d+(?:[.,]\d+)?)?\s*(kg|g)?\s*(.*)", text)
            qty = float(mo.group(1).replace(",", ".")) if mo.group(1) else 0
            rest = mo.group(3).strip()
            food = next((f for f in self.foods if f["name"].lower() == rest.lower()), None) or {"name": rest}
            unit = {"id": "u-" + mo.group(2), "name": mo.group(2)} if mo.group(2) else None
            return ok({"input": text, "ingredient": {"quantity": qty, "unit": unit, "food": food, "note": ""}})
        if path == "/households/shopping/items/create-bulk":
            for it in body:
                row = dict(it, id=uuid.uuid4().hex, checked=False)
                food = next((f for f in self.foods if f["id"] == it.get("foodId")), None)
                if food:
                    row["food"] = food
                    if food.get("label"):
                        row["label"] = food["label"]
                self.items.append(row)
            return ok({"createdItems": body}, 201)
        if path == "/households/shopping/items" and m == "PUT":
            for it in body:
                cur = next(x for x in self.items if x["id"] == it["id"])
                cur.update(it)
            return ok({"updatedItems": body})
        if path == "/households/shopping/items" and m == "DELETE":
            ids = set(q.get("ids") or [])
            self.items = [x for x in self.items if x["id"] not in ids]
            return ok({"message": ""})
        return httpx.Response(404, json={"detail": f"fake: {m} {path}"})


@pytest.fixture
def fake():
    return FakeMealie()


@pytest.fixture
def made():
    """The per-request Mealie clients the app created: (base, public, client)."""
    return []


@pytest.fixture
def client(fake, made, monkeypatch):
    from fastapi.testclient import TestClient

    from chef_agent import app as appmod
    monkeypatch.delenv("CHEF_API_KEY", raising=False)
    monkeypatch.delenv("CHEF_API_KEY_FILE", raising=False)
    monkeypatch.delenv("MEALIE_ALLOWED_URLS", raising=False)
    monkeypatch.setenv("MEALIE_URL", "http://mealie.test")
    monkeypatch.setenv("MEALIE_PUBLIC_URL", "https://mealie.example")

    # recipe URLs are checked against DNS (public hosts only): offline here
    from chef_agent import video

    async def _public(host, port):
        return {"93.184.216.34"}
    monkeypatch.setattr(video, "_resolve", _public)

    def factory(base, token, public):
        m = Mealie(base, token, public, transport=httpx.MockTransport(fake.handler))
        made.append((base, public, m))
        return m
    appmod.app.state.mealie_factory = factory
    with TestClient(appmod.app, headers=CALLER) as c:
        yield c
    appmod.app.state.mealie_factory = None
