# SPDX-License-Identifier: MPL-2.0
"""shared/authz-golden/ (data-plane plan §7.1) replayed through eri-rag-api's own resolver.

eri-brain-api builds the plain `ActorResolver`; eri-rag-api builds `_RagActorResolver`, which is now the same
class. The vectors of the plain resolver are therefore the vectors of eri-brain-api, and this file proves the
rag service gives the SAME answer to every one of them (an untrusted `X-Forwarded-Email` is a 403 in both).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

import test_isolation as ti

GOLDEN = Path(__file__).resolve().parents[1] / "shared" / "authz-golden"
sys.path.insert(0, str(GOLDEN))
import authz_harness as H  # noqa: E402

srv = ti.srv
WORLD = H.load_world(GOLDEN)
CASES = H.load_cases(GOLDEN)
RESOLVER_FNS = ("resolve_headers", "actor_rules")


def _cases():
    for f in ("credentials.jsonl", "impersonation.jsonl", "members.jsonl"):
        for i, c in enumerate(CASES[f]):
            if c["fn"] in RESOLVER_FNS:
                yield pytest.param(c, id=f"{f.split('.')[0]}:{i}:{c['group']}:{c['name']}"[:120])


@pytest.mark.parametrize("case", list(_cases()))
def test_rag_resolver_gives_the_golden_answer(case):
    got = H.run_case(WORLD, case, resolver_cls=srv._RagActorResolver)
    assert got == {k: case[k] for k in ("out", "error") if k in case}


def test_an_untrusted_identity_header_is_refused_here_as_in_eri_brain_api():
    """Used to be the one DIVERGENCE: eri-brain-api ignored the header and fell back to the token. Now one rule."""
    from brain_core.auth.actor import ActorResolver
    assert srv._RagActorResolver is ActorResolver
    c = next(c for f in ("credentials.jsonl",) for c in CASES[f] if c["name"] == "trust_off_email_service")
    assert c["error"] == {"status": 403, "code": None}
    assert H.run_case(WORLD, c, resolver_cls=srv._RagActorResolver) == {"error": {"status": 403, "code": None}}


def test_project_scoped_members_are_refused_by_every_route_that_does_not_filter():
    """norm_user (eri-rag-api; eri-brain-api's identity.norm_user has the same rule): a member limited to selected
    projects reaches only the routes that filter by project (`project_filtered=True`)."""
    from brain_core.auth import deps as auth_deps
    world = WORLD
    res = H.make_resolver(world, {"registry": "members", "config": H.BASE_CFG_FOR_TESTS}, srv._RagActorResolver)
    for who, sc, ok in (("bob", "w-aaaaaaaa", True), ("hal", "w-aaaaaaaa", True), ("eve", "w-aaaaaaaa", True)):
        act = res.resolve_headers({"X-Forwarded-Email": f"{who}@example.org", "X-Brain-Space": "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"})
        with auth_deps.acting_as(act):
            with pytest.raises(srv.HTTPException) as e:
                srv.norm_user("", project_filtered=False)
            assert (e.value.status_code, e.value.headers["X-Error-Code"]) == (403, "space.project_scoped")
            assert srv.norm_user("", project_filtered=True) == sc
    # a whole-space member is not project-scoped
    act = res.resolve_headers({"X-Forwarded-Email": "bob@example.org", "X-Brain-Space": "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"})
    with auth_deps.acting_as(act):
        assert srv.norm_user("", project_filtered=False) == "w-7k2m9q4z"
