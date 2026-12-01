# SPDX-License-Identifier: AGPL-3.0-only
"""Triage: red flags are deterministic and come first."""
import pytest

from health_agent import triage


@pytest.mark.parametrize("text", [
    "dolore al petto da mezz'ora", "mia moglie ha la bocca storta e parla male",
    "non riesco a respirare, labbra blu", "lingua gonfia dopo aver mangiato arachidi, faccio fatica a respirare",
    "mal di testa improvviso, il peggiore della mia vita", "febbre alta e collo rigido",
    "ho vomito con sangue", "penso al suicidio", "ho preso troppe pastiglie"])
def test_emergencies(text):
    e = triage.valuta(text)
    assert e.flags and e.flags[0][0] == "emergenza", (text, e.flags)


def test_numbers_by_country():
    e = triage.valuta("dolore al petto")
    assert "15 (SAMU)" in triage.formatta(e, "FR")
    assert "112 (o 118" in triage.formatta(e, "IT")
    t = triage.formatta(triage.valuta("voglio farla finita, penso al suicidio"), "FR")
    assert "3114" in t


def test_fever_rules():
    assert any(lv == "medico_oggi" for lv, _ in triage.valuta("febbre", febbre=38.5, giorni=4).flags)
    assert any(lv == "medico_oggi" for lv, _ in triage.valuta("febbre", febbre=40.1).flags)
    assert any(lv == "ps" for lv, _ in triage.valuta("febbre", febbre=38.2, eta=0).flags)
    assert any(lv == "ps" for lv, _ in triage.valuta("febbre", febbre=38.5,
                                                         condizioni="in chemioterapia").flags)
    assert any(lv == "medico_oggi" for lv, _ in triage.valuta("brividi", febbre=38.3, gravidanza=True).flags)


def test_benign_cold_has_no_flags_but_advice():
    e = triage.valuta("raffreddore e un po' di tosse", giorni=2)
    assert e.flags == [] and "respiro" in e.aree
    t = triage.formatta(e)
    assert "Nessun segnale d'allarme" in t and "NON una diagnosi" in t


def test_cauda_equina_and_appendicitis():
    assert triage.valuta("mal di pancia fortissimo in basso a destra").flags[0][0] == "ps"
    e = triage.valuta("mal di schiena")
    assert "cauda equina" in triage.formatta(e)


def test_two_days_of_fever_is_not_a_flag_by_itself():
    assert triage.valuta("ho la febbre da 2 giorni e mal di gola").flags == []
