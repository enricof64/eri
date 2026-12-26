# SPDX-License-Identifier: MPL-2.0
"""The rule engine (SPEC 943.6.1-2). Pure: no I/O, no clock.

A rule is `{conditions, category, priority, origin, enabled}`. Conditions are a GROUPED tree: `{"all": [...]}` / `{"any": [...]}` nodes
of leaves, nested (AND and OR mix freely). Leaves, one key each:
  {"merchant": "<normalised key>"}                     {"text": {"contains": "..."}} | {"text": {"regex": "^..."}}
  {"amount": {"min": 5, "max": 20}}  (units, absolute)  {"account": "<id>"}   {"direction": "in"|"out"}
  {"day_of_month": 5} | {"day_of_month": [1, 7]}        {"kind": "<feed kind>"}
First match by (person rules, then learned, then accepted_llm; then `priority`, then `id`) wins. The person's own category on a
movement (overlay) beats every rule. A rule in mode `ask` never applies: it only proposes."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .. import cashflow
from .types import PlanTx

ORIGINS = ("person", "learned", "accepted_llm")
MODES = ("apply", "ask")
_ORIGIN_RANK = {"person": 0, "learned": 1, "accepted_llm": 2}
MAX_DEPTH, MAX_LEAVES = 4, 20
MAX_REGEX, MAX_TEXT = 80, 300
TRANSFER_CATEGORY = "Transfer"
UNCATEGORISED = "Uncategorised"


class RuleError(ValueError):
    """A safe sentence about a rule that is refused."""


@dataclass(frozen=True)
class Rule:
    id: int
    person: str
    category: str
    conditions: Dict[str, Any]
    priority: int = 100
    origin: str = "person"
    mode: str = "apply"
    enabled: bool = True
    hits: int = 0
    last_hit: str = ""

    @property
    def sort_key(self) -> Tuple[int, int, int]:
        return (_ORIGIN_RANK.get(self.origin, 9), self.priority, self.id)


# ── validation ──────────────────────────────────────────────────────────────

_NESTED_QUANT = re.compile(r"\([^()]*[+*][^()]*\)\s*[+*{]|\([^()]*\|[^()]*\)\s*[+*{]|\\[1-9]|\(\?[=!<]")


def safe_regex(pattern: str) -> "re.Pattern":
    """An anchored, short regex without nested quantifiers, alternation under a quantifier, back-references or look-arounds.
    Matching is also run on a truncated text, so a pattern cannot make the engine hang."""
    if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_REGEX:
        raise RuleError("a regular expression is 1 to 80 characters")
    if not (pattern.startswith("^") or pattern.endswith("$")):
        raise RuleError("a regular expression must be anchored with ^ or $")
    if _NESTED_QUANT.search(pattern):
        raise RuleError("this regular expression could take too long: nested repetition is not allowed")
    try:
        return re.compile(pattern, re.I)
    except re.error:
        raise RuleError("the regular expression is not valid") from None


def _leaf(node: Mapping[str, Any]) -> Dict[str, Any]:
    if len(node) != 1:
        raise RuleError("a condition has exactly one field")
    (k, v), = node.items()
    if k == "merchant":
        if not isinstance(v, str) or not 1 <= len(v) <= 80:
            raise RuleError("merchant is a name")
        return {k: cashflow.fold(v)}
    if k == "text":
        if not isinstance(v, Mapping) or len(v) != 1:
            raise RuleError("text is contains or regex")
        (t, s), = v.items()
        if t == "contains":
            if not isinstance(s, str) or not 1 <= len(s) <= 80:
                raise RuleError("text contains 1 to 80 characters")
            return {k: {"contains": s}}
        if t == "regex":
            safe_regex(s)
            return {k: {"regex": s}}
        raise RuleError("text is contains or regex")
    if k == "amount":
        if not isinstance(v, Mapping) or not set(v) <= {"min", "max"} or not v:
            raise RuleError("amount has min and/or max")
        out = {}
        for b in ("min", "max"):
            if b in v:
                try:
                    out[b] = round(float(v[b]), 2)
                except (TypeError, ValueError):
                    raise RuleError("amount bounds are numbers") from None
                if out[b] < 0:
                    raise RuleError("amount bounds are absolute values, not negative")
        if "min" in out and "max" in out and out["min"] > out["max"]:
            raise RuleError("amount min is above max")
        return {k: out}
    if k == "account":
        if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_.:@\-]{1,100}", v):
            raise RuleError("account is an account id")
        return {k: v}
    if k == "direction":
        if v not in ("in", "out"):
            raise RuleError("direction is in or out")
        return {k: v}
    if k == "day_of_month":
        r = v if isinstance(v, (list, tuple)) else [v, v]
        if len(r) != 2 or not all(isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= 31 for x in r) or r[0] > r[1]:
            raise RuleError("day_of_month is a day 1-31 or a range [from, to]")
        return {k: [r[0], r[1]]}
    if k == "kind":
        if not isinstance(v, str) or not 1 <= len(v) <= 40:
            raise RuleError("kind is a word")
        return {k: v}
    raise RuleError("unknown condition field")


def validate(tree: Any) -> Dict[str, Any]:
    """The cleaned tree, or a `RuleError`. Depth <= 4, <= 20 leaves, no empty group."""
    count = [0]

    def walk(n: Any, depth: int) -> Dict[str, Any]:
        if depth > MAX_DEPTH:
            raise RuleError("the rule is nested too deeply")
        if not isinstance(n, Mapping) or not n:
            raise RuleError("a condition is an object")
        if set(n) & {"all", "any"}:
            if len(n) != 1:
                raise RuleError("a group has only all or any")
            (g, kids), = n.items()
            if not isinstance(kids, (list, tuple)) or not kids:
                raise RuleError("a group needs at least one condition")
            return {g: [walk(c, depth + 1) for c in kids]}
        count[0] += 1
        if count[0] > MAX_LEAVES:
            raise RuleError("the rule has too many conditions")
        return _leaf(n)

    return walk(tree, 1)


def from_pattern(pattern: str) -> Dict[str, Any]:
    """A legacy `category_rule` row (no conditions) reads as a contains-match, exactly as `cashflow.categorize` words work."""
    return {"text": {"contains": pattern}}


# ── matching ────────────────────────────────────────────────────────────────

def _eval(n: Mapping[str, Any], t: PlanTx) -> bool:
    if "all" in n:
        return all(_eval(c, t) for c in n["all"])
    if "any" in n:
        return any(_eval(c, t) for c in n["any"])
    (k, v), = n.items()
    if k == "merchant":
        return cashflow.mkey(t.merchant) == cashflow.mkey(v) or cashflow.fold(t.merchant) == v
    if k == "text":
        d = cashflow.fold(t.desc)[:MAX_TEXT]
        if "contains" in v:
            return cashflow.fold(v["contains"]) in d
        return bool(safe_regex(v["regex"]).search(d))
    if k == "amount":
        a = abs(t.cents) / 100.0
        return v.get("min", 0) <= a + 1e-9 and a - 1e-9 <= v.get("max", float("inf"))
    if k == "account":
        return t.account == v
    if k == "direction":
        return (t.cents > 0) == (v == "in")
    if k == "day_of_month":
        return v[0] <= t.day.day <= v[1]
    if k == "kind":
        return str(getattr(t, "kind", "")) == v
    return False


def matches(rule: Rule, t: PlanTx) -> bool:
    try:
        return _eval(rule.conditions, t)
    except RuleError:
        return False


def ordered(rules: Iterable[Rule]) -> List[Rule]:
    return sorted((r for r in rules if r.enabled), key=lambda r: r.sort_key)


def first_match(t: PlanTx, rules: Sequence[Rule]) -> Optional[Rule]:
    """The winning APPLY rule; an `ask` rule that would have matched first is not returned (it proposes, see `ask_match`)."""
    for r in ordered(rules):
        if r.mode == "apply" and matches(r, t):
            return r
    return None


def ask_match(t: PlanTx, rules: Sequence[Rule]) -> Optional[Rule]:
    for r in ordered(rules):
        if r.mode == "ask" and matches(r, t):
            return r
    return None


@dataclass(frozen=True)
class Resolved:
    category: str
    source: str            # own | transfer | person_rule | learned_rule | accepted_llm | profile | suggestion | existing | none
    rule_id: int = 0


def categorise(t: PlanTx, rules: Sequence[Rule], own: Optional[Mapping[str, str]] = None, linked: Iterable[str] = (),
               profile_category: str = "", suggestion: str = "") -> Resolved:
    """SPEC 943.6.2 in order: transfers first (a linked movement is «Transfer»), the person's own category, person rule, learned
    rule, merchant profile's category, the LLM suggestion ONLY when accepted (passed as `suggestion` by the caller once accepted),
    else «Uncategorised»."""
    if t.id in set(linked):
        return Resolved(TRANSFER_CATEGORY, "transfer")
    if own and t.id in own:
        return Resolved(own[t.id], "own")
    r = first_match(t, rules)
    if r is not None:
        return Resolved(r.category, {"person": "person_rule", "learned": "learned_rule"}.get(r.origin, r.origin), r.id)
    if profile_category:
        return Resolved(profile_category, "profile")
    if suggestion:
        return Resolved(suggestion, "suggestion")
    return Resolved(UNCATEGORISED, "none")


def current_category(t: PlanTx) -> str:
    """What the movement shows today (the feed's own cashflow category), used as the baseline of a dry-run."""
    return t.category or UNCATEGORISED


def dry_run(rule: Rule, txs: Sequence[PlanTx], rules: Sequence[Rule] = (), own: Optional[Mapping[str, str]] = None) -> Dict[str, int]:
    """How many past movements the rule would match and how many of them would CHANGE category when it is saved. The person's own
    categories are never changed (they are counted as `kept`)."""
    others = [r for r in rules if r.id != rule.id]
    cand = [r for r in [rule] + others]
    matched = changed = kept = 0
    for t in txs:
        if not matches(rule, t):
            continue
        matched += 1
        if own and t.id in own:
            kept += 1
            continue
        before = categorise(t, others, own)
        after = categorise(t, cand, own)
        before_c = before.category if before.source != "none" else current_category(t)
        if after.category != before_c:
            changed += 1
    return {"matched": matched, "changed": changed, "kept": kept}
