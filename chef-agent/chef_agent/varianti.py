"""Recipe variants («rendila gourmet»): a NEW recipe linked to its original.

The original is never written to: its ingredients, steps and notes stay as
they are (a Mealie PATCH, even of `extras` alone, regenerates the ingredients'
referenceIds and the steps' ids — verified on mealie:nightly 2026-10-12). The
link lives on the variant:
- tag `Variante` (+ `Gourmet` unless told otherwise);
- `extras` (Mealie's key/value field): `variante_di` = the original's slug,
  `variante_di_nome`, `cosa_cambia`;
- two notes at the top, «Variante di» (name, slug, link) and «Cosa cambia».
On the original only a COMMENT points to the variant (comments are their own
table: the recipe is not rewritten); if Mealie refuses it, the variant is
still saved and linked.

`varianti_ricetta` finds variants by the `variante` tag and their
`variante_di`, so it works even if the comment was deleted.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .app import (R, _ING, _fold, _recipe_fields, _resolve_recipe, _slugify, _text, _tool_refs,
                  mealie, notes_payload)
from .mealie import Mealie, MealieError

router = APIRouter()

TAG_VARIANT = {"name": "Variante", "slug": "variante"}
TAG_GOURMET = {"name": "Gourmet", "slug": "gourmet"}
SCAN_MAX = 40          # variants read per call: a home recipe book, not a catalogue


def original_of(rec: Dict[str, Any]) -> str:
    """The slug this recipe is a variant of ('' if it is not a variant)."""
    return str((rec.get("extras") or {}).get("variante_di") or "").strip()


class VarianteIn(BaseModel):
    ricetta: str = Field(..., description="slug o nome della ricetta ORIGINALE (non viene modificata)")
    cosa_cambia: str = Field(..., description="cosa cambia rispetto all'originale e perché, in breve")
    etichetta: str = Field("versione gourmet", description="nome = '<originale> — <etichetta>'")
    nome: str = Field("", description="nome completo; vuoto = dall'etichetta")
    gourmet: bool = Field(True, description="aggiunge il tag Gourmet")
    descrizione: str = ""
    porzioni: Optional[float] = Field(None, description="vuoto = quelle dell'originale")
    tempo_preparazione: str = ""
    tempo_cottura: str = ""
    tempo_totale: str = ""
    ingredienti: List[str] = Field(..., description="TUTTI gli ingredienti della variante. " + _ING)
    passaggi: List[str] = Field(..., description="TUTTI i passaggi; '# Titolo' apre una fase")
    note: List[str] = Field(default_factory=list, description="'Titolo: testo' (vino, impiattamento…)")
    tag: List[str] = Field(default_factory=list, description="in più a quelli dell'originale")
    strumenti: List[str] = Field(default_factory=list, description="vuoto = quelli dell'originale")
    fonte: str = Field("", description="URL di ispirazione")


def _merge_tags(*groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for g in groups:
        for t in g:
            slug = t.get("slug") or _slugify(t.get("name", ""))
            if slug and slug not in seen:
                seen.add(slug)
                out.append({"name": t.get("name") or slug, "slug": slug})
    return out


@router.post("/ricette/variante", operation_id="crea_variante", **R,
             summary="Salva una variante (es. gourmet) come NUOVA ricetta collegata all'originale, "
                     "che resta intatta")
async def crea_variante(body: VarianteIn, m: Mealie = Depends(mealie)):
    if not body.cosa_cambia.strip():
        raise HTTPException(422, "scrivi in breve cosa cambia e perché (cosa_cambia)")
    if not [x for x in body.ingredienti if str(x or "").strip()] or \
            not [x for x in body.passaggi if str(x or "").strip()]:
        raise HTTPException(422, "una variante è una ricetta completa: servono ingredienti e passaggi")
    orig = await _resolve_recipe(m, body.ricetta)
    name = body.nome.strip() or f"{orig.get('name')} — {body.etichetta.strip() or 'versione gourmet'}"
    if _fold(name) == _fold(orig.get("name", "")):
        raise HTTPException(422, "la variante ha bisogno di un nome diverso dall'originale")
    slug = (await m.create_recipe(name)).strip('"')
    if slug == orig["slug"]:              # never write over the original, whatever Mealie did
        raise HTTPException(409, "Mealie ha restituito lo slug dell'originale: variante non salvata")
    link_orig = await m.recipe_link(orig["slug"])
    data = _recipe_fields(body, partial=False)
    if body.porzioni is None and orig.get("recipeServings"):
        data["recipeServings"] = orig["recipeServings"]
        data["recipeYield"] = orig.get("recipeYield")
    data["notes"] = ([{"title": "Variante di", "text": f"{orig.get('name')} (slug: {orig['slug']}) — {link_orig}"},
                      {"title": "Cosa cambia", "text": body.cosa_cambia.strip()}]
                     + notes_payload(body.note))
    data["tags"] = _merge_tags(orig.get("tags") or [], data.get("tags") or [], [TAG_VARIANT],
                               [TAG_GOURMET] if body.gourmet else [])
    if body.strumenti:
        data["tools"] = await _tool_refs(m, body.strumenti)
    elif orig.get("tools"):
        data["tools"] = [{"id": t["id"], "name": t["name"], "slug": t["slug"]} for t in orig["tools"]]
    data["extras"] = {"variante_di": orig["slug"], "variante_di_nome": str(orig.get("name") or ""),
                      "cosa_cambia": body.cosa_cambia.strip()[:500]}
    rec = await m.patch_recipe(slug, data)
    link = await m.recipe_link(slug)
    try:
        await m.add_comment(orig["id"], f"Variante: «{rec.get('name') or name}» (slug: {slug}) — {link}\n"
                                        f"Cosa cambia: {body.cosa_cambia.strip()[:300]}")
        back = "Sull'originale ho lasciato un commento con il link (ricetta originale invariata)."
    except MealieError:
        back = "Originale invariato; non sono riuscito a commentarlo: il collegamento è solo nella variante."
    return _text(f"Salvata la variante «{rec.get('name') or name}» (slug: {slug}) di «{orig.get('name')}» "
                 f"(slug: {orig['slug']}): {len(data.get('recipeIngredient', []))} ingredienti, "
                 f"{len(data.get('recipeInstructions', []))} passaggi.\n{back}\nLink: {link}")


@router.get("/ricette/varianti", operation_id="varianti_ricetta", **R,
            summary="Le varianti salvate di una ricetta (o, per una variante, la sua originale)")
async def varianti_ricetta(ricetta: str = Query(..., description="slug o nome"),
                           m: Mealie = Depends(mealie)):
    rec = await _resolve_recipe(m, ricetta)
    out: List[str] = []
    root = rec["slug"]
    parent = original_of(rec)
    if parent:
        root = parent
        try:
            o = await m.recipe(parent)
            out.append(f"«{rec.get('name')}» è una variante di «{o.get('name')}» (slug: {parent}). "
                       f"Link: {await m.recipe_link(parent)}")
        except MealieError as e:
            if e.status != 404:
                raise
            out.append(f"«{rec.get('name')}» è una variante di {parent}, che non è più nel ricettario.")
        if (rec.get("extras") or {}).get("cosa_cambia"):
            out.append(f"Cosa cambia: {rec['extras']['cosa_cambia']}")
    d = await m.search_recipes("", [TAG_VARIANT["slug"]], None, SCAN_MAX)
    found = []
    for it in d.get("items") or []:
        if it.get("slug") in (rec["slug"], root):
            continue
        full = await m.recipe(it["slug"])
        if original_of(full) == root:
            change = str((full.get("extras") or {}).get("cosa_cambia") or "").strip()
            found.append(f"- {full.get('name')} (slug: {full['slug']})" + (f" · {change[:160]}" if change else ""))
    what = "Altre varianti dell'originale" if parent else f"Varianti di «{rec.get('name')}»"
    if found:
        out.append(f"{what} ({len(found)}):")
        out += found
    elif not parent:
        out.append(f"«{rec.get('name')}» non ha varianti salvate (crea_variante per crearne una).")
    if (d.get("total") or 0) > SCAN_MAX:
        out.append(f"(Lette solo le {SCAN_MAX} varianti più recenti del ricettario.)")
    return _text("\n".join(out))
