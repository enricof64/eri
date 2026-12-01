# SPDX-License-Identifier: AGPL-3.0-only
"""Impostazioni d'istanza in brain-assist: ambiente > valore salvato in
mem0-api (Sistema → Istanza) > default neutro; prompt STT dal registro."""
import pytest

from assist import config, instance


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("ASSISTANT_NAME", "TTS_VOICE", "TTS_MODEL", "STT_MODEL", "STT_PROMPT", "STT_HINTS",
              "STT_VOCABULARY", "ASSIST_MODEL", "ASSIST_MODEL_DEEP", "ASSIST_MODELS_ALLOWED"):
        monkeypatch.delenv(k, raising=False)
    instance.reset()
    config.reset()
    yield
    instance.reset()
    config.reset()


def test_neutral_defaults():
    s = config.settings()
    assert (s.assistant_name, s.stt_model, s.tts_model, s.tts_voice) == ("ERI", "whisper-1", "tts-1", "alloy")
    assert s.stt_prompt == "Conversazione in italiano con ERI, l'assistente di casa."
    assert s.models_allowed == ("eri-tastiera", "eri-high")


def test_saved_values_apply_and_env_wins(monkeypatch):
    monkeypatch.setenv("TTS_VOICE", "giovanni")
    config.reset()
    instance._apply({"stored": {"assistant_name": "Nova", "tts_voice": "nova", "stt_vocabulary": "Immich"},
                     "household": ["Alice", "Bob"]})
    s = config.settings()
    assert s.assistant_name == "Nova" and config.assistant_name() == "Nova"
    assert s.tts_voice == "giovanni"
    assert s.stt_prompt == ("Conversazione in italiano con Nova, l'assistente di casa. "
                            "Si parla di Immich.")


def test_custom_and_disabled_prompt(monkeypatch):
    instance._apply({"stored": {"stt_prompt": "Testo mio."}, "household": ["Alice"]})
    assert config.settings().stt_prompt == "Testo mio."
    monkeypatch.setenv("STT_PROMPT", "")            # storico: vuota = nessun prompt
    config.reset()
    assert config.settings().stt_prompt == ""


def test_models_allowed(monkeypatch):
    monkeypatch.setenv("ASSIST_MODEL", "eri-nothink")
    config.reset()
    assert config.settings().models_allowed == ("eri-tastiera", "eri-high", "eri-nothink")
    monkeypatch.setenv("ASSIST_MODELS_ALLOWED", "a, b")
    config.reset()
    assert config.settings().models_allowed == ("a", "b")


def test_apply_resets_settings_only_on_change():
    s1 = config.settings()
    assert instance._apply({"stored": {}, "household": []}) is False
    assert config.settings() is s1
    assert instance._apply({"stored": {"assistant_name": "Ada"}, "household": []}) is True
    assert config.settings().assistant_name == "Ada"


def test_seed_values_come_from_env(monkeypatch):
    from brain_core import instance as spec
    monkeypatch.setenv("TTS_VOICE", "giovanni")
    monkeypatch.setenv("ASSISTANT_NAME", "ERI")
    assert spec.seed_values()["tts_voice"] == "giovanni"
