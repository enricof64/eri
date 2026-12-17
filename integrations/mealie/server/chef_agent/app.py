# SPDX-License-Identifier: MPL-2.0
"""ERI Chef — OpenAPI tool server over Mealie (SPEC §30).

ERI Chat connects it as an OpenAPI tool server (SPEC §19.7, `type: openapi`,
agent-only): every operation below becomes a tool `oapi__chef__<operationId>`
that only the «ERI Chef» agent is offered. Same shape as media-agent: the
model decides WHAT to do, this service gives it short Italian verbs and does
the Mealie plumbing (ids, households, units, scaling) itself.

Conventions (they matter to the model and to the prompt cache):
- GET = reading or pure arithmetic: runs at once. POST = writes to Mealie:
  ERI asks for the owner's approval on the phone unless the owner marked the
  operation «trusted» (see scripts/register.py for the suggested split).
- Answers are compact Italian TEXT, never raw Mealie JSON: ERI truncates tool
  results at 4000 characters and every token is prefill.
- The OpenAPI document is trimmed (no `title`s, no validation-error schemas):
  each tool schema is offered in every turn of the agent.

Who acts (SPEC §30.6): the person talking to ERI, never a service account.
brain-assist forwards, on every call, `X-Brain-User` and that person's own
Mealie token (`X-Connector-Token`, plus `X-Connector-Url` if they set one)
from the connector registry. This service keeps no Mealie credentials: a
request without a user and a token is refused (401), except `/health` and the
OpenAPI document; a URL outside MEALIE_URL / MEALIE_ALLOWED_URLS is refused
(400) so a connector cannot turn this service into a proxy to anywhere.

Knowledge without Mealie: the operations that read no personal data (manual,
foods, pairings, cooking calculator, conversions, scaling of free lines, recipe
from a video) need the person (`X-Brain-User`) but NOT a Mealie token. The
OpenAPI document marks them `x-second-brain: {"connector": "optional"}` (see
lean_openapi: derived from the route's dependencies, so it cannot drift), and
brain-assist then calls them also for people without the Mealie connector.
"""
from __future__ import annotations

import json
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import alimenti, cottura, identity, kitchen, sapere, video, web
from .mealie import Mealie, MealieError

MAX_CHARS = 3800
ENTRY_TYPES = {"colazione": "breakfast", "pranzo": "lunch", "cena": "dinner", "contorno": "side",
               "spuntino": "snack", "merenda": "snack", "bevanda": "drink", "dolce": "dessert",
               "dessert": "dessert"}
ENTRY_LABEL = {v: k for k, v in ENTRY_TYPES.items() if k not in ("merenda", "dessert")}
WEEKDAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("TZ") or "Europe/Paris")
    except Exception:  # noqa: BLE001
        return ZoneInfo("Europe/Paris")


def _today() -> date:
    return datetime.now(_tz()).date()


def default_list_name() -> str:
    return os.environ.get("CHEF_SHOPPING_LIST", "Shopping").strip() or "Shopping"


# ── app, auth, errors ────────────────────────────────────────────────────────

log = logging.getLogger("chef-agent")



def _norm_url(u: str) -> str:
    return (u or "").strip().rstrip("/")


def mealie_bases() -> Dict[str, str]:
    """Mealie instances this service may talk to: base URL -> public URL (for
    links). MEALIE_URL (default for everyone) plus MEALIE_ALLOWED_URLS."""
    default = _norm_url(os.environ.get("MEALIE_URL", "http://mealie:9000"))
    out = {default: _norm_url(os.environ.get("MEALIE_PUBLIC_URL", "")) or default}
    for u in os.environ.get("MEALIE_ALLOWED_URLS", "").split(","):
        u = _norm_url(u)
        if u.startswith(("http://", "https://")):
            out.setdefault(u, u)
    return out


def default_factory(base: str, token: str, public: str) -> Mealie:
    return Mealie(base, token, public)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    if getattr(app.state, "mealie_factory", None) is None:
        app.state.mealie_factory = default_factory
    identity.startup_check()
    if os.environ.get("MEALIE_TOKEN") or os.environ.get("MEALIE_TOKEN_FILE"):
        # Not read any more: one token for everybody is what made everyone act
        # as its owner. It now lives in the owner's Mealie connector.
        log.warning("MEALIE_TOKEN is ignored: tokens come per person from brain-assist "
                    "(Impostazioni → Moduli collegati → Mealie; SPEC §30.6)")
    yield


app = FastAPI(title="ERI Chef", version="1.0.0", lifespan=_lifespan,
              description="ERI's sous-chef: recipe book, tools, menus and shopping list on Mealie.",
              docs_url=None, redoc_url=None)


async def auth(request: Request) -> None:
    """Bearer CHEF_API_KEY when set (ERI stores it encrypted, SPEC §19.3). The
    key alone is not an identity: `persona` verifies the broker's signature."""
    identity.check_key(request)


async def who(request: Request) -> identity.Caller:
    """The VERIFIED caller (signed `X-Brain-Identity`, once per request)."""
    return identity.identify(request)


async def persona(request: Request) -> str:
    """Who is talking: required on EVERY operation, also on those that never
    touch Mealie (brain-assist always sends the signed identity). The user
    comes only from the verified token, never from `X-Brain-User` alone."""
    return (await who(request)).user


async def caller(request: Request, user: str = Depends(persona)) -> str:
    """The person AND their Mealie token: required by every Mealie operation."""
    if identity.identify(request).mealie() is None:
        raise HTTPException(401, f"manca il token Mealie di {user}: ERI Chef agisce sempre come la persona "
                                 "che parla (collegare Mealie in Impostazioni → Moduli collegati)")
    return user


def _open_mealie(request: Request) -> Mealie:
    bases = mealie_bases()
    cfg = identity.identify(request).mealie() or {"url": "", "token": ""}
    want = _norm_url(cfg["url"]) or next(iter(bases))
    if want not in bases:
        raise HTTPException(400, "l'URL Mealie del connettore di questa persona non è fra quelli "
                                 "autorizzati sul server (MEALIE_ALLOWED_URLS)")
    factory: Callable[[str, str, str], Mealie] = (getattr(request.app.state, "mealie_factory", None)
                                                or default_factory)
    return factory(want, cfg["token"], bases[want])


async def mealie(request: Request, user: str = Depends(caller)) -> AsyncIterator[Mealie]:
    """A Mealie client with the CALLER's token, for this request only."""
    m = _open_mealie(request)
    try:
        yield m
    finally:
        await m.aclose()


async def mealie_facoltativo(request: Request, user: str = Depends(persona)) -> AsyncIterator[Optional[Mealie]]:
    """Like `mealie`, but None for a person without the Mealie connector: for
    the operations that only optionally read the cookbook or the kitchen."""
    if identity.identify(request).mealie() is None:
        yield None
        return
    m = _open_mealie(request)
    try:
        yield m
    finally:
        await m.aclose()


SENZA_MEALIE = ("manca il token Mealie: per leggere una ricetta del ricettario collega Mealie "
                "(Impostazioni → Moduli collegati); senza, passa le righe in 'ingredienti'")


@app.exception_handler(MealieError)
async def _mealie_error(_: Request, e: MealieError):
    status = e.status if 400 <= e.status < 600 and e.status not in (401, 403) else 502
    return JSONResponse({"detail": e.message}, status_code=status)


from . import addon as _addon  # noqa: E402  the add-on manifest, /.well-known/eri-addon.json (SPEC «Add-on manifest»)
app.include_router(_addon.router)


@app.get("/health", include_in_schema=False)
async def health() -> Dict[str, str]:
    return {"ok": "yes"}


def _text(s: str) -> PlainTextResponse:
    s = s.strip()
    if len(s) > MAX_CHARS:
        s = s[:MAX_CHARS - 60].rstrip() + "\n… (tagliato: chiedi una parte sola)"
    return PlainTextResponse(s)


def _fold(s: str) -> str:
    return kitchen._fold(s)


def _fmt_q(q: Any) -> str:
    """Servings and factors: plain decimals with a comma (1,5 — not ½)."""
    try:
        x = round(float(q), 2)
    except (TypeError, ValueError):
        return ""
    return str(int(x)) if x == int(x) else f"{x:g}".replace(".", ",")


# ── recipe formatting ────────────────────────────────────────────────────────

def ingredient_text(ing: Dict[str, Any]) -> str:
    """Our own rendering: plain numbers (Mealie's `display` uses ¹/₂ glyphs)
    so that kitchen.scale_line can parse it back."""
    q = ing.get("quantity")
    unit = (ing.get("unit") or {}).get("name") if isinstance(ing.get("unit"), dict) else None
    food = (ing.get("food") or {}).get("name") if isinstance(ing.get("food"), dict) else None
    note = (ing.get("note") or "").strip()
    parts = []
    if q:
        parts.append(_fmt_q(q))
        if unit:
            parts.append(kitchen.unit_label(unit, float(q)))
    if food:
        parts.append(food)
    if note:
        parts.append(note if not food else f"({note})")
    text = " ".join(parts).strip()
    return text or (ing.get("display") or ing.get("originalText") or "").strip()


def _tool_names(rec: Dict[str, Any], hh: str) -> str:
    out = []
    for t in rec.get("tools") or []:
        mark = "" if not hh else (" ✓" if hh in (t.get("householdsWithTool") or []) else " (non in cucina)")
        out.append(f"{t.get('name')}{mark}")
    return ", ".join(out)


def format_recipe(rec: Dict[str, Any], link: str = "", servings: Optional[float] = None,
                  part: str = "tutto", hh: str = "") -> str:
    base = float(rec.get("recipeServings") or 0) or None
    factor = (servings / base) if (servings and base) else None
    head = [f"# {rec.get('name')}" + (f" (slug: {rec['slug']})" if rec.get("slug") else "")]
    if link:
        head.append(f"Link: {link}")
    meta = []
    if base:
        meta.append(f"Porzioni: {_fmt_q(base)}" + (f" → scalata a {_fmt_q(servings)} (×{_fmt_q(factor)})"
                                                    if factor else ""))
    elif rec.get("recipeYield"):
        meta.append(f"Resa: {rec['recipeYield']}")
    for k, lab in (("prepTime", "Preparazione"), ("performTime", "Cottura"), ("totalTime", "Totale")):
        if rec.get(k):
            meta.append(f"{lab} {rec[k]}")
    top = list(head)                      # title and link: kept by every `parte`
    if meta:
        head.append(" · ".join(meta))
        top.append(head[-1])
    if servings and not base:
        head.append("(Porzioni base sconosciute: quantità NON scalate.)")
    tags = ", ".join(t.get("name", "") for t in rec.get("tags") or [])
    if tags:
        head.append(f"Tag: {tags}")
    tools = _tool_names(rec, hh)
    if tools:
        head.append(f"Strumenti: {tools}")
    if rec.get("orgURL"):
        head.append(f"Fonte: {rec['orgURL']}")
    if rec.get("description"):
        head.append(str(rec["description"]).strip())
    ing = ["## Ingredienti"]
    for i in rec.get("recipeIngredient") or []:
        if i.get("title"):
            ing.append(f"[{i['title']}]")
        line = ingredient_text(i)
        if factor:
            line = kitchen.scale_line(line, factor)
        ing.append(f"- {line}")
    steps = ["## Procedimento"]
    for n, s in enumerate(rec.get("recipeInstructions") or [], 1):
        title = f"[{s['title']}] " if s.get("title") else ""
        steps.append(f"{n}. {title}{(s.get('text') or '').strip()}")
    notes = []
    if rec.get("notes"):
        notes = ["## Note"] + [f"- {n.get('title') or 'Nota'}: {(n.get('text') or '').strip()}"
                               for n in rec["notes"]]
    blocks = {"ingredienti": ing, "passaggi": steps, "note": notes}
    if part in blocks:
        body = top + blocks[part]
    else:
        body = head + ing + steps + notes
    return "\n".join(body)


def summary_line(r: Dict[str, Any]) -> str:
    bits = [f"- {r.get('name')} (slug: {r.get('slug')})"]
    if r.get("totalTime"):
        bits.append(f"{r['totalTime']}")
    if r.get("recipeServings"):
        bits.append(f"{_fmt_q(r['recipeServings'])} porz.")
    tags = ", ".join(t.get("name", "") for t in r.get("tags") or [])
    if tags:
        bits.append(f"tag: {tags}")
    desc = (r.get("description") or "").strip()
    if desc:
        bits.append(desc[:120] + ("…" if len(desc) > 120 else ""))
    return " · ".join(bits)


# ── recipe input (lines, as the model writes them) ───────────────────────────

_SECTION = re.compile(r"^\s*#+\s*(.+?)\s*:?\s*$")


def ingredients_payload(lines: List[str]) -> List[Dict[str, Any]]:
    """"200 g di farina 00" → quantity 200, note "g farina 00" (Mealie shows
    "200 g farina 00" and scales the 200). "# Per la crema" opens a section.
    Ranges and q.b. stay text only."""
    out: List[Dict[str, Any]] = []
    title = None
    for raw in lines or []:
        raw = str(raw or "").strip().lstrip("-•* ").strip()
        if not raw:
            continue
        m = _SECTION.match(raw) if raw.startswith("#") else None
        if m:
            title = m.group(1)
            continue
        ln = kitchen.parse_line(raw)
        item: Dict[str, Any] = {"quantity": None, "unit": None, "food": None, "note": raw,
                                "originalText": raw}
        if ln.qty is not None and ln.qty_max is None and not kitchen._QB.search(raw):
            unit = ""
            if ln.unit is not None:
                unit = kitchen.PLURAL.get(ln.unit.label, ln.unit.label) if ln.qty > 1 else ln.unit.label
            item["quantity"] = ln.qty
            item["note"] = " ".join(x for x in (unit, ln.rest) if x) or raw
        if title:
            item["title"] = title
            title = None
        out.append(item)
    return out


def steps_payload(lines: List[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    title = None
    for raw in lines or []:
        raw = str(raw or "").strip()
        if not raw:
            continue
        m = _SECTION.match(raw) if raw.startswith("#") else None
        if m:
            title = m.group(1)
            continue
        raw = re.sub(r"^\d+[.)]\s+", "", raw)
        step: Dict[str, Any] = {"text": raw, "ingredientReferences": []}
        if title:
            step["title"] = title
            title = None
        out.append(step)
    return out


def notes_payload(lines: List[str]) -> List[Dict[str, str]]:
    out = []
    for raw in lines or []:
        raw = str(raw or "").strip()
        if not raw:
            continue
        title, sep, text = raw.partition(":")
        if sep and 0 < len(title) <= 40:
            out.append({"title": title.strip(), "text": text.strip()})
        else:
            out.append({"title": "Nota", "text": raw})
    return out


def _slugify(s: str) -> str:
    s = _fold(s)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


async def _tool_refs(m: Mealie, names: List[str]) -> List[Dict[str, Any]]:
    """Recipe tools by name: existing ones reused, missing ones created in the
    catalogue WITHOUT marking them as owned (that is aggiungi_strumento)."""
    have = await m.tools()
    out = []
    for n in names or []:
        n = str(n or "").strip()
        if not n:
            continue
        t = _find_tool(have, n)
        if t is None:
            t = await m.create_tool(n, [])
            have.append(t)
        out.append({"id": t["id"], "name": t["name"], "slug": t["slug"]})
    return out


def _find_tool(tools: List[Dict[str, Any]], name: str) -> Optional[Dict[str, Any]]:
    f, s = _fold(name), _slugify(name)
    for t in tools:
        if _fold(t.get("name", "")) == f or t.get("slug") == s:
            return t
    return None


_SLUG_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,199}$")


async def _resolve_recipe(m: Mealie, ref: str) -> Dict[str, Any]:
    """A recipe by slug, else by name (exact, then the only search hit)."""
    ref = (ref or "").strip()
    if not ref:
        raise HTTPException(422, "indica la ricetta (slug o nome)")
    # a ref that is already a slug is used as it is; anything else (a name, a
    # path like `../users/self`) is slugified: never a raw path segment (V3-H1)
    slug = ref if _SLUG_RX.match(ref) else _slugify(ref)
    try:
        if not slug:
            raise MealieError(404, "non trovato in Mealie")
        return await m.recipe(slug)
    except MealieError as e:
        if e.status != 404:
            raise
    res = (await m.search_recipes(ref, per_page=6)).get("items") or []
    exact = [r for r in res if _fold(r.get("name", "")) == _fold(ref)]
    pick = exact[0] if exact else res[0] if len(res) == 1 else None
    if pick is None:
        if not res:
            raise HTTPException(404, f"nessuna ricetta «{ref}» nel ricettario")
        raise HTTPException(409, "più ricette corrispondono, scegli lo slug: "
                            + "; ".join(f"{r.get('name')} ({r.get('slug')})" for r in res))
    return await m.recipe(pick["slug"])


# ── models (POST bodies) ─────────────────────────────────────────────────────

_ING = ("Righe come le scriveresti: '200 g farina 00', '2 uova', 'sale q.b.'. "
        "Una riga '# Per la crema' apre una sezione.")


class RecipeIn(BaseModel):
    nome: str = Field(..., description="title of the recipe")
    descrizione: str = ""
    porzioni: Optional[float] = Field(None, description="base number of servings")
    tempo_preparazione: str = Field("", description="e.g. '20 min'")
    tempo_cottura: str = ""
    tempo_totale: str = ""
    ingredienti: List[str] = Field(default_factory=list, description=_ING)
    passaggi: List[str] = Field(default_factory=list, description="one step per line; '# Title' opens a phase")
    note: List[str] = Field(default_factory=list, description="'Title: text' (wine, variations, storage)")
    tag: List[str] = Field(default_factory=list)
    strumenti: List[str] = Field(default_factory=list, description="tools needed")
    fonte: str = Field("", description="inspiration URL")


class RecipePatch(BaseModel):
    ricetta: str = Field(..., description="slug or name of the recipe to edit")
    nome: Optional[str] = None
    descrizione: Optional[str] = None
    porzioni: Optional[float] = None
    tempo_preparazione: Optional[str] = None
    tempo_cottura: Optional[str] = None
    tempo_totale: Optional[str] = None
    ingredienti: Optional[List[str]] = Field(None, description="REPLACES all the ingredients. " + _ING)
    passaggi: Optional[List[str]] = Field(None, description="REPLACES all the steps")
    note: Optional[List[str]] = Field(None, description="REPLACES the notes")
    tag: Optional[List[str]] = Field(None, description="REPLACES the tags")
    strumenti: Optional[List[str]] = Field(None, description="REPLACES the tools")
    fonte: Optional[str] = None


class ImportIn(BaseModel):
    url: str = Field(..., description="recipe page")
    tag: List[str] = Field(default_factory=list, description="tags to add")


class ToolsIn(BaseModel):
    nomi: List[str] = Field(..., description="tools, e.g. ['Planetaria', 'Termometro a sonda']")


class PlanIn(BaseModel):
    data: str = Field(..., description="YYYY-MM-DD")
    tipo: str = Field("cena", description="colazione|pranzo|cena|contorno|spuntino|bevanda|dolce")
    ricetta: str = Field("", description="slug or name of a recipe in the recipe book")
    titolo: str = Field("", description="free dish if it is not in the recipe book")
    nota: str = ""


class PlanDel(BaseModel):
    id: int = Field(..., description="id of the menu entry (from menu)")


class ShopAdd(BaseModel):
    voci: List[str] = Field(..., description="e.g. ['3 limoni', '200 g burro', 'basilico']")
    lista: str = Field("", description="name of the list; empty = the default one")


class ShopRecipe(BaseModel):
    ricetta: str = Field(..., description="slug or name")
    porzioni: Optional[float] = Field(None, description="servings to buy; empty = those of the recipe")
    lista: str = ""


class ShopCheck(BaseModel):
    voci: List[str] = Field(..., description="text or code [xxxxxxxx] of the items")
    spuntato: bool = Field(True, description="false = untick")
    lista: str = ""


class ShopClear(BaseModel):
    lista: str = ""
    solo_spuntati: bool = Field(True, description="false = empty the WHOLE list")


# ── recipes ──────────────────────────────────────────────────────────────────

R = dict(dependencies=[Depends(auth), Depends(caller)], response_class=PlainTextResponse)
# Knowledge and arithmetic: the person is required, their Mealie token is not.
K = dict(dependencies=[Depends(auth), Depends(persona)], response_class=PlainTextResponse)


@app.get("/ricette", operation_id="cerca_ricette", **R,
         summary="Search the Mealie recipe book by text, tag or tool")
async def cerca_ricette(q: str = Query("", description="free text; empty = the most recent"),
                        tag: str = Query("", description="slug of a tag"),
                        strumento: str = Query("", description="slug of a tool"),
                        limite: int = Query(10, ge=1, le=30), m: Mealie = Depends(mealie)):
    d = await m.search_recipes(q.strip(), [tag] if tag else None, [strumento] if strumento else None, limite)
    items = d.get("items") or []
    if not items:
        return _text("Nessuna ricetta trovata nel ricettario." if (q or tag or strumento)
                     else "Il ricettario è vuoto.")
    return _text(f"{d.get('total', len(items))} ricette, le prime {len(items)}:\n"
                 + "\n".join(summary_line(r) for r in items))


@app.get("/ricette/leggi", operation_id="leggi_ricetta", **R,
         summary="Read a recipe (ingredients, steps, notes), also scaled to N servings")
async def leggi_ricetta(ricetta: str = Query(..., description="slug or name"),
                        porzioni: Optional[float] = Query(None, gt=0, description="riscala a queste porzioni"),
                        parte: str = Query("tutto", description="tutto|ingredienti|passaggi|note"),
                        m: Mealie = Depends(mealie)):
    rec = await _resolve_recipe(m, ricetta)
    return _text(format_recipe(rec, await m.recipe_link(rec["slug"]), porzioni, parte.strip().lower(),
                               await m.household_slug()))


@app.get("/ricette/suggerimenti", operation_id="suggerisci_ricette", **R,
         summary="Recipes in the recipe book that can be made with the tools I have in my kitchen")
async def suggerisci_ricette(limite: int = Query(8, ge=1, le=20), m: Mealie = Depends(mealie)):
    d = await m.suggestions(limite)
    rows = []
    for it in (d or {}).get("items") or []:
        r = it.get("recipe") or {}
        miss = [t.get("name") for t in it.get("missingTools") or []]
        rows.append(summary_line(r) + (f" · mancano: {', '.join(miss)}" if miss else ""))
    return _text("\n".join(rows) if rows else "Nessun suggerimento: il ricettario è vuoto o non c'è nulla di fattibile.")


@app.get("/ricette/anteprima", operation_id="anteprima_ricetta_url", **R,
         summary="Read a recipe from a website WITHOUT saving it (chef-agent fetches the page itself, public sites only)")
async def anteprima_ricetta_url(url: str = Query(..., description="recipe page")):
    # A GET, so brain-assist runs it with no approval: it is exactly as harmful as
    # read_url (a guarded fetch of a public page) and no more — see web.py.
    page = await _page(url)
    rec = web.schema_recipe(page.text)
    if not isinstance(rec, dict) or not rec.get("name"):
        return _text(SCRAPE_FAILED)
    return _text(format_schema_org(rec, page.url) + "\n(Anteprima: non salvata. Per salvarla: importa_ricetta_url.)")


SCRAPE_FAILED = ("Non riesco a leggere la ricetta da questa pagina (blocco anti-bot o pagina senza dati "
                 "strutturati schema.org). Alternativa: read_url sulla pagina, poi crea_ricetta con fonte=<url>.")


def _duration(v: Any) -> str:
    """"PT1H30M" → "1 h 30 min"; anything else as it is."""
    s = str(v or "").strip()
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?", s, re.I)
    if not m or not (m.group(1) or m.group(2)):
        return s
    h, mi = int(m.group(1) or 0), int(m.group(2) or 0)
    h, mi = h + mi // 60, mi % 60
    return " ".join(x for x in (f"{h} h" if h else "", f"{mi} min" if mi else ""))


def _steps_of(node: Any, out: List[str], section: str = "") -> None:
    if isinstance(node, str):
        for line in [x.strip() for x in node.split("\n") if x.strip()]:
            out.append(line)
    elif isinstance(node, list):
        for x in node:
            _steps_of(x, out, section)
    elif isinstance(node, dict):
        if node.get("itemListElement"):
            if node.get("name"):
                out.append(f"[{node['name']}]")
            _steps_of(node["itemListElement"], out)
        elif node.get("text"):
            out.append(str(node["text"]).strip())


def format_schema_org(d: Dict[str, Any], url: str = "") -> str:
    """A scraped page (schema.org Recipe, what Mealie's test-scrape returns)."""
    head = [f"# {d.get('name')}"]
    src = d.get("url") or url
    if src:
        head.append(f"Fonte: {src}")
    meta = []
    y = d.get("recipeYield")
    if isinstance(y, list):
        y = next((str(x) for x in y if not str(x).isdigit()), y[0] if y else "")
    if y:
        meta.append(f"Resa: {y}")
    for k, lab in (("prepTime", "Preparazione"), ("cookTime", "Cottura"), ("totalTime", "Totale")):
        if d.get(k):
            meta.append(f"{lab} {_duration(d[k])}")
    if meta:
        head.append(" · ".join(meta))
    if d.get("description"):
        desc = str(d["description"]).strip()
        head.append(desc[:400] + ("…" if len(desc) > 400 else ""))
    ing = ["## Ingredienti"] + [f"- {str(x).strip()}" for x in d.get("recipeIngredient") or []
                                 if str(x).strip()]
    steps: List[str] = []
    _steps_of(d.get("recipeInstructions"), steps)
    body = ["## Procedimento"]
    n = 0
    for st in steps:
        if st.startswith("[") and st.endswith("]"):
            body.append(st)
        else:
            n += 1
            body.append(f"{n}. {st}")
    return "\n".join(head + ing + body)


async def _page(url: str) -> web.Page:
    """The page at `url`, fetched BY US through the SSRF guard (every redirect hop
    vetted, address pinned, size and time capped): see web.py. Mealie only ever
    receives the recipe, never a URL it could resolve and follow itself."""
    if not re.match(r"^https?://[^\s/]+\.[^\s/]+", url or ""):
        raise HTTPException(422, "serve un URL http(s) completo")
    try:
        return await web.fetch(url)
    except web.WebError as e:
        raise HTTPException(e.status, e.message) from None


@app.post("/ricette/importa", operation_id="importa_ricetta_url", **R,
          summary="Import the recipe of a web page into the recipe book")
async def importa_ricetta_url(body: ImportIn, m: Mealie = Depends(mealie)):
    page = await _page(body.url)
    rec0 = web.schema_recipe(page.text)
    if not isinstance(rec0, dict) or not rec0.get("name"):
        raise HTTPException(422, SCRAPE_FAILED)
    try:
        # the recipe WITHOUT its image: Mealie's scraper would download it from inside the
        # server network. We fetch the image ourselves (guarded) and upload it.
        slug = (await m.import_html(json.dumps(web.without_images(rec0), ensure_ascii=False))).strip('"')
    except MealieError as e:
        if 400 <= e.status < 500 and e.status not in (401, 403, 404):
            raise HTTPException(422, SCRAPE_FAILED)
        raise
    rec = await m.recipe(slug)
    tags = list(rec.get("tags") or [])
    have = {x.get("slug") for x in tags}
    tags += [{"name": t, "slug": _slugify(t)} for t in body.tag if _slugify(t) not in have]
    rec = await m.patch_recipe(slug, {"orgURL": page.url, "tags": tags})
    img = web.image_url(rec0, page.url)
    if img:
        try:
            pic = await web.fetch(img, accept=tuple(web.IMAGE_TYPES), limit=web.MAX_IMAGE_BYTES)
            await m.upload_image(slug, pic.body, web.IMAGE_TYPES[pic.ctype])
        except (web.WebError, MealieError):
            log.info("recipe image not imported")
    n_ing = len(rec.get("recipeIngredient") or [])
    n_steps = len(rec.get("recipeInstructions") or [])
    return _text(f"Importata «{rec.get('name')}» (slug: {slug}): {n_ing} ingredienti, {n_steps} passaggi, "
                 f"{_fmt_q(rec.get('recipeServings')) or '?'} porzioni.\nLink: {await m.recipe_link(slug)}")


def _recipe_fields(b: Any, partial: bool) -> Dict[str, Any]:
    def given(v: Any) -> bool:
        return v is not None if partial else True
    data: Dict[str, Any] = {}
    if given(b.descrizione):
        data["description"] = b.descrizione or ""
    if given(b.porzioni) and b.porzioni is not None:
        data["recipeServings"] = float(b.porzioni)
        data["recipeYield"] = f"{_fmt_q(b.porzioni)} porzioni"
    for attr, key in (("tempo_preparazione", "prepTime"), ("tempo_cottura", "performTime"),
                      ("tempo_totale", "totalTime")):
        v = getattr(b, attr)
        if given(v):
            data[key] = v or None
    if given(b.ingredienti):
        data["recipeIngredient"] = ingredients_payload(b.ingredienti or [])
    if given(b.passaggi):
        data["recipeInstructions"] = steps_payload(b.passaggi or [])
    if given(b.note):
        data["notes"] = notes_payload(b.note or [])
    if given(b.tag):
        data["tags"] = [{"name": t.strip(), "slug": _slugify(t)} for t in b.tag or [] if t.strip()]
    if given(b.fonte):
        data["orgURL"] = b.fonte or None
    return data


@app.post("/ricette/crea", operation_id="crea_ricetta", **R,
          summary="Save a recipe worked out together in the recipe book")
async def crea_ricetta(body: RecipeIn, m: Mealie = Depends(mealie)):
    if not body.nome.strip():
        raise HTTPException(422, "la ricetta ha bisogno di un nome")
    slug = (await m.create_recipe(body.nome.strip())).strip('"')
    data = _recipe_fields(body, partial=False)
    if body.strumenti:
        data["tools"] = await _tool_refs(m, body.strumenti)
    rec = await m.patch_recipe(slug, data)
    return _text(f"Salvata «{rec.get('name')}» (slug: {slug}): {len(data.get('recipeIngredient', []))} "
                 f"ingredienti, {len(data.get('recipeInstructions', []))} passaggi.\n"
                 f"Link: {await m.recipe_link(slug)}")


@app.post("/ricette/aggiorna", operation_id="aggiorna_ricetta", **R,
          summary="Edit a recipe: only the given fields (lists are replaced)")
async def aggiorna_ricetta(body: RecipePatch, m: Mealie = Depends(mealie)):
    rec = await _resolve_recipe(m, body.ricetta)
    data = _recipe_fields(body, partial=True)
    if body.nome:
        data["name"] = body.nome.strip()
    if body.strumenti is not None:
        data["tools"] = await _tool_refs(m, body.strumenti)
    if not data:
        raise HTTPException(422, "nessun campo da modificare")
    rec = await m.patch_recipe(rec["slug"], data)
    names = {"description": "descrizione", "recipeServings": "porzioni", "prepTime": "preparazione",
             "performTime": "cottura", "totalTime": "tempo totale", "recipeIngredient": "ingredienti",
             "recipeInstructions": "passaggi", "notes": "note", "tags": "tag", "tools": "strumenti",
             "orgURL": "fonte", "name": "nome"}
    changed = ", ".join(names[k] for k in data if k in names)
    return _text(f"Aggiornata «{rec.get('name')}» (slug: {rec.get('slug')}): {changed}.\n"
                 f"Link: {await m.recipe_link(rec.get('slug'))}")


# ── arithmetic ───────────────────────────────────────────────────────────────

@app.get("/cucina/scala", operation_id="scala_porzioni", **K,
         summary="Rescale the ingredients of a recipe (or of free lines) to N servings")
async def scala_porzioni(a: float = Query(..., gt=0, description="wanted servings"),
                         ricetta: str = Query("", description="slug or name (or use 'ingredienti')"),
                         ingredienti: str = Query("", description="lines separated by ';' or newline"),
                         da: Optional[float] = Query(None, gt=0, description="starting servings"),
                         m: Optional[Mealie] = Depends(mealie_facoltativo)):
    if ricetta.strip():
        if m is None:
            raise HTTPException(401, SENZA_MEALIE)
        rec = await _resolve_recipe(m, ricetta)
        base = da or float(rec.get("recipeServings") or 0) or None
        lines = [ingredient_text(i) for i in rec.get("recipeIngredient") or []]
        head = f"{rec.get('name')}: da {_fmt_q(base)} a {_fmt_q(a)} porzioni" if base else ""
    else:
        base = da
        lines = [x.strip() for x in re.split(r"[;\n]", ingredienti) if x.strip()]
        head = f"Da {_fmt_q(base)} a {_fmt_q(a)} porzioni" if base else ""
    if not base:
        raise HTTPException(422, "porzioni di partenza sconosciute: indica 'da'")
    if not lines:
        raise HTTPException(422, "nessun ingrediente da scalare")
    f = a / base
    return _text(head + f" (×{_fmt_q(f)}):\n" + "\n".join(f"- {kitchen.scale_line(x, f)}" for x in lines)
                 + "\n(Uova, lievito e spezie: arrotonda con buon senso; tempi di cottura NON scalano in proporzione.)")


@app.get("/cucina/converti", operation_id="converti_unita", **K,
         summary="Convert kitchen units: weight, volume, cups/spoons, °C/°F, and volume↔weight per ingredient")
async def converti_unita(quantita: float = Query(..., description="e.g. 1.5"),
                         da: str = Query(..., description="e.g. cup, tazza, oz, °F, cucchiaio"),
                         a: str = Query(..., description="e.g. g, ml, °C"),
                         ingrediente: str = Query("", description="needed for volume↔weight (flour, butter…)")):
    try:
        return _text(kitchen.convert(quantita, da, a, ingrediente))
    except ValueError as e:
        raise HTTPException(422, str(e))


# ── cooking calculator (pure arithmetic, cottura.py) ─────────────────────────

class CotturaIn(BaseModel):
    alimento: str = Field(..., description="cut or food: 'T-bone', 'costata', 'petto di pollo', 'pollo intero', 'lonza di maiale', 'salmone', 'orata', 'polpo', 'uova', 'patate'… (Italian names)")
    peso_g: Optional[float] = Field(None, description="weight of the piece in grams")
    spessore_cm: Optional[float] = Field(None, description="thickness (steaks, fillets) or diameter (roasts): more precise than weight")
    cottura: str = Field("", description="al sangue|media al sangue|media|ben cotta|rosa…; eggs: alla coque|barzotto|sodo|in camicia; empty = the recommended one")
    temperatura_cuore: Optional[float] = Field(None, ge=30, le=98, description="wanted final core °C, instead of 'cottura'")
    metodo: str = Field("", description="forno|ventilato|cottura inversa|padella|griglia|friggitrice ad aria|sottovuoto|vapore|bollito|brasato; empty = the recommended one")
    partenza: str = Field("frigo", description="frigo|ambiente")
    temperatura_forno: Optional[float] = Field(None, description="oven °C if already decided")
    utensili: Optional[List[str]] = Field(None, description="empty = those registered in the kitchen (Mealie, if connected)")


async def _my_tools(m: Mealie) -> Optional[List[str]]:
    """Kitchen tools of the caller's household; None when Mealie can't say."""
    try:
        hh = await m.household_slug()
        return [t["name"] for t in await m.tools() if hh in (t.get("householdsWithTool") or [])]
    except MealieError:
        return None


@app.post("/cucina/cottura", operation_id="calcola_cottura", **K,
          summary="Calculated cooking plan: core temperature, times (ranges), resting, food safety")
async def calcola_cottura(body: CotturaIn, m: Optional[Mealie] = Depends(mealie_facoltativo)):
    """Deterministic calculation (heat-conduction model + USDA-FSIS tables): use it BEFORE giving
    times or temperatures for meat, fish, eggs or vegetables, instead of estimating them. Report the ranges as they are."""
    # Senza Mealie collegato: nessun controllo degli utensili (None = non si sa).
    tools = body.utensili if body.utensili is not None else (await _my_tools(m) if m is not None else None)
    try:
        piano = cottura.calcola(body.alimento, body.peso_g, body.spessore_cm, body.cottura, body.temperatura_cuore,
                                body.metodo, body.partenza, body.temperatura_forno, tools)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return _text(piano.testo())


@app.get("/cucina/cottura/tabella", operation_id="tabella_cotture", **K,
         summary="Reference table: doneness → core °C, safety minimums, sous-vide times by thickness")
async def tabella_cotture(alimento: str = Query("", description="empty = list of the supported foods")):
    try:
        return _text(cottura.tabella(alimento))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/cucina/cottura/forno", operation_id="converti_forno", **K,
         summary="Convert temperature and time between a static oven, a fan oven and an air fryer")
async def converti_forno(temperatura: float = Query(..., ge=30, le=300, description="°C of the recipe"),
                         da: str = Query(..., description="statico|ventilato|friggitrice"),
                         a: str = Query(..., description="statico|ventilato|friggitrice"),
                         tempo_min: Optional[float] = Query(None, gt=0, description="minutes of the recipe")):
    try:
        return _text(cottura.converti_forno(temperatura, tempo_min, da, a))
    except ValueError as e:
        raise HTTPException(422, str(e))


# ── kitchen tools ────────────────────────────────────────────────────────────

@app.get("/strumenti", operation_id="strumenti_cucina", **R,
         summary="The tools I have in my kitchen (and, with tutti=true, those only mentioned by recipes)")
async def strumenti_cucina(tutti: bool = Query(False), m: Mealie = Depends(mealie)):
    hh = await m.household_slug()
    tools = await m.tools()
    mine = [t["name"] for t in tools if hh in (t.get("householdsWithTool") or [])]
    other = [t["name"] for t in tools if hh not in (t.get("householdsWithTool") or [])]
    out = [f"In cucina ({len(mine)}): " + (", ".join(mine) if mine else "nessuno registrato")]
    if tutti and other:
        out.append(f"Nel catalogo ma non in cucina ({len(other)}): " + ", ".join(other))
    return _text("\n".join(out))


@app.post("/strumenti/aggiungi", operation_id="aggiungi_strumento", **R,
          summary="Register the tools I have in my kitchen (creates the new ones)")
async def aggiungi_strumento(body: ToolsIn, m: Mealie = Depends(mealie)):
    hh = await m.household_slug()
    tools = await m.tools()
    added, already = [], []
    for n in body.nomi:
        n = n.strip()
        if not n:
            continue
        t = _find_tool(tools, n)
        if t is None:
            t = await m.create_tool(n, [hh])
            tools.append(t)
            added.append(t["name"])
        elif hh in (t.get("householdsWithTool") or []):
            already.append(t["name"])
        else:
            t["householdsWithTool"] = list(t.get("householdsWithTool") or []) + [hh]
            await m.update_tool(t, t["householdsWithTool"])
            added.append(t["name"])
    out = []
    if added:
        out.append("Aggiunti alla cucina: " + ", ".join(added) + ".")
    if already:
        out.append("Già presenti: " + ", ".join(already) + ".")
    return _text(" ".join(out) or "Nessun nome valido.")


@app.post("/strumenti/rimuovi", operation_id="rimuovi_strumento", **R,
          summary="Remove tools from my kitchen (they stay in the recipe catalogue)")
async def rimuovi_strumento(body: ToolsIn, m: Mealie = Depends(mealie)):
    hh = await m.household_slug()
    tools = await m.tools()
    removed, missing = [], []
    for n in body.nomi:
        t = _find_tool(tools, n)
        if t is None or hh not in (t.get("householdsWithTool") or []):
            missing.append(n)
            continue
        t["householdsWithTool"] = [x for x in t.get("householdsWithTool") or [] if x != hh]
        await m.update_tool(t, t["householdsWithTool"])
        removed.append(t["name"])
    out = []
    if removed:
        out.append("Tolti dalla cucina: " + ", ".join(removed) + ".")
    if missing:
        out.append("Non risultavano in cucina: " + ", ".join(missing) + ".")
    return _text(" ".join(out) or "Niente da fare.")


# ── meal plan ────────────────────────────────────────────────────────────────

def _date(s: str, default: date) -> date:
    s = (s or "").strip()
    if not s:
        return default
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise HTTPException(422, f"data non valida: {s} (usa YYYY-MM-DD)")


@app.get("/menu", operation_id="menu", **R, summary="The meal plan (menu) between two dates")
async def menu(dal: str = Query("", description="YYYY-MM-DD; empty = today"),
               al: str = Query("", description="YYYY-MM-DD; empty = from + 6 days"),
               m: Mealie = Depends(mealie)):
    a = _date(dal, _today())
    b = _date(al, a + timedelta(days=6))
    if b < a:
        a, b = b, a
    if (b - a).days > 62:
        raise HTTPException(422, "al massimo due mesi alla volta")
    rows = await m.mealplans(a.isoformat(), b.isoformat())
    if not rows:
        return _text(f"Menu vuoto dal {a.isoformat()} al {b.isoformat()}.")
    order = list(ENTRY_LABEL)
    rows.sort(key=lambda e: (e.get("date") or "", order.index(e.get("entryType")) if e.get("entryType") in order else 9))
    out, cur = [], None
    for e in rows:
        d = e.get("date")
        if d != cur:
            cur = d
            try:
                wd = WEEKDAYS[date.fromisoformat(d).weekday()]
            except (TypeError, ValueError):
                wd = ""
            out.append(f"{wd} {d}:")
        rec = e.get("recipe") or {}
        what = f"{rec.get('name')} (slug: {rec.get('slug')})" if rec else (e.get("title") or "?")
        extra = f" — {e['text']}" if e.get("text") else ""
        out.append(f"  - [{e.get('id')}] {ENTRY_LABEL.get(e.get('entryType'), e.get('entryType'))}: {what}{extra}")
    return _text("\n".join(out))


@app.post("/menu/aggiungi", operation_id="pianifica_pasto", **R,
          summary="Put a dish on a day's menu (a recipe from the recipe book or a free title)")
async def pianifica_pasto(body: PlanIn, m: Mealie = Depends(mealie)):
    d = _date(body.data, _today())
    kind = ENTRY_TYPES.get(_fold(body.tipo), body.tipo if body.tipo in ENTRY_LABEL else None)
    if kind is None:
        raise HTTPException(422, "tipo: colazione, pranzo, cena, contorno, spuntino, bevanda o dolce")
    data: Dict[str, Any] = {"date": d.isoformat(), "entryType": kind, "text": body.nota or ""}
    what = body.titolo.strip()
    if body.ricetta.strip():
        rec = await _resolve_recipe(m, body.ricetta)
        data["recipeId"] = rec["id"]
        what = rec.get("name") or what
    elif what:
        data["title"] = what
    else:
        raise HTTPException(422, "indica una ricetta o un titolo")
    e = await m.add_mealplan(data)
    return _text(f"Nel menu: {WEEKDAYS[d.weekday()]} {d.isoformat()}, {ENTRY_LABEL[kind]}: {what} [id {e.get('id')}].")


@app.post("/menu/rimuovi", operation_id="rimuovi_dal_menu", **R, summary="Remove an entry from the menu")
async def rimuovi_dal_menu(body: PlanDel, m: Mealie = Depends(mealie)):
    e = await m.mealplan(body.id)
    what = (e.get("recipe") or {}).get("name") or e.get("title") or "?"
    await m.delete_mealplan(body.id)
    return _text(f"Tolto dal menu: {e.get('date')} {ENTRY_LABEL.get(e.get('entryType'), '')}: {what}.")


# ── shopping list ────────────────────────────────────────────────────────────

async def _pick_list(m: Mealie, name: str, create: bool) -> Optional[Dict[str, Any]]:
    lists = await m.shopping_lists()
    want = (name or "").strip()
    if want:
        for lst in lists:
            if _fold(lst.get("name", "")) == _fold(want):
                return lst
        if not create:
            raise HTTPException(404, f"nessuna lista «{want}». Liste: "
                                + (", ".join(x.get("name", "") for x in lists) or "nessuna"))
    else:
        default = default_list_name()
        for lst in lists:
            if _fold(lst.get("name", "")) == _fold(default):
                return lst
        if len(lists) == 1:
            return lists[0]
        if lists and not create:
            raise HTTPException(409, "più liste: indica quale. Liste: "
                                + ", ".join(x.get("name", "") for x in lists))
        want = default
    if not create:
        return None
    return await m.create_shopping_list(want)


def _item_text(i: Dict[str, Any]) -> str:
    q = i.get("quantity") or 0
    unit = (i.get("unit") or {}).get("name") if isinstance(i.get("unit"), dict) else None
    food = (i.get("food") or {}).get("name") if isinstance(i.get("food"), dict) else None
    parts = [_fmt_q(q)] if q else []
    if unit:
        parts.append(kitchen.unit_label(unit, float(q or 0)))
    if food:
        parts.append(food)
    if i.get("note"):
        parts.append(str(i["note"]).strip())
    return " ".join(parts).strip() or (i.get("display") or "").strip()


@app.get("/spesa", operation_id="lista_spesa", **R, summary="The Mealie shopping list")
async def lista_spesa(lista: str = Query("", description="name; empty = the default one"),
                      spuntati: bool = Query(False, description="also show the items already taken"),
                      m: Mealie = Depends(mealie)):
    lst = await _pick_list(m, lista, create=False)
    if lst is None:
        return _text("Nessuna lista della spesa in Mealie: la creo alla prima aggiunta.")
    full = await m.shopping_list(lst["id"])
    items = full.get("listItems") or []
    todo = [i for i in items if not i.get("checked")]
    done = [i for i in items if i.get("checked")]
    out = [f"Lista «{full.get('name')}»: {len(todo)} da prendere, {len(done)} spuntate."]
    out += [f"- [{i['id'][:8]}] {_item_text(i)}" for i in todo]
    if spuntati and done:
        out.append("Spuntate:")
        out += [f"- [{i['id'][:8]}] ✓ {_item_text(i)}" for i in done]
    return _text("\n".join(out))


def _shop_item(raw: str, list_id: str) -> Dict[str, Any]:
    raw = raw.strip()
    ln = kitchen.parse_line(raw)
    if ln.qty is not None and ln.qty_max is None and ln.rest:
        unit = ""
        if ln.unit is not None:
            unit = kitchen.PLURAL.get(ln.unit.label, ln.unit.label) if ln.qty > 1 else ln.unit.label
        return {"shoppingListId": list_id, "quantity": ln.qty,
                "note": " ".join(x for x in (unit, ln.rest) if x)}
    return {"shoppingListId": list_id, "quantity": 0, "note": raw}


async def add_to_list(m: Mealie, list_id: str, items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Adds prepared items (`_shop_item`, or a food-linked item) to a list:
    a free-text voce already open in the list gets its quantity summed (or is
    skipped when there is no quantity to add); a food-linked one is left to
    Mealie, which merges same food and unit itself. Returns (new, merged)."""
    full = await m.shopping_list(list_id)
    open_items = {_fold(i.get("note") or ""): i for i in full.get("listItems") or []
                  if not i.get("checked") and not i.get("foodId") and not i.get("unitId")}
    new: List[Dict[str, Any]] = []
    merged: List[Dict[str, Any]] = []
    for it in items:
        if it.get("foodId"):
            new.append(it)
            continue
        same = open_items.get(_fold(it["note"]))
        if same is not None and (same.get("quantity") or 0) and it["quantity"]:
            same = dict(same, quantity=float(same["quantity"]) + float(it["quantity"]))
            merged = [x for x in merged if x.get("id") != same.get("id")] + [same]
            open_items[_fold(it["note"])] = same
        elif same is not None and not it["quantity"]:
            continue                                   # already on the list, no quantity to add
        else:
            new.append(it)
    if new:
        await m.add_items(new)
    if merged:
        await m.update_items(merged)
    return new, merged


@app.post("/spesa/aggiungi", operation_id="aggiungi_alla_spesa", **R,
          summary="Add items to the shopping list (quantities of identical items are added up)")
async def aggiungi_alla_spesa(body: ShopAdd, m: Mealie = Depends(mealie)):
    voci = [v for v in body.voci if str(v or "").strip()]
    if not voci:
        raise HTTPException(422, "nessuna voce")
    lst = await _pick_list(m, body.lista, create=True)
    new, merged = await add_to_list(m, lst["id"], [_shop_item(v, lst["id"]) for v in voci])
    parts = []
    if new:
        parts.append("aggiunte: " + ", ".join(_item_text(i) for i in new))
    if merged:
        parts.append("quantità aggiornate: " + ", ".join(_item_text(i) for i in merged))
    return _text(f"Lista «{lst.get('name')}»: " + ("; ".join(parts) or "erano già tutte in lista") + ".")


@app.post("/spesa/ricetta", operation_id="aggiungi_ricetta_alla_spesa", **R,
          summary="Put the ingredients of a recipe on the list, scaled to the servings")
async def aggiungi_ricetta_alla_spesa(body: ShopRecipe, m: Mealie = Depends(mealie)):
    rec = await _resolve_recipe(m, body.ricetta)
    base = float(rec.get("recipeServings") or 0) or None
    scale = (body.porzioni / base) if (body.porzioni and base) else 1.0
    lst = await _pick_list(m, body.lista, create=True)
    await m.add_recipe_to_list(lst["id"], rec["id"], scale)
    note = "" if (not body.porzioni or base) else " (porzioni base sconosciute: quantità della ricetta)"
    return _text(f"Ingredienti di «{rec.get('name')}» in lista «{lst.get('name')}»"
                 f" (×{_fmt_q(scale)}){note}. Togli ciò che hai già in dispensa con spunta_spesa.")


@app.post("/spesa/spunta", operation_id="spunta_spesa", **R,
          summary="Tick (or untick) items of the shopping list")
async def spunta_spesa(body: ShopCheck, m: Mealie = Depends(mealie)):
    lst = await _pick_list(m, body.lista, create=False)
    if lst is None:
        raise HTTPException(404, "nessuna lista della spesa")
    items = (await m.shopping_list(lst["id"])).get("listItems") or []
    changed, unknown, ambiguous = [], [], []
    for v in body.voci:
        v = str(v or "").strip().strip("[]")
        if not v:
            continue
        hit = [i for i in items if i["id"].startswith(v)] if re.fullmatch(r"[0-9a-f-]{6,36}", v) else []
        if not hit:
            f = _fold(v)
            pool = [i for i in items if bool(i.get("checked")) != body.spuntato]
            exact = [i for i in pool if _fold(_item_text(i)) == f or _fold(i.get("note") or "") == f]
            hit = exact or [i for i in pool if f in _fold(_item_text(i))]
        if not hit:
            unknown.append(v)
        elif len(hit) > 1:
            ambiguous.append(f"«{v}»: " + ", ".join(f"[{i['id'][:8]}] {_item_text(i)}" for i in hit[:5]))
        else:
            changed.append(dict(hit[0], checked=body.spuntato))
    if changed:
        await m.update_items(changed)
    out = []
    if changed:
        out.append(("Spuntate: " if body.spuntato else "Rimesse in lista: ")
                   + ", ".join(_item_text(i) for i in changed) + ".")
    if ambiguous:
        out.append("Ambigue (usa il codice): " + "; ".join(ambiguous) + ".")
    if unknown:
        out.append("Non trovate: " + ", ".join(unknown) + ".")
    return _text(" ".join(out) or "Niente da fare.")


@app.post("/spesa/svuota", operation_id="svuota_spesa", **R,
          summary="Delete the ticked items from the list (or all of them, with solo_spuntati=false)")
async def svuota_spesa(body: ShopClear, m: Mealie = Depends(mealie)):
    lst = await _pick_list(m, body.lista, create=False)
    if lst is None:
        return _text("Nessuna lista della spesa.")
    items = (await m.shopping_list(lst["id"])).get("listItems") or []
    gone = [i for i in items if i.get("checked") or not body.solo_spuntati]
    if not gone:
        return _text(f"Lista «{lst.get('name')}»: niente da eliminare.")
    await m.delete_items([i["id"] for i in gone])
    left = len(items) - len(gone)
    return _text(f"Lista «{lst.get('name')}»: eliminate {len(gone)} voci, ne restano {left}.")


# ── extra routers (one module per feature, to keep this file stable) ────────

from .spesa_app import router as _spesa_app_router  # noqa: E402
from .varianti import router as _varianti_router  # noqa: E402

# Included routers with their extra dependencies: connector_optional_ops reads
# them here (FastAPI ≥ 0.13x no longer copies included routes in app.routes).
_INCLUDED: List[Any] = []


def _include(router: Any, deps: Optional[List[Any]] = None) -> None:
    _INCLUDED.append((router, list(deps or [])))
    app.include_router(router, dependencies=deps)


_include(_varianti_router)
# ERI Task's «Spesa» screen (JSON, not a tool: hidden from the OpenAPI document)
_include(_spesa_app_router, [Depends(auth), Depends(caller)])


# ── a lean OpenAPI document ──────────────────────────────────────────────────

# ── sapere: manuale di cucina e alimenti (moduli propri, stessa auth) ───────

# Sapere generale: serve la persona, non Mealie (x-second-brain connector optional).
_include(sapere.router, [Depends(auth), Depends(persona)])
_include(alimenti.router, [Depends(auth), Depends(persona)])
_include(video.router, [Depends(auth), Depends(persona)])


def _strip(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in node.items() if k != "title" or not isinstance(v, str)}
    if isinstance(node, list):
        return [_strip(x) for x in node]
    return node


def _depends_on(dep: Any, target: Callable[..., Any]) -> bool:
    return any(d.call is target or _depends_on(d, target) for d in dep.dependencies)


def connector_optional_ops() -> set:
    """operationIds that do NOT need the caller's Mealie token: every route
    whose dependency tree lacks `caller`. Derived, never listed by hand, so a
    new knowledge route is marked by itself and a Mealie one can never be."""
    routes = [(r, []) for r in app.routes if isinstance(r, APIRoute)]
    routes += [(r, deps) for router, deps in _INCLUDED for r in router.routes if isinstance(r, APIRoute)]
    needs = {r.operation_id for r, deps in routes
             if _depends_on(r.dependant, caller) or any(d.dependency is caller for d in deps)}
    return {r.operation_id for r, _ in routes
            if r.include_in_schema and r.operation_id and r.operation_id not in needs}


# SPEC §32.7: brain-assist calls these also for a person without the Mealie
# connector, with the identity headers only.
CONNECTOR_OPTIONAL = {"connector": "optional"}


def lean_openapi() -> Dict[str, Any]:
    """Every byte of a tool schema is prompt: drop Pydantic's `title`s and the
    422 responses (ERI never reads responses' schemas). Operations that work
    without Mealie get `x-second-brain: {"connector": "optional"}`."""
    if app.openapi_schema:
        return app.openapi_schema
    doc = get_openapi(title=app.title, version=app.version, description=app.description,
                      routes=app.routes)
    optional = connector_optional_ops()
    for item in doc.get("paths", {}).values():
        for op in item.values():
            if isinstance(op, dict):
                op.get("responses", {}).pop("422", None)
                if op.get("operationId") in optional:
                    op["x-second-brain"] = dict(CONNECTOR_OPTIONAL)
    comps = doc.get("components", {}).get("schemas", {})
    for k in ("HTTPValidationError", "ValidationError"):
        comps.pop(k, None)
    info = doc["info"]
    doc = _strip(doc)
    doc["info"] = info
    app.openapi_schema = doc
    return doc


app.openapi = lean_openapi  # type: ignore[method-assign]
