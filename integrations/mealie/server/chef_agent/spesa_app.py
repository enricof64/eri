# SPDX-License-Identifier: AGPL-3.0-only
"""The shopping list as JSON for ERI Task's «Spesa» screen (SPEC §36.10).

Not tools: these routes are hidden from the OpenAPI document (ERI's model
keeps `lista_spesa` & co., which answer in Italian text). brain-assist calls
them for the app at `/v1/tasks/shopping/*` with the caller's identity and
THEIR OWN Mealie token (`X-Brain-User` + `X-Connector-Token`, same `caller`
dependency as every Mealie tool): the list is the one of that person's Mealie
household — shared by design with whoever lives in the same household.

Every write answers with the whole list again, so the app replaces its cache
with the server's truth after each queued action. Item ids that are no longer
in the list are ignored (an action queued offline can arrive after somebody
else already removed the item).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .app import _fold, _item_text, _shop_item, add_to_list, default_list_name, mealie
from .mealie import Mealie, MealieError

router = APIRouter(prefix="/app/spesa", include_in_schema=False)

MAX_VOCI = 50


class AppAdd(BaseModel):
    lista: str = Field("", max_length=100)
    voci: List[str] = Field(..., min_length=1, max_length=MAX_VOCI)


class AppIds(BaseModel):
    lista: str = Field(..., min_length=1, max_length=100)
    ids: List[str] = Field(..., min_length=1, max_length=500)
    checked: bool = True


class AppClear(BaseModel):
    lista: str = Field(..., min_length=1, max_length=100)


_UUID_RX = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def valid_list_id(v: str) -> str:
    """A Mealie list id (a UUID) or 422: it ends up in the upstream URL path
    (V3-H1). The empty string means «the default list» where it is allowed."""
    if v and not _UUID_RX.match(v):
        raise HTTPException(422, "id lista non valido")
    return v


# ── choosing the list ───────────────────────────────────────────────────────

def default_of(lists: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """CHEF_SHOPPING_LIST by name, else the only (or first by name) list."""
    want = _fold(default_list_name())
    for lst in lists:
        if _fold(lst.get("name", "")) == want:
            return lst
    return sorted(lists, key=lambda x: _fold(x.get("name", "")))[0] if lists else None


async def _list(m: Mealie, lista: str, create: bool) -> Optional[Dict[str, Any]]:
    """The full list `lista` (a Mealie list id), or the default one."""
    if lista:
        return await m.shopping_list(valid_list_id(lista))       # 404 for a list of another household
    lst = default_of(await m.shopping_lists())
    if lst is None:
        if not create:
            return None
        lst = await m.create_shopping_list(default_list_name())
    return await m.shopping_list(lst["id"])


# ── JSON shape ──────────────────────────────────────────────────────────────

def _name(v: Any) -> Optional[str]:
    return (v.get("name") or None) if isinstance(v, dict) else None


async def list_json(m: Mealie, full: Dict[str, Any]) -> Dict[str, Any]:
    pos = {s.get("labelId"): int(s.get("position") or 0) for s in full.get("labelSettings") or []
           if isinstance(s, dict)}
    recipes: Dict[str, Dict[str, Any]] = {}
    for ref in full.get("recipeReferences") or []:
        rec = ref.get("recipe") if isinstance(ref.get("recipe"), dict) else {}
        rid = ref.get("recipeId") or rec.get("id")
        if not rid or not rec.get("slug"):
            continue
        try:
            url = await m.recipe_link(rec["slug"])
        except MealieError:
            url = ""
        recipes[rid] = {"id": rid, "name": rec.get("name") or rec["slug"], "slug": rec["slug"], "url": url}
    items = []
    for i in full.get("listItems") or []:
        lab = i.get("label") if isinstance(i.get("label"), dict) else None
        label = None
        if lab and lab.get("id"):
            label = {"id": lab["id"], "name": lab.get("name") or "", "color": lab.get("color") or None,
                     "position": pos.get(lab["id"], 1000)}
        refs = [recipes[r["recipeId"]] for r in i.get("recipeReferences") or []
                if isinstance(r, dict) and r.get("recipeId") in recipes]
        q = i.get("quantity") or 0
        items.append({
            "id": str(i.get("id")), "text": _item_text(i) or (i.get("display") or "").strip(),
            "quantity": float(q) if q else 0.0, "unit": _name(i.get("unit")), "food": _name(i.get("food")),
            "note": (i.get("note") or "").strip(), "checked": bool(i.get("checked")),
            "position": int(i.get("position") or 0), "label": label, "recipes": refs,
        })
    return {"list": {"id": str(full.get("id")), "name": full.get("name") or ""},
            "items": items, "unchecked": sum(1 for x in items if not x["checked"])}


EMPTY: Dict[str, Any] = {"list": None, "items": [], "unchecked": 0}


# ── parsing like Mealie does ────────────────────────────────────────────────

async def prepared(m: Mealie, text: str, list_id: str) -> Dict[str, Any]:
    """One typed line as a list item. Mealie's own parser first: when it
    recognises a food of the household («2 kg patate» → patate), the item is
    linked to it (and to its unit and label: the list groups it by aisle).
    Otherwise the chef's own parse: quantity + free text (`_shop_item`)."""
    fallback = _shop_item(text, list_id)
    try:
        r = await m.parse_ingredient(text)
    except MealieError:
        return fallback
    ing = (r or {}).get("ingredient") if isinstance(r, dict) else None
    food = (ing or {}).get("food")
    if not isinstance(food, dict) or not food.get("id") or not food.get("name"):
        return fallback
    # the parser matches loosely: the food must really be in what was typed
    if _fold(str(food["name"]))[:4] not in _fold(text):
        return fallback
    unit = ing.get("unit") if isinstance(ing.get("unit"), dict) else None
    item: Dict[str, Any] = {"shoppingListId": list_id, "quantity": float(ing.get("quantity") or 0),
                            "foodId": food["id"], "note": str(ing.get("note") or "").strip()}
    if unit and unit.get("id"):
        item["unitId"] = unit["id"]
    label_id = food.get("labelId") or ((food.get("label") or {}).get("id") if isinstance(food.get("label"), dict) else None)
    if label_id:
        item["labelId"] = label_id
    return item


# ── routes ──────────────────────────────────────────────────────────────────

@router.get("/liste")
async def app_liste(m: Mealie = Depends(mealie)):
    """The household's shopping lists and which one is the default."""
    lists = await m.shopping_lists()
    d = default_of(lists)
    out = []
    for x in sorted(lists, key=lambda x: _fold(x.get("name", ""))):
        items = x.get("listItems")
        out.append({"id": str(x.get("id")), "name": x.get("name") or "",
                    "unchecked": sum(1 for i in items if not i.get("checked")) if isinstance(items, list) else None})
    return {"lists": out, "default_id": str(d["id"]) if d else None, "default_name": default_list_name()}


@router.get("")
async def app_lista(lista: str = Query("", max_length=100), m: Mealie = Depends(mealie)):
    full = await _list(m, lista, create=False)
    return EMPTY if full is None else await list_json(m, full)


@router.post("/voci")
async def app_aggiungi(body: AppAdd, m: Mealie = Depends(mealie)):
    voci = [" ".join(str(v or "").split())[:200] for v in body.voci]
    voci = [v for v in voci if v]
    if not voci:
        raise HTTPException(422, "nessuna voce")
    full = await _list(m, body.lista, create=True)
    lid = str(full["id"])
    await add_to_list(m, lid, [await prepared(m, v, lid) for v in voci])
    return await list_json(m, await m.shopping_list(lid))


async def _items(m: Mealie, lista: str, ids: List[str]) -> List[Dict[str, Any]]:
    full = await m.shopping_list(valid_list_id(lista))
    want = set(ids)
    return [i for i in full.get("listItems") or [] if str(i.get("id")) in want]


@router.post("/spunta")
async def app_spunta(body: AppIds, m: Mealie = Depends(mealie)):
    hit = [dict(i, checked=body.checked) for i in await _items(m, body.lista, body.ids)
           if bool(i.get("checked")) != body.checked]
    if hit:
        await m.update_items(hit)
    return await list_json(m, await m.shopping_list(valid_list_id(body.lista)))


@router.post("/elimina")
async def app_elimina(body: AppIds, m: Mealie = Depends(mealie)):
    hit = await _items(m, body.lista, body.ids)
    if hit:
        await m.delete_items([str(i["id"]) for i in hit])
    return await list_json(m, await m.shopping_list(valid_list_id(body.lista)))


@router.post("/svuota")
async def app_svuota(body: AppClear, m: Mealie = Depends(mealie)):
    """Removes the checked items («svuota spuntati»)."""
    full = await m.shopping_list(valid_list_id(body.lista))
    gone = [str(i["id"]) for i in full.get("listItems") or [] if i.get("checked")]
    if gone:
        await m.delete_items(gone)
    return await list_json(m, await m.shopping_list(valid_list_id(body.lista)))
