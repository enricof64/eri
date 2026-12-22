# SPDX-License-Identifier: MPL-2.0
"""Books slice B: the category tree, the classification run (engine, rules that ask, the local model that only suggests), the review queue.
Invented people, merchants and amounts only."""
import json
from datetime import date

import httpx
import pytest

import finance_agent.books.categories  # noqa: F401  register
import finance_agent.books.classify  # noqa: F401
from books_support import World, do, run
from finance_agent.books import categories as C, classify as K, engine as E, llm as L, registry
from finance_agent.plan import rules as R
from finance_agent.plan.opsbase import OpError, StaleRequest

D = date(2026, 12, 10)


@pytest.fixture
def w():
    return World()


# ── the tree ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_tree_create_move_archive_idempotent_and_undoable(w):
    c = w.ctx()
    _, m = do("category_create", c, "alice", {"name": "House"})
    _, again = do("category_create", c, "alice", {"name": "house"})                # case is ignored
    assert "added" in m and "already there" in again
    do("category_create", c, "alice", {"name": "Utilities", "parent": "House"})
    do("category_create", c, "alice", {"name": "Electricity", "parent": "Utilities"})
    with pytest.raises(OpError, match="levels deep"):
        do("category_create", c, "alice", {"name": "Meter", "parent": "Electricity"})
    with pytest.raises(OpError, match="elsewhere"):
        do("category_create", c, "alice", {"name": "Utilities"})                    # it exists under House: move it instead
    tree = run(C.tree(c, "alice"))
    assert [n["name"] for n in tree] == ["House"] and tree[0]["children"][0]["name"] == "Utilities"
    assert C.descendants(run(w.cats.categories("alice")), "House") == ["House", "Utilities", "Electricity"]
    with pytest.raises(OpError, match="itself or under one of its own"):
        do("category_move", c, "alice", {"name": "House", "parent": "Electricity"})
    do("category_create", c, "alice", {"name": "Car"})
    with pytest.raises(OpError, match="levels deep"):
        do("category_move", c, "alice", {"name": "House", "parent": "Car"})              # House carries two levels: it would be four deep
    do("category_move", c, "alice", {"name": "Utilities", "parent": None})         # to the top
    _, noop = do("category_move", c, "alice", {"name": "Utilities", "parent": None})
    assert "already" in noop.lower()
    do("category_move", c, "alice", {"name": "Utilities", "parent": "House"})       # the undo of a move is a move back
    with pytest.raises(StaleRequest, match="sub-categories"):
        do("category_archive", c, "alice", {"name": "Utilities"})
    do("category_archive", c, "alice", {"name": "Electricity"})
    do("category_archive", c, "alice", {"name": "Utilities"})
    _, a2 = do("category_archive", c, "alice", {"name": "Utilities"})
    assert "already archived" in a2
    _, back = do("category_create", c, "alice", {"name": "Utilities", "parent": "House"})
    assert "back" in back                                                           # create is also the undo of an archive


def test_reserved_names_validation_and_isolation(w):
    c = w.ctx()
    for bad in ({"name": "Transfer"}, {"name": "uncategorised"}, {"name": ""}, {"name": "x", "kind": "other"}, {"name": "x", "bogus": 1}):
        with pytest.raises(OpError):
            registry.OPS["category_create"].validate(dict(bad))
    do("category_create", c, "alice", {"name": "Car"})
    cb = w.ctx("bob")
    assert run(C.tree(cb, "bob")) == []                                              # bob sees none of alice's tree
    with pytest.raises(OpError, match="not found"):
        do("category_move", cb, "bob", {"name": "Car", "parent": None})
    with pytest.raises(OpError, match="not found"):
        do("category_archive", cb, "bob", {"name": "Car"})
    do("category_create", cb, "bob", {"name": "Car"})                               # the same name is his own
    assert [c.name for c in run(w.cats.categories("alice"))] == ["Car"] and [c.name for c in run(w.cats.categories("bob"))] == ["Car"]


def test_names_used_by_rules_are_implicit_roots_and_can_be_grouped(w):
    c = w.ctx()
    run(w.rules.add_rule("alice", "Groceries", R.from_pattern("MARKET"), 100, "person", "apply"))
    tree = run(C.tree(c, "alice"))
    assert [(n["name"], n["rules"]) for n in tree] == [("Groceries", 1)]
    do("category_create", c, "alice", {"name": "Food"})
    do("category_move", c, "alice", {"name": "Groceries", "parent": "Food"})         # an implicit root can be moved: the row is created
    tree = run(C.tree(c, "alice"))
    assert tree[0]["name"] == "Food" and tree[0]["children"][0]["name"] == "Groceries" and tree[0]["children"][0]["rules"] == 1


# ── classification ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _txs(w):
    ids = {}
    ids["market"] = w.add_tx("alice", "a-bank", D, -42.5, "CARD MARKET PARIS", "MARKET PARIS")
    ids["fuel"] = w.add_tx("alice", "a-bank", D, -60.0, "CARD FUEL STATION", "FUEL STATION")
    ids["gym"] = w.add_tx("alice", "a-bank", D, -30.0, "DD GYM CLUB", "GYM CLUB")
    ids["mystery"] = w.add_tx("alice", "a-bank", D, -12.0, "CARD ZETA SHOP", "ZETA SHOP")
    return ids


def fake_llm(answer, calls=None):
    async def f(payload):
        f.seen.append(payload)
        f.calls += 1
        return answer(payload)
    f.seen, f.calls, f.model = [], 0, "local-test"
    return f


def test_run_records_matches_proposes_ask_rules_and_changes_no_category(w):
    ids = _txs(w)
    run(w.rules.add_rule("alice", "Groceries", {"merchant": "MARKET PARIS"}, 100, "person", "apply"))
    run(w.rules.add_rule("alice", "Leisure", {"merchant": "GYM CLUB"}, 100, "learned", "ask"))
    c = w.ctx()
    prev, msg = do("classify_run", c, "alice", {"days": 30})
    assert "1 match a rule now" in prev and "No category changes" in prev
    assert "Checked 4 movements: 1 match your rules, 1 suggestions" in msg
    st = run(w.rules.suggestions("alice"))
    assert [(s["tx_id"], s["category"], s["state"]) for s in st] == [(ids["gym"], "Leisure", "open")]
    assert run(w.rules.overrides("alice")) == {}                                     # a run changes no category by itself
    assert run(w.cats.match_counts("alice")) == {1: 1} and run(w.cats.last_run("alice")).engine == "python"
    n_before = len(run(w.rules.suggestions("alice")))
    do("classify_run", c, "alice", {"days": 30})                                      # again: the same rows
    assert len(run(w.rules.suggestions("alice"))) == n_before and run(w.cats.match_counts("alice")) == {1: 1}


def test_accept_and_reject_are_idempotent_and_a_decision_is_never_reopened(w):
    ids = _txs(w)
    run(w.rules.add_rule("alice", "Leisure", {"merchant": "GYM CLUB"}, 100, "learned", "ask"))
    run(w.rules.add_rule("alice", "Fuel", {"merchant": "FUEL STATION"}, 100, "learned", "ask"))
    c = w.ctx()
    do("classify_run", c, "alice", {"days": 30})
    do("suggestion_accept", c, "alice", {"tx_id": ids["gym"]})
    _, again = do("suggestion_accept", c, "alice", {"tx_id": ids["gym"]}, rev=False)
    assert "Already accepted" in again and run(w.rules.overrides("alice")) == {ids["gym"]: "Leisure"}
    do("suggestion_reject", c, "alice", {"tx_id": ids["fuel"]})
    _, r2 = do("suggestion_reject", c, "alice", {"tx_id": ids["fuel"]}, rev=False)
    assert "Already dismissed" in r2
    do("classify_run", c, "alice", {"days": 30})                                      # a decided suggestion is not reopened
    assert run(w.rules.suggestions("alice", "open")) == []
    assert {s["tx_id"] for s in run(w.rules.suggestions("alice", "rejected"))} == {ids["fuel"]}
    with pytest.raises(StaleRequest):
        do("suggestion_accept", c, "alice", {"tx_id": ids["fuel"]})                  # rejected: not waiting
    with pytest.raises(StaleRequest):
        do("suggestion_accept", w.ctx("bob"), "bob", {"tx_id": ids["gym"]})          # bob has no such suggestion


def test_the_model_only_suggests_sees_only_keys_and_bands_and_skips_known_merchants(w):
    ids = _txs(w)
    run(w.rules.add_rule("alice", "Groceries", {"merchant": "MARKET PARIS"}, 100, "person", "apply"))
    c = w.ctx()
    llm = fake_llm(lambda p: [{"key": i["key"], "category": "Groceries" if "ZETA" in i["key"] else "Fuel", "confidence": 0.9, "rationale": "by the name"}
                              for i in p["items"]])
    c.llm, c.llm_local = llm, True
    do("category_create", c, "alice", {"name": "Fuel"})
    prev, msg = do("classify_run", c, "alice", {"days": 30, "use_model": True})
    assert "ask the local model about 3 of the 3 merchants" in prev
    sent = json.dumps(llm.seen)
    assert llm.calls == 1 and "MARKET" not in sent                                    # the merchant a rule knows is never sent
    for forbidden in ("CARD ZETA SHOP", "-12", "42.5", "a-bank", "2026-12", "DD GYM"):
        assert forbidden not in sent                                                  # no description, exact amount, account or date
    assert all(set(i) == {"key", "direction", "band"} for i in llm.seen[0]["items"]) and {"under 10", "10 to 50", "50 to 200"} >= {i["band"] for i in llm.seen[0]["items"]}
    s = {x["tx_id"]: x for x in run(w.rules.suggestions("alice"))}
    assert set(s) == {ids["fuel"], ids["gym"], ids["mystery"]} and all(x["category"] in ("Fuel", "Groceries") for x in s.values())
    assert run(w.rules.overrides("alice")) == {}                                      # suggested, never applied
    assert run(w.cats.last_run("alice")).model_calls == 1
    llm2 = fake_llm(lambda p: [])
    c.llm = llm2
    do("classify_run", c, "alice", {"days": 30, "use_model": True})
    assert llm2.calls == 0 and len(run(w.rules.suggestions("alice"))) == 3            # already suggested: the model is not asked again, same rows


def test_a_non_local_model_is_refused_and_an_unconfigured_one_is_said(w, monkeypatch):
    _txs(w)
    c = w.ctx()
    c.llm, c.llm_local = fake_llm(lambda p: [{"key": "x", "category": "Fuel", "confidence": 1, "rationale": ""}]), False
    do("classify_run", c, "alice", {"days": 30, "use_model": True})
    assert c.llm.calls == 0 and run(w.rules.suggestions("alice")) == []               # NotLocalModel: nothing was sent
    for k in ("FINANCE_BOOKS_LLM_URL", "FINANCE_BOOKS_LLM_MODEL", "FINANCE_BOOKS_LLM_LOCAL"):
        monkeypatch.delenv(k, raising=False)
    c2 = w.ctx()
    _, msg = do("classify_run", c2, "alice", {"days": 30, "use_model": True})
    assert "not available" in msg


def test_a_run_never_leaks_between_people(w):
    _txs(w)
    run(w.rules.add_rule("alice", "Groceries", {"merchant": "MARKET PARIS"}, 100, "person", "apply"))
    w.add_tx("bob", "b-bank", D, -42.5, "CARD MARKET PARIS", "MARKET PARIS")
    cb = w.ctx("bob")
    _, msg = do("classify_run", cb, "bob", {"days": 30})
    assert "0 match your rules" in msg and run(w.cats.match_counts("bob")) == {} and run(w.rules.suggestions("bob")) == []


@pytest.mark.parametrize("bad", [{"days": 3}, {"days": 999}, {"days": "30"}, {"days": True}, {"use_model": "yes"}, {"bogus": 1}])
def test_classify_validation(bad):
    with pytest.raises(OpError):
        registry.OPS["classify_run"].validate(dict(bad))


# ── the engine ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _rust(handler):
    return E.FallbackEngine(E.RustHttpEngine("http://127.0.0.1:9", transport=httpx.MockTransport(handler)))


def test_rust_engine_answer_is_used_and_labelled(w):
    ids = _txs(w)
    run(w.rules.add_rule("alice", "Groceries", {"merchant": "MARKET PARIS"}, 100, "person", "apply"))

    def handler(req):
        doc = json.loads(req.content)
        assert doc["contract"] == E.CLASSIFY_CONTRACT and {"id", "day", "cents", "account", "desc", "merchant", "direction"} == set(doc["transactions"][0])
        return httpx.Response(200, json={"contract": E.CLASSIFY_CONTRACT, "results": [
            {"id": t["id"], "category": "Groceries" if t["id"] == ids["market"] else "", "source": "person_rule" if t["id"] == ids["market"] else "none",
             "rule_id": 1 if t["id"] == ids["market"] else 0} for t in doc["transactions"]]})
    c = w.ctx()
    c.engine = _rust(handler)
    _, msg = do("classify_run", c, "alice", {"days": 30})
    assert "1 match your rules" in msg and run(w.cats.last_run("alice")).engine == "rust"


@pytest.mark.parametrize("handler", [
    lambda r: httpx.Response(503),
    lambda r: httpx.Response(200, json={"contract": "other", "results": []}),
    lambda r: httpx.Response(200, json={"contract": E.CLASSIFY_CONTRACT, "results": [{"id": "zzz", "category": "x", "source": "none"}]}),
    lambda r: httpx.Response(200, json={"contract": E.CLASSIFY_CONTRACT, "results": [{"id": "a", "secret": 1}]}),
    lambda r: httpx.Response(200, text="not json"),
    lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")),
])
def test_an_unavailable_or_malformed_engine_falls_back_to_python_and_says_so(w, handler):
    _txs(w)
    run(w.rules.add_rule("alice", "Groceries", {"merchant": "MARKET PARIS"}, 100, "person", "apply"))
    c = w.ctx()
    c.engine = _rust(handler)
    _, msg = do("classify_run", c, "alice", {"days": 30})
    assert "1 match your rules" in msg and "rust engine unavailable" in msg and run(w.cats.last_run("alice")).engine == "python"


def test_engine_selection_is_local_only():
    assert E.select({}).primary is None
    assert E.select({"FINANCE_MATCH_URL": "http://127.0.0.1:7071"}).primary.name == "rust"
    assert E.select({"FINANCE_MATCH_URL": "http://eri-finance-match:7071"}).primary.name == "rust"
    assert E.select({"FINANCE_MATCH_URL": "https://engine.example.com"}).primary is None          # a movement never leaves the host


# ── the model client and its strict JSON ────────────────────────────────────────────────────────────────────────────────

CATS = ["Groceries", "Fuel"]


def _doc(*items):
    return json.dumps({"items": list(items)})


def _it(**kw):
    return {"key": "ZETA SHOP", "category": "Fuel", "confidence": 0.8, "rationale": "fuel by the name", **kw}


@pytest.mark.parametrize("raw", [
    "not json", "[]", _doc(_it(category="Cars")), _doc(_it(key="OTHER")), _doc(_it(confidence=1.5)), _doc(_it(confidence=True)),
    _doc(_it(rationale="x" * 201)), _doc(_it(extra=1)), _doc({"key": "ZETA SHOP"}), json.dumps({"items": [], "more": 1}),
    _doc(_it(runner_up="Cars")), _doc(_it()) + "tail", _doc(_it(category=5)),
])
def test_validation_discards_everything_outside_the_contract(raw):
    assert L.validate_items(raw, ["ZETA SHOP"], CATS) == []


def test_validation_keeps_the_good_items_once_and_normalises_the_category():
    good = L.validate_items("```json\n" + _doc(_it(category="fuel", runner_up="groceries"), _it()) + "\n```", ["ZETA SHOP"], CATS)
    assert good == [{"key": "ZETA SHOP", "category": "Fuel", "confidence": 0.8, "runner_up": "Groceries", "rationale": "fuel by the name"}]


def test_local_client_sends_the_schema_and_nothing_personal_and_is_off_unless_declared_local():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": _doc(_it())}}]})
    cl = L.LocalLlm("http://litellm.test/v1", "local-nothink", "k", transport=httpx.MockTransport(handler))
    rows = run(cl({"categories": [{"name": "Fuel", "about": "Fuel"}], "items": [{"key": "ZETA SHOP", "direction": "out", "band": "10 to 50"}]}))
    assert rows[0]["category"] == "Fuel" and cl.calls == 1
    b = seen["body"]
    assert b["response_format"]["json_schema"]["strict"] is True and b["response_format"]["json_schema"]["schema"] == L.SCHEMA and b["temperature"] == 0
    assert "JSON" in b["messages"][0]["content"] and seen["auth"] == "Bearer k"
    down = L.LocalLlm("http://litellm.test/v1", "m", transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    assert run(down({"categories": [{"name": "Fuel", "about": ""}], "items": [{"key": "A", "direction": "out", "band": "x"}]})) == []
    env = {"FINANCE_BOOKS_LLM_URL": "http://litellm.test/v1", "FINANCE_BOOKS_LLM_MODEL": "m"}
    assert L.configured(env) == (None, False)                                                    # not declared local: no model at all
    assert L.configured({**env, "FINANCE_BOOKS_LLM_LOCAL": "1"})[1] is True and L.configured({})[0] is None


def test_without_the_plans_rules_nothing_is_recorded_that_would_change_nothing_visible(w):
    ids = _txs(w)
    run(w.rules.add_rule("alice", "Leisure", {"merchant": "GYM CLUB"}, 100, "learned", "ask"))
    c = w.ctx()
    c.rules_flag = False
    for op, args in (("classify_run", {"days": 30}), ("suggestion_accept", {"tx_id": ids["gym"]}), ("suggestion_reject", {"tx_id": ids["gym"]})):
        with pytest.raises(StaleRequest, match="rules of your plan are off"):
            do(op, c, "alice", args)
    assert run(w.cats.last_run("alice")) is None and run(w.rules.overrides("alice")) == {}           # the plan's gate is not bypassed
    do("category_create", c, "alice", {"name": "House"})                                                 # the tree needs no gate


def test_the_model_is_one_bounded_call_and_needs_the_operators_switch(w):
    for i in range(25):
        w.add_tx("alice", "a-bank", D, -10.0 - i, f"CARD SHOP{i:02d}", f"SHOP{i:02d} PARIS")
    c = w.ctx()
    llm = fake_llm(lambda p: [{"key": i["key"], "category": "Fuel", "confidence": 0.9, "rationale": "r"} for i in p["items"]])
    c.llm, c.llm_local = llm, True
    do("category_create", c, "alice", {"name": "Fuel"})
    prev, msg = do("classify_run", c, "alice", {"days": 30, "use_model": True})
    assert "20 of the 25 merchants" in prev and llm.calls == 1 and len(llm.seen[0]["items"]) == K.MODEL_KEYS_PER_RUN
    assert "5 merchants are left: run it again" in msg and len(run(w.rules.suggestions("alice"))) == 20
    _, msg2 = do("classify_run", c, "alice", {"days": 30, "use_model": True})                           # the next run takes the rest
    assert "run it again" not in msg2 and len(run(w.rules.suggestions("alice"))) == 25 and llm.calls == 2
    c.llm_flag = False                                                                                   # FINANCE_PLAN_LLM off: no model at all
    prev3, _ = do("classify_run", c, "alice", {"days": 30, "use_model": True})
    assert "not available" in prev3 and llm.calls == 2
