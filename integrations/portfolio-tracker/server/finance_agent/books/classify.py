# SPDX-License-Identifier: MPL-2.0
"""Slice B, the classification run and the review queue (docs/dev/eri-finance-settings.md section 3.3).

A run applies the person's rules to the movements of the last N days through the match engine (`books/engine.py`: Rust when configured and
reachable, else Python, and it says which), records which rule decided which movement (`rule_match`, no description, no amount), proposes the
rules the person marked «ask», and, only when asked and only on the LOCAL model, suggests a category for the merchants nothing else knows.

A run changes NO category by itself: rules marked «apply» already categorise at read time (SPEC 943.6), and everything else becomes an OPEN
SUGGESTION that the person accepts (`suggestion_accept` = the plan's own `category_set`) or rejects. A suggestion the person already decided is never
reopened. Running twice with the same inputs stores the same rows."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from .. import cashflow
from ..plan import categoriser as CAT, ops_rules, rules as R, store_rules  # noqa: F401  (ops_rules registers the rule store and `category_set`)
from ..plan import registry as plan_registry
from ..plan.opsbase import Op, OpError, Prepared, StaleRequest
from ..plan.types import PlanTx, to_plan_txs
from . import categories as C, engine as E, flags, learn as LN, llm as L, registry
from .ctx import BooksCtx
from .util import Unavailable, digest, need_rev, only, text, tx_id

DEFAULT_DAYS, MIN_DAYS, MAX_DAYS = 90, 7, 400
QUEUE_LIMIT = 100
MODEL_KEYS_PER_RUN = 20          # ONE model call per run: the screen's request must answer well inside the proxy's 25 s
SOURCES_BY_RULE = ("person_rule", "learned_rule", "accepted_llm")


@dataclass
class Outcome:
    examined: int = 0
    matched: int = 0
    asked: int = 0
    model_suggested: int = 0
    model_keys: int = 0
    model_left: int = 0
    learned: int = 0
    auto_applied: int = 0
    model_calls: int = 0
    engine: str = "python"
    note: str = ""


def _v_run(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("days", "use_model"), "classify_run")
    days = a.get("days", DEFAULT_DAYS)
    if isinstance(days, bool) or not isinstance(days, int) or not MIN_DAYS <= days <= MAX_DAYS:
        raise OpError(f"days is a whole number from {MIN_DAYS} to {MAX_DAYS}")
    use = a.get("use_model", False)
    if not isinstance(use, bool):
        raise OpError("use_model is true or false")
    return {"days": days, "use_model": use}


def _engine(ctx: BooksCtx) -> E.FallbackEngine:
    return ctx.engine if ctx.engine is not None else E.select()


async def _need_rules(ctx: BooksCtx, person: str) -> None:
    """Rules, suggestions and the person's own categories show on the screens only while the plan's categorisation is on for them: say so
    rather than record something that changes nothing they see (and never bypass the plan's own gate)."""
    if not await ctx.rules_on(person):
        raise Unavailable("the categorisation rules of your plan are off, so a category set here would not show; turn them on first")


def _llm(ctx: BooksCtx):
    if not ctx.model_allowed():
        return None, False
    if ctx.llm is not None:
        return ctx.llm, ctx.llm_local
    return L.configured()


async def closed_list(ctx: BooksCtx, person: str) -> Dict[str, str]:
    """The categories the model may choose from, with a one-line description (the path in the tree): the person's, then the defaults."""
    cats = await C.known(ctx, person)
    out: Dict[str, str] = {}
    for c in sorted(cats.values(), key=lambda c: (C.depth(cats, c.name), c.name.lower())):
        if c.archived:
            continue
        path, cur, seen = [c.name], c, set()
        while cur.parent and cur.parent.lower() in cats and cur.name.lower() not in seen:
            seen.add(cur.name.lower())
            cur = cats[cur.parent.lower()]
            path.append(cur.name)
        out[c.name] = " > ".join(reversed(path))
    for r in cashflow.load_rules():
        if r.tipo not in ("trasferimento",) and r.categoria and r.categoria.lower() not in {k.lower() for k in out} and r.categoria.lower() not in C.RESERVED:
            out[r.categoria] = r.categoria
    return out


async def _state(ctx: BooksCtx, person: str, days: int):
    rs = await ctx.get("rules")
    txs = to_plan_txs(await ctx.txs(person, days))
    rules = await rs.rules(person)
    own = await rs.overrides(person)
    links = await ctx.get("links")
    linked = sorted({x for l in await links.links(person, ("auto", "confirmed")) for x in (l.out_tx, l.in_tx) if x})
    decided = {s["tx_id"] for st in ("accepted", "rejected") for s in await rs.suggestions(person, st)}
    return rs, txs, rules, own, linked, decided


def _rev(rules: Sequence[R.Rule], own: Dict[str, str], n: int) -> str:
    return digest([[r.id, r.category, r.enabled, r.mode, r.priority] for r in rules], len(own), n)


async def _p_run(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    await _need_rules(ctx, person)
    rs, txs, rules, own, linked, decided = await _state(ctx, person, a["days"])
    ans = await _engine(ctx).classify(txs, rules, own, linked)
    matched = sum(1 for i in ans.items if i.rule_id)
    asks = sum(1 for i in ans.items if i.ask_rule_id and i.tx_id not in decided)
    unknown = len({CAT.key_of(t) for t, i in zip(txs, ans.items) if i.source == "none" and CAT.key_of(t)})
    model = ""
    if a["use_model"]:
        llm, _ = _llm(ctx)
        model = (f" and ask the local model about {min(unknown, MODEL_KEYS_PER_RUN)} of the {unknown} merchants nothing else knows (it only suggests)"
                 if llm is not None else " (the local model is not available: no model will be used)")
    note = f" ({ans.engine} engine{', ' + ans.note if ans.note else ''})"
    if ctx.learn_on():
        o = await _learn(ctx, person, rs, txs, ans, own, decided, a["days"], write=False)
        sure = (f" {len(o[1])} are so sure that they WILL BE CATEGORISED NOW (listed under «applied by itself», each one can be undone)."
                if ctx.learn_auto_on() else "")
        learn = f" {len(o[0])} get a suggestion learned from your own categories.{sure}"
        tail = " Nothing else changes: you review what is proposed." if ctx.learn_auto_on() else " No category changes: you review what is proposed."
    else:
        learn, tail = "", " No category changes: you review what is proposed."
    return Prepared(_rev(rules, own, len(txs)), f"Check your rules against {len(txs)} movements of the last {a['days']} days{model}{note}. "
                    f"{matched} match a rule now, {asks} are proposed by a rule that asks.{learn}{tail}")


async def _learn(ctx: BooksCtx, person: str, rs, txs: Sequence[PlanTx], ans, own: Dict[str, str], decided: set, days: int, write: bool):
    """Proposals from the person's own earlier categories for the movements nothing else categorises. Returns (suggestions, automatic) as lists of
    `(tx_id, Proposal)`. With `write`, the automatic ones are applied here (the override only: no correction is recorded, so the machine never
    trains on its own output) and remembered in `category_auto`."""
    cs = await ctx.get("categories")
    known = {a["tx_id"] for st in ("applied", "confirmed", "undone") for a in await cs.autos(person, st)}
    machine = {a["tx_id"]: a["category"] for a in await cs.autos(person, "applied")}
    wide = txs if days >= MAX_DAYS else to_plan_txs(await ctx.txs(person, MAX_DAYS))
    ex = LN.examples_from(await rs.corrections(person), own, wide, [t for t, c in machine.items() if own.get(t) == c])
    by_id = {t.id: t for t in txs}
    auto_on, threshold, floor = ctx.learn_auto_on(), ctx.learn_threshold(), flags.learn_min()
    sure: List[tuple] = []
    maybe: List[tuple] = []
    for i in ans.items:
        t = by_id.get(i.tx_id)
        if t is None or i.source != "none" or i.ask_rule_id or i.tx_id in decided or i.tx_id in known:
            continue
        p = LN.propose(t, ex, floor)
        if p is None:
            continue
        (sure if auto_on and LN.auto_ok(p, threshold) else maybe).append((i.tx_id, p))
    if write:
        for tx, p in sure:
            await rs.set_override(person, tx, p.category)
            await cs.auto_put(person, tx, p.category, p.confidence, p.why)
        for tx, p in maybe:
            await rs.put_suggestion(person, tx, CAT.Suggestion(CAT.key_of(by_id[tx]), p.category, p.confidence, p.why), "examples")
    return maybe, sure


async def run(ctx: BooksCtx, person: str, days: int, use_model: bool, write: bool = True) -> Outcome:
    rs, txs, rules, own, linked, decided = await _state(ctx, person, days)
    ans = await _engine(ctx).classify(txs, rules, own, linked)
    by_id = {t.id: t for t in txs}
    out = Outcome(examined=len(txs), engine=ans.engine, note=ans.note)
    matches = [(i.tx_id, i.rule_id, i.category) for i in ans.items if i.rule_id and i.source in SOURCES_BY_RULE]
    out.matched = len(matches)
    new: List[tuple] = []
    for i in ans.items:
        if i.ask_rule_id and i.tx_id not in decided and i.tx_id in by_id:
            t = by_id[i.tx_id]
            new.append((i.tx_id, CAT.Suggestion(CAT.key_of(t), i.ask_category, 1.0, "one of your rules asks you each time for this merchant"), ""))
    out.asked = len(new)
    mine: set = set()
    if ctx.learn_on():
        maybe, sure = await _learn(ctx, person, rs, txs, ans, own, decided, days, write)
        out.learned, out.auto_applied = len(maybe), len(sure)
        mine = {t for t, _p in maybe} | {t for t, _p in sure}
    if use_model:
        llm, local = _llm(ctx)
        if llm is not None:
            waiting = {s["tx_id"] for s in await rs.suggestions(person, "open")}                  # already suggested: the model is not asked again
            todo = [by_id[i.tx_id] for i in ans.items if i.source == "none" and not i.ask_rule_id and i.tx_id not in decided
                    and i.tx_id not in waiting and i.tx_id not in mine and i.tx_id in by_id]
            order: List[str] = []
            for t in todo:
                if CAT.key_of(t) and CAT.key_of(t) not in order:
                    order.append(CAT.key_of(t))
            take = set(order[:MODEL_KEYS_PER_RUN])                       # one bounded call; the rest waits for the next run
            out.model_left = max(0, len(order) - len(take))
            todo = [t for t in todo if CAT.key_of(t) in take]
            cats = await closed_list(ctx, person)
            before = getattr(llm, "calls", 0)
            try:
                sug = await CAT.suggest(todo, rules, cats, llm, local, {}, own)
            except CAT.NotLocalModel:
                sug = {}
            keys = {CAT.key_of(t) for t in todo}
            out.model_keys = len(keys)
            for t in todo:
                s = sug.get(CAT.key_of(t))
                if s is not None and s.category:
                    new.append((t.id, s, getattr(llm, "model", "")))
            out.model_suggested = sum(1 for n in new if n[2])
            out.model_calls = max(0, getattr(llm, "calls", 0) - before)
        else:
            out.note = (out.note + "; " if out.note else "") + "the local model is not available: no model was used"
    if write:
        for tx, s, model in new:
            await rs.put_suggestion(person, tx, s, model)
        st = await ctx.get("categories")
        run_id = await st.add_run(person, ans.engine, days, out.examined, out.matched, len(new) + out.learned, out.model_calls)
        await st.replace_matches(person, run_id, matches)
    return out


async def _e_run(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    await _need_rules(ctx, person)
    if a.get("rev"):
        _rs, txs, rules, own, _l, _d = await _state(ctx, person, a["days"])
        need_rev(a, _rev(rules, own, len(txs)))
    o = await run(ctx, person, a["days"], a["use_model"])
    extra = f" The model looked at {o.model_keys} merchants." if a["use_model"] and o.model_keys else ""
    extra += f" {o.model_left} merchants are left: run it again." if o.model_left else ""
    extra += f" {o.learned} suggestions come from your own earlier categories." if o.learned else ""
    extra += f" {o.auto_applied} were categorised by themselves: review them, each one can be undone." if o.auto_applied else ""
    return (f"Checked {o.examined} movements: {o.matched} match your rules, {o.asked + o.model_suggested + o.learned} suggestions are waiting for your review."
            + extra + (f" ({o.note})" if o.note else ""))


# ── the review queue ────────────────────────────────────────────────────────────────────────────────────────────────────

def _v_tx(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("tx_id",), "suggestion")
    return {"tx_id": tx_id(a.get("tx_id"), "tx_id")}


async def _open(rs, person: str, tx: str) -> Optional[Dict[str, Any]]:
    return next((s for s in await rs.suggestions(person, "open") if s["tx_id"] == tx), None)


async def _state_of(rs, person: str, tx: str) -> str:
    for st in ("open", "accepted", "rejected"):
        if any(s["tx_id"] == tx for s in await rs.suggestions(person, st)):
            return st
    return ""


async def _p_accept(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    await _need_rules(ctx, person)
    rs = await ctx.get("rules")
    s = await _open(rs, person, a["tx_id"])
    if s is None:
        st = await _state_of(rs, person, a["tx_id"])
        if st == "accepted":
            return Prepared(digest(a["tx_id"], st), "That suggestion was already accepted: nothing changes.")
        raise StaleRequest("that suggestion is not waiting any more")
    return Prepared(digest(a["tx_id"], s["category"], "open"), f"Put this movement in «{s['category']}» (your own category: it wins over every rule).")


async def _e_accept(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    await _need_rules(ctx, person)
    rs = await ctx.get("rules")
    s = await _open(rs, person, a["tx_id"])
    if s is None:
        if await _state_of(rs, person, a["tx_id"]) == "accepted":
            return "Already accepted: nothing changed."
        raise StaleRequest("that suggestion is not waiting any more")
    need_rev(a, digest(a["tx_id"], s["category"], "open"))
    op, args = plan_registry.OPS["category_set"], {"tx_id": a["tx_id"], "category": s["category"], "always": False}
    args = op.validate(args)                                          # the plan's own validation, as `plan/write` runs it
    args["rev"] = (await op.prepare(ctx, person, args)).rev            # the plan's own op, with the revision it asks for: one place decides what a category is
    await op.execute(ctx, person, args)
    await rs.set_suggestion_state(person, a["tx_id"], "accepted")
    return "The category is set."


async def _p_reject(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    await _need_rules(ctx, person)
    rs = await ctx.get("rules")
    s = await _open(rs, person, a["tx_id"])
    if s is None:
        if await _state_of(rs, person, a["tx_id"]) == "rejected":
            return Prepared(digest(a["tx_id"], "rejected"), "That suggestion was already rejected: nothing changes.")
        raise StaleRequest("that suggestion is not waiting any more")
    return Prepared(digest(a["tx_id"], s["category"], "open"), "Dismiss this suggestion: this movement keeps its category and is not suggested again.")


async def _e_reject(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    await _need_rules(ctx, person)
    rs = await ctx.get("rules")
    s = await _open(rs, person, a["tx_id"])
    if s is None:
        if await _state_of(rs, person, a["tx_id"]) == "rejected":
            return "Already dismissed: nothing changed."
        raise StaleRequest("that suggestion is not waiting any more")
    await rs.set_suggestion_state(person, a["tx_id"], "rejected")
    return "The suggestion is dismissed."


# ── what the machine applied by itself (only with FINANCE_BOOKS_LEARN_AUTO): review, keep or undo ────────────────────────────────────

async def _applied(ctx: BooksCtx, person: str, tx: str):
    cs = await ctx.get("categories")
    row = await cs.auto_row(person, tx)
    return cs, row


async def _p_auto_undo(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    await _need_rules(ctx, person)
    _cs, row = await _applied(ctx, person, a["tx_id"])
    if row is None:
        raise StaleRequest("that movement was not categorised by itself")
    if row["state"] == "undone":
        return Prepared(digest(a["tx_id"], "undone"), "That was already undone: nothing changes.")
    return Prepared(digest(a["tx_id"], row["category"], row["state"]),
                    f"Take back the category «{row['category']}» that was applied by itself: the movement goes back to uncategorised and is not offered again.")


async def _e_auto_undo(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    await _need_rules(ctx, person)
    cs, row = await _applied(ctx, person, a["tx_id"])
    if row is None:
        raise StaleRequest("that movement was not categorised by itself")
    if row["state"] == "undone":
        return "Already undone: nothing changed."
    need_rev(a, digest(a["tx_id"], row["category"], row["state"]))
    rs = await ctx.get("rules")
    if (await rs.overrides(person)).get(a["tx_id"]) == row["category"]:      # a category the person set since then is theirs: it stays
        await rs.set_override(person, a["tx_id"], None)
    await cs.auto_set_state(person, a["tx_id"], "undone")
    return "The category is taken back."


async def _p_auto_keep(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    await _need_rules(ctx, person)
    _cs, row = await _applied(ctx, person, a["tx_id"])
    if row is None:
        raise StaleRequest("that movement was not categorised by itself")
    if row["state"] == "confirmed":
        return Prepared(digest(a["tx_id"], "confirmed"), "That was already confirmed: nothing changes.")
    if row["state"] == "undone":
        raise StaleRequest("that category was taken back")
    return Prepared(digest(a["tx_id"], row["category"], row["state"]),
                    f"Confirm «{row['category']}»: it becomes one of your own categories and the next suggestions learn from it.")


async def _e_auto_keep(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    await _need_rules(ctx, person)
    cs, row = await _applied(ctx, person, a["tx_id"])
    if row is None or row["state"] == "undone":
        raise StaleRequest("that category was taken back or never applied")
    if row["state"] == "confirmed":
        return "Already confirmed: nothing changed."
    need_rev(a, digest(a["tx_id"], row["category"], row["state"]))
    op = plan_registry.OPS["category_set"]
    rs = await ctx.get("rules")
    if (await rs.overrides(person)).get(a["tx_id"]) != row["category"]:
        await cs.auto_set_state(person, a["tx_id"], "undone")             # the person has set another category meanwhile: theirs wins
        return "You already set another category on this movement: nothing changed."
    # the plan's own op records the correction (a human example) once; the override is cleared first so it counts as a change
    await rs.set_override(person, a["tx_id"], None)
    args = op.validate({"tx_id": a["tx_id"], "category": row["category"], "always": False})
    args["rev"] = (await op.prepare(ctx, person, args)).rev
    await op.execute(ctx, person, args)
    await cs.auto_set_state(person, a["tx_id"], "confirmed")
    return "The category is confirmed."


for _op in (Op("classify_run", _v_run, _p_run, _e_run), Op("suggestion_accept", _v_tx, _p_accept, _e_accept),
            Op("suggestion_reject", _v_tx, _p_reject, _e_reject), Op("auto_undo", _v_tx, _p_auto_undo, _e_auto_undo),
            Op("auto_keep", _v_tx, _p_auto_keep, _e_auto_keep)):
    registry.register_op(_op)


async def classification_view(ctx: BooksCtx, person: str) -> Dict[str, Any]:
    rs, st = await ctx.get("rules"), await ctx.get("categories")
    last = await st.last_run(person)
    llm, local = _llm(ctx)
    q = (await rs.suggestions(person, "open"))[:QUEUE_LIMIT]
    cs = await ctx.get("categories")
    auto = (await cs.autos(person, "applied"))[:QUEUE_LIMIT] if ctx.learn_on() else []
    label = {}
    if q or auto:                                    # the person's own movements, so a row can say what it is (never sent to a model)
        label = {t.id: t for t in to_plan_txs(await ctx.txs(person, MAX_DAYS))}

    def what(tx: str) -> Dict[str, Any]:
        t = label.get(tx)
        return {} if t is None else {"day": t.day.isoformat(), "merchant": (t.merchant or t.desc)[:60], "cents": t.cents}
    return {"engine": _engine(ctx).describe(), "model": {"configured": llm is not None, "local": bool(local and llm is not None)},
            "rules_on": await ctx.rules_on(person),
            "last_run": None if last is None else {"at": last.at, "engine": last.engine, "days": last.days, "examined": last.examined,
                                                   "matched": last.matched, "suggested": last.suggested, "model_calls": last.model_calls},
            "queue": [{"tx_id": s["tx_id"], "category": s["category"], "confidence": s["confidence"], "rationale": s["rationale"],
                       "by": "learned" if s.get("model") == "examples" else ("model" if s.get("model") else "rule"), **what(s["tx_id"])} for s in q],
            "learning": {"on": ctx.learn_on(), "auto": ctx.learn_auto_on(), "threshold": ctx.learn_threshold() if ctx.learn_auto_on() else None},
            "auto_applied": [{"tx_id": a["tx_id"], "category": a["category"], "confidence": a["confidence"], "reason": a["reason"],
                              "at": a["at"], **what(a["tx_id"])} for a in auto],
            "matches_by_rule": {str(k): v for k, v in sorted((await st.match_counts(person)).items())},
            "basis": "A run changes no category: it records which rule decided which movement and queues suggestions. Nothing a suggestion says "
                     "is applied until you accept it; the model, when used, sees merchant keys, direction and an amount band only."}


async def categories_view(ctx: BooksCtx, person: str) -> Dict[str, Any]:
    return {"tree": await C.tree(ctx, person), "max_depth": C.MAX_DEPTH,
            "basis": "A group is a roll-up for reports: a movement keeps its own category. Names used by your rules are shown even when not in the tree."}
