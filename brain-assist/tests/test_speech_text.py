# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §853: written text -> text that is easy to say (Italian)."""
import asyncio

import pytest

from assist import llm, speech_text, ws
from assist.speech_text import cardinal, speakable


@pytest.mark.parametrize("n,words", [
    (0, "zero"), (1, "uno"), (11, "undici"), (21, "ventuno"), (23, "ventitré"), (28, "ventotto"),
    (80, "ottanta"), (100, "cento"), (101, "centouno"), (108, "centotto"), (180, "centottanta"),
    (200, "duecento"), (999, "novecentonovantanove"), (1000, "mille"), (1001, "milleuno"),
    (2026, "duemilaventisei"), (2500, "duemila cinquecento"), (21000, "ventunomila"),
    (292089, "duecentonovantaduemilaottantanove"), (1_000_000, "un milione"),
    (2_000_000, "due milioni"), (1_250_000, "un milione duecentocinquantamila"),
    (3_000_000_000, "tre miliardi"), (-2, "meno due"),
])
def test_cardinal(n, words):
    assert cardinal(n) == words


def test_cardinal_elision_and_range():
    assert cardinal(1, elide=True) == "un"
    assert cardinal(21, elide=True) == "ventun"
    assert cardinal(100, elide=True) == "cento"
    assert cardinal(10 ** 12) == str(10 ** 12)          # out of range: left as digits


@pytest.mark.parametrize("written,spoken", [
    # decimals
    ("3,5 gradi", "tre virgola cinque gradi"),
    ("0,05", "zero virgola zero cinque"),
    ("2,005", "due virgola zero zero cinque"),
    ("3,1415", "tre virgola uno quattro uno cinque"),
    ("3.5 gradi", "tre virgola cinque gradi"),            # English-style point
    ("0.250", "zero virgola duecentocinquanta"),              # a leading zero is never thousands
    # thousands
    ("3.500 persone", "tremila cinquecento persone"),
    ("1.250,50", "mille duecentocinquanta virgola cinquanta"),
    ("292 089,21", "duecentonovantaduemilaottantanove virgola ventuno"),
    # negative
    ("Fa -2 domani", "Fa meno due domani"),
    ("-2° domani", "meno due gradi domani"),
    ("tra 5-7 giorni", "tra cinque-sette giorni"),         # a range without a unit: plain numbers only
    # percent
    ("il 45,2% di umidità", "il quarantacinque virgola due per cento di umidità"),
    ("il 21 %", "il ventuno per cento"),
    ("10-20%", "da dieci a venti per cento"),
    # currency
    ("1 €", "un euro"),
    ("21 €", "ventun euro"),
    ("1.580,35 €", "mille cinquecentottanta euro e trentacinque centesimi"),
    ("292.089,21 €", "duecentonovantaduemilaottantanove euro e ventun centesimi"),
    ("12,00 €", "dodici euro"),
    ("€ 5", "cinque euro"),
    ("2.000.000 €", "due milioni di euro"),
    ("1.250,50 euro", "mille duecentocinquanta euro e cinquanta centesimi"),
    ("£ 3,50", "tre sterline e cinquanta penny"),
    ("5 $", "cinque dollari"),
    # units
    ("0,3 mm", "zero virgola tre millimetri"),
    ("7,8 km/h", "sette virgola otto chilometri orari"),
    ("1 km", "un chilometro"),
    ("21 km", "ventun chilometri"),
    ("1,5 l", "uno virgola cinque litri"),
    ("250 g", "duecentocinquanta grammi"),
    ("83 m²", "ottantatré metri quadrati"),
    ("40 m2", "quaranta metri quadrati"),
    ("18 kWh", "diciotto chilowattora"),
    ("4°C", "quattro gradi"),
    ("1°C", "un grado"),
    ("70°F", "settanta gradi Fahrenheit"),
    ("1 h", "un'ora"),
    ("2 h", "due ore"),
    ("5-7 mm", "da cinque a sette millimetri"),
    ("3 m/s", "tre metri al secondo"),
    ("100 GB", "cento gigabyte"),
    # time
    ("alle 14:30", "alle quattordici e trenta"),
    ("alle 9:05", "alle nove e cinque"),
    ("alle 14:00", "alle quattordici"),
    ("all'1:10", "all'una e dieci"),
    ("25:99", "venticinque:novantanove"),                  # not a time: plain numbers only
    # dates
    ("08/12/2026", "otto dicembre duemilaventisei"),
    ("il 08/12/2026", "l'otto dicembre duemilaventisei"),
    ("Il 8-12-2026", "L'otto dicembre duemilaventisei"),
    ("il 5/3/2026", "il cinque marzo duemilaventisei"),
    ("del 11/05/2026", "dell'undici maggio duemilaventisei"),
    ("il 1/3/2026", "il primo marzo duemilaventisei"),
    ("31/02/2026", "trentuno febbraio duemilaventisei"),   # calendar validity is not our job
    ("40/13/2026", "40/13/2026"),
    # ordinals
    ("il 1º posto", "il primo posto"),
    ("la 3ª", "la terza"),
    # plain integers and misc
    ("Anno 2026", "Anno duemilaventisei"),
    ("21 persone", "ventuno persone"),
    ("tu & io", "tu e io"),
    ("circa ≈ 5", "circa circa cinque"),
])
def test_italian_rewrites(written, spoken):
    assert speakable(written, "it") == spoken


@pytest.mark.parametrize("text", [
    "Chiama +39 333 123 4567",
    "Chiama 01 23 45 67 89",
    "numero 0612345678",
    "carta 1234567890123456",
    "versione 1.2.3",
    "ora 5G e 3D e 4x4",
    "frazione 5/7",
    "codice 007",
    "https://example.org/a/12",
    "Nessun numero qui.",
    "",
])
def test_identifiers_and_plain_text_are_left_alone(text):
    assert speakable(text, "it") == text


@pytest.mark.parametrize("lang", ["en", "fr", "", "de"])
def test_other_languages_are_untouched(lang):
    assert speakable("Fa 3,5 gradi, 1.250,50 € e 7,8 km/h.", lang) == "Fa 3,5 gradi, 1.250,50 € e 7,8 km/h."


def test_the_bank_example_that_started_it():
    out = speakable("Al 5 novembre il capitale residuo era 299.914,33 €, rata 1.580,35 € al 3,23%.", "it")
    assert "299" not in out and "€" not in out and "%" not in out
    assert "duecentonovantanovemila novecentoquattordici euro e trentatré centesimi" in out
    assert "tre virgola ventitré per cento" in out


def test_speaker_sends_spoken_text_but_keeps_written_pieces(monkeypatch):
    """SPEC §853: the engine gets «tre virgola cinque», `pieces` (what `heard_until` splits and what is
    stored as heard) keeps «3,5»."""
    monkeypatch.setenv("ASSIST_LANG", "it")
    sent = []

    async def fake_stream(text, fmt="pcm"):
        sent.append(text)
        yield b"RIFF" + b"\x00" * 36 + b"data" + b"\x00\x00\x00\x00" + b"\x01\x00" * 480

    monkeypatch.setattr(llm, "speech_stream", fake_stream)

    class Out:
        async def emit(self, m):
            pass

        async def send_bytes(self, b):
            pass

    async def run():
        sp = ws.Speaker(Out(), "t1", 0.0, True)
        sp.feed("Fa 3,5 gradi e 7,8 km/h. ")
        await sp.finish()
        return sp

    sp = asyncio.run(run())
    assert sent == ["Fa tre virgola cinque gradi e sette virgola otto chilometri orari."]
    assert [t for t, _ in sp.pieces] == ["Fa 3,5 gradi e 7,8 km/h."]
    assert speech_text.speakable("x", "it") == "x"
