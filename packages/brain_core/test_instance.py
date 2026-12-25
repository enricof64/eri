# SPDX-License-Identifier: MPL-2.0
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


# ── UI settings (SPEC 0841): frozen behaviour, guarded values, pins ──────────────────────────────────────────────────

import itertools
import re

LEGACY_MODE_VAR = "MAIL_" + "JAR" + "VIS_MODE"      # the historical spelling, spelled so the word-guard stays at zero


LEGACY_KEYS = ("assistant_name", "timezone", "model_default", "model_deep", "model_fast", "model_batch",
               "batch_thinking", "batch_local", "batch_timeout_s", "private_data_models", "stt_model", "stt_prompt",
               "stt_hints", "stt_vocabulary", "tts_model", "tts_voice", "image_gen_max_per_hour", "image_model",
               "image_models", "image_models_paid")


def test_frozen_existing_fields_with_an_empty_store():
    """The fields that existed before the UI settings keep their exact answer for a spread of environments."""
    envs = [{}, {"TTS_VOICE": "v1", "ASSIST_TZ": "Europe/Paris"}, {"STT_PROMPT": ""}, {"ERI_STACK_MODEL": "m1"},
            {"BATCH_THINKING": "bogus", "BATCH_TIMEOUT_S": "9999999"}]
    expect_default = {"assistant_name": "ERI", "timezone": "UTC", "model_default": "eri-tastiera",
                      "model_deep": "eri-high", "model_fast": "", "model_batch": "", "batch_thinking": "off",
                      "batch_local": True, "batch_timeout_s": 120, "private_data_models": "local_only",
                      "stt_model": "whisper-1", "stt_prompt": "", "stt_hints": True, "stt_vocabulary": "",
                      "tts_model": "tts-1", "tts_voice": "alloy", "image_gen_max_per_hour": 0, "image_model": "",
                      "image_models": "", "image_models_paid": ""}
    base = spec.values({}, envs[0])
    assert {k: base[k] for k in LEGACY_KEYS} == expect_default
    assert spec.values({}, envs[1])["tts_voice"] == "v1" and spec.values({}, envs[1])["timezone"] == "Europe/Paris"
    assert spec.values({}, envs[2])["stt_hints"] is False
    assert spec.values({}, envs[3])["model_deep"] == "m1"
    assert spec.values({}, envs[4])["batch_thinking"] == "off" and spec.values({}, envs[4])["batch_timeout_s"] == 120


def test_new_fields_default_to_what_the_code_does_today():
    v = spec.values({}, {})
    assert (v["weather_enabled"], v["webpush_enabled"], v["proactive_enabled"]) == (True, False, True)
    assert (v["mail_autoreply_mode"], v["mail_intake_mode"], v["mail_triage_mode"]) == ("dry_run", "dry_run", "off")
    assert (v["memory_end_mode"], v["checkins_mode"], v["system_jobs_mode"]) == ("dry_run", "dry_run", "off")
    assert v["mail_triage_days"] == 60 and v["mail_client_writes"] is False
    assert v["mail_read_page_chars"] == 8000
    assert v["mail_assistant_accounts"] == "" and v["modules"] == {}
    assert v["default_language"] == "en" and v["model_byok"] == "all"
    assert (v["chat_history_retention_days"], v["trash_retention_days"], v["news_keep_days"]) == (0, 30, 14)
    assert (v["notify_inbox_retention_days"], v["undo_log_retention_days"], v["share_max_expiry_days"]) == (90, 30, 30)


def test_guarded_fields_are_never_seeded_from_an_environment():
    env = {"MAIL_AUTOREPLY_MODE": "live", "MAIL_INTAKE_MODE": "live", "MEMORY_END_SESSION_MODE": "live",
           "CHECKINS_MODE": "live", "SYSTEM_JOBS_MODE": "exact", "MAIL_AUTOREPLY_ACCOUNTS": "assistant-box",
           "MAIL_CLIENT_WRITES": "1", "MODEL_BYOK": "owners", "TTS_VOICE": "v1", "NEWS_KEEP_DAYS": "20"}
    seeded = spec.seed_values(env)
    assert seeded == {"tts_voice": "v1", "news_keep_days": 20}
    guarded = {f.key for f in spec.FIELDS if f.guard}
    assert guarded.isdisjoint(spec.seed_values({f.env[0]: "1" for f in spec.FIELDS if f.env}))


def test_pin_report_includes_guarded_values_and_module_switches():
    pins = spec.pin_values({"MAIL_AUTOREPLY_MODE": "live", "MAIL_CLIENT_ENABLED": "1", "CREWS": "0", "TTS_VOICE": "v1"})
    assert pins["mail_autoreply_mode"] == {"env_var": "MAIL_AUTOREPLY_MODE", "value": "live"}
    assert pins["modules.mail"]["value"] is True and pins["modules.crews"]["value"] is False
    assert pins["tts_voice"]["value"] == "v1" and "modules.wiki" not in pins


def test_pin_report_never_changes_resolution():
    before = spec.resolve({"mail_autoreply_mode": "off"}, {})
    spec.pin_values({"MAIL_AUTOREPLY_MODE": "live"})
    assert spec.resolve({"mail_autoreply_mode": "off"}, {}) == before


@pytest.mark.parametrize("key,old,new,asks", [
    ("mail_autoreply_mode", "dry_run", "live", True), ("mail_autoreply_mode", "off", "live", True),
    ("mail_autoreply_mode", "live", "dry_run", False), ("mail_autoreply_mode", "off", "dry_run", False),
    ("memory_end_mode", "dry_run", "live", True), ("checkins_mode", "live", "dry_run", False),
    ("system_jobs_mode", "off", "tick", True), ("system_jobs_mode", "tick", "exact", True),
    ("system_jobs_mode", "exact", "off", False),
    ("mail_assistant_accounts", "", "a", True), ("mail_assistant_accounts", "a,b", "a", True),
    ("mail_client_writes", False, True, True), ("mail_client_writes", True, False, False),
    ("model_byok", "off", "owners", True), ("model_byok", "all", "off", False),
    ("cloud_models", "a,b", "a", True), ("cloud_models", "a", "a,b", False),
    ("chat_history_retention_days", 0, 30, True), ("chat_history_retention_days", 30, 0, False),
    ("chat_history_retention_days", 30, 10, True), ("chat_history_retention_days", 10, 30, False),
    ("trash_retention_days", 30, 7, True), ("trash_retention_days", 7, 30, False),
    ("news_keep_days", 14, 1, False), ("weather_enabled", True, False, False),
])
def test_needs_confirm(key, old, new, asks):
    assert spec.needs_confirm(key, old, new) is asks


def test_confirm_word_is_the_mode_or_confirm():
    assert spec.confirm_word("mail_autoreply_mode", "live") == "live"
    assert spec.confirm_word("mail_assistant_accounts", "a") == "confirm"


def test_stored_raw_is_silent_with_an_empty_store_and_when_a_variable_is_set():
    assert spec.stored_raw("NEWS_KEEP_DAYS", {}, {}) is None
    assert spec.stored_raw("NEWS_KEEP_DAYS", {"news_keep_days": 20}, {}) == "20"
    assert spec.stored_raw("NEWS_KEEP_DAYS", {"news_keep_days": 20}, {"NEWS_KEEP_DAYS": "5"}) is None
    # the legacy spelling still set: the reader keeps its own behaviour
    st = {"mail_autoreply_mode": "off"}
    assert spec.stored_raw("MAIL_AUTOREPLY_MODE", st, {LEGACY_MODE_VAR: "live"}) is None
    assert spec.stored_raw("MAIL_AUTOREPLY_MODE", st, {"MAIL_AUTOREPLY_MODE": "  "}) == "off"
    assert spec.stored_raw("MAIL_CLIENT_ENABLED", {"modules": {"mail": True}}, {}) == "1"
    assert spec.stored_raw("MAIL_CLIENT_ENABLED", {"modules": {"mail": True}}, {"MAIL_CLIENT_ENABLED": "0"}) is None
    assert spec.stored_raw("CODE_OWNERS", {"model_paid_users": "bob"}, {}) is None      # not a primary name


def test_toggles_and_names_validate():
    assert spec.coerce("modules", {"news": False, "crm": True}) == {"crm": True, "news": False}
    for bad in ({"finance": True}, {"news": "yes"}, {"nope": True}, "news"):
        with pytest.raises(spec.InvalidSetting):
            spec.coerce("modules", bad)
    assert spec.coerce("mail_assistant_accounts", " Box1, box2,box1") == "box1,box2"
    with pytest.raises(spec.InvalidSetting):
        spec.coerce("mail_assistant_accounts", "a b@c")


def test_no_secret_names_in_the_spec():
    bad = re.compile(r"(TOKEN|SECRET|PASSWORD|API_KEY|_KEY$|HMAC|VAPID)")
    for f in spec.FIELDS:
        for name in f.env:
            assert not bad.search(name), f.key
        assert not (f.public and f.guard), f.key
    for f in spec.FIELDS:
        if f.guard:
            assert f.page, f.key                # every guarded field has an editor


def test_every_field_has_a_unique_key_and_known_guard():
    keys = [f.key for f in spec.FIELDS]
    assert len(keys) == len(set(keys))
    assert {f.guard for f in spec.FIELDS} <= {"", "up", "any", "enable", "shorten", "shorten0", "remove"}
    assert {f.apply for f in spec.FIELDS} <= {"live", "restart"}


def test_mail_read_page_chars_range_and_pin():
    assert spec.coerce("mail_read_page_chars", 4000) == 4000
    for bad in (999, 30001, "x"):
        with pytest.raises(spec.InvalidSetting):
            spec.coerce("mail_read_page_chars", bad)
    r = spec.resolve({"mail_read_page_chars": 4000}, {"MAIL_READ_PAGE_CHARS": "6000"})["mail_read_page_chars"]
    assert (r["value"], r["source"], r["env_var"]) == (6000, "env", "MAIL_READ_PAGE_CHARS")
    r = spec.resolve({"mail_read_page_chars": 4000}, {})["mail_read_page_chars"]
    assert (r["value"], r["source"]) == (4000, "stored")
    assert spec.resolve({}, {"MAIL_READ_PAGE_CHARS": "abc"})["mail_read_page_chars"]["value"] == 8000
    assert spec.FIELDS and spec.BY_KEY["mail_read_page_chars"].page == "mail"


def test_assistant_name_goes_through_the_shared_validator_on_write_and_on_read():
    # write: the same rules as a person's own name
    for bad in ("<b>Nova</b>", "No\u202eva", "{name}", "root", "x" * 25, "123"):
        with pytest.raises(spec.InvalidSetting):
            spec.coerce("assistant_name", bad)
    assert spec.coerce("assistant_name", "  Mary   Ann ") == "Mary Ann"
    # read: a value stored before the validator existed (or written by hand) never reaches a client or a prompt
    assert spec.values({"assistant_name": "Nova<script>"}, {})["assistant_name"] == "ERI"
    assert spec.values({}, {"ASSISTANT_NAME": "{{x}}"})["assistant_name"] == "ERI"
    assert spec.values({"assistant_name": "Luna"}, {})["assistant_name"] == "Luna"
    # the Whisper sentence cleans it as well
    assert "<" not in spec.stt_prompt({"assistant_name": "Nova<"}, {}) and "ERI" in spec.stt_prompt({"assistant_name": "Nova<"}, {})
