# SPDX-License-Identifier: MPL-2.0
"""The keyword generator (docs/dev/voice-profile.md): segmentation, length classes, safety. Invented names only."""
from __future__ import annotations

import os
import re

import pytest

from assist.voice import wake_word as ww

LINE = re.compile(r"^▁\S+( \S+)* :\d+\.\d+ #0\.\d+ @[A-Z0-9_]+$")


def test_vocabulary_is_the_packs_and_segments_the_measured_phrases_like_sentencepiece():
    v = ww.vocab()
    assert len(v.score) >= 490 and len(v.source_sha256) == 64
    # the pieces the repo's own measured lines use (SPEC §178.2)
    assert v.encode("HEY ERI") == ["▁HE", "Y", "▁E", "RI"]
    assert v.encode("EHI ERI") == ["▁E", "H", "I", "▁E", "RI"]
    assert " ".join(v.encode("HEY NOVA")) == "▁HE Y ▁NO V A"


_PACK = os.path.join(os.sep, "tmp", "kws-pack", "bpe.model")  # by hand: unpack the KWS pack there, pip install sentencepiece


@pytest.mark.skipif(not os.path.exists(_PACK), reason="needs the pack's bpe.model and sentencepiece")
def test_same_as_sentencepiece_on_many_names():  # pragma: no cover - run by hand against the real pack
    import sentencepiece as spm
    m = spm.SentencePieceProcessor(model_file=_PACK)
    for n in ("NOVA", "LUNA", "AURORA", "MARY ANN", "ZOE", "ORION", "BELLATRIX", "JO"):
        assert ww.vocab().encode(f"HEY {n}") == m.encode(f"HEY {n}", out_type=str)


def test_spoken_reduces_to_ascii_letters_digits_spaces():
    assert ww.spoken("Zoë") == "ZOE"
    assert ww.spoken("Mary-Ann") == "MARY ANN"
    assert ww.spoken("  d'Artagnan ") == "DARTAGNAN"
    assert ww.spoken("<b>x</b>\n;:@#") == "B X B"
    assert ww.spoken("") == "" and ww.spoken(None) == ""


def test_classes_and_values():
    assert ww.length_class(2) == ("short", 3.0, 0.05)
    assert ww.length_class(3) == ("medium", 2.5, 0.10)
    assert ww.length_class(5) == ("long", 2.0, 0.15)


def test_generated_lines_are_well_formed_and_never_a_bare_short_name():
    for name in ("Nova", "Luna", "Aurora", "Mary-Ann", "Bellatrix"):
        g = ww.generate(name)
        assert g["keywords"], name
        for ln in g["keywords"].split("\n"):
            assert LINE.match(ln), ln
            assert len(ln.split(" :")[0].split(" ")) > 2, f"bare short phrase: {ln}"
    g = ww.generate("Luna")
    assert [s["phrase"] for s in g["skipped"]] == ["luna"] and g["skipped"][0]["reason"] == "too_short"
    assert g["label"] == "Hey Luna" and g["class"] == "medium"


def test_long_name_also_gets_the_bare_phrase():
    g = ww.generate("Bellatrix Lestrange")
    assert g["class"] == "long" and [ln["phrase"] for ln in g["lines"]] == ["hey bellatrix lestrange",
                                                                         "ehi bellatrix lestrange",
                                                                         "bellatrix lestrange"]
    assert g["skipped"] == []


def test_no_injection_through_the_name():
    g = ww.generate("Nova\n:x #y @EVIL")
    assert "\n:x" not in g["keywords"] and g["keywords"].count("@") == len(g["keywords"].split("\n"))
    assert set(re.findall(r"@(\S+)", g["keywords"])) == {"NOVA_X_Y_EVIL"}
    for bad in ("???", "R2D2"):  # nothing to say / a digit the letter vocabulary cannot spell
        with pytest.raises(ww.WakeWordError) as e:
            ww.generate(bad)
        assert e.value.code == "wake_word.unspellable"


def test_tuning_and_extra_lines_apply_and_bad_extra_lines_are_dropped():
    g = ww.generate("Nova", ["▁HE Y ▁NO V E", "not a line\n@X", "▁QQQ ZZZ"], {"boost": 4.0, "threshold": 0.2})
    ks = g["keywords"].split("\n")
    assert any(k.startswith("▁HE Y ▁NO V E :4.0 #0.20") for k in ks)
    assert all(":4.0 #0.20" in k for k in ks) and len(ks) == 3
    assert "QQQ" not in g["keywords"]


def test_parse_model_reads_a_sentencepiece_piece_table():
    def v(n):
        out = b""
        while True:
            b = n & 0x7F
            n >>= 7
            out += bytes([b | (0x80 if n else 0)])
            if not n:
                return out
    import struct
    def piece(p, sc, t=None):
        body = b"\x0a" + v(len(p.encode())) + p.encode() + b"\x15" + struct.pack("<f", sc)
        if t is not None:
            body += b"\x18" + v(t)
        return b"\x0a" + v(len(body)) + body
    blob = piece("<unk>", 0.0, 2) + piece("▁A", -1.5) + b"\x12\x02\x08\x01" + piece("B", -2.25)
    assert ww.parse_model(blob) == [("<unk>", 0.0, 2), ("▁A", -1.5, 1), ("B", -2.25, 1)]
