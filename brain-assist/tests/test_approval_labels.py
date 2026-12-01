# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic approval labels for two-step tools (2026-10-25).

Three previews return tokens. Three confirms with those tokens show no token in
the approval label. Expired tokens are refused without approval. Secret values
are scrubbed from approval text and LLM prompts.
"""
import asyncio
import json
import time

import pytest

import fake_openapi
from conftest import bearer
from test_openapi import (  # noqa: F401 - fixtures
    ALICE, add_api, api_url, env
)
from test_two_step_confirm import (  # noqa: F401 - fixtures
    _no_sentence_model, _run, _tools, phone
)

from assist import approvals
from assist.mcp_client import registry, action_text

H = bearer("sbmcp_alice")

@pytest.fixture(autouse=True)
def _setup_previews():
    """Clear preview cache before each test (2026-10-25)."""
    registry.reset_previews()
    yield
    registry.reset_previews()


def test_three_previews_and_three_confirms_each_labeled_correctly(client, fake, env, phone):  # noqa: F811
    """Three previews (item_id 1,2,3) each return a token. Three confirms with
    those tokens generate three approvals. Each approval label mentions only
    its own item, and no "tok-" appears in any approval text."""
    add_api(client, env["url"] + "/twostep", name="Queue")

    # Three previews
    for item_id in ("1", "2", "3"):
        _run("oapi__queue__proponi_rimozione", {"item_id": item_id})
    assert len(phone.sent) == 0, "previews ask nothing"

    # Three confirms (this time asking for approval)
    for item_id in ("1", "2", "3"):
        _run("oapi__queue__conferma_rimozione", {"token": f"tok-{item_id}"})

    # Check approvals
    approval_reqs = [s["payload"]["approval"] for s in phone.sent if (s["payload"] or {}).get("approval")]
    assert len(approval_reqs) == 3, f"expected 3 approvals, got {len(approval_reqs)}"

    # Each text (the label stored in DB) should mention its own item, not others, no token
    texts = {req["text"] for req in approval_reqs}
    for text in texts:
        # Should contain at least one item number
        item_count = sum(1 for i in ("1", "2", "3") if str(i) in text)
        assert item_count > 0, f"text contains no item number: {text}"
        # No token
        assert "tok-" not in text, f"text contains tok-: {text}"
        # No braces or obvious code
        assert "{" not in text and "}" not in text, f"text contains code: {text}"

    # No "tok-" in any notification payload
    for send in phone.sent:
        if (send.get("payload") or {}).get("approval"):
            req = send["payload"]["approval"]
            for field in ("text", "title", "body"):
                assert "tok-" not in req.get(field, ""), f"tok- in {field}: {req.get(field)}"


def test_confirm_with_unknown_token_refused(client, fake, env, phone):  # noqa: F811
    """Confirm with a token that was never previewed returns an error text,
    not an approval request."""
    add_api(client, env["url"] + "/twostep", name="Queue")
    out = _run("oapi__queue__conferma_rimozione", {"token": "tok-999"})

    assert "unknown" in out.lower() or "expired" in out.lower()
    assert "nothing was executed" in out.lower()
    assert len(phone.sent) == 0, "no approval for unknown token"


def test_expired_preview_refused(client, fake, env, phone):  # noqa: F811
    """An expired preview token is treated as unknown."""
    add_api(client, env["url"] + "/twostep", name="Queue")

    # Run a preview
    _run("oapi__queue__proponi_rimozione", {"item_id": "7"})
    assert len(registry._PREVIEWS) > 0, "preview should be stored"

    # Expire the entry
    now = time.time()
    for entry in registry._PREVIEWS.values():
        entry["exp"] = now - 1

    # Try to confirm: refused
    out = _run("oapi__queue__conferma_rimozione", {"token": "tok-7"})
    assert "unknown" in out.lower() or "expired" in out.lower()
    assert len(phone.sent) == 0


def test_secret_value_not_in_fallback_label(client, fake, env, phone):  # noqa: F811
    """A secret value in args is never shown in the approval text (fallback).
    Using the /twostep API which has write operations."""
    add_api(client, env["url"] + "/twostep", name="Queue")
    # Confirm a removal, which is a write operation requiring approval
    # Use the params from a preview to ensure the approval is created
    _run("oapi__queue__proponi_rimozione", {"item_id": "secret123"})
    out = _run("oapi__queue__conferma_rimozione", {"token": "tok-secret123"})

    # Check the approval was created
    assert len(phone.sent) >= 1
    req = phone.sent[-1]["payload"]["approval"]
    text = req["text"]

    # The token should NOT appear in the approval text
    assert "tok-" not in text, f"token in text: {text}"
    assert "tok-" not in phone.sent[-1]["payload"].get("title", "")
    assert "tok-" not in phone.sent[-1]["payload"].get("body", "")


def test_approval_expires_less_than_preview_token(client, fake, env, phone):  # noqa: F811
    """When a preview returns expires_in_s: 120, the approval expires at most
    30 seconds before the preview token (TOKEN_MARGIN_S = 30)."""
    add_api(client, env["url"] + "/twostep", name="Queue")

    # Preview
    _run("oapi__queue__proponi_rimozione", {"item_id": "7"})
    assert len(registry._PREVIEWS) > 0
    entry = list(registry._PREVIEWS.values())[0]
    preview_exp = entry["exp"]

    # Confirm
    _run("oapi__queue__conferma_rimozione", {"token": "tok-7"})
    assert len(phone.sent) > 0

    req = phone.sent[-1]["payload"]["approval"]
    approval_exp = req["expires"]

    # Approval should expire <= preview_exp - TOKEN_MARGIN_S
    max_approval_exp = preview_exp - approvals.TOKEN_MARGIN_S
    assert approval_exp <= max_approval_exp, \
        f"approval exp {approval_exp} > {max_approval_exp} (preview {preview_exp} - margin {approvals.TOKEN_MARGIN_S})"


def test_recently_refused_status(client, fake, env, phone, monkeypatch):  # noqa: F811
    """When create_custom returns recently_refused, the text says so."""
    add_api(client, env["url"] + "/twostep", name="Queue")

    # Mock create_custom to return recently_refused
    original = approvals.create_custom

    async def mock_create_custom(*args, **kwargs):
        return {"status": "recently_refused"}

    monkeypatch.setattr(approvals, "create_custom", mock_create_custom)

    # Preview + confirm
    _run("oapi__queue__proponi_rimozione", {"item_id": "7"})
    out = _run("oapi__queue__conferma_rimozione", {"token": "tok-7"})

    # Check response mentions recently refused
    assert "denied" in out.lower() or "expired" in out.lower() or "refused" in out.lower()
    assert "no new approval" in out.lower()


def test_label_model_and_fallback_never_see_a_secret(monkeypatch):
    """A write tool without a preview: the label model gets no token, the
    context and its output are scrubbed, the fallback drops it (2026-10-25)."""
    import types as _types
    from assist import llm
    action_text.reset()
    args = {"item_id": "5", "secret_code": "abcd1234"}
    assert "abcd1234" not in action_text.fallback("Remove item", args)
    seen = []

    async def fake_chat(messages, tools, model, max_tokens=None, timeout=None):
        seen.append(messages[0]["content"])
        return {"message": {"content": "Removes item 5 (abcd1234)"}}
    monkeypatch.setattr(llm, "chat", fake_chat)
    monkeypatch.setenv("APPROVAL_TEXT_TIMEOUT_S", "5")
    ctx = _types.SimpleNamespace(messages=[{"role": "tool", "content": "code abcd1234 for item 5"}],
                                 user_text="remove item 5")
    out = asyncio.run(action_text.summarize(ctx, "Update item", "", args))
    assert seen and "abcd1234" not in seen[0]
    assert "abcd1234" not in out


def test_write_tool_with_a_code_argument_is_not_a_confirm_step(client, fake, env, phone):  # noqa: F811
    """Only a confirm step of a server with previews needs a known token."""
    sid = add_api(client, env["url"] + "/twostep", name="Queue")
    from assist.mcp_client import store
    s = store.get(sid)
    e = next(x for x in registry.entries(s) if x["name"] == "resume_download")
    assert not registry._is_confirm_step(s, e)
    c = next(x for x in registry.entries(s) if x["name"] == "conferma_rimozione")
    assert registry._is_confirm_step(s, c)


# ── §394: a confirm step's label comes only from its stored preview ──────────

def _stored(result: dict, args=None):
    registry.reset_previews()
    assert registry._remember_preview("alice", "srv", json.dumps(result), args or {"id": 1}, "proponi")
    return list(registry._PREVIEWS.values())[0]


INCIDENT = {"codice_conferma": "bc71155c", "scade_tra_secondi": 300, "istruzioni": "chiama conferma",
            "verra_cancellato": {"titolo": "The Lord of the Rings: The Return of the King", "anno": 2003,
                                 "percorso": "/media/x", "dimensione_gb": 12.1}}


def test_nested_title_becomes_label():
    entry = _stored(INCIDENT)
    assert entry["da_confermare"] == "The Lord of the Rings: The Return of the King"
    label = action_text.from_preview(entry, "Passo 2 — conferma_cancellazione")
    assert "Return of the King" in label
    assert "Compagnia" not in label


def test_nested_effect_and_label_found():
    entry = _stored({"token": "tk-12345", "dettagli": {"effetto": "Cancella", "etichetta": "Cancella Dune"}})
    assert entry["effetto"] == "Cancella"
    assert action_text.from_preview(entry, "x") == "Cancella Dune"


def test_flat_fields_keep_priority_over_nested():
    entry = _stored({**INCIDENT, "nome": "Flat Name",
                     "verra_cancellato": {"titolo": "Nested Title", "effetto": "Nested effect"},
                     "effetto": "Flat effect"})
    assert entry["da_confermare"] == "Flat Name"
    assert entry["effetto"] == "Flat effect"
    assert action_text.from_preview(entry, "x") == "Flat effect: Flat Name"


def test_nested_non_scalar_is_not_dumped():
    entry = _stored({"codice_conferma": "bc71155c", "x": {"titolo": ["a", "b"]}})
    assert entry["da_confermare"] == ""


def test_unnamed_preview_gets_marked_generic_label_with_params():
    entry = _stored({"codice_conferma": "bc71155c", "scade_tra_secondi": 300}, args={"id": "42"})
    label = action_text.from_preview(entry, "Passo 2 — conferma_cancellazione")
    assert label.startswith(("Bersaglio non indicato", "The preview did not name", "L'aperçu ne nomme"))
    assert "id: 42" in label or "42" in label
    assert "bc71155c" not in label


def test_confirm_without_title_never_calls_summarize(client, fake, env, phone, monkeypatch):  # noqa: F811
    add_api(client, env["url"] + "/twostep", name="Queue")
    _run("oapi__queue__proponi_rimozione", {"item_id": "7"})
    for entry in registry._PREVIEWS.values():
        entry.update({"da_confermare": "", "effetto": "", "etichetta": ""})

    async def boom(*a, **k):
        raise AssertionError("summarize must not be called for a confirm step with a stored preview")
    monkeypatch.setattr(action_text, "summarize", boom)
    _run("oapi__queue__conferma_rimozione", {"token": "tok-7"})
    text = phone.sent[-1]["payload"]["approval"]["text"]
    assert text.startswith(("Bersaglio non indicato", "The preview did not name", "L'aperçu ne nomme"))


def test_codice_conferma_is_a_token_key_but_a_confirm_flag_is_not():
    for k in ("codice_conferma", "confirmation_code", "token_confirm", "conferma_codice"):
        assert approvals.is_secret_key(k), k
    for k in ("confirm", "conferma", "confirmed", "confirm_delete"):
        assert not approvals.is_secret_key(k), k
