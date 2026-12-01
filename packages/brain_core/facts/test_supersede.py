# SPDX-License-Identifier: AGPL-3.0-only
"""I quattro casi che la regola deve distinguere.

Il primo è il guasto che ha motivato la regola (qui con date inventate): una
data di nascita con giorno e mese invertiti aveva soppiantato molte memorie
corrette, e il brain
rispondeva con la data sbagliata. Gli altri tre sono ciò che la correzione non
deve rompere — sono la ragione per cui la regola non è semplicemente «vince chi
ha più voti».
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from brain_core.facts import e_datato_dal_fatto, vincitore


def _ordina(rows):
    """Come le passa il chiamante: (valid_from, created_at) crescente."""
    return sorted(rows, key=lambda r: ((r[2] or ""), (r[3] or "")))


def test_data_di_nascita_vince_il_consenso_non_la_trasposizione():
    """Molti documenti dicono 02/01/2000, uno dice 01/02/2000.

    Con la regola della recenza vinceva l'errore, perché 2000-02-01 è
    maggiore di 2000-01-02. È il guasto che ha prodotto questa regola.
    """
    rows = [(f"id{i}", "Nato il 02/01/2000", "2000-01-02", "2026-07-27")
            for i in range(14)]
    rows.append(("idX", "Nato il 01/02/2000", "2000-02-01", "2026-07-27"))
    keep, regola = vincitore(_ordina(rows))
    assert "02/01/2000" in keep[1]
    assert regola.startswith("consenso")


def test_busta_paga_resta_sulla_recenza():
    """valid_from qui è la data del documento: il più recente ha ragione,
    anche se è in minoranza numerica."""
    rows = [("s1", "38.000 (luglio)", "2026-07-25", "2026-07-25"),
            ("s2", "37.000 (giugno)", "2026-06-25", "2026-06-25"),
            ("s3", "37.000 (giugno, secondo documento)", "2026-06-25", "2026-06-26")]
    keep, regola = vincitore(_ordina(rows))
    assert "luglio" in keep[1]
    assert regola == "recenza"
    assert not e_datato_dal_fatto(_ordina(rows))


def test_fatti_che_cambiano_con_valid_from_lontano():
    """Due datori di lavoro con date d'inizio diverse: valori distinti, nessun
    gruppo, quindi vince comunque il più recente. È il caso che una regola
    ingenua a maggioranza avrebbe rotto."""
    rows = [("e1", "IBM dal 2009", "2009-10-01", "2026-07-27"),
            ("e2", "CDI attuale dal 2024", "2024-03-01", "2026-07-27")]
    keep, _ = vincitore(_ordina(rows))
    assert "2024" in keep[1]


def test_parita_ricade_sulla_recenza():
    """Due contro due non è consenso: senza un segnale netto non si inventa
    una preferenza."""
    rows = [("p1", "valore A", "1990-01-01", "2026-01-01"),
            ("p2", "valore A", "1990-01-01", "2026-01-02"),
            ("p3", "valore B", "1990-02-01", "2026-01-01"),
            ("p4", "valore B", "1990-02-01", "2026-01-02")]
    keep, regola = vincitore(_ordina(rows))
    assert "valore B" in keep[1]
    assert "nessun consenso" in regola


def test_dentro_il_gruppo_vincente_tiene_la_piu_recente():
    """Stesso valore, testi di lunghezza diversa: si tiene l'ultima ingerita,
    che è in genere la più completa."""
    rows = [("a", "Nato il 02/01/1990", "1990-01-02", "2026-07-01"),
            ("b", "Nato il 02/01/1990, in una città di provincia", "1990-01-02", "2026-07-27"),
            ("c", "Nato il 01/02/1990", "1990-02-01", "2026-07-27")]
    keep, _ = vincitore(_ordina(rows))
    assert keep[0] == "b"


def test_senza_date_non_si_decide_per_consenso():
    """Se le date mancano non c'è modo di dire che classe di fatto sia:
    si resta sulla regola di sempre invece di indovinare."""
    rows = [("a", "valore", "", ""), ("b", "altro valore", "", "")]
    assert not e_datato_dal_fatto(rows)
    _, regola = vincitore(_ordina(rows))
    assert regola == "recenza"
