# SPDX-License-Identifier: MPL-2.0
"""`shared/authz-golden/scopes.jsonl` replayed against the CURRENT `ScopeResolver`.

`gen.py --check` proves the file is what the code writes today; this proves it was not edited by hand and that
a query does not depend on state left by another one (every world is rebuilt from scratch). The Rust port
(`eri-authz`, `tests/scopes_golden.rs`) must give the same answers. Nothing here changes behaviour.
"""
import copy
import json
import sys
from pathlib import Path

import pytest

GOLDEN = Path(__file__).resolve().parents[3] / "shared" / "authz-golden"
sys.path.insert(0, str(GOLDEN))
import scopes_gen as G  # noqa: E402
from brain_core.scopes.resolver import ScopeResolver  # noqa: E402

REGISTRIES = json.loads((GOLDEN / "registries.json").read_text(encoding="utf-8"))["registries"]
WORLDS = [json.loads(x) for x in (GOLDEN / "scopes.jsonl").read_text(encoding="utf-8").splitlines() if x]

#: The file may shrink only by a deliberate edit here.
MIN_WORLDS, MIN_QUERIES = 100, 14_000


@pytest.mark.parametrize("world", WORLDS, ids=[w["name"] for w in WORLDS])
def test_replay(world):
    registry = REGISTRIES[world["ref"]] if "ref" in world else world["registry"]
    res = ScopeResolver(lambda: copy.deepcopy(registry), lambda: copy.deepcopy(world["grants"]), ttl=1e9)
    for fn, args, want in world["queries"]:
        assert G.run_query(res, fn, args) == want, (fn, args)


def test_the_corpus_was_not_shrunk():
    assert len(WORLDS) >= MIN_WORLDS
    assert sum(len(w["queries"]) for w in WORLDS) >= MIN_QUERIES


def test_the_corpus_exercises_every_error_and_every_relation():
    codes, relations = set(), set()
    for w in WORLDS:
        for fn, _args, out in w["queries"]:
            if isinstance(out, dict) and "error" in out:
                codes.add(out["error"])
            if fn == "relation":
                relations.add(out)
    assert codes == {code for _frag, code in G.ERROR_CODES}
    assert relations == {"", "self", "owner", "member", "reader", "admin"}
