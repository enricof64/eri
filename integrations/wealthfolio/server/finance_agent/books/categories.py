# SPDX-License-Identifier: MPL-2.0
"""Slice B, the category TREE (docs/dev/eri-finance-settings.md section 3.3).

Categories are NAMES everywhere else (rules, the person's own category on a movement, merchant profiles): the tree is a layer over the names, so
nothing that refers to a name changes. A name that a rule or an override uses but that has no row here is a ROOT (an existing person sees today's
flat list unchanged). A parent is a roll-up only. Three levels at most. No rename (it would rewrite rules and history): archive and create.
Idempotent, audited by name only."""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

from ..plan import ops_rules, rules as R  # noqa: F401  (ops_rules registers the 'rules' store)
from ..plan.opsbase import Op, OpError, Prepared, StaleRequest
from . import registry
from .ctx import BooksCtx
from .store_b import Cat, PgCategories  # noqa: F401  registers the store
from .util import digest, need_rev, only, text

MAX_DEPTH = 3
RESERVED = {R.UNCATEGORISED.lower(), R.TRANSFER_CATEGORY.lower()}
KINDS = ("expense", "income")


def by_name(cats: Iterable[Cat]) -> Dict[str, Cat]:
    return {c.name.lower(): c for c in cats}


def depth(cats: Dict[str, Cat], name: str) -> int:
    """1 for a root. A broken chain (a parent that is gone) counts as a root."""
    n, cur, seen = 1, cats.get(name.lower()), set()
    while cur is not None and cur.parent and cur.parent.lower() in cats and cur.name.lower() not in seen:
        seen.add(cur.name.lower())
        n += 1
        cur = cats[cur.parent.lower()]
    return n


def height(cats: Dict[str, Cat], name: str) -> int:
    """Levels in the subtree under `name`, itself included."""
    kids = [c for c in cats.values() if (c.parent or "").lower() == name.lower() and c.name.lower() != name.lower()]
    return 1 + max((height(cats, k.name) for k in kids), default=0)


def descendants(cats: Iterable[Cat], name: str) -> List[str]:
    """`name` and every category under it (the roll-up of reports)."""
    allc = list(cats)
    out, todo = [name], [name]
    while todo:
        cur = todo.pop()
        for c in allc:
            if (c.parent or "").lower() == cur.lower() and c.name not in out:
                out.append(c.name)
                todo.append(c.name)
    return out


async def used_names(ctx: BooksCtx, person: str) -> List[str]:
    """Names the person's rules and own categories already use (their implicit roots)."""
    rs = await ctx.get("rules")
    names = {r.category for r in await rs.rules(person)} | set((await rs.overrides(person)).values())
    return sorted(n for n in names if n)


async def known(ctx: BooksCtx, person: str) -> Dict[str, Cat]:
    cats = by_name(await (await ctx.get("categories")).categories(person))
    for n in await used_names(ctx, person):
        cats.setdefault(n.lower(), Cat(n))
    return cats


def _name(v: Any, what: str = "name") -> str:
    n = text(v, 60, what)
    if n.lower() in RESERVED:
        raise OpError(f"«{n}» is a name ERI uses itself")
    return n


# ── create ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_create(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("name", "parent", "kind"), "category_create")
    out: Dict[str, Any] = {"name": _name(a.get("name")), "kind": a.get("kind") or "expense"}
    if out["kind"] not in KINDS:
        raise OpError("kind is expense or income")
    if a.get("parent") is not None:
        out["parent"] = _name(a["parent"], "parent")
    return out


async def _check_create(ctx: BooksCtx, person: str, a: Dict[str, Any]):
    cats = await known(ctx, person)
    have = cats.get(a["name"].lower())
    parent = cats.get(a["parent"].lower()) if a.get("parent") else None
    if a.get("parent") and (parent is None or parent.archived):
        raise OpError("that parent category was not found")
    if parent is not None and depth(cats, parent.name) + 1 > MAX_DEPTH:
        raise OpError(f"categories go {MAX_DEPTH} levels deep at most")
    return cats, have, parent


async def _p_create(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    cats, have, parent = await _check_create(ctx, person, a)
    st = await ctx.get("categories")
    rev = digest(await st.rev(person, [a["name"], a.get("parent") or ""]), have is not None)
    if have is not None and not have.archived:
        if (have.parent or None) == (parent.name if parent else None) or (have.parent is None and parent is None):
            return Prepared(rev, "That category is already there: nothing changes.")
        raise OpError("a category of that name exists elsewhere in the tree: move it instead")
    return Prepared(rev, f"Add the category «{a['name']}»" + (f" under «{parent.name}»." if parent else " at the top.")
                    if have is None else f"Bring back the category «{have.name}».")


async def _e_create(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    cats, have, parent = await _check_create(ctx, person, a)
    st = await ctx.get("categories")
    want_parent = parent.name if parent else None
    if have is not None and not have.archived:
        if (have.parent or None) == want_parent:
            return "That category is already there: nothing changed."
        raise OpError("a category of that name exists elsewhere in the tree: move it instead")
    need_rev(a, digest(await st.rev(person, [a["name"], a.get("parent") or ""]), have is not None))
    await st.put(person, Cat(have.name if have else a["name"], want_parent, a["kind"], have.position if have else len(cats), False))
    return "The category is added." if have is None else "The category is back."


# ── move ────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_move(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("name", "parent"), "category_move")
    return {"name": _name(a.get("name")), "parent": _name(a["parent"], "parent") if a.get("parent") else None}


async def _check_move(ctx: BooksCtx, person: str, a: Dict[str, Any]):
    cats = await known(ctx, person)
    c = cats.get(a["name"].lower())
    if c is None or c.archived:
        raise OpError("that category was not found")
    p = None
    if a["parent"]:
        p = cats.get(a["parent"].lower())
        if p is None or p.archived:
            raise OpError("that parent category was not found")
        if p.name.lower() == c.name.lower() or p.name.lower() in {n.lower() for n in descendants(cats.values(), c.name)}:
            raise OpError("a category cannot go under itself or under one of its own sub-categories")
        if depth(cats, p.name) + height(cats, c.name) > MAX_DEPTH:
            raise OpError(f"categories go {MAX_DEPTH} levels deep at most")
    return cats, c, p


async def _p_move(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    cats, c, p = await _check_move(ctx, person, a)
    st = await ctx.get("categories")
    same = (c.parent or None) == (p.name if p else None)
    return Prepared(await st.rev(person, [c.name, a["parent"] or ""]), "That category is already there: nothing changes." if same else
                    f"Move «{c.name}» " + (f"under «{p.name}»" if p else "to the top") + ". Rules and past movements keep their category: only the grouping of reports changes.")


async def _e_move(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    cats, c, p = await _check_move(ctx, person, a)
    st = await ctx.get("categories")
    new_parent = p.name if p else None
    if (c.parent or None) == new_parent:
        return "It was already there: nothing changed."
    need_rev(a, await st.rev(person, [c.name, a["parent"] or ""]))
    await st.put(person, Cat(c.name, new_parent, c.kind, c.position, False))
    return "The category is moved."


# ── archive ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_archive(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("name",), "category_archive")
    return {"name": _name(a.get("name"))}


async def _check_archive(ctx: BooksCtx, person: str, a: Dict[str, Any]):
    cats = await known(ctx, person)
    c = cats.get(a["name"].lower())
    if c is None:
        raise OpError("that category was not found")
    kids = [k for k in cats.values() if (k.parent or "").lower() == c.name.lower() and not k.archived]
    if kids and not c.archived:
        raise StaleRequest("move or archive its sub-categories first")
    return c


async def _p_archive(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    c = await _check_archive(ctx, person, a)
    st = await ctx.get("categories")
    return Prepared(await st.rev(person, [c.name]), "That category is already archived: nothing changes." if c.archived else
                    f"Archive «{c.name}»: it is no longer offered for new movements. Its rules, its past movements and its history stay.")


async def _e_archive(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    c = await _check_archive(ctx, person, a)
    if c.archived:
        return "It was already archived: nothing changed."
    st = await ctx.get("categories")
    need_rev(a, await st.rev(person, [c.name]))
    await st.put(person, Cat(c.name, c.parent, c.kind, c.position, True))
    return "The category is archived."


for _op in (Op("category_create", _v_create, _p_create, _e_create), Op("category_move", _v_move, _p_move, _e_move),
            Op("category_archive", _v_archive, _p_archive, _e_archive)):
    registry.register_op(_op)


async def tree(ctx: BooksCtx, person: str) -> List[Dict[str, Any]]:
    """The nested tree for the screens, each node with the number of rules that point at it. Implicit roots (names used by a rule) are included."""
    cats = await known(ctx, person)
    rs = await ctx.get("rules")
    n_rules: Dict[str, int] = {}
    for r in await rs.rules(person):
        n_rules[r.category.lower()] = n_rules.get(r.category.lower(), 0) + 1

    def node(c: Cat) -> Dict[str, Any]:
        kids = sorted((k for k in cats.values() if (k.parent or "").lower() == c.name.lower() and k.name.lower() != c.name.lower()),
                      key=lambda k: (k.position, k.name.lower()))
        return {"name": c.name, "kind": c.kind, "archived": c.archived, "rules": n_rules.get(c.name.lower(), 0), "children": [node(k) for k in kids]}
    roots = [c for c in cats.values() if not c.parent or c.parent.lower() not in cats]
    return [node(c) for c in sorted(roots, key=lambda c: (c.position, c.name.lower()))]
