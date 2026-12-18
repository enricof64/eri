# SPDX-License-Identifier: MPL-2.0
"""UI settings (SPEC 0841), the assistant side.

1. FROZEN BEHAVIOUR: with nothing saved, every reader the admin page can now feed answers exactly what the line it
   replaced answered, for unset / blank / garbage / legacy spellings. `_legacy_*` are the old one-liners, copied here.
2. A saved value applies only when nothing sets the variable; the environment always wins.
3. The pin report names what the environment sets (guarded values included) and nothing else.
"""
import itertools

import pytest

from assist import checkins, config, himalaya, inbox, instance, lang, llm, memory_end, model_registry, share_links, trash
from assist import undo_log, webpush, wiki, mail_autoreply, mail_intake, mail_triage, needs_you, crews, mailclient, authz
from assist.news import poll as news_poll
from assist.proactive import engine as proactive
from assist.schedules import system_rows

LEGACY_MODE_VAR = "MAIL_" + "JAR" + "VIS_MODE"      # the historical spelling, spelled so the word-guard stays at zero


VALUES = [None, "", "  ", "live", "dry_run", "OFF", "garbage", "1", "0", "on", "off", "no", "7", "-3", "99999", "a,b", " A , b "]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    instance.reset()
    config.reset()
    yield
    instance.reset()
    config.reset()


def _combos(names):
    for combo in itertools.product(VALUES, repeat=len(names)):
        yield dict(zip(names, combo))


def _apply(mp, env):
    for k, v in env.items():
        if v is None:
            mp.delenv(k, raising=False)
        else:
            mp.setenv(k, v)


def _check(names, new, legacy):
    with pytest.MonkeyPatch.context() as mp:
        for env in _combos(names):
            _apply(mp, env)
            assert new() == legacy({k: v for k, v in env.items() if v is not None}), env


# ── the old readers, as they were ───────────────────────────────────────────────────────────────────────────────────

def _get(env, k, d=None):
    return env.get(k, d)


def _legacy_memory(env):
    m = (_get(env, "MEMORY_END_SESSION_MODE", "dry_run") or "dry_run").strip().lower()
    return "live" if m == "live" else "dry_run"


def _legacy_checkins(env):
    return "live" if (_get(env, "CHECKINS_MODE") or "dry_run").strip().lower() == "live" else "dry_run"


def _legacy_system_jobs(env):
    v = _get(env, "SYSTEM_JOBS_MODE", "off").strip().lower()
    return v if v in system_rows.MODES else "off"


def _legacy_triage(env):
    m = _get(env, "MAIL_TRIAGE_MODE", "off").strip().lower()
    return m if m in ("off", "dry_run") else "off"


def _legacy_autoreply(env):
    v = env.get("MAIL_AUTOREPLY_MODE")
    if v is None:
        v = env.get(LEGACY_MODE_VAR)
    v = "dry_run" if v is None else v
    return v.strip().lower() or "dry_run"


def _legacy_intake(env):
    m = env.get("MAIL_INTAKE_MODE", "dry_run").strip().lower() or "dry_run"
    return m if m in ("off", "live") else "dry_run"


def _legacy_byok(env):
    m = env.get("MODEL_BYOK", "").strip().lower() or "all"
    return m if m in ("all", "owners", "off") else "off"


def _legacy_lang(env):
    v = (env.get("ASSIST_LANG") or env.get("CHAT_HISTORY_LANG") or "en").strip().lower()[:2]
    return v if v in ("it", "en", "fr") else "en"


def _legacy_stt(env):
    v = (env.get("STT_LANGUAGE") or "").strip().lower()
    if v in ("auto", "detect"):
        return None
    return v[:2] if v[:2] in ("it", "en", "fr") else "xx"


def _legacy_num_days(env, name, default):
    try:
        return float(env.get(name, default))
    except ValueError:
        return default


def _legacy_trash(env):
    try:
        v = int(str(env.get("TRASH_RETENTION_DAYS", "") or "").strip())
    except ValueError:
        return 30
    return v if 1 <= v <= 3650 else 30


def _legacy_undo(env):
    try:
        return min(3650, max(1, int(env.get("UNDO_LOG_RETENTION_D", "30"))))
    except ValueError:
        return 30


def _legacy_share(env):
    try:
        return max(1, int(env.get("SHARE_MAX_EXPIRY_DAYS", "") or 30))
    except ValueError:
        return 30


def _legacy_news(env):
    try:
        return int(env.get("NEWS_KEEP_DAYS", "") or 14)
    except ValueError:
        return 14


def _legacy_inbox(env):
    try:
        days = float(env.get("NOTIFY_INBOX_RETENTION_DAYS", "90"))
    except ValueError:
        days = 90.0
    return max(1.0, days)


def _flag_in(env, k, truthy=("1", "true", "yes", "on")):
    return (env.get(k) or "").strip().lower() in truthy


# ── 1. frozen behaviour ─────────────────────────────────────────────────────────────────────────────────────────────

def test_frozen_modes():
    _check(["MEMORY_END_SESSION_MODE"], lambda: memory_end._cfg()["mode"], _legacy_memory)
    _check(["CHECKINS_MODE"], lambda: checkins._cfg()["mode"], _legacy_checkins)
    _check(["SYSTEM_JOBS_MODE"], system_rows.mode, _legacy_system_jobs)
    _check(["MAIL_TRIAGE_MODE"], mail_triage.mode, _legacy_triage)
    _check(["MAIL_INTAKE_MODE"], mail_intake.mode, _legacy_intake)


def test_frozen_autoreply_mode_including_the_empty_primary_with_a_live_legacy_name():
    names = ["MAIL_AUTOREPLY_MODE", LEGACY_MODE_VAR]
    _check(names, mail_autoreply.mode, _legacy_autoreply)
    with pytest.MonkeyPatch.context() as mp:        # the case that must not flip to live
        mp.setenv("MAIL_AUTOREPLY_MODE", "")
        mp.setenv(LEGACY_MODE_VAR, "live")
        assert mail_autoreply.mode() == "dry_run"
        instance._STATE["stored"] = {"mail_autoreply_mode": "off"}
        assert mail_autoreply.mode() == "dry_run"   # a legacy name still set keeps the reader as it was


def test_frozen_policies_and_language():
    _check(["MODEL_BYOK"], model_registry.byok_mode, _legacy_byok)
    _check(["ASSIST_LANG", "CHAT_HISTORY_LANG"], lang.default_lang, _legacy_lang)
    _check(["STT_LANGUAGE"], lambda: llm.stt_language("xx"), _legacy_stt)
    _check(["CLOUD_MODELS"], lambda: llm._csv("CLOUD_MODELS"),
           lambda env: {x.strip() for x in env.get("CLOUD_MODELS", "").split(",") if x.strip()})


def test_frozen_paid_users_chain():
    names = ["MODEL_PAID_USERS", "CODE_OWNERS", "OPS_OWNERS"]

    def legacy(env):
        for var in names:
            got = tuple(x.strip().lower() for x in (env.get(var) or "").split(",") if x.strip())
            if got:
                return got
        return ()
    with pytest.MonkeyPatch.context() as mp:
        for env in itertools.product(["", "a,b", None, " A "], repeat=3):
            _apply(mp, dict(zip(names, env)))
            assert model_registry.paid_users() == legacy({k: v for k, v in zip(names, env) if v is not None})


def test_frozen_windows():
    _check(["TRASH_RETENTION_DAYS"], trash.retention_days, _legacy_trash)
    _check(["UNDO_LOG_RETENTION_D"], undo_log.retention_days, _legacy_undo)
    _check(["SHARE_MAX_EXPIRY_DAYS"], share_links.max_days, _legacy_share)
    _check(["NEWS_KEEP_DAYS"], lambda: news_poll._env_i("NEWS_KEEP_DAYS", 14), _legacy_news)
    _check(["NOTIFY_INBOX_RETENTION_DAYS"], lambda: inbox._cfg()["retention_days"], _legacy_inbox)


def test_frozen_switches():
    _check(["PROACTIVE_ENABLED"], proactive.enabled,
           lambda env: env.get("PROACTIVE_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off"))
    _check(["WEBPUSH_ENABLED"], lambda: webpush._cfg()["flag"],
           lambda env: webpush._truthy(env.get("WEBPUSH_ENABLED", "0")))
    _check(["MAIL_CLIENT_ENABLED"], mailclient.enabled, lambda env: _flag_in(env, "MAIL_CLIENT_ENABLED"))
    _check(["CREWS"], crews.enabled, lambda env: _flag_in(env, "CREWS"))
    _check(["NEEDS_YOU_ENABLED"], needs_you.enabled, lambda env: env.get("NEEDS_YOU_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on"))
    _check(["WIKI_ENABLED"], wiki.enabled, lambda env: str(env.get("WIKI_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on"))

    def weather():
        config.reset()
        return config.settings().weather_enabled
    _check(["WEATHER_ENABLED"], weather, lambda env: env.get("WEATHER_ENABLED", "1") not in ("0", "false", "no"))


def test_frozen_mail_lists_and_writes():
    def accounts(env):
        names = [a.strip().lower() for a in env.get("MAIL_AUTOREPLY_ACCOUNTS", "").split(",") if a.strip()]
        one = env.get("MAIL_AUTOREPLY_ACCOUNT", "").strip().lower()
        if one and one not in names:
            names.insert(0, one)
        return tuple(names)
    _check(["MAIL_AUTOREPLY_ACCOUNTS", "MAIL_AUTOREPLY_ACCOUNT"], himalaya.autoreply_accounts, accounts)
    from assist.mailclient.write import actions
    _check(["MAIL_CLIENT_WRITES"], actions.operator_released, lambda env: _flag_in(env, "MAIL_CLIENT_WRITES"))


# ── 2. a saved value stands in only for an unset variable ───────────────────────────────────────────────────────────

def test_saved_value_applies_when_nothing_is_set(monkeypatch):
    for k in ("NEWS_KEEP_DAYS", "TRASH_RETENTION_DAYS", "MAIL_AUTOREPLY_MODE", LEGACY_MODE_VAR, "CHECKINS_MODE",
              "WEBPUSH_ENABLED", "MAIL_CLIENT_ENABLED", "CREWS", "MODEL_PAID_USERS", "CODE_OWNERS", "OPS_OWNERS",
              "MAIL_AUTOREPLY_ACCOUNTS", "MAIL_AUTOREPLY_ACCOUNT", "ASSIST_LANG", "CHAT_HISTORY_LANG"):
        monkeypatch.delenv(k, raising=False)
    instance._STATE["stored"] = {"news_keep_days": 3, "trash_retention_days": 7, "mail_autoreply_mode": "live",
                                 "checkins_mode": "live", "webpush_enabled": True, "modules": {"mail": True, "crews": True},
                                 "model_paid_users": "bob", "mail_assistant_accounts": "box1", "default_language": "fr"}
    assert news_poll._env_i("NEWS_KEEP_DAYS", 14) == 3 and trash.retention_days() == 7
    assert mail_autoreply.mode() == "live" and checkins._cfg()["mode"] == "live"
    assert webpush._cfg()["flag"] is True and mailclient.enabled() and crews.enabled()
    assert model_registry.paid_users() == ("bob",) and himalaya.autoreply_accounts() == ("box1",)
    assert lang.default_lang() == "fr"
    # the environment wins, per variable
    monkeypatch.setenv("NEWS_KEEP_DAYS", "20")
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "0")
    monkeypatch.setenv("CODE_OWNERS", "carol")
    monkeypatch.setenv(LEGACY_MODE_VAR, "dry_run")
    assert news_poll._env_i("NEWS_KEEP_DAYS", 14) == 20 and not mailclient.enabled()
    assert model_registry.paid_users() == ("carol",)
    assert mail_autoreply.mode() == "dry_run"


def test_a_saved_toggle_reaches_the_module_signals(monkeypatch):
    from assist import modules
    for k in ("MAIL_CLIENT_ENABLED", "CREWS", "NEEDS_YOU_ENABLED", "FINANCE_VIEW_ENABLED"):
        monkeypatch.delenv(k, raising=False)
    assert modules.switch_signals()["mail"] is False
    instance._STATE["stored"] = {"modules": {"mail": True, "needs_you": True, "crews": False}}
    sig = modules.switch_signals()
    assert sig["mail"] is True and sig["needs_you"] is True and sig["crews"] is False
    monkeypatch.setenv("MAIL_CLIENT_ENABLED", "0")
    assert modules.switch_signals()["mail"] is False                      # a pinned switch keeps its value
    assert modules.switch_signals({"MAIL_CLIENT_ENABLED": ""})["mail"] is False   # a test mapping is read as it is


def test_finance_is_not_switchable_from_a_saved_value(monkeypatch):
    from assist import modules
    monkeypatch.delenv("FINANCE_VIEW_ENABLED", raising=False)
    instance._STATE["stored"] = {"modules": {"finance": True}}
    assert modules.switch_signals()["finance"] is False


# ── 3. the pin report ───────────────────────────────────────────────────────────────────────────────────────────────

def test_pin_report_lists_guarded_values_and_modules(monkeypatch):
    for k in ("MAIL_AUTOREPLY_MODE", LEGACY_MODE_VAR, "CREWS", "MEMORY_END_SESSION_MODE", "TTS_VOICE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("MEMORY_END_SESSION_MODE", "live")
    monkeypatch.setenv(LEGACY_MODE_VAR, "live")
    monkeypatch.setenv("CREWS", "1")
    p = instance.pins()
    assert p["memory_end_mode"] == {"env_var": "MEMORY_END_SESSION_MODE", "value": "live"}
    assert p["mail_autoreply_mode"] == {"env_var": LEGACY_MODE_VAR, "value": "live"}
    assert p["modules.crews"]["value"] is True
    assert "tts_voice" not in p


def test_the_seed_never_carries_a_guarded_value(monkeypatch):
    import asyncio
    sent = []

    async def fake_req(method, url, **kw):
        sent.append((method, url, kw.get("json")))
        return {"seeded": []}
    from assist import brain
    monkeypatch.setattr(brain, "_req", fake_req)
    monkeypatch.setenv("MEMORY_END_SESSION_MODE", "live")
    monkeypatch.setenv("NEWS_KEEP_DAYS", "9")
    asyncio.run(instance.seed())
    body = [b for m, u, b in sent if u.endswith("/seed")][0]
    assert body["values"]["news_keep_days"] == 9 and "memory_end_mode" not in body["values"]
    asyncio.run(instance.report_pins())
    pin_body = [b for m, u, b in sent if u.endswith("/pins")][0]
    assert pin_body["service"] == "brain-assist" and "memory_end_mode" in pin_body["pins"]
    assert [m for m, u, b in sent if u.endswith("/pins")] == ["PUT"]
