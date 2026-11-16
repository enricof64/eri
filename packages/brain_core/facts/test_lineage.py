"""Regole pure della guardia sul lignaggio (dati inventati)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from brain_core.facts import lineage as L


def test_la_classe_ignora_il_prefisso_di_area():
    assert L.key_class("Contact_Home_Address") == "home_address"
    assert L.key_class("identity_date_of_birth") == "date_of_birth"
    assert L.key_class("pet_name") == "pet_name"


def test_default_legacy_e_modalita_lineage_da_env(monkeypatch):
    monkeypatch.delenv("FACT_KEY_SUPERSEDE_MODE", raising=False)
    assert L.mode() == L.MODE_LEGACY
    monkeypatch.setenv("FACT_KEY_SUPERSEDE_MODE", "lineage")
    assert L.mode() == L.MODE_LINEAGE
    monkeypatch.setenv("FACT_KEY_SUPERSEDE_MODE", "boh")
    assert L.mode() == L.MODE_LEGACY


def test_documento_sconosciuto_non_e_mai_lo_stesso_documento():
    assert L.lineage_of("paperless", None) is None
    assert not L.same_lineage(None, None)
    assert L.same_lineage(L.lineage_of("p", "1"), L.lineage_of("p", "1"))


def test_la_firma_delle_cifre_ignora_le_parole():
    assert L.digit_signature("Rata 100 al mese") == L.digit_signature("Mensile: 100")
    assert L.digit_signature("nessun numero") == ""
