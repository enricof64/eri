# SPDX-License-Identifier: AGPL-3.0-only
"""Il piano dello script di migrazione scripts/relabel-ownership.py.

Solo le parti pure: chi va dove, quando si cancella invece di rietichettare,
e che le istruzioni SQL tocchino SOLO la sorgente, il documento e il vecchio
proprietario indicati. Niente database, niente docker.
"""
import importlib.util
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "relabel-ownership.py")


@pytest.fixture(scope="module")
def rl():
    spec = importlib.util.spec_from_file_location("relabel_ownership", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_calendario_family_va_al_proprietario(rl):
    rows = [("calendar-a", "family"), ("calendar-b", "family"), ("calendar-c", "bob")]
    relabel, delete = rl.plan_moves(rows, rl.calendar_target("family", "alice"))
    assert relabel == [("calendar-a", "family", "alice"), ("calendar-b", "family", "alice")]
    assert delete == []


def test_doppione_si_cancella_invece_di_rietichettare(rl):
    rows = [("calendar-a", "family"), ("calendar-a", "alice")]
    relabel, delete = rl.plan_moves(rows, rl.calendar_target("family", "alice"))
    assert relabel == []
    assert delete == [("calendar-a", "family", "alice")]


def test_siyuan_segue_la_mappa_e_i_non_mappati_vanno_al_proprietario(rl):
    boxes = {"d1": "nb-casa", "d2": "nb-projects", "d3": "nb-helper", "d4": "nb-nuovo"}
    mapping = {"nb-casa": "family", "nb-projects": "alice", "nb-helper": "helper"}
    rows = [("siyuan:d1", "family"), ("siyuan:d2", "family"), ("siyuan:d3", "helper"),
            ("siyuan:d4", "family"), ("siyuan:sparito", "family")]
    relabel, delete = rl.plan_moves(rows, rl.siyuan_target(boxes, mapping, "alice"))
    assert relabel == [("siyuan:d2", "family", "alice"), ("siyuan:d4", "family", "alice")]
    assert delete == []


def test_le_istruzioni_toccano_solo_sorgente_documento_e_vecchio_proprietario(rl):
    st = rl.statements("siyuan", [("siyuan:d'2", "family", "alice")], [], "purge")
    joined = "\n".join(st)
    assert "payload->>'source' = 'siyuan'" in joined
    assert "payload->>'doc_id' = 'siyuan:d''2'" in joined      # apice scappato
    assert "payload->>'user_id' = 'family'" in joined
    assert "DELETE FROM mem0_memories" in joined
    assert "payload->>'distilled' = 'true'" in joined
    assert "UPDATE distill_candidates SET status='superseded'" in joined
    assert "DELETE FROM jarvis_rag" not in joined


def test_distillati_spostati_se_richiesto(rl):
    st = rl.statements("calendar", [], [("calendar-a", "family", "alice")], "relabel")
    joined = "\n".join(st)
    assert "DELETE FROM jarvis_rag" in joined
    assert "UPDATE mem0_memories SET payload = jsonb_set" in joined
    assert "DELETE FROM mem0_memories" not in joined


def test_dry_run_e_il_default(rl, monkeypatch):
    """Senza --commit nessuna istruzione arriva a psql."""
    eseguite = []

    def finto_sql(query):
        eseguite.append(query)
        if "FROM brain_users" in query:
            return "1\n"
        return ""

    monkeypatch.setattr(rl, "sql", finto_sql)
    monkeypatch.setattr(rl, "siyuan_boxes", lambda: ({}, ""))
    monkeypatch.setattr("sys.argv", ["relabel-ownership.py"])
    assert rl.main() == 0
    assert not any(q.startswith("BEGIN") for q in eseguite)
    assert all(q.lstrip().upper().startswith("SELECT") for q in eseguite)
