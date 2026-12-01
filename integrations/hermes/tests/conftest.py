# SPDX-License-Identifier: AGPL-3.0-only
"""Fixture condivise. I test unitari non fanno rete: il client e' sempre finto."""
import importlib.util
import sys
from pathlib import Path

# Il pacchetto si prende DAL REPOSITORY, non dalla directory viva del container.
# Prima qui c'era il percorso assoluto della copia installata sul server:
# fuori da questa macchina non esiste (in CI la raccolta fallisce), e su questa
# macchina i test verificavano la copia deployata invece di quella versionata —
# cioe' un file diverso da quello che si sta per pubblicare, senza dirlo. E' la
# stessa forma di guasto gia' corretta in tests/test_brain_auth.py: un controllo
# che smette di controllare restando verde.
# L'allineamento fra le due copie e' un problema separato, e lo sorveglia
# integrations/hermes/sync.sh.
_PKG = Path(__file__).resolve().parent.parent / "second-brain"
if "second_brain" not in sys.modules:
    spec = importlib.util.spec_from_file_location(
        "second_brain", _PKG / "__init__.py",
        submodule_search_locations=[str(_PKG)],
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["second_brain"] = mod
    spec.loader.exec_module(mod)

import pytest


class FakeClient:
    """Sostituto di BrainClient che registra le chiamate invece di farle."""

    def __init__(self, memories=None, ask_result=None, fail=False, location=None):
        self._memories = memories or []
        self._location = location
        self.location_asked = []
        self._ask_result = ask_result if ask_result is not None else []
        self._fail = fail
        self.added = []
        self.sessions = []

    def list_memories(self, user_id, category=None, limit=50):
        if self._fail:
            raise RuntimeError("brain unreachable")
        return [m for m in self._memories
                if m.get("user_id") == user_id
                and (category is None or m.get("category") == category)]

    def add_memory(self, text, user_id, category=None, fact_key=None, tags=None):
        if self._fail:
            raise RuntimeError("brain unreachable")
        rec = {"text": text, "user_id": user_id, "category": category,
               "fact_key": fact_key, "tags": tags}
        self.added.append(rec)
        return rec

    def ask(self, query, user_id):
        if self._fail:
            raise RuntimeError("brain unreachable")
        return self._ask_result

    def current_location(self, user_id, timeout=2.0):
        self.location_asked.append(user_id)
        if self._fail:
            return None
        return self._location

    def save_session(self, session_id, summary, user_id, session_type="hermes_chat"):
        if self._fail:
            raise RuntimeError("brain unreachable")
        rec = {"session_id": session_id, "summary": summary,
               "user_id": user_id, "type": session_type}
        self.sessions.append(rec)
        return rec


@pytest.fixture
def fake_client():
    return FakeClient()
