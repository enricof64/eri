# SPDX-License-Identifier: AGPL-3.0-only
"""V3-H2(2): the four health writes are ONE call, gated by brain-assist's approval card.

The old two-step (preview + `codice` in the answer text) protected nothing the
model could not undo: it read the code from the preview and sent `conferma=true`
in the same turn, with no human in between when the owner had marked the tool
trusted, and cost two phone approvals when not (a POST named like that is never
a «preview» for brain-assist). Now: no code exists anywhere, the write tools are
plain POSTs (approval unless the owner explicitly trusts them) and the card shows
the frozen arguments.

Contract assumed from brain-assist (mcp_client/registry.py, not edited here):
a non-`readOnlyHint` OpenAPI operation (any POST) is risk `write` and asks the
owner's approval before it runs, unless `is_preview(tool)` (name or summary
starts with proponi/propose/preview/anteprima/dry-run/simula/step 1…): then it
runs at once. The write operations below must therefore never look like previews.
"""
import re

import pytest
from conftest import ALICE, BOB

from test_app import LAB, WRITE_OPS

BODIES = {
    "/esami/registra": LAB,
    "/esami/elimina": {"data": "2026-10-01", "analita": "TSH"},
    "/farmaci/aggiorna": {"voci": [{"nome": "Eutirox 75", "dose": "75 mcg"}]},
    "/scheda/aggiorna": {"campo": "allergie", "valori": ["penicillina"]},
}


def test_registra_esami_writes_in_one_call(client):
    r = client.post("/esami/registra", json=LAB)
    assert r.status_code == 200, r.text
    assert "Salvati 5 risultati" in r.text
    assert client.get("/esami").text.count("Ferritina") == 1


def test_no_confirmation_code_is_ever_put_in_front_of_the_model(client):
    client.post("/esami/registra", json=LAB)                      # something to delete
    for path, body in BODIES.items():
        for variant in (body, dict(body, conferma=False)):
            r = client.post(path, json=variant)
            assert r.status_code == 200, (path, r.text)
            assert "codice" not in r.text.lower() and not re.search(r'\b[0-9a-f]{8}\b', r.text), (path, r.text)


def test_a_model_cannot_confirm_with_a_code_it_read(client):
    """The attack: read the preview, send the code in the same turn. There is no code
    and no second step any more: a stale `conferma`/`codice` writes nothing extra."""
    r = client.post("/esami/registra", json=dict(LAB, conferma=False))
    assert "Salvati" not in r.text
    assert "Nessun esame salvato" in client.get("/esami").text    # a dry run writes nothing
    r = client.post("/esami/registra", json=dict(LAB, conferma=True, codice="deadbeef"))
    assert "Salvati 5 risultati" in r.text
    assert client.get("/esami").text.count("Ferritina") == 1


def test_a_stale_two_step_prompt_still_ends_with_one_record(client):
    for body in (dict(LAB, conferma=False), dict(LAB, conferma=True, codice="x"), LAB):
        assert client.post("/esami/registra", json=body).status_code == 200
    assert client.get("/esami").text.count("Ferritina") == 1
    med = BODIES["/farmaci/aggiorna"]
    for body in (dict(med, conferma=False), dict(med, conferma=True), med):
        assert client.post("/farmaci/aggiorna", json=body).status_code == 200
    assert client.get("/farmaci").text.count("Eutirox") == 1


def test_writes_stay_private_to_the_caller(client):
    client.post("/esami/registra", json=LAB)
    assert "Nessun esame salvato" in client.get("/esami", headers=BOB).text


# brain-assist's own preview detection (mcp_client/registry.py _PREVIEW_NAME/_PREVIEW_TITLE),
# copied: a reworded summary must never turn a write into an un-approved «preview».
_PREVIEW_NAME = re.compile(r"^(proponi|propose|preview|anteprima|dry_?run|simula|simulate)(_|$)"
                           r"|_(preview|anteprima|dry_?run)$", re.I)
_PREVIEW_TITLE = re.compile(r"^\W*(passo\s*1|step\s*1|fase\s*1|primo\s+passo|first\s+step|"
                            r"dry[\s-]?run|anteprima|preview)\b", re.I)


def test_write_operations_are_posts_brain_assist_asks_approval_for(client):
    doc = client.get("/openapi.json").json()
    ops = {op["operationId"]: (m, p, op) for p, item in doc["paths"].items() for m, op in item.items()}
    for name in WRITE_OPS:
        method, path, op = ops[name]
        assert method == "post", name                                  # non-GET = risk write
        assert not _PREVIEW_NAME.search(name), name
        assert not _PREVIEW_TITLE.search(op.get("summary", "")[:120]), name
        assert "Two calls" not in op.get("summary", "") and "code" not in op.get("summary", "").lower(), name
        assert "codice" not in str(op).lower(), name


@pytest.mark.parametrize("path", sorted(BODIES))
def test_body_schema_has_no_code_field(client, path):
    doc = client.get("/openapi.json").json()
    schemas = doc["components"]["schemas"]
    assert "codice" not in str(schemas)
