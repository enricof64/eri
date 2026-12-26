# SPDX-License-Identifier: MPL-2.0
"""The assistant's name where it speaks (notifications, cards, auto-replies): the person's name, «ERI» for the
platform. `speaker_name(person)` asks `config.assistant_name(person)` and falls back to the instance value."""
import importlib.util
from pathlib import Path

import pytest

from assist import apns, config, mail_autoreply, notify, speaker, webpush


@pytest.fixture(autouse=True)
def _clean():
    config.reset()
    yield
    config.reset()


def _per_person(monkeypatch, table):
    monkeypatch.setattr(config, "assistant_name", lambda person=None: table.get((person or "").lower(), "ERI"))


def test_fallback_is_the_instance_value(monkeypatch):
    monkeypatch.setattr(config, "assistant_name", lambda: "Nova")      # instance-only resolver (no `person`)
    assert speaker.speaker_name("alice") == "Nova"
    assert speaker.speaker_name() == "Nova"


def test_resolver_error_never_breaks_a_notification(monkeypatch):
    def boom(person=None):
        raise RuntimeError("down")
    monkeypatch.setattr(config, "assistant_name", boom)
    assert speaker.speaker_name("alice") == "ERI"


def test_per_person_name_and_fill(monkeypatch):
    _per_person(monkeypatch, {"alice": "Nova", "bob": "Luna"})
    assert speaker.speaker_name("Alice") == "Nova" and speaker.speaker_name("bob") == "Luna"
    assert speaker.speaker_name("carol") == "ERI"
    assert speaker.fill("{name} · x", "alice") == "Nova · x"
    # the name is inserted once: a placeholder inside it is not expanded again
    assert speaker.fill("{name}", name="{name}") == "{name}"


def test_apns_titles_carry_the_persons_name_the_app_keeps_eri(monkeypatch):
    _per_person(monkeypatch, {"alice": "Nova"})
    clean = {"title": "x", "body": "y"}
    reg = {"locale": "it", "user_id": "alice", "preview": False}
    aps = apns.build_payload(reg, clean, "approval")[0]["aps"]["alert"]
    assert aps == {"title": "Nova chiede la tua approvazione", "body": "Apri ERI per vedere i dettagli."}
    fr = apns.build_payload({**reg, "locale": "fr"}, clean, "alert")[0]["aps"]["alert"]["title"]
    assert fr == "Alerte de Nova"
    # default name: byte-identical in English
    other = apns.build_payload({**reg, "locale": "en", "user_id": "bob"}, clean, "task")[0]["aps"]["alert"]["title"]
    assert other == "ERI finished a task"


def test_webpush_default_labels(monkeypatch):
    _per_person(monkeypatch, {"alice": "Nova"})
    import json
    d = json.loads(webpush.build_payload({"user_id": "alice"}, "message", "/chat.html", None))
    assert d["t"] == "New message from Nova" and d["b"] == "Open ERI to see the details."


def test_notify_default_title_is_the_assistant(monkeypatch):
    c = notify._clean_payload({"body": "b"}, "job", "Nova")
    assert c["title"] == "Nova"
    assert notify._clean_payload({"body": "b"}, "job")["title"] == "ERI"
    assert notify._wa_text({"title": "Nova", "body": "b"}, "Nova") == "b"      # the default title is not printed twice


def test_mail_signature_is_the_owners_assistant():
    out = mail_autoreply.sign("Grazie del messaggio, buongiorno.\n\nNova", "Alice", "Nova")
    assert out.endswith("—\nNova, assistente AI di Alice — risposta automatica")
    assert out.count("Nova") == 1
    # a model signature that says only «ERI» is still removed, default output unchanged
    old = mail_autoreply.sign("Thank you for your message.\nERI", "Alice")
    assert old.endswith("—\nERI, Alice's AI assistant — automated reply") and old.count("ERI") == 1


def _lint():
    p = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "assistant-name-check.py"
    spec = importlib.util.spec_from_file_location("assistant_name_check", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_lint_flags_a_new_bare_eri_and_spares_modules(tmp_path):
    lint = _lint()
    lint.ROOT = tmp_path
    f = tmp_path / "x.py"
    f.write_text(
        'A = "ERI finished a task"\n'
        'B = "ERI Brain is ready"\n'
        'C = "ERI_APPROVAL"\n'
        'D = "Open ERI"  # speaker-name:allow\n'
        'def g(who="ERI"):\n    return who if who != "ERI" else "x"\n',
        encoding="utf-8")
    keys = [k for _, k in lint.findings(f)]
    assert keys == ["x.py::ERI finished a task"]
