# SPDX-License-Identifier: MPL-2.0
"""SPEC §853: written text -> text that is easy to say (Italian)."""
import asyncio

import pytest

from assist import llm
from assist.voice import speech_text, ws
from assist.voice.speech_text import cardinal, speakable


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
    ("tra 5-7 giorni", "tra cinque e sette giorni"),     # a range of days/months/years (SPEC §853.5)
    # percent
    ("il 45,2% di umidità", "il quarantacinque virgola due per cento di umidità"),
    ("il 21 %", "il ventuno per cento"),
    ("10-20%", "da dieci a venti per cento"),
    # currency
    ("1 €", "un euro"),
    ("21 €", "ventun euro"),
    ("2.340,10 €", "duemila trecentoquaranta euro e dieci centesimi"),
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
    out = speakable("Al 5 novembre il capitale residuo era 299.914,33 €, rata 2.340,10 € al 2,75%.", "it")
    assert "299" not in out and "€" not in out and "%" not in out
    assert "duecentonovantanovemila novecentoquattordici euro e trentatré centesimi" in out
    assert "due virgola settantacinque per cento" in out


def test_speaker_sends_spoken_text_but_keeps_written_pieces(monkeypatch):
    """SPEC §853: the engine gets «tre virgola cinque», `pieces` (what `heard_until` splits and what is
    stored as heard) keeps «3,5»."""
    monkeypatch.setenv("ASSIST_LANG", "it")
    sent, langs = [], []

    async def fake_stream(text, fmt="pcm", lang=None):
        sent.append(text)
        langs.append(lang)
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
    assert langs == ["it"]                                  # SPEC §853.6: Italian asked on every piece
    assert speech_text.speakable("x", "it") == "x"


# ── SPEC §853.5: markup, tables, «~», «k», «€/mese». Invented figures, same shapes as the answer that
# sounded wrong on 2026-12-10 (a finance answer with a table, citations, bold and ranges). ──
TABLE = """| Voce | Valore |
|---|---|
| Interessi che paghi oggi | ~512 €/mese |
| A 12 mesi | ~6.140 € + ~380 € |
"""

ANSWER = """Chiusura adesso. **Il punto in una riga:** il debito costa il 2,75% *netto* [1][2].

**I numeri** (fisso 2,75%, residuo ~180k, rata 2.340,10 € [3]):

| Voce | Valore |
|---|---|
| Interessi oggi | ~512 €/mese |
| Fondi monetari oggi | ~2,3-2,5% lordo → ~1,6-1,75% netto [3] |
| Gap che ti "guadagna" il mutuo | ~1,1-1,2% l'anno ≈ 210-260 €/mese sul capitale |
| Penale (IRA) | max ~3.120 € (6 mesi) — verificala, serve lordo ≥ 3,9% (PFU 30%) |

**Piano operativo:**
1. Chiedi a BNP il **rimborso** e fatti quotare capitale + IRA (2 minuti).
2. Tieni i 400k in conto remunerato/fondo monetario per 6-12 mesi.
3. Se laPlusvalenza è rilevante, dati al 10/12/2026, ~36k con PEA a 19k [5].
"""


def test_table_is_read_row_by_row():
    out = speakable(TABLE, "it")
    assert out.splitlines() == [
        "Interessi che paghi oggi: circa cinquecentododici euro al mese.",
        "A dodici mesi: circa seimila centoquaranta euro più circa trecentottanta euro.",
    ]


def test_table_with_header_names_the_columns():
    out = speakable("| Anno | Rendimento | Costo |\n|---|---|---|\n| Primo | 3% | 1% |\n", "it")
    assert out == "Primo: Rendimento tre per cento; Costo uno per cento."


def test_a_lone_table_row_or_separator_works_as_a_streamed_piece():
    assert speakable("| Penale | max ~3.120 € |", "it") == "Penale: max circa tremila centoventi euro."
    assert speakable("|---|---|", "it") == ""


@pytest.mark.parametrize("raw,spoken", [
    ("~512 €/mese", "circa cinquecentododici euro al mese"),
    ("1.222 €/mese netti", "mille duecentoventidue euro al mese netti"),
    ("circa 900 euro/anno", "circa novecento euro all'anno"),
    ("residuo ~180k", "residuo circa centottantamila"),
    ("il 200k basso", "il duecentomila basso"),
    ("1,5k", "mille cinquecento"),
    ("ultima rata 2051 [1][2], poi", "ultima rata duemilacinquantuno, poi"),
    ("rende [3] poco", "rende poco"),
    ("più del 2,75% [3, 4].", "più del due virgola settantacinque per cento."),
    ("**lordo del 4,6%** con *rischio* zero", "lordo del quattro virgola sei per cento con rischio zero"),
    ("## Piano\n1. Chiedi a BNP\n- poi aspetta", "Piano\nChiedi a bi enne pi\npoi aspetta"),
    ("tasso → 3%", "tasso, quindi tre per cento"),
    ("serve ≥ 3,9%", "serve almeno tre virgola nove per cento"),
    ("~2,3-2,5% lordo", "da circa due virgola tre a due virgola cinque per cento lordo"),
    ("≈ 210-260 €/mese", "da circa duecentodieci a duecentosessanta euro al mese"),
    ("tra 6-12 mesi", "tra sei e dodici mesi"),
    ("rata + interessi", "rata più interessi"),
    ("conto remunerato/fondo monetario", "conto remunerato o fondo monetario"),
    ("km/h e e/o", "km/h e e/o"),
    ("costo — alto — ma", "costo, alto, ma"),
    ("la IRA e il PFU", "la i erre a e il pi effe u"),
    ("di dellaPlusvalenza", "di della Plusvalenza"),
    ("iPhone e WhatsApp", "iPhone e WhatsApp"),
    ("[link](https://x.org/a) qui", "link qui"),
])
def test_markup_and_symbols(raw, spoken):
    assert speakable(raw, "it") == spoken


def test_a_whole_answer_has_no_leftover_symbols():
    out = speakable(ANSWER, "it")
    for bad in ("|", "~", "*", "[1]", "[3]", "---", "€", "%", "≈", "≥", "→", "k ", "PFU", "laPlus"):
        assert bad not in out, bad
    assert not any(ch.isdigit() for ch in out), out


def test_other_languages_only_get_the_markup_cleaned():
    assert speakable("**3,5 km** [1]", "en") == "3,5 km"
    assert speakable("plain text", "en") == "plain text"


def test_speaker_reads_a_streamed_table(monkeypatch):
    monkeypatch.setenv("ASSIST_LANG", "it")
    sent = []

    async def fake_stream(text, fmt="pcm", lang=None):
        sent.append(text)
        yield b"RIFF" + b"\x00" * 36 + b"data" + b"\x00\x00\x00\x00" + b"\x01\x00" * 480

    monkeypatch.setattr(llm, "speech_stream", fake_stream)

    class Out:
        async def emit(self, m):
            pass

        async def send_bytes(self, b):
            pass

    async def run():
        sp = ws.Speaker(Out(), "t2", 0.0, True)
        sp.feed("Ecco [1]:\n| Voce | Valore |\n|---|---|\n| Rata | ~512 €/mese |\n\nFine.")
        await sp.finish()

    asyncio.run(run())
    joined = " ".join(sent)
    assert "Rata: circa cinquecentododici euro al mese." in joined
    assert not any(c in joined for c in "|~[]")


def test_speech_stream_sends_the_language_only_on_the_direct_path(monkeypatch):
    posted = []

    class Resp:
        status_code = 200

        async def aiter_bytes(self):
            yield b"x"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Client:
        def stream(self, method, url, headers=None, json=None, timeout=None):
            posted.append(json)
            return Resp()

    class S:
        tts_base = "http://tts:8000/v1"
        litellm_base = "http://litellm:8083/v1"
        tts_model = "tts-1"
        tts_voice = "voice-a"

    monkeypatch.setattr(llm, "settings", lambda: S)
    monkeypatch.setattr(llm.http, "client", lambda: Client())
    monkeypatch.setattr(llm, "_h", lambda: {})

    async def run(lang):
        return [c async for c in llm.speech_stream("ciao", fmt="wav", lang=lang)]

    asyncio.run(run("it-IT"))
    asyncio.run(run("de"))
    S.tts_base = ""                                  # through LiteLLM: no extra field
    asyncio.run(run("it"))
    assert posted[0]["language"] == "it"
    assert "language" not in posted[1] and "language" not in posted[2]
