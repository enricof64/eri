# SPDX-License-Identifier: AGPL-3.0-only
"""Analyte recognition, unit conversion, ranges and flags."""
import pytest

from health_agent import labs


@pytest.mark.parametrize("nome,key", [
    ("Emoglobina", "emoglobina"), ("Hémoglobine", "emoglobina"), ("HGB", "emoglobina"),
    ("Glycémie à jeun", "glicemia"), ("Glicemia a digiuno", "glicemia"),
    ("Colesterolo HDL (metodo diretto)", "hdl"), ("Cholestérol LDL", "ldl"),
    ("GOT", "ast"), ("ASAT", "ast"), ("ALAT", "alt"), ("Gamma GT", "ggt"),
    ("25-OH Vitamina D", "vitamina_d"), ("Vitamine D", "vitamina_d"), ("PCR", "pcr"), ("CRP", "pcr"),
    ("Ferritine", "ferritina"), ("TSH", "tsh"), ("Leucociti", "globuli_bianchi"), ("HbA1c", "hba1c")])
def test_names(nome, key):
    a = labs.trova(nome)
    assert a is not None and a.key == key


def test_unknown_and_lookalikes_are_not_guessed():
    assert labs.trova("Bilirubina indiretta") is None          # never the total
    assert labs.trova("qualcosa di nuovo") is None


@pytest.mark.parametrize("nome,v,u,expect", [
    ("Glicemia", 5.2, "mmol/L", 93.7), ("Glycémie", 0.95, "g/L", 95.0), ("Colesterolo totale", 5.0, "mmol/l", 193.4),
    ("Trigliceridi", 1.0, "mmol/L", 88.6), ("Creatinina", 88.42, "µmol/L", 1.0), ("Vitamina D", 75, "nmol/L", 30.0),
    ("Emoglobina", 145, "g/L", 14.5), ("Leucociti", 6500, "/mm3", 6.5), ("Leucociti", 6.5, "10³/µL", 6.5),
    ("HbA1c", 48, "mmol/mol", 6.54), ("PCR", 0.3, "mg/dL", 3.0), ("TSH", 2.0, "µUI/mL", 2.0),
    ("Vitamina B12", 300, "pmol/L", 406.5), ("Testosterone", 20, "nmol/L", 576.8)])
def test_conversions(nome, v, u, expect):
    r = labs.normalizza({"nome": nome, "valore": v, "unita": u}, "2026-10-01", "")
    assert r["valore_std"] == pytest.approx(expect, rel=0.01), r


def test_lab_range_wins_and_is_converted():
    r = labs.normalizza({"nome": "Glicemia", "valore": "6,4", "unita": "mmol/L", "rif_testo": "3,9 - 5,5"},
                        "2026-10-01", "")
    assert r["flag"] == "H" and not r.get("rif_indicativo")
    assert r["rif_max_std"] == pytest.approx(99.1, rel=0.01)


def test_indicative_range_by_sex_and_union():
    m = labs.normalizza({"nome": "Emoglobina", "valore": 12.8, "unita": "g/dL"}, "d", "", "M")
    f = labs.normalizza({"nome": "Emoglobina", "valore": 12.8, "unita": "g/dL"}, "d", "", "F")
    u = labs.normalizza({"nome": "Emoglobina", "valore": 12.8, "unita": "g/dL"}, "d", "", "")
    assert m["flag"] == "L" and f["flag"] == "" and u["flag"] == "" and u["rif_indicativo"]


def test_qualifiers_text_and_thousands():
    assert labs.parse_valore("< 0,5") == (0.5, "<", "")
    assert labs.parse_valore("negativo") == (None, "", "negativo")
    assert labs.parse_valore("1.234,5")[0] == 1234.5
    r = labs.normalizza({"nome": "PCR", "valore": "<5", "unita": "mg/L", "rif_max": 5}, "d", "")
    assert r["flag"] == ""


def test_unknown_unit_is_kept_and_said():
    r = labs.normalizza({"nome": "Ferritina", "valore": 50, "unita": "furlong"}, "d", "")
    assert r["valore_std"] == 50 and "non convertibile" in r["conversione"]


def test_trend():
    s = [{"data": "2026-01-01", "valore_std": 100.0}, {"data": "2026-06-01", "valore_std": 80.0}]
    assert labs.trend(s).startswith("↘ -20%")
