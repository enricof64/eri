# SPDX-License-Identifier: MPL-2.0
"""STT dei turni a voce: allucinazioni di Whisper sul rumore, prompt, STT diretto."""
import asyncio

import httpx

from assist import config, llm
from assist.voice import stt_filter

# Una frase come quella che brain_core.instance.stt_prompt() compone.
PROMPT = ("Conversazione in italiano con ERI, l'assistente di casa. Si parla di Nextcloud, "
          "Immich, Home Assistant, Navidrome, Vikunja, Alice e Bob.")


# ── filtro sul solo testo ───────────────────────────────────────────────────
def test_subtitle_hallucinations_are_dropped():
    # frasi viste davvero nella storia di ERI / nelle prove col rumore (11/10)
    for t in ["Grazie per la visione!", "Grazie a tutti.", "Grazie a tutti, grazie a tutti, grazie a tutti.",
              "Sottotitoli creati dalla comunità Amara.org", "Iscriviti al canale!", "Alla prossima.",
              "No, no, no, no, no, no, no, no.",
              # large-v3 sul brusio (11/10)
              "Grazie per aver guardato il video, se il video vi è piaciuto iscrivetevi al canale e attivate le notifiche.",
              "Grazie per aver guardato il video, vi ringrazio per aver guardato il video."]:
        assert stt_filter.clean_text(t) == "", t


def test_real_requests_are_kept():
    for t in ["Spegni tutte le luci in cucina.", "Grazie.", "Ciao, Eri.", "No, le luci da cucina sono accese.",
              "Mi porto l'ombrello o no?", "Grazie, spegni anche la presa."]:
        assert stt_filter.clean_text(t) == t, t


def test_prompt_echo_is_dropped():
    p = PROMPT
    leak = "Si parla di Nextcloud, Immich, Home Assistant, Navidrome, Vikunja, Alice e Bob."
    assert stt_filter.clean_text(leak, prompt=p) == ""
    assert stt_filter.clean_text("Cerca Alice su Nextcloud.", prompt=p) == "Cerca Alice su Nextcloud."


def test_hallucinated_tail_is_cut_from_a_real_request():
    assert stt_filter.clean_text("Spegni la luce del corridoio. Grazie per la visione!") == \
        "Spegni la luce del corridoio."
    assert stt_filter.clean_text("Accendi la radio, grazie a tutti.") == "Accendi la radio."


def test_short_plausible_phrases_only_go_when_unsure():
    assert stt_filter.clean_text("Grazie.", unsure=False) == "Grazie."
    assert stt_filter.clean_text("Grazie.", unsure=True) == ""
    assert stt_filter.clean_text("No, no, no, no.", unsure=True) == ""
    # ma una richiesta vera resta anche se il modello e' insicuro
    assert stt_filter.clean_text("Grazie, spegni la luce.", unsure=True) == "Grazie, spegni la luce."


def test_segments_use_confidence_and_loops():
    segs = [
        {"text": " Che tempo fa domani?", "avg_logprob": -0.12, "compression_ratio": 0.9, "no_speech_prob": 0.0},
        {"text": " Grazie.", "avg_logprob": -0.81, "compression_ratio": 0.6, "no_speech_prob": 0.0},
        {"text": " di un'ora di un'ora di un'ora di un'ora di un'ora", "avg_logprob": -0.4,
         "compression_ratio": 3.1, "no_speech_prob": 0.0},
        {"text": " boh", "avg_logprob": -1.4, "compression_ratio": 1.0, "no_speech_prob": 0.9},
    ]
    assert stt_filter.clean_segments(segs) == "Che tempo fa domani?"
    # un "Grazie." detto davvero (sicuro) resta
    assert stt_filter.clean_segments([{"text": " Grazie.", "avg_logprob": -0.15}]) == "Grazie."


# ── transcribe_speech: prompt, filtro, STT diretto ──────────────────────────
def test_voice_stt_sends_italian_prompt_and_filters(fake):
    fake.stt_text = "Grazie a tutti."
    assert asyncio.run(llm.transcribe_speech(b"RIFF", "turn.wav", "it")) == ""
    stt = [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"][-1]
    assert b'name="prompt"' in stt.content and "ERI".encode() in stt.content
    # lingua automatica: niente prompt italiano (spingerebbe verso l'italiano)
    fake.stt_text = "Bonjour"
    assert asyncio.run(llm.transcribe_speech(b"RIFF", "d.wav", None)) == "Bonjour"
    stt = [c for c in fake.calls if c.url.path == "/v1/audio/transcriptions"][-1]
    assert b'name="prompt"' not in stt.content


def test_direct_stt_uses_vad_and_segments(fake, monkeypatch):
    monkeypatch.setenv("STT_BASE", "http://stt/v1")
    config.reset()
    seen = []

    def direct(req):
        seen.append(req)
        return httpx.Response(200, json={"text": "Accendi la luce. Grazie.", "segments": [
            {"text": " Accendi la luce.", "avg_logprob": -0.1, "compression_ratio": 1.0},
            {"text": " Grazie.", "avg_logprob": -0.8, "compression_ratio": 0.6}]})
    fake.routes["POST stt/v1/audio/transcriptions"] = direct
    try:
        assert asyncio.run(llm.transcribe_speech(b"RIFF", "turn.wav", "it")) == "Accendi la luce."
        body = seen[0].content
        assert b'name="vad_filter"\r\n\r\ntrue' in body
        assert b'name="response_format"\r\n\r\nverbose_json' in body
        assert b"faster-whisper" in body
        # nessuna chiamata a LiteLLM
        assert not [c for c in fake.calls if c.url.host == "llm" and c.url.path == "/v1/audio/transcriptions"]
    finally:
        monkeypatch.delenv("STT_BASE")
        config.reset()


def test_direct_stt_failure_falls_back_to_litellm(fake, monkeypatch):
    monkeypatch.setenv("STT_BASE", "http://stt/v1")
    config.reset()
    fake.routes["POST stt/v1/audio/transcriptions"] = lambda req: httpx.Response(503, text="down")
    fake.stt_text = "Che ore sono?"
    try:
        assert asyncio.run(llm.transcribe_speech(b"RIFF", "turn.wav", "it")) == "Che ore sono?"
    finally:
        monkeypatch.delenv("STT_BASE")
        config.reset()


# ── prova di voce (Silero di speaches) e corpus di allucinazioni (13/10) ─────
# Uscite vere di large-v3-turbo sul corpus di brain-assist/scripts/stt-eval.
HALLUCINATIONS = [
    "Grazie a tutti.", "Grazie per la visione!", "Thank you for watching!", "You",
    "Продолжение следует...", "Gracias por ver el video.", "Sottotitoli a cura di QTSS",
    "Iscriviti al canale!", "M-M-H.", "Ehm...", "Ah.", "Hmm.",
]


def test_hallucination_corpus_is_dropped_whatever_the_evidence():
    for t in HALLUCINATIONS:
        assert stt_filter.clean_text(t) == "", t
        for sp in (None, 300, 2000):
            assert stt_filter.clean_segments([{"text": " " + t, "avg_logprob": -0.2}], speech_ms=sp) == "", (t, sp)


def test_no_speech_gate():
    assert stt_filter.no_speech(0, 250) and stt_filter.no_speech(224, 250)
    assert not stt_filter.no_speech(448, 250)
    assert not stt_filter.no_speech(None, 250)      # non si sa: decide il testo
    assert not stt_filter.no_speech(0, 0)           # spento


def seg(text, lp, **kw):
    return dict({"text": " " + text, "avg_logprob": lp, "compression_ratio": 0.5, "no_speech_prob": 0.0}, **kw)


def test_short_courtesy_needs_speech_evidence():
    # misurati: "Grazie." inventato su una sillaba (320 ms, -0,72); veri: >= 448 ms
    assert stt_filter.clean_segments([seg("Grazie.", -0.72)], speech_ms=320) == ""
    assert stt_filter.clean_segments([seg("Ciao.", -0.70)], speech_ms=288) == ""
    # un "Grazie." vero col rumore (704 ms, -0,67): prima si perdeva, ora resta
    assert stt_filter.clean_segments([seg("Grazie.", -0.67)], speech_ms=704) == "Grazie."
    assert stt_filter.clean_segments([seg("Grazie mille.", -0.44)], speech_ms=672) == "Grazie mille."
    # breve ma sicuro: resta
    assert stt_filter.clean_segments([seg("Grazie.", -0.3)], speech_ms=400) == "Grazie."


def test_answers_are_kept_when_there_is_voice():
    # "No."/"Sì." veri hanno logprob bassi (-0,57/-0,89): con la voce restano
    assert stt_filter.clean_segments([seg("No.", -0.89)], speech_ms=544) == "No."
    assert stt_filter.clean_segments([seg("Sì.", -0.57)], speech_ms=480) == "Sì."
    assert stt_filter.clean_segments([seg("Ok.", -0.57)], speech_ms=576) == "Ok."
    # senza prova di voce: come prima (insicuro → via)
    assert stt_filter.clean_segments([seg("No.", -0.89)]) == ""


def test_unsure_syllable_without_voice_is_dropped_but_real_requests_stay():
    assert stt_filter.clean_segments([seg("Allai.", -0.92)], speech_ms=288) == ""
    assert stt_filter.clean_segments([seg("Spegni la luce.", -0.85)], speech_ms=1100) == "Spegni la luce."
    # "grazie" dentro una richiesta vera non si tocca mai
    assert stt_filter.clean_segments([seg("Grazie, spegni la luce della cucina.", -0.18)], speech_ms=1504) == \
        "Grazie, spegni la luce della cucina."
    # coda insicura dopo una richiesta: via (piu' segmenti)
    assert stt_filter.clean_segments([seg("Accendi la radio.", -0.1), seg("Grazie.", -0.8)], speech_ms=1500) == \
        "Accendi la radio."


def test_partial_prompt_echo_is_dropped():
    p = PROMPT
    # TV lontana (13/10): un pezzo del prompt con una parola sbagliata
    assert stt_filter.clean_text("IRI, l'assistente di casa.", prompt=p) == ""
    for keep in ["Apri Home Assistant e Navidrome.", "Chiedi ad Alice e Bob se vengono.",
                 "Cerca Alice su Nextcloud."]:
        assert stt_filter.clean_text(keep, prompt=p) == keep


def _direct(fake, monkeypatch, segments, vad):
    monkeypatch.setenv("STT_BASE", "http://stt/v1")
    config.reset()
    calls = []

    def stt(req):
        calls.append(req)
        return httpx.Response(200, json={"text": " ".join(s["text"] for s in segments), "segments": segments})
    fake.routes["POST stt/v1/audio/transcriptions"] = stt
    if vad is not None:
        fake.routes["POST stt/v1/audio/speech/timestamps"] = vad
    return calls


def test_direct_stt_returns_nothing_without_voice(fake, monkeypatch):
    seen = []

    def vad(req):
        seen.append(req)
        return httpx.Response(200, json=[{"start": 600, "end": 824}])     # 224 ms
    _direct(fake, monkeypatch, [seg("Grazie.", -0.3)], vad)
    try:
        assert asyncio.run(llm.transcribe_speech(b"RIFF", "turn.wav", "it")) == ""
        body = seen[0].content
        assert b'name="speech_pad_ms"\r\n\r\n0' in body and b'name="threshold"\r\n\r\n0.5' in body
    finally:
        monkeypatch.delenv("STT_BASE")
        config.reset()


def test_direct_stt_keeps_a_real_grazie_and_sends_temperature_zero(fake, monkeypatch):
    calls = _direct(fake, monkeypatch, [seg("Grazie.", -0.67)],
                    lambda req: httpx.Response(200, json=[{"start": 480, "end": 1184}]))
    try:
        assert asyncio.run(llm.transcribe_speech(b"RIFF", "turn.wav", "it")) == "Grazie."
        body = calls[0].content
        assert b'name="temperature"\r\n\r\n0' in body and b'name="language"\r\n\r\nit' in body
    finally:
        monkeypatch.delenv("STT_BASE")
        config.reset()


def test_direct_stt_without_vad_endpoint_falls_back_to_the_text_rules(fake, monkeypatch):
    # speaches senza /audio/speech/timestamps (404): si va avanti come prima
    _direct(fake, monkeypatch, [seg("Che ore sono?", -0.2)], None)
    try:
        assert asyncio.run(llm.transcribe_speech(b"RIFF", "turn.wav", "it")) == "Che ore sono?"
    finally:
        monkeypatch.delenv("STT_BASE")
        config.reset()


def test_long_transcripts_skip_the_vad_call(fake, monkeypatch):
    _direct(fake, monkeypatch, [seg("Ricordami di comprare il latte domani.", -0.2)],
            lambda req: httpx.Response(200, json=[]))
    try:
        assert asyncio.run(llm.transcribe_speech(b"RIFF", "turn.wav", "it")) == \
            "Ricordami di comprare il latte domani."
        assert not [c for c in fake.calls if c.url.path.endswith("/speech/timestamps")]
    finally:
        monkeypatch.delenv("STT_BASE")
        config.reset()


def test_min_speech_zero_disables_the_gate(fake, monkeypatch):
    monkeypatch.setenv("STT_MIN_SPEECH_MS", "0")
    _direct(fake, monkeypatch, [seg("Spegni.", -0.2)], lambda req: httpx.Response(200, json=[]))
    try:
        assert asyncio.run(llm.transcribe_speech(b"RIFF", "turn.wav", "it")) == "Spegni."
        assert not [c for c in fake.calls if c.url.path.endswith("/speech/timestamps")]
    finally:
        monkeypatch.delenv("STT_BASE")
        monkeypatch.delenv("STT_MIN_SPEECH_MS")
        config.reset()


# ── SPEC §41.3: the phone's cue heard as the user ───────────────────────────

CUES = ["Sì, signore?", "Bentornato, signore.", "Un momento, prego.", "Fatto, signore.",
        "Temo ci sia un problema.", "Ok."]


def test_cue_at_the_start_or_end_is_removed():
    # a cue echo as Whisper transcribes it
    assert stt_filter.strip_cue_echo("Bentornato, signore. Lumus.", CUES) == ("Lumus.", "Bentornato, signore.")
    # Whisper's own spelling of a cue
    assert stt_filter.strip_cue_echo("Bentornato signore, che ore sono?", CUES)[0] == "che ore sono?"
    assert stt_filter.strip_cue_echo("Accendi la luce. Fatto signore.", CUES)[0] == "Accendi la luce."
    # a longer cue whose first word was lost under the user's voice
    assert stt_filter.strip_cue_echo("Ci sia un problema, accendi la luce", CUES)[0] == "accendi la luce"
    # only the cue: nothing left (the turn is empty)
    assert stt_filter.strip_cue_echo("Sì signore.", CUES) == ("", "Sì, signore?")


def test_a_cue_cut_by_the_edge_of_the_turn_is_removed():
    # measured: the last 350 ms of «Fatto, signore.» before the
    # user's words (whisper-gpu, large-v3-turbo)
    assert stt_filter.strip_cue_echo("Signore, che ore sono?", CUES)[0] == "che ore sono?"
    assert stt_filter.strip_cue_echo("Signore Lumos.", CUES)[0] == "Lumos."
    assert stt_filter.strip_cue_echo("Signore.", CUES)[0] == ""
    # the beginning of a cue that started as the user finished
    assert stt_filter.strip_cue_echo("Che ore sono? Un momento", CUES)[0] == "Che ore sono?"
    assert stt_filter.strip_cue_echo("Bentornato.", CUES) == ("", "Bentornato, signore.")


def test_what_the_user_says_is_left_alone():
    for said in ("Che ore sono?", "Che orario è?", "Accendi la luce, signore",
                 "Dimmi se Bentornato signore è un film", "Ok, accendi la luce",
                 "Buongiorno, che tempo fa?", "Prego, accendi", "Accendi la luce. Fatto"):
        assert stt_filter.strip_cue_echo(said, CUES) == (said, None), said
    # one cue at the start at most: a second one is the user's words
    assert stt_filter.strip_cue_echo("Fatto, signore. Fatto signore. Lumos", CUES)[0] == "Fatto signore. Lumos"
    # the user's word right after the cue is never taken with it
    assert stt_filter.strip_cue_echo("Bentornato signore lumus", CUES)[0] == "lumus"
    assert stt_filter.strip_cue_echo("", CUES) == ("", None)
    assert stt_filter.strip_cue_echo("Bentornato, signore. Lumus.", []) == ("Bentornato, signore. Lumus.", None)
