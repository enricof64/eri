# SPDX-License-Identifier: MPL-2.0
"""assistant_name: the one validator of the assistant's name. Invented names only."""
import unicodedata

import pytest

from brain_core import assistant_name as an
from brain_core.assistant_name import MAX_LEN, RESERVED, check_assistant_name, clean_assistant_name


@pytest.mark.parametrize("raw,want", [
    ("Nova", "Nova"),
    ("  Luna  ", "Luna"),
    ("Mary  Ann", "Mary Ann"),
    ("Jean-Luc", "Jean-Luc"),
    ("D'Artagnan", "D'Artagnan"),
    ("D’Artagnan", "D’Artagnan"),
    ("Zoë", "Zoë"),
    ("Åsa", "Åsa"),
    ("Łukasz", "Łukasz"),
    ("Ωmega", "Ωmega"),
    ("Миро", "Миро"),
    ("星河", "星河"),
    ("سديم", "سديم"),
    ("R2 D2", "R2 D2"),
    ("Nova7", "Nova7"),
    ("a", "a"),
])
def test_accepts_real_names(raw, want):
    assert clean_assistant_name(raw) == want


def test_nfc_is_applied():
    decomposed = "Zoë"
    assert decomposed != "Zoë"
    out = clean_assistant_name(decomposed)
    assert out == "Zoë" and unicodedata.is_normalized("NFC", out)
    # the length is counted after NFC: 24 composed letters pass even if they are 48 code points decomposed
    assert clean_assistant_name(unicodedata.normalize("NFD", "é" * MAX_LEN)) == "é" * MAX_LEN


@pytest.mark.parametrize("raw", [
    "Nova\u202e", "\u202eNova", "No\u202ava", "\u2066Nova\u2069", "\u200eNova", "\u200fNova",          # bidi controls
    "No\u200bva", "No\u200dva", "No\u2060va", "\ufeffNova", "No\u00advaa", "\U000e0041Nova",             # format / tag
])
def test_rejects_bidi_and_format_characters(raw):
    assert check_assistant_name(raw) == (None, an.INVALID_CHARS)


@pytest.mark.parametrize("raw", ["No\nva", "Nova\r", "No\tva", "\x00Nova", "No\x1bva", "Nova\x7f", "No\u0085va",
                                 "No\u2028va", "No\u2029va"])
def test_rejects_controls_and_line_breaks(raw):
    assert check_assistant_name(raw) == (None, an.INVALID_CHARS)


@pytest.mark.parametrize("raw", ["No va", "No　va", "No va"])
def test_only_the_plain_space_is_a_space(raw):
    assert clean_assistant_name(raw) is None


@pytest.mark.parametrize("raw", [
    "<b>Nova</b>", "Nova<", "Nova>", "{name}", "Nova{", "}", "{{7*7}}", "${HOME}", "$Nova", "%s", "%(name)s", "Nova%",
    "[Nova]", "Nova]", "[[x]]", "`Nova`", "Nova\\", "\\n", "Nova|x", "Nova;", "Nova:", "Nova/x", "Nova=x", "Nova&x",
    "#Nova", "@Nova", "Nova!", "Nova?", "Nova.", "Nova,", "Nova*", "Nova_x", "Nova+x", "~Nova", "^Nova",
])
def test_rejects_markup_braces_and_template_punctuation(raw):
    assert clean_assistant_name(raw) is None


@pytest.mark.parametrize("raw", ['"Nova"', "Nova\"", "“Nova”", "„Nova", "«Nova»", "‘Nova",
                                 "‹Nova›", "「Nova」"])
def test_rejects_quotes(raw):
    assert clean_assistant_name(raw) is None


def test_apostrophes_and_hyphens_are_only_the_two_plain_kinds():
    assert clean_assistant_name("L'Aube") == "L'Aube"
    assert clean_assistant_name("L’Aube") == "L’Aube"
    for bad in ("L′Aube", "L`Aube", "L´Aube", "Jean–Luc", "Jean—Luc", "Jean‐Luc",
                "Jean−Luc"):
        assert clean_assistant_name(bad) is None, bad


def test_needs_a_letter():
    for raw in ("123", "-", "'", "- -", "7 7", "́", "'-'"):
        assert clean_assistant_name(raw) is None, raw
    assert check_assistant_name("123") == (None, an.NO_LETTER)
    assert check_assistant_name("  ") == (None, an.EMPTY)
    assert check_assistant_name("") == (None, an.EMPTY)


def test_length_limit_is_24_and_is_not_truncated():
    assert MAX_LEN == 24
    assert clean_assistant_name("a" * 24) == "a" * 24
    assert check_assistant_name("a" * 25) == (None, an.TOO_LONG)
    # spaces around and inside are normalised BEFORE the count
    assert clean_assistant_name("  " + "a" * 24 + "   ") == "a" * 24
    assert clean_assistant_name("a" + " " * 30 + "b") == "a b"


def test_invisible_letters_and_marks_are_refused():
    for raw in ("No\u3164va", "No\u115fva", "No\u1160va", "No\uffa0va", "No\ufe0fva", "No\u034fva", "No\u180bva"):
        assert clean_assistant_name(raw) is None, repr(raw)


def test_combining_marks_are_allowed():
    assert clean_assistant_name("Nová") == "Nová"


@pytest.mark.parametrize("raw", ["system", "SYSTEM", "System", "admin", "Administrator", "root", "NULL", "none", "None",
                                 "assistant", "Assistant", "ad-min", "sys tem", "\u00c1dmin", "ROOT ", " user", "r'oot"])
def test_reserved_names_are_refused(raw):
    assert check_assistant_name(raw) == (None, an.RESERVED_NAME)


def test_reserved_list_is_small_lowercase_and_in_one_place():
    assert {"system", "admin", "administrator", "root", "null", "none", "assistant"} <= RESERVED
    assert all(w == w.lower() and w.isalnum() for w in RESERVED)
    assert len(RESERVED) <= 20
    # "ERI" is the default name: it must stay acceptable
    assert clean_assistant_name("ERI") == "ERI"


def test_a_name_that_merely_contains_a_reserved_word_is_fine():
    assert clean_assistant_name("Rootsy") == "Rootsy"
    assert clean_assistant_name("Admiral") == "Admiral"


@pytest.mark.parametrize("raw", [None, 7, 3.5, b"Nova", ["Nova"], {"n": "Nova"}, True])
def test_non_strings_never_raise(raw):
    assert clean_assistant_name(raw) is None
    assert check_assistant_name(raw)[1] in (an.INVALID_TYPE,)


def test_is_idempotent_and_returns_a_str():
    for raw in ("Nova", " Mary  Ann ", "Zoë", "Jean-Luc"):
        once = clean_assistant_name(raw)
        assert isinstance(once, str) and clean_assistant_name(once) == once


def test_every_code_is_listed():
    seen = {check_assistant_name(x)[1] for x in ("", "a" * 99, "<", "123", "root", 5, "Nova")}
    assert seen == set(an.CODES) | {""}
