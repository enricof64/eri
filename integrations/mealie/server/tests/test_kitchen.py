# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from chef_agent import kitchen as k


@pytest.mark.parametrize("text,qty,unit,rest", [
    ("200 g di farina 00", 200, "g", "farina 00"),
    ("200g farina", 200, "g", "farina"),
    ("2 uova", 2, None, "uova"),
    ("1 1/2 tazze di zucchero", 1.5, "cup", "zucchero"),
    ("½ cucchiaino di sale", 0.5, "tsp", "sale"),
    ("1,5 l di brodo", 1.5, "l", "brodo"),
    ("3 cucchiai d'olio", 3, "tbsp", "olio"),
    ("2 cups flour", 2, "cup", "flour"),
    ("1 cuillère à soupe de miel", 1, "tbsp", "miel"),
    ("sale q.b.", None, None, "sale q.b."),
    ("2 limoni", 2, None, "limoni"),
    ("1 litro latte", 1, "l", "latte"),
])
def test_parse_line(text, qty, unit, rest):
    ln = k.parse_line(text)
    assert ln.qty == qty
    assert (ln.unit.key if ln.unit else None) == unit
    assert ln.rest == rest


def test_parse_line_keeps_words_that_start_like_units():
    # "latte" starts with "l", "gamberi" with "g": they are not units.
    assert k.parse_line("200 gamberi").unit is None
    assert k.parse_line("2 lattine di pomodori").unit.key == "can"


def test_range():
    ln = k.parse_line("2-3 spicchi d'aglio")
    assert (ln.qty, ln.qty_max, ln.unit.key, ln.rest) == (2, 3, "clove", "aglio")


@pytest.mark.parametrize("line,factor,out", [
    ("200 g farina", 0.5, "100 g farina"),
    ("320 g riso", 1.5, "480 g riso"),
    ("2 uova", 1.5, "3 uova"),
    ("3 uova", 0.5, "1½ uova"),
    ("1 cucchiaio di olio", 2, "2 cucchiai olio"),
    ("1 cucchiaino di sale", 0.5, "½ cucchiaino sale"),
    ("sale q.b.", 3, "sale q.b."),
    ("2-3 spicchi d'aglio", 2, "4-6 spicchi aglio"),
    ("1 kg patate", 0.25, "0,25 kg patate"),
    ("137 g burro", 1, "135 g burro"),
])
def test_scale_line(line, factor, out):
    assert k.scale_line(line, factor) == out


def test_convert_volume_to_mass_needs_food():
    with pytest.raises(ValueError):
        k.convert(1, "cup", "g")
    assert k.convert(1, "cup", "g", "farina 00").startswith("1 tazza = 125 g")
    assert "densità" in k.convert(1, "tazza", "g", "burro")


def test_convert_same_kind_and_temperatures():
    assert k.convert(2, "tbsp", "ml") == "2 cucchiai = 30 ml"
    assert k.convert(8, "oz", "g") == "8 oz = 225 g"
    assert k.convert(350, "°F", "°C") == "350 °F = 177 °C"
    assert k.convert(180, "C", "F") == "180 °C = 356 °F"
    assert k.convert(200, "°C", "gas") == "200 °C = 6 (gas mark)"


def test_convert_rejects_unknown_and_count_units():
    with pytest.raises(ValueError):
        k.convert(1, "manciata", "g")
    with pytest.raises(ValueError):
        k.convert(2, "spicchio", "g", "aglio")


def test_unit_label_from_mealie_english_names():
    assert k.unit_label("tablespoon", 2) == "cucchiai"
    assert k.unit_label("gram", 200) == "g"
    assert k.unit_label("bushel") == "bushel"
