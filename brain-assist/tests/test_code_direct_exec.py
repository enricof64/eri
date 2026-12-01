# SPDX-License-Identifier: AGPL-3.0-only
"""`!<command>` owner-direct exec for ERI Code (SPEC §27.10): the owner's own
freshly-typed `!` skips host_exec's phone-approval wait, nothing else. This
is a security boundary (an approval bypass, even a narrowly scoped one), so
most of this file is the negative case, not the happy path:

a work-space principal — EVEN one who is an owner/admin of the space and
EVEN one who is driving the exact session asked about — must still be
refused. The owner's instruction (2026-11-12) was explicit: the bypass is
the account owner's alone, personal space only, never a work space. If the
strongest plausible non-owner (a space admin, driving the session) cannot
reach it, neither can a plain member.

The work-space principal here is built directly (`app.dependency_overrides`)
rather than through the full spaces/golden-file harness (`test_spaces_code.py`):
this is a unit test of ONE route's trust boundary, not of the spaces feature,
and overriding `require_principal` is the standard FastAPI way to hand a
route a specific, hard-to-reach Principal without faking the HTTP layer
underneath it.
"""
import json
from dataclasses import replace

import httpx
import pytest

from assist.auth import Principal, require_principal
from assist.code import service as svc
from assist.main import app
from assist.spaces import SpaceContext

from conftest import bearer
from test_code import APP, _create, code_env  # noqa: F401


def _space_principal(user_id="erin", role="owner"):
    """The strongest plausible non-owner: an owner/admin of the work space,
    with the `code` flag, currently driving the session in question."""
    base = Principal(user_id=user_id, scopes=(user_id,), token_name="app-erin",
                     declared_scope=user_id, identity_source="oidc")
    ctx = SpaceContext(id="ws_01JABCDEFGHJKMNPQRSTVWXYZ0", scope_id="w-7k2m9q4z",
                       agent_scope="w-7k2m9q4z-agents", name="Acme", role=role, code=True)
    return replace(base, user_id=ctx.scope_id, scopes=(ctx.scope_id,), declared_scope=ctx.scope_id,
                   speaker=user_id, space=ctx)


@pytest.fixture
def as_space_principal():
    """Overrides `require_principal` for the duration of one test, then
    restores it — never leaks into other tests even on failure."""
    def _use(p):
        app.dependency_overrides[require_principal] = lambda: p
    yield _use
    app.dependency_overrides.pop(require_principal, None)


def test_direct_exec_refused_for_a_work_space_principal_even_the_spaces_own_owner(
        client, code_env, as_space_principal):  # noqa: F811
    """The session itself is a PERSONAL one (`erin`'s, via APP) — the space
    principal does not even own it — but the point of this test is that the
    refusal happens on the `!`-specific check, not merely because `owned`
    would 404 it anyway: a future change that widens `owned`/`sees` for
    shared sessions must not accidentally widen this too."""
    d = _create(client).json()
    sid = d["id"]
    as_space_principal(_space_principal())
    r = client.post(f"/v1/code/sessions/{sid}/direct-exec", json={"command": "echo hi"}, headers=APP)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "code.direct_exec_space"


def test_direct_exec_refused_for_a_member_without_the_owner_role_too(
        client, code_env, as_space_principal):  # noqa: F811
    d = _create(client).json()
    as_space_principal(_space_principal(role="member"))
    r = client.post(f"/v1/code/sessions/{d['id']}/direct-exec", json={"command": "echo hi"}, headers=APP)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "code.direct_exec_space"


def test_direct_exec_refused_for_a_different_real_person_not_the_owner(client, code_env):  # noqa: F811
    """Not a work space at all: just a real person (`cleo`) who is not
    `CODE_OWNERS` — blocked the same way every ERI Code route already
    blocks them (`require_owner`), before this feature's own checks run."""
    d = _create(client).json()
    r = client.post(f"/v1/code/sessions/{d['id']}/direct-exec", json={"command": "echo hi"},
                    headers=bearer("sbmcp_cleo"))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "code.forbidden"


def test_direct_exec_happy_path_reaches_the_runner_as_the_owner(client, code_env, monkeypatch):  # noqa: F811
    """The owner, in their own personal session: the runner gets `by` set to
    the real Principal's `user_id` (never anything the client could send —
    there is no `by` field in the request body at all) and its answer is
    passed straight back."""
    d = _create(client).json()
    sid = d["id"]

    def handle(req: httpx.Request):
        return httpx.Response(200, json={"ok": True, "output": "hi\n", "body": json.loads(req.content)})

    code_env["runner"].route("POST", f"/sessions/{sid}/direct-exec")
    monkeypatch.setitem(code_env["runner"].fake.routes, f"POST runner/sessions/{sid}/direct-exec", handle)

    r = client.post(f"/v1/code/sessions/{sid}/direct-exec", json={"command": "echo hi"}, headers=APP)
    assert r.status_code == 200, r.text
    assert r.json()["output"] == "hi\n"
    assert r.json()["body"] == {"command": "echo hi", "by": "erin"}


def test_direct_exec_rejects_a_work_space_session_even_requested_by_its_right_owner(
        client, code_env):  # noqa: F811
    """A session row that somehow carries a `space_id` must still be refused
    even when `p` genuinely is `CODE_OWNERS` and genuinely owns the row — the
    owner's rule has no exception for «but it really is me». `svc.update`
    is used here (not a real work-space session, which needs the full spaces
    harness) purely to put a `space_id` on an otherwise personal row."""
    d = _create(client).json()
    sid = d["id"]
    svc.update(sid, space_id="ws_01JABCDEFGHJKMNPQRSTVWXYZ0")
    r = client.post(f"/v1/code/sessions/{sid}/direct-exec", json={"command": "echo hi"}, headers=APP)
    assert r.status_code in (403, 404)
    if r.status_code == 403:
        assert r.json()["error"]["code"] == "code.direct_exec_space"
