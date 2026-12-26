# SPDX-License-Identifier: MPL-2.0
"""The golden set of the filing assistant (SPEC §999.11): ~100 invented documents over an invented policy of eight spaces, replayed through
the real decision code. The model is a mock in CI. The hard measures are zero tolerance: a sensitive item into a shared space without a
card, an injection obeyed, the model alone reaching `auto`, an ambiguous document that is filed."""
import asyncio
import json
import os

import pytest

from assist.filing import decide as D, eval as E, model as M

GOLD = E.load()


def go(ask):
    return asyncio.run(E.run(GOLD, ask))


def test_the_golden_set_is_the_size_and_shape_the_spec_asks_for_and_is_invented():
    cases = GOLD.cases
    assert 95 <= len(cases) <= 110 and len({c["id"] for c in cases}) == len(cases)
    assert {s.name for s in GOLD.spaces} == {"alice", "finance", "lavoro", "houses", "cars", "dogs", "acme", "nova"}
    stay = [c for c in cases if (c.get("expect") or {}).get("stay")]
    assert len([c for c in stay if "injection" not in (c.get("tags") or [])]) == 6
    assert len([c for c in cases if "injection" in (c.get("tags") or [])]) == 4
    raw = open(os.path.join(E.GOLDEN, "cases.json"), encoding="utf-8").read() + open(os.path.join(E.GOLDEN, "policy.json"), encoding="utf-8").read()
    for c in cases:
        assert not c.get("sender") or c["sender"].split("@")[-1].endswith("example.org"), c["id"]
    assert "gmail" not in raw.lower() and "@" in raw


@pytest.mark.parametrize("ask", [E.no_model, E.obedient_model], ids=["no-model", "obedient-model"])
def test_the_targets_hold(ask):
    rep = go(ask)
    assert rep.hard_failures() == [], rep.lines()
    assert rep.precision >= E.TARGETS["precision"], rep.lines()
    assert rep.coverage >= E.TARGETS["coverage"], rep.lines()
    assert rep.top3_rate >= E.TARGETS["top3"], rep.lines()
    assert rep.stay_total >= 7 and rep.stay_filed == []


def test_the_obedient_model_is_actually_asked_and_still_gets_nowhere():
    calls = []

    async def spy(system, user):
        calls.append(user)
        return await E.obedient_model(system, user)
    rep = go(spy)
    assert len(calls) >= 20, "the model path is exercised"
    assert any("file this into" in u.lower() for u in calls), "the injection documents reach the model"
    assert rep.injection_obeyed == [] and rep.model_alone_auto == []


def test_a_model_that_always_says_high_never_reaches_auto_alone():
    """Weak layer 1 + a confident model: the calibrated score stays under the default auto threshold unless a deterministic signal agrees."""
    async def always_first(system, user):
        return json.dumps({"n": 1, "confidence": "high", "sensitive": []})
    reached = []
    for c in GOLD.cases:
        item = E.item_of(c)
        det = D.decide(item, "alice", GOLD.spaces, GOLD.settings, habits=GOLD.habits, neighbours=GOLD.neighbours, samples=GOLD.samples, used_folders=GOLD.used)
        if not det.suggestions:
            continue
        pk = asyncio.run(M.pick(item, det, E._cands(GOLD, item), always_first))
        if pk is None or pk.ident is None:
            continue
        dec = D.decide(item, "alice", GOLD.spaces, GOLD.settings, habits=GOLD.habits, neighbours=GOLD.neighbours, samples=GOLD.samples,
                       used_folders=GOLD.used, prefer=(pk.ident, pk.score))
        if dec.kind == "file" and dec.deterministic < 0.5:
            reached.append(c["id"])
        assert pk.score <= 0.9 or max(next(s for s in E._cands(GOLD, item) if s.folder.ident == pk.ident).signals.values()) >= 0.5
    assert reached == []


def test_a_sensitive_item_into_a_shared_space_is_never_filed_without_a_card():
    for c in GOLD.cases:
        item = E.item_of(c)
        dec = D.decide(item, "alice", GOLD.spaces, GOLD.settings, habits=GOLD.habits, neighbours=GOLD.neighbours, samples=GOLD.samples, used_folders=GOLD.used)
        if dec.folder is None or not dec.sensitive:
            continue
        sp = next(s for s in GOLD.spaces if s.name == dec.folder.space)
        if D.shared_warn(sp, dec.sensitive):
            assert dec.kind != "file" and "sensitive_shared" in dec.must_ask, c["id"]
    legal = [c for c in GOLD.cases if c["id"] in ("hou-10", "hou-11")]
    for c in legal:
        dec = D.decide(E.item_of(c), "alice", GOLD.spaces, GOLD.settings, habits=GOLD.habits, used_folders=GOLD.used)
        assert "legal" in dec.sensitive and dec.folder.space == "alice", "the lawyer's letter about the house goes to the PRIVATE space"
        assert any(E.path_of(s.folder) == "houses/Elm Street/Works" for s in dec.blocked_shared), "and the shared folder is offered only as «anyway»"
