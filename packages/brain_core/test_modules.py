# SPDX-License-Identifier: MPL-2.0
from brain_core import modules as m


def on(res, name):
    return res[name]["on"]


def test_unset_means_everything_on_by_default():
    res = m.resolve({}, env={})
    assert all(v["on"] for v in res.values()) and {v["source"] for v in res.values()} == {"default"}
    assert set(res) == set(m.KNOWN)


def test_all_is_the_same_as_unset():
    assert m.declared({"ERI_MODULES": "all"}) is None and m.declared({"ERI_MODULES": " "}) is None
    assert on(m.resolve({}, env={"ERI_MODULES": "all"}), "finance")


def test_signals_decide_when_nothing_is_declared():
    res = m.resolve({"finance": False, "health": True, "crm": None}, env={})
    assert not on(res, "finance") and res["finance"]["source"] == "config"
    assert on(res, "health") and on(res, "crm") and res["crm"]["source"] == "default"


def test_explicit_list_turns_off_everything_it_does_not_name():
    env = {"ERI_MODULES": "memory, assist,Finance"}
    res = m.resolve({}, env=env)
    assert m.declared(env) == ["memory", "assist", "finance"]
    assert on(res, "assist") and on(res, "finance") and res["finance"]["source"] == "env"
    assert not on(res, "health") and not on(res, "crm") and not on(res, "work")


def test_a_true_signal_or_an_addon_still_turns_a_module_on_under_an_explicit_list():
    res = m.resolve({"mail": True}, env={"ERI_MODULES": "assist"}, addon_capabilities=["health"])
    assert on(res, "mail") and res["mail"]["source"] == "config"
    assert on(res, "health") and res["health"]["source"] == "addon"
    assert not on(res, "crm")


def test_addon_can_declare_a_module_nobody_knew():
    res = m.resolve({}, env={}, addon_capabilities=["browser"])
    assert on(res, "browser") and res["browser"]["source"] == "addon"


def test_enabled_helper_and_flag():
    assert m.enabled("finance", {"finance": False}, env={}) is False
    assert m.enabled("nonexistent", env={}) is True
    assert m.flag("On") and m.flag("1") and not m.flag("") and not m.flag("no")


# ── a saved toggle (SPEC 0841) ────────────────────────────────────────────────────────────────────────────────────────
import itertools


def test_stored_empty_changes_nothing_for_every_combination():
    for sig, words, addon in itertools.product((None, True, False), ("", "all", "news", "crm"), ((), ("news",))):
        env = {"ERI_MODULES": words} if words else {}
        s = {"news": sig}
        assert m.resolve(s, env=env, addon_capabilities=addon) == \
            m.resolve(s, env=env, addon_capabilities=addon, stored={}, pinned=())


def test_stored_replaces_only_the_signal():
    res = m.resolve({"crm": True}, env={}, stored={"crm": False, "news": False})
    assert res["crm"] == {"on": False, "source": "stored"} and res["news"] == {"on": False, "source": "stored"}
    assert res["map"]["source"] == "default"


def test_stored_loses_to_addon_list_and_pin():
    assert m.resolve({}, env={}, addon_capabilities=("news",), stored={"news": False})["news"]["source"] == "addon"
    assert m.resolve({}, env={"ERI_MODULES": "crm"}, stored={"news": True, "crm": False})["crm"] == {"on": True, "source": "env"}
    assert m.resolve({}, env={"ERI_MODULES": "crm"}, stored={"news": True})["news"] == {"on": False, "source": "env"}
    pinned = m.resolve({"wiki": True}, env={}, stored={"wiki": False}, pinned=("wiki",))
    assert pinned["wiki"] == {"on": True, "source": "config"}


def test_stored_ignores_non_booleans():
    assert m.resolve({}, env={}, stored={"news": "no"})["news"]["source"] == "default"
