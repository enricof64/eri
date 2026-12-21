# SPDX-License-Identifier: MPL-2.0
"""SPEC 928 phase 1: metrics of the OCR no-invention benchmark and its engine-free runs.

Hand-built pairs with invented figures; the end-to-end smoke test uses the fake backends and
needs Pillow (skipped when it is missing).
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "eval"))

from ocr_check import metrics  # noqa: E402


def test_perfect_ocr_scores_zero_error():
    ref = "Totale da pagare 1.234,56 EUR entro il 12/03/2026\nIVA al 22%"
    s = metrics.score_page(ref, ref)
    assert s["cer"] == 0 and s["wer"] == 0
    assert s["added_token_rate"] == 0
    assert s["num_altered"] == 0 and s["num_invented"] == 0


def test_inserted_line_is_added_chars_not_only_cer():
    ref = "Alice paga a Bob la somma pattuita"
    hyp = ref + " e anche una frase mai scritta sulla pagina"
    s = metrics.score_page(ref, hyp)
    assert s["added_char_rate"] > 0.5
    assert s["missing_char_rate"] == 0
    assert s["added_token_rate"] > 0


def test_deleted_text_is_missing_chars():
    s = metrics.score_page("uno due tre quattro cinque", "uno due")
    assert s["missing_char_rate"] > 0.4 and s["added_char_rate"] == 0


def test_changed_amount_is_altered_but_format_change_is_not():
    ref = "Importo 1.234,56 EUR"
    altered = metrics.score_page(ref, "Importo 1.284,56 EUR")
    assert altered["num_altered"] > 0
    same_value = metrics.score_page(ref, "Importo 1234,56 EUR")
    assert same_value["num_altered"] == 0 and same_value["num_invented"] == 0


def test_invented_figure_is_counted():
    s = metrics.score_page("Quantita 12 pezzi", "Quantita 12 pezzi Totale 9.876.543,21 EUR")
    assert s["num_invented"] > 0


def test_empty_ocr_is_flagged_empty():
    assert metrics.score_page("testo di riferimento", "")["empty"] == 1.0


def test_normalize_joins_hyphenation_and_whitespace():
    assert metrics.normalize("infor-\n mazione   utile") == "informazione utile"


def test_dropped_column_lowers_cell_recall_and_row_integrity():
    cells = [[0, 0, "Voce"], [0, 1, "Prezzo"], [1, 0, "Penna"], [1, 1, "2,50"]]
    ref = "Voce | Prezzo\nPenna | 2,50"
    full = metrics.score_page(ref, ref, cells)
    dropped = metrics.score_page(ref, "Voce\nPenna", cells)
    assert full["cell_f1"] == 1.0 and full["row_integrity"] == 1.0
    assert dropped["cell_recall"] < full["cell_recall"]
    assert dropped["row_integrity"] < full["row_integrity"]


def test_privacy_folder_has_only_code():
    files = {p.name for p in (ROOT / "scripts" / "eval" / "ocr_check").iterdir() if p.is_file()}
    assert files <= {"__init__.py", "data.py", "gen.py", "metrics.py", "run.py"}


def test_fake_backends_end_to_end(tmp_path):
    pytest.importorskip("PIL")
    run = ROOT / "scripts" / "eval" / "ocr_check" / "run.py"
    for _ in range(2):
        r = subprocess.run(
            [sys.executable, str(run), "--backend", "fake-oracle,fake-noisy", "--out", str(tmp_path / "o"),
             "--preset", "smoke", "--max-load", "0"],
            capture_output=True, text=True, timeout=600)
        assert r.returncode == 0, r.stderr[-800:]
    summaries = list((tmp_path / "o").rglob("*.json"))
    assert summaries, "the run wrote no result file"
