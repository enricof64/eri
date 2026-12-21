# SPDX-License-Identifier: MPL-2.0
"""Oracle of `brain_core.scopes.resolver` (D1 of the data plane): who sees what, from a registry and the grants.

`gen.py` writes `scopes.jsonl` from here and `gen.py --check` fails when it is stale. A Rust `ScopeResolver`
(`rust/crates/eri-authz/src/scopes.rs`, test `tests/scopes_golden.rs`) must give the same answers.

One line is one world: a registry snapshot, the rows of `brain_scope_grants`, and the queries asked of it with
the answers the Python code gives. A world is either `named` (one of the registries of `registries.json`, with
its own grants, the way eri-brain-api feeds the resolver) or `inline` (random but seeded, so the file never
changes between runs). A query is `[fn, args, out]`; `out` is the answer or `{"error": code}`.

The random worlds are the property test: they are built to hit what a hand-written case forgets (ids with
spaces, `\\x1c`, `İ` and capitals, a deactivated owner, a work agent, an administrator, int/bool/None cells,
grant rows as dicts, 3/4/5/6-tuples and rows with a bad mode, a grant to oneself). Every id is synthetic.

Cases the file does not carry, on purpose: the TTL cache (an injected clock; unit tests in both languages) and
the execution of a `Statement` on a connection (`eri-pg`).
"""
from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "packages"))

from brain_core.scopes import resolver as R  # noqa: E402
from brain_core.scopes.resolver import ScopeError, ScopeResolver  # noqa: E402

SEED = 20261222
RANDOM_WORLDS = 100

#: The Italian messages of ScopeError are not part of the contract; their reason is. Each fragment is checked
#: in order, and a message none of them matches stops the generator (a new rule needs a new code on both sides).
ERROR_CODES = (
    ("obbligatori", "required"),
    ("a sé stesso", "self_grant"),
    ("mode dev'essere", "bad_mode"),
    ("soggetto '", "subject_inactive"),
    ("oggetto '", "object_inactive"),
    ("spazi di lavoro", "space_scope"),
    ("non è un utente condiviso", "member_needs_shared"),
    ("contenitore condiviso", "shared_subject"),
    ("riga di grant non riconosciuta", "bad_row"),
)


def error_code(e: ScopeError) -> str:
    for frag, code in ERROR_CODES:
        if frag in str(e):
            return code
    raise AssertionError(f"ScopeError without a code: {e}")


def _jsonable(v):
    if isinstance(v, (set, frozenset)):
        return sorted(v)
    if isinstance(v, tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return v


def _stmt(s):
    return {"sql": s.sql, "params": list(s.params)}


def run_query(res: ScopeResolver, fn: str, args: list):
    """One query against the Python resolver: the answer, or {"error": code}."""
    try:
        if fn == "scopes_of":
            return sorted(res.scopes_of(*args))
        if fn == "grant":
            return _stmt(res.grant(*args))
        if fn == "revoke":
            return _stmt(res.revoke(*args))
        if fn == "grant_sql":
            return _stmt(R.grant_sql(*args))
        if fn == "revoke_sql":
            return _stmt(R.revoke_sql(*args))
        if fn == "outgoing" or fn == "incoming":
            return [g.as_dict() for g in getattr(res, fn)(*args)]
        if fn == "grant_parse":
            return R.Grant.parse(args[0]).as_dict()
        return _jsonable(getattr(res, fn)(*args))
    except ScopeError as e:
        return {"error": error_code(e)}


# ── the worlds ────────────────────────────────────────────────────────────────────────────────────────────────

IDS = ["alice", "bob", "carol", "dave", "eve", "family", "club", "helper", "bob-agents", "root",
       "w-7k2m9q4z", "w-7k2m9q4z-agents", "w-aaaaaaaa", "orphan", "kid"]
#: spellings that must normalise to the same id (or to nothing)
WEIRD = {"alice": [" ALICE ", "Alice\x1c", " alice"], "bob": ["BOB", "bob\t"], "family": ["Family "]}
KINDS = ["human", "human", "human", "shared", "shared", "agent", "work", "Agent", "Shared", " shared ", "", None, "robot"]
EMAILS = ["a@example.org", "B@Example.org", "", None, "c@example.net"]
MODES = ["member", "reader", "member", "reader", "MEMBER", " reader ", "owner", "", None, "admin"]
CELLS = [True, True, True, False, 1, 0, None, "yes", ""]


def _user(rng: random.Random, uid: str, owner_pool: list) -> dict:
    kind = rng.choice(KINDS)
    row = {"user_id": uid, "kind": kind, "active": rng.choice([True] * 6 + CELLS),
           "is_admin": rng.choice([False] * 8 + [True, 1, "x"]),
           "is_primary": rng.choice([False] * 6 + [True]),
           "display_name": rng.choice([uid.title(), uid.title(), "", None, "Zoë"]),
           "emails": [rng.choice(EMAILS) for _ in range(rng.choice([0, 0, 1, 2]))]}
    if kind and kind.strip().lower() == "agent" or rng.random() < 0.1:
        row["owner_id"] = rng.choice(owner_pool + ["", None, "ghost", " BOB "])
    if rng.random() < 0.05:
        del row["kind"]
    return row


def _grant_row(rng: random.Random, ids: list):
    def pick():
        return rng.choice(ids + ["ghost", "", None, 7, True]) if rng.random() < 0.08 else rng.choice(ids)

    s, o, m = pick(), pick(), rng.choice(MODES)
    if isinstance(s, str) and rng.random() < 0.25:
        s = rng.choice(WEIRD.get(s, [s]))
    if rng.random() < 0.04:
        o = s                                           # a grant to oneself
    if rng.random() < 0.4:
        return {"subject": s, "object": o, "mode": m, "granted_by": rng.choice(["root", "", None, "Alice"]),
                "created_at": rng.choice([None, 1700000000, "2026-12-01T10:00:00+00:00"])}
    n = rng.choice([2, 3, 3, 4, 5, 5, 6])
    return [s, o, m, "root", "2026-11-01", "extra"][:n]


def _query_args(rng: random.Random, ids: list) -> list:
    out = list(ids)
    for k, spellings in WEIRD.items():
        if k in ids:
            out += spellings
    return out + ["", None, "ghost", "  ", "İstanbul"]


def _queries(rng: random.Random, ids: list, with_writes: bool) -> list:
    args = _query_args(rng, ids)
    qs = []
    for u in rng.sample(args, min(len(args), 7)):
        for fn in ("scopes_of", "merge_scopes", "memberships", "expand_scopes", "writable_of", "readable_of",
                   "grants_of", "is_active", "is_admin", "owner_of"):
            qs.append([fn, [u]])
    for u in rng.sample(args, min(len(args), 3)):
        qs.append(["visible_users", [u]])
    pick = lambda: rng.choice(ids if rng.random() < 0.85 else args)  # noqa: E731
    for _ in range(12):
        s, o = pick(), pick()
        qs.append(["can_read", [s, o]])
        qs.append(["relation", [s, o]])
    for u in rng.sample(args, min(len(args), 3)):
        for mode in (None, "member", "reader", " "):
            qs.append(["outgoing", [u, mode]])
            qs.append(["incoming", [u, mode]])
    if with_writes:
        for _ in range(12):
            s, o, m = pick(), pick(), rng.choice(MODES[:4] * 3 + MODES)
            qs.append(["grant", [s, o, m, rng.choice(["", "Root", None])]])
            qs.append(["revoke", [s, o, rng.choice([None, "member", "reader", "bogus"])]])
    return qs


def _world(name: str, registry: dict, grants: list, queries: list, ref: str = "") -> dict:
    res = ScopeResolver(lambda: copy.deepcopy(registry), lambda: copy.deepcopy(grants), ttl=1e9)
    w = {"name": name, "grants": grants,
         "queries": [[fn, args, run_query(res, fn, args)] for fn, args in queries]}
    w.update({"ref": ref} if ref else {"registry": registry})
    return w


def random_world(rng: random.Random, i: int) -> dict:
    ids = rng.sample(IDS, rng.randint(3, 10))
    owner_pool = [x for x in ids if x not in ("family", "club")]
    users = {u: _user(rng, u, owner_pool) for u in ids}
    if "w-7k2m9q4z" in users and rng.random() < 0.8:
        users["w-7k2m9q4z"]["kind"] = "work"
    if "w-7k2m9q4z-agents" in users and rng.random() < 0.8:
        users["w-7k2m9q4z-agents"].update(kind="agent", owner_id="w-7k2m9q4z")
    if rng.random() < 0.08:                              # a registry key that is not normalised
        users["Eve"] = _user(rng, "Eve", owner_pool)
    groups = {u: rng.sample(ids, rng.randint(0, 2)) for u in ids if rng.random() < 0.4}
    registry = {"users": users, "groups": groups, "primary": rng.choice(ids + ["", None])}
    grants = [_grant_row(rng, ids) for _ in range(rng.randint(0, 14))]
    return _world(f"random-{i:03d}", registry, grants, _queries(rng, ids, True))


def named_worlds() -> list:
    world = json.loads((HERE / "registries.json").read_text(encoding="utf-8"))
    out = []
    for name, reg in sorted(world["registries"].items()):
        ids = list(reg["users"])
        rng = random.Random(f"{SEED}-{name}")
        out.append(_world(f"named-{name}", reg, reg.get("grants") or [], _queries(rng, ids, True), ref=name))
    return out


def edge_worlds() -> list:
    rng = random.Random(SEED)
    ids = ["alice", "bob", "family"]
    out = [_world("empty-registry", {}, [], [["scopes_of", ["alice"]], ["merge_scopes", ["alice"]],
                                              ["visible_users", ["alice"]], ["relation", ["alice", "bob"]],
                                              ["grant", ["alice", "bob", "reader", ""]]])]
    base = {"users": {"alice": {"kind": "human", "active": True, "is_admin": False, "display_name": "Alice"},
                      "bob": {"kind": "human", "active": True},
                      "family": {"kind": "shared", "active": True}},
            "groups": {"alice": ["family"]}, "primary": "alice"}
    q = [["grant_sql", ["alice", "bob", "reader", "root"]], ["grant_sql", ["", "bob"]],
         ["grant_sql", ["alice", "alice"]], ["grant_sql", ["alice", "bob", "owner"]],
         ["revoke_sql", ["alice", "bob"]], ["revoke_sql", ["alice", "bob", "member"]],
         ["revoke_sql", ["alice", "bob", "x"]], ["revoke_sql", ["", "bob"]]]
    for row in ([], ["a"], ["a", "b"], ["a", "b", "member", "x", "y", "z"], {"subject": " A ", "object": "B"},
                {}, "abc", 5, None, ("A", "B", "READER")):
        q.append(["grant_parse", [list(row) if isinstance(row, tuple) else row]])
    out.append(_world("pure-functions", base, [], q))
    q = [["scopes_of", [u]] for u in ids] + [["visible_users", [u]] for u in ids] + _queries(rng, ids, True)[:0]
    out.append(_world("legacy-groups-are-not-read", base, [], q + [["merge_scopes", ["alice"]],
                                                                     ["memberships", ["alice"]]]))
    return out


def cases() -> list:
    rng = random.Random(SEED)
    worlds = edge_worlds() + named_worlds()
    worlds += [random_world(rng, i) for i in range(RANDOM_WORLDS)]
    return worlds


def render() -> str:
    return "".join(json.dumps(w, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n" for w in cases())
