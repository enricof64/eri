"""§395: the LLM approval sentence must be grounded in the arguments / tool text."""
import asyncio
from types import SimpleNamespace

import pytest

from assist import llm
from assist.mcp_client import action_text
from assist.mcp_client.texts import t

CTX = SimpleNamespace(messages=[
    {"role": "user", "content": "delete the film The Return of the King"},
    {"role": "assistant", "content": "ok, The Lord of the Rings: The Return of the King"}],
    user_text="")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    action_text.reset()
    monkeypatch.setenv("APPROVAL_TEXT_TIMEOUT_S", "5")
    yield
    action_text.reset()


def _model(monkeypatch, sentence):
    calls = []

    async def chat(*a, **k):
        calls.append(1)
        return {"message": {"content": sentence}}
    monkeypatch.setattr(llm, "chat", chat)
    return calls


def _run(*a, **k):
    return asyncio.run(action_text.summarize(CTX, *a, **k))


def test_incident_rejected_and_marked(monkeypatch):
    calls = _model(monkeypatch, "Cancella The Lord of the Rings: The Return of the King dalla libreria")
    out = _run("Conferma cancellazione", "", {"codice_conferma": "bc71155c"}, name="conferma_x", risk="write")
    assert "Lord of the Rings" not in out and "Return of the King" not in out
    assert out.startswith(t("approval_unnamed", label="")[:20])
    assert "bc71155c" not in out
    assert not calls            # destructive: model not even asked


def test_ungrounded_discarded_harmless(monkeypatch):
    calls = _model(monkeypatch, "Adds The Return of the King to favourites")
    out = _run("Aggiorna preferiti", "Updates favourites", {"film_id": 5}, name="set_fav")
    assert calls and "Return of the King" not in out
    assert out.startswith(t("approval_unnamed", label="")[:20])   # opaque ids


def test_grounded_kept_no_marker(monkeypatch):
    _model(monkeypatch, "Renames «Weekend Plans» list")
    out = _run("Rename list", "Renames a list", {"name": "Weekend Plans"}, name="rename_list")
    assert out == "Renames «Weekend Plans» list"


def test_destructive_name_never_calls_model(monkeypatch):
    calls = _model(monkeypatch, "Deletes «Anything»")
    out = _run("Remove item", "Removes it", {"title": "Natale in India"}, name="radarr_delete")
    assert not calls
    assert "Natale in India" in out and "Anything" not in out


def test_read_risk_not_destructive(monkeypatch):
    assert not action_text.is_destructive("delete_x", "Delete", "", "read")
    assert action_text.is_destructive("x", "Invia mail", "", "write")


def test_opaque_only_marker():
    assert action_text.opaque_only({"film_id": 5, "ref": "a1b2c3d4e5"})
    assert not action_text.opaque_only({"film_id": 5, "title": "Natale"})
    assert not action_text.opaque_only({})


def test_secrets_scrubbed(monkeypatch):
    _model(monkeypatch, "Does it with hunter2secret")
    out = _run("Delete thing", "", {"token": "hunter2secret", "name": "Foo"}, name="delete_thing")
    assert "hunter2secret" not in out


def test_named_things():
    n = action_text.named_things("Removes «Foo Bar» and Mario Rossi mario@x.org id 12345 a.pdf")
    assert {"foo bar", "mario rossi", "mario@x.org", "12345", "a.pdf"} <= set(n)
