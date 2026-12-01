# SPDX-License-Identifier: AGPL-3.0-only
from second_brain.context import build_prompt_block, format_location, format_recall


def test_blocco_vuoto_se_non_c_e_nulla():
    assert build_prompt_block([], []) == ""


def test_blocco_contiene_soul_e_persona_etichettati():
    soul = [{"text": "la visione passa da mmproj su CPU"}]
    persona = [{"text": "l'utente vive a Springfield"}]
    out = build_prompt_block(soul, persona)
    assert "mmproj su CPU" in out
    assert "l'utente vive a Springfield" in out
    assert out.index("mmproj") < out.index("Springfield")  # il soul viene prima


def test_blocco_rispetta_il_budget():
    soul = [{"text": "s" * 5000}]
    out = build_prompt_block(soul, [], budget=200)
    assert len(out) <= 200


def test_recall_vuoto_resta_vuoto():
    assert format_recall([], budget=100) == ""
    assert format_recall([{"layer": "memory", "text": "   "}], budget=100) == ""


def test_recall_etichetta_il_layer_di_provenienza():
    hits = [{"layer": "memory", "text": "abita a Springfield"},
            {"layer": "document", "text": "contratto di affitto"}]
    out = format_recall(hits, budget=500)
    assert "memory" in out and "abita a Springfield" in out
    assert "document" in out and "contratto di affitto" in out


def test_recall_troncato_segnala_il_troncamento():
    hits = [{"layer": "memory", "text": "x" * 500}]
    out = format_recall(hits, budget=100)
    assert len(out) <= 100
    assert out.endswith("…")


def test_recall_ignora_hit_senza_testo():
    hits = [{"layer": "memory"}, {"layer": "document", "text": "buono"}]
    out = format_recall(hits, budget=500)
    assert "buono" in out
    assert out.count("- ") == 1


def test_campi_alternativi_del_brain_sono_accettati():
    out = build_prompt_block([{"memory": "dal campo memory"}], [])
    assert "dal campo memory" in out


# -- il brain scrive record di AUDIT come se fossero memorie ------------------
# 75 trail di supersessione solo su alice: finivano nel prompt cogli ID interni.

def test_i_trail_di_supersessione_sono_esclusi():
    items = [{"text": "[2026-07-26] Full-consolidation supersession trail:\n- \"x\" [abc] -> y"},
             {"text": "l'utente vive a Springfield"}]
    out = build_prompt_block([], items, budget=500)
    assert "Springfield" in out
    assert "supersession" not in out.lower()
    assert "[abc]" not in out


def test_esclusi_anche_per_tag():
    items = [{"text": "qualcosa", "metadata": {"tags": ["supersession"]}},
             {"text": "un fatto vero"}]
    out = build_prompt_block([], items, budget=500)
    assert "un fatto vero" in out
    assert "qualcosa" not in out


def test_un_blocco_di_solo_rumore_resta_vuoto():
    items = [{"text": "Supersession trail: roba"}]
    assert build_prompt_block([], items, budget=500) == ""


# -- posizione ---------------------------------------------------------------

def test_posizione_al_passato_con_eta():
    out = format_location({"place": "Springfield", "age_seconds": 7200}, "alice")
    assert "alice was at Springfield 2 hours ago" in out
    assert "NOT the current location" in out


def test_posizione_oltre_24_ore_non_si_scrive():
    assert format_location({"place": "Springfield", "age_seconds": 90000}) == ""


def test_posizione_senza_nome_usa_le_coordinate():
    out = format_location({"lat": 1.5, "lon": 2.25, "age_seconds": 30})
    assert "1.5000, 2.2500" in out and "moments ago" in out
