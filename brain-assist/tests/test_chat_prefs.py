# SPDX-License-Identifier: MPL-2.0
"""Chat preferences (SPEC §37.3): the three defaults for new chats next to show_thinking / ironic_tone."""
import pytest

from conftest import bearer

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
URL = "/v1/app/chat/prefs"


@pytest.fixture
def users(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    fake.add_token("sbmcp_alice", "alice", ["alice"])
    fake.add_token("sbmcp_bob", "bob", ["bob"])
    yield fake


def test_defaults_have_all_ten(client, users):
    assert client.get(URL, headers=A).json() == {
        "show_thinking": True, "ironic_tone": False, "reasoning_default": True,
        "reasoning_level": None, "default_model": None, "projects_space": None, "work_mode": False,
        "feedback_project": None, "sampling_chat": None, "sampling_code": None, "animations": "playful",
        "pinned_models": None, "content_language": None, "today_widgets": None, "board": False,
        "call_greeting": "informal", "call_greeting_phrase": None}


def test_sampling_prefs_set_clear_and_reject(client, users):
    """SPEC §199: a profile per context; unknown names are refused, empty clears."""
    assert client.put(URL, json={"sampling_chat": "creativo", "sampling_code": "preciso"},
                      headers=A).json()["sampling_chat"] == "creativo"
    assert client.get(URL, headers=B).json()["sampling_chat"] is None      # per person
    assert client.put(URL, json={"sampling_chat": "folle"}, headers=A).status_code == 422
    assert client.put(URL, json={"sampling_chat": ""}, headers=A).json()["sampling_chat"] is None
    ch = client.get("/v1/app/chat/sampling", headers=A).json()
    assert [p["id"] for p in ch["profiles"]] == ["preciso", "bilanciato", "creativo"]
    assert ch["defaults"] == {"chat": "bilanciato", "code": "preciso"}


def test_feedback_project_set_and_clear(client, users):
    """SPEC §152: the work project where «Non va» files its tickets."""
    target = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0/prj_1"
    assert client.put(URL, json={"feedback_project": target}, headers=A).json()["feedback_project"] == target
    assert client.get(URL, headers=B).json()["feedback_project"] is None
    assert client.put(URL, json={"feedback_project": ""}, headers=A).json()["feedback_project"] is None
    assert client.put(URL, json={"feedback_project": "personal/x"}, headers=A).status_code == 422


def test_work_mode_default(client, users):
    assert client.put(URL, json={"work_mode": True}, headers=A).json()["work_mode"] is True
    assert client.put(URL, json={"ironic_tone": True}, headers=A).json()["work_mode"] is True
    assert client.get(URL, headers=B).json()["work_mode"] is False


def test_projects_space_set_and_clear(client, users):
    ws = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
    assert client.put(URL, json={"projects_space": ws}, headers=A).json()["projects_space"] == ws
    assert client.put(URL, json={"projects_space": "personal"}, headers=A).json()["projects_space"] == "personal"
    assert client.put(URL, json={"projects_space": ""}, headers=A).json()["projects_space"] is None
    assert client.put(URL, json={"projects_space": "personal:bob"}, headers=A).status_code == 422


def test_put_one_field_keeps_the_others(client, users):
    client.put(URL, json={"ironic_tone": True, "reasoning_level": "high"}, headers=A)
    d = client.put(URL, json={"default_model": "eri-high"}, headers=A).json()
    assert d["ironic_tone"] is True and d["reasoning_level"] == "high" and d["default_model"] == "eri-high"
    d = client.put(URL, json={"reasoning_default": True, "reasoning_level": None}, headers=A).json()
    assert d["reasoning_default"] is True and d["reasoning_level"] == "high"


def test_empty_string_clears(client, users):
    client.put(URL, json={"reasoning_level": "low", "default_model": "eri-high"}, headers=A)
    d = client.put(URL, json={"reasoning_level": "", "default_model": ""}, headers=A).json()
    assert d["reasoning_level"] is None and d["default_model"] is None


@pytest.mark.parametrize("body", [{"reasoning_level": "Hi there!"}, {"reasoning_level": "x" * 33},
                                  {"default_model": "a b"}, {"default_model": "m" * 129}])
def test_invalid_values_422(client, users, body):
    assert client.put(URL, json=body, headers=A).status_code == 422


def test_per_person(client, users):
    client.put(URL, json={"reasoning_level": "high"}, headers=A)
    assert client.get(URL, headers=B).json()["reasoning_level"] is None


def test_animations_pref_is_validated_and_per_person(client, users):
    assert client.get(URL, headers=A).json()["animations"] == "playful"
    assert client.put(URL, json={"animations": "calm"}, headers=A).json()["animations"] == "calm"
    assert client.put(URL, json={"animations": "wild"}, headers=A).status_code == 422
    assert client.get(URL, headers=B).json()["animations"] == "playful"
    assert client.put(URL, json={"animations": ""}, headers=A).json()["animations"] == "playful"


def test_pinned_models_order_empty_and_per_person(client, users):
    """SPEC §73.3: the pinned cloud models, in the person's order; null until customised, [] on purpose."""
    assert client.get(URL, headers=A).json()["pinned_models"] is None
    r = client.put(URL, json={"pinned_models": ["m/b", "m/a", "m/b", " ", "m/c"]}, headers=A).json()
    assert r["pinned_models"] == ["m/b", "m/a", "m/c"]              # repeats and blanks dropped, order kept
    assert client.get(URL, headers=B).json()["pinned_models"] is None
    # another field leaves the pins alone; an empty list means «none pinned», not «back to default»
    assert client.put(URL, json={"ironic_tone": True}, headers=A).json()["pinned_models"] == ["m/b", "m/a", "m/c"]
    assert client.put(URL, json={"pinned_models": []}, headers=A).json()["pinned_models"] == []
    assert client.put(URL, json={"pinned_models": [str(i) for i in range(41)]}, headers=A).status_code == 422


def test_reasoning_default_is_on_and_a_saved_no_is_kept(client, users, monkeypatch, tmp_path):
    """SPEC §831: a new chat starts reasoning at the model's recommended level; a person who SAVED «no» keeps it."""
    assert client.get(URL, headers=A).json()["reasoning_default"] is True            # nothing saved: the new default
    client.put(URL, json={"reasoning_default": False}, headers=B)
    assert client.get(URL, headers=B).json()["reasoning_default"] is False           # saved: kept
    assert client.get(URL, headers=A).json()["reasoning_default"] is True
    from assist import chat_prefs
    assert chat_prefs.reasoning_explicit("bob") is True and chat_prefs.reasoning_explicit("alice") is False


def test_content_language_roundtrip_validation_and_clear(client, users):
    """Language policy: what ERI WRITES for the person; BCP-47-ish input is normalised, unsupported is refused."""
    assert client.put(URL, json={"content_language": "fr-FR"}, headers=A).json()["content_language"] == "fr"
    assert client.get(URL, headers=A).json()["content_language"] == "fr"
    assert client.get(URL, headers=B).json()["content_language"] is None          # per person
    assert client.put(URL, json={"content_language": "de"}, headers=A).status_code == 422
    assert client.put(URL, json={"content_language": "not a tag!"}, headers=A).status_code == 422
    assert client.get(URL, headers=A).json()["content_language"] == "fr"           # refused = unchanged
    assert client.put(URL, json={"show_thinking": False}, headers=A).json()["content_language"] == "fr"
    assert client.put(URL, json={"content_language": ""}, headers=A).json()["content_language"] is None


def test_person_language_helper_and_fallback(client, users, monkeypatch):
    from assist import lang
    monkeypatch.delenv("ASSIST_LANG", raising=False)
    monkeypatch.delenv("CHAT_HISTORY_LANG", raising=False)
    assert lang.person_language("alice") == "en"                       # not chosen: the server's, which is English
    monkeypatch.setenv("ASSIST_LANG", "it")
    assert lang.person_language("alice") == "it"                       # ... the server's configured language
    client.put(URL, json={"content_language": "fr"}, headers=A)
    assert lang.person_language("alice") == "fr"                       # the person's own wins
    assert lang.person_language("bob") == "it"
    assert lang.person_language(type("P", (), {"user_id": "alice"})()) == "fr"   # a Principal works too
    assert lang.localize_for("write in <<language>>", "alice") == "write in French"
    assert lang.person_language("nobody-here") == "it" and lang.person_language("") == "it"


def test_today_widgets_default_set_validate_and_reset(client, users):
    """SPEC §835: never customised = null; unknown ids ignored, no repeats, order kept, [] kept; per person."""
    assert client.get(URL, headers=A).json()["today_widgets"] is None
    r = client.put(URL, json={"today_widgets": ["journal", "nope", "agenda", "journal", "projects_overview"]}, headers=A)
    assert r.json()["today_widgets"] == ["journal", "agenda", "projects_overview"]
    assert client.get(URL, headers=B).json()["today_widgets"] is None
    assert client.put(URL, json={"ironic_tone": True}, headers=A).json()["today_widgets"] == ["journal", "agenda", "projects_overview"]
    assert client.put(URL, json={"today_widgets": []}, headers=A).json()["today_widgets"] == []
    assert client.put(URL, json={"reset_today_widgets": True}, headers=A).json()["today_widgets"] is None


def test_today_widgets_bounds(client, users):
    assert client.put(URL, json={"today_widgets": ["agenda"] * 25}, headers=A).status_code == 422
    assert client.put(URL, json={"today_widgets": ["x" * 41]}, headers=A).status_code == 422
    from assist import chat_prefs
    assert set(chat_prefs.TODAY_DEFAULT) < set(chat_prefs.TODAY_WIDGETS)
    assert chat_prefs.TODAY_WIDGETS[-1] == "projects_overview" and "projects_overview" not in chat_prefs.TODAY_DEFAULT
