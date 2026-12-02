# SPDX-License-Identifier: AGPL-3.0-only
"""V3-H2(2): `registra_operazione` is ONE call, gated by brain-assist's approval card.

`conferma=true` was a flag the model could set by itself in the same turn (no
secret, no human) and, because a POST that is not named like a «preview» always
asks for approval, the preview call cost the user a second phone approval.
Now a call writes; the owner's approval (scripts/register.py keeps the tool NOT
trusted) is the single confirmation, and the card shows the frozen arguments.
`conferma=false` stays as a dry run for stale agent presets.

Contract assumed from brain-assist (mcp_client/registry.py, not edited here): a
non-`readOnlyHint` OpenAPI operation (any POST) is risk `write` and asks the
owner's approval, unless its name/summary looks like a preview.
"""
import re

from conftest import BOB

from test_app import OP

_PREVIEW_NAME = re.compile(r"^(proponi|propose|preview|anteprima|dry_?run|simula|simulate)(_|$)"
                           r"|_(preview|anteprima|dry_?run)$", re.I)
_PREVIEW_TITLE = re.compile(r"^\W*(passo\s*1|step\s*1|fase\s*1|primo\s+passo|first\s+step|"
                            r"dry[\s-]?run|anteprima|preview)\b", re.I)


def test_a_call_writes_once(client, fake):
    r = client.post("/operazioni/registra", json=OP)
    assert r.status_code == 200 and r.text.startswith("Registrata"), r.text
    assert len(fake.imported) == 1


def test_legacy_dry_run_writes_nothing(client, fake):
    r = client.post("/operazioni/registra", json=dict(OP, conferma=False))
    assert r.text.startswith("ANTEPRIMA") and fake.imported == []
    assert "conferma=true" not in r.text                          # no longer asks the model to confirm itself


def test_stale_two_step_prompt_ends_with_one_activity(client, fake):
    for body in (dict(OP, conferma=False), dict(OP, conferma=True), OP):
        assert client.post("/operazioni/registra", json=body).status_code == 200
    assert len(fake.imported) == 1                                # the second is refused as a duplicate by Wealthfolio's check


def test_registration_stays_scoped_to_the_caller(client, fake):
    assert client.post("/operazioni/registra", json=OP, headers=BOB).status_code == 401
    assert fake.imported == []


def test_the_write_is_not_a_preview_for_brain_assist(client):
    doc = client.get("/openapi.json").json()
    ops = {op["operationId"]: (m, op) for item in doc["paths"].values() for m, op in item.items()}
    method, op = ops["registra_operazione"]
    assert method == "post"
    assert not _PREVIEW_NAME.search("registra_operazione")
    assert not _PREVIEW_TITLE.search(op.get("summary", "")[:120])
    assert "conferma=true" not in op.get("summary", "")
