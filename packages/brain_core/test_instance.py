# SPDX-License-Identifier: AGPL-3.0-only
"""brain_core.instance: env > saved > default, and an STT sentence built from
the registry instead of names written in the source."""
import pytest

from brain_core import instance as spec

REG = {
    "primary": "alice",
    "users": {
        "bob": {"display_name": "Bob", "kind": "human", "active": True},
        "alice": {"display_name": "Alice", "kind": "human", "active": True},
        "family": {"display_name": "Family", "kind": "shared", "active": True},
        "helper": {"display_name": "Helper", "kind": "agent", "active": True},
        "gone": {"display_name": "Gone", "kind": "human", "active": False},
    },
}


def test_defaults_are_neutral():
    v = spec.values({}, {})
    assert v["assistant_name"] == "ERI"
    assert v["timezone"] == "UTC"
    assert v["stt_model"] == "whisper-1"
    assert (v["tts_model"], v["tts_voice"]) == ("tts-1", "alloy")
    assert v["stt_hints"] is True and v["stt_prompt"] == ""


def test_env_beats_stored_beats_default():
    r = spec.resolve({"assistant_name": "Nova", "tts_voice": "nova"}, {"TTS_VOICE": "giovanni"})
    assert r["tts_voice"] == {"value": "giovanni", "source": "env", "env_var": "TTS_VOICE",
                              "stored": "nova", "default": "alloy"}
    assert r["assistant_name"]["value"] == "Nova" and r["assistant_name"]["source"] == "stored"
    assert r["stt_model"]["source"] == "default"


def test_timezone_reads_assist_tz_then_tz():
    assert spec.values({}, {"TZ": "Europe/Rome"})["timezone"] == "Europe/Rome"
    assert spec.values({}, {"TZ": "Europe/Rome", "ASSIST_TZ": "Europe/Paris"})["timezone"] == "Europe/Paris"
    # a broken value in compose never takes the service down: ignored
    assert spec.values({}, {"ASSIST_TZ": "Mars/Base"})["timezone"] == "UTC"


def test_empty_env_is_absent_except_stt_prompt():
    assert spec.values({}, {"ASSISTANT_NAME": ""})["assistant_name"] == "ERI"
    r = spec.resolve({}, {"STT_PROMPT": ""})
    assert r["stt_prompt"]["source"] == "env"
    assert r["stt_hints"]["value"] is False          # historical: empty = no prompt
    assert spec.stt_prompt(spec.values({}, {"STT_PROMPT": ""}), REG) == ""


def test_patch_validation():
    assert spec.validate_patch({"assistant_name": "  Nova  ", "tts_voice": None}) == \
        {"assistant_name": "Nova", "tts_voice": None}
    assert spec.validate_patch({"stt_hints": "no"}) == {"stt_hints": False}
    for bad in ({"nope": 1}, {"assistant_name": "x" * 41}, {"timezone": "Mars/Base"},
                {"assistant_name": ""}, {"stt_hints": "maybe"}, {"tts_voice": ["a"]},
                {"stt_vocabulary": "a\x00b"}):
        with pytest.raises(spec.InvalidSetting):
            spec.validate_patch(bad)


def test_seed_only_takes_what_env_sets():
    env = {"TTS_VOICE": "giovanni", "ASSISTANT_NAME": "ERI", "ASSIST_MODEL": "eri-nothink",
           "UNRELATED": "x", "STT_MODEL": ""}
    assert spec.seed_values(env) == {"tts_voice": "giovanni", "assistant_name": "ERI",
                                     "model_default": "eri-nothink"}
    assert spec.seed_values(env, keys=["tts_voice"]) == {"tts_voice": "giovanni"}


def test_household_from_registry_primary_first():
    assert spec.household_names(REG) == ["Alice", "Bob"]
    assert spec.household_names({}) == []


def test_stt_prompt_auto_custom_off():
    auto = spec.stt_prompt({"assistant_name": "Nova", "stt_vocabulary": "Nextcloud, Immich"}, REG)
    # no household names: they pull short questions onto them (2026-10-14)
    assert auto == ("Conversazione in italiano con Nova, l'assistente di casa. "
                    "Si parla di Nextcloud e Immich.")
    assert spec.stt_prompt({"assistant_name": "Nova"}, {}) == \
        "Conversazione in italiano con Nova, l'assistente di casa."
    assert spec.stt_prompt({"stt_prompt": "Testo mio."}, REG) == "Testo mio."
    assert spec.stt_prompt({"stt_hints": False, "stt_prompt": "x"}, REG) == ""
    assert spec.stt_prompt({"stt_vocabulary": "Alice"}, REG, household=["Bob"]).endswith("Si parla di Alice.")


def test_image_gen_limit_is_an_int_setting_and_zero_means_no_limit():
    assert spec.values({}, {})["image_gen_max_per_hour"] == 0
    assert spec.values({"image_gen_max_per_hour": 5}, {})["image_gen_max_per_hour"] == 5
    r = spec.resolve({"image_gen_max_per_hour": 5}, {"IMAGE_GEN_MAX_PER_HOUR": "0"})["image_gen_max_per_hour"]
    assert (r["value"], r["source"], r["env_var"]) == (0, "env", "IMAGE_GEN_MAX_PER_HOUR")
    assert spec.validate_patch({"image_gen_max_per_hour": " 12 "}) == {"image_gen_max_per_hour": 12}
    assert spec.validate_patch({"image_gen_max_per_hour": None}) == {"image_gen_max_per_hour": None}
    for bad in ("many", -1, 10_001, True, [3], 2.5):
        with pytest.raises(spec.InvalidSetting):
            spec.validate_patch({"image_gen_max_per_hour": bad})
    assert "image_gen_max_per_hour" not in spec.PUBLIC_KEYS


def test_image_model_aliases_are_validated_and_normalised():
    assert spec.values({}, {})["image_model"] == "" and spec.values({}, {})["image_models"] == ""
    assert spec.validate_patch({"image_model": " local-image "}) == {"image_model": "local-image"}
    assert spec.validate_patch({"image_models": "a, b ,a,,c/x:1"}) == {"image_models": "a,b,c/x:1"}
    assert spec.validate_patch({"image_models_paid": ""}) == {"image_models_paid": ""}
    assert spec.validate_patch({"image_models": None}) == {"image_models": None}
    for key, bad in (("image_model", "a,b"), ("image_models", "ok,has space"), ("image_models", "k=sk-123"),
                     ("image_model", 5), ("image_models", ["a"]), ("image_models", "x" * 700)):
        with pytest.raises(spec.InvalidSetting):
            spec.validate_patch({key: bad})
    r = spec.resolve({"image_models": "a"}, {"IMAGE_MODELS": "b"})["image_models"]
    assert (r["value"], r["source"]) == ("b", "env")
    assert "image_model" not in spec.PUBLIC_KEYS


def test_by_hand_stack_names_fill_the_models_but_never_beat_your_own():
    stack = {"ERI_STACK_MODEL": "m1", "ERI_STACK_MODEL_FAST": "f1"}
    r = spec.resolve({}, stack)
    # the deep model of an empty LLM_MODEL_DEEP is the chat model (.env.example), not the built-in `eri-high`
    assert (r["model_default"]["value"], r["model_deep"]["value"], r["model_fast"]["value"]) == ("m1", "m1", "f1")
    r = spec.resolve({}, {**stack, "ERI_STACK_MODEL_DEEP": "d1"})
    assert r["model_deep"]["value"] == "d1"
    r = spec.resolve({}, {**stack, "ASSIST_MODEL": "mine", "ASSIST_MODEL_DEEP": "mine-deep", "FAST_MODEL": "mine-fast"})
    assert (r["model_default"]["value"], r["model_deep"]["value"], r["model_fast"]["value"]) == ("mine", "mine-deep", "mine-fast")
    # nothing set at all (a deployment that does not pass the stack names): the built-in defaults, as before
    r = spec.resolve({}, {})
    assert (r["model_default"]["value"], r["model_deep"]["value"]) == ("eri-tastiera", "eri-high")
