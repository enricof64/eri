# SPDX-License-Identifier: AGPL-3.0-only
"""Provider catalog validity + the auth strategy interface."""
import json
import sys
from pathlib import Path

import pytest

_PACKAGES = Path(__file__).resolve().parents[1]
if str(_PACKAGES) not in sys.path:
    sys.path.insert(0, str(_PACKAGES))

from brain_core import mail_auth, mail_providers as mp  # noqa: E402
from brain_core.connectors import registry  # noqa: E402


def test_catalog_is_valid():
    assert mp.validate() == []


def test_required_entries_and_microsoft_declared_not_built():
    ids = {p["id"] for p in mp.PROVIDERS}
    assert {"gmail", "icloud", "yahoo", "fastmail", "generic", "microsoft"} <= ids
    ms = mp.get("microsoft")
    assert ms["auth"] == ["oauth2"] and ms["available"] is False
    for pid in ("gmail", "icloud", "yahoo", "fastmail"):
        assert mp.get(pid)["available"] and "app_password" in mp.get(pid)["auth"]


def test_gmail_guidance_and_link():
    g = mp.get("gmail")
    assert g["link"] == "https://myaccount.google.com/apppasswords"
    assert any("{link}" in s for s in g["steps"]["en"]) and any("{link}" in s for s in g["steps"]["it"])
    assert "app_password_required" in g["hints"] and "imap_disabled" in g["hints"]


def test_no_plaintext_anywhere():
    for p in mp.PROVIDERS:
        assert p["imap"]["security"] in ("tls", "starttls") and p["smtp"]["security"] in ("tls", "starttls")
        assert p["imap"]["port"] not in (143, 25) or p["imap"]["security"] == "starttls"


def test_hints_fall_back_to_common_and_both_languages():
    for code in ("timeout", "unreachable", "tls", "blocked"):
        for lang in ("it", "en"):
            assert mp.hint("gmail", code, lang)
    assert mp.hint("gmail", "app_password_required", "it") != mp.hint("gmail", "app_password_required", "en")
    assert mp.hint("nope", "nonsense") == ""


def test_public_is_json_and_has_no_internal_notes():
    out = mp.public()
    json.dumps(out)
    assert all("verified" not in p for p in out)


def test_validate_catches_a_bad_entry(monkeypatch):
    bad = dict(mp.get("gmail"), id="evil", imap={"host": "x", "port": 143, "security": "plain"})
    monkeypatch.setattr(mp, "PROVIDERS", mp.PROVIDERS + [bad])
    assert any("evil" in e for e in mp.validate())


def test_email_connector_presets_come_from_the_catalog():
    from brain_core.connectors.email import Email, PRESETS, preset_for
    assert set(PRESETS) == {"gmail", "icloud", "yahoo", "fastmail"}      # microsoft is not available, generic has no host
    # an explicit provider wins over the domain (Google Workspace on a custom domain)
    r = Email().resolve({"address": "me@corp.example", "provider": "gmail", "password": "p"})
    assert r["imap_host"] == "imap.gmail.com" and r["provider"] == "gmail"
    assert preset_for("me@corp.example") == ("", {})
    assert registry.validate("email", {"provider": "microsoft"})          # not available
    assert registry.validate("email", {"auth": "oauth2"})                  # not built
    assert registry.validate("email", {"provider": "gmail", "auth": "app_password"}) == []


def test_strategy_resolves_password_and_refuses_oauth2():
    c = mail_auth.resolve_credentials({"address": "a@b.example", "password": "pw"})
    assert (c.kind, c.login, c.secret) == ("password", "a@b.example", "pw")
    assert "pw" not in repr(c) and c.fresh() is c
    with pytest.raises(mail_auth.AuthUnavailable) as e:
        mail_auth.resolve_credentials({"address": "a@b.example", "auth": "oauth2"})
    assert e.value.code == "oauth2_unavailable"
    with pytest.raises(mail_auth.AuthUnavailable) as e:
        mail_auth.resolve_credentials({"address": "a@b.example", "password": ""})
    assert e.value.code == "incomplete"
    with pytest.raises(mail_auth.AuthUnavailable):
        mail_auth.resolve_credentials({"address": "a@b.example", "auth": "magic"})
