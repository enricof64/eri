# SPDX-License-Identifier: MPL-2.0
"""Secrets level as data: validation, defaults, clamping and redaction. Every value below is invented."""
import pytest

from code_runner import secrets_policy as S


def test_default_is_redact():
    assert S.DEFAULT_LEVEL == "redact"
    assert S.validate(None) == {"version": 1, "secrets": "redact"}
    assert S.validate({}) == {"version": 1, "secrets": "redact"}
    assert S.resolve(None) == "redact"


@pytest.mark.parametrize("bad", ["redact", [], 3, {"secrets": "all"}, {"secrets": None}, {"version": 2},
                                 {"version": True}, {"secrets": "redact", "extra": 1}, {"secrets": ["read"]}])
def test_invalid_is_rejected_and_resolves_to_default(bad):
    with pytest.raises(ValueError):
        S.validate(bad)
    assert S.resolve(bad, admin=True) == "redact"      # corrupt data is never "read"


def test_read_is_admin_only():
    assert S.resolve({"secrets": "read"}, admin=True) == "read"
    assert S.resolve({"secrets": "read"}, admin=False) == "ask"
    assert S.resolve({"secrets": "ask"}) == "ask"
    assert S.clamp("bogus", admin=True) == "redact"


def test_level_semantics():
    assert S.reading_asks("ask") and not S.reading_asks("redact") and not S.reading_asks("read")
    assert S.shows_values("read") and not S.shows_values("ask") and not S.shows_values("redact")


def test_shipped_lists_levels():
    s = S.shipped()
    assert s["levels"] == ["redact", "ask", "read"] and s["default"] == "redact" and s["admin_only"] == ["read"]


@pytest.mark.parametrize("text,gone", [
    ("token ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2", "ghp_a1B2"),
    ("key sk-" + "x" * 30, "sk-xxxx"),
    ("AWS " + "AKIA" + "ABCDEFGHIJKLMNOP" + " end", "ABCDEFGHIJKLMNOP"),
    ("DB_PASSWORD=hunter2-invented", "hunter2-invented"),
    ('{"api_key": "not-a-real-key-123"}', "not-a-real-key-123"),
    ("postgres://app:s3cretinvented@db.example.test/x", "s3cretinvented"),
    ("Authorization: Bearer abc.def.invented", "abc.def.invented"),
    ("-----BEGIN " + "RSA PRIVATE KEY-----\nMIIfake\n-----END " + "RSA PRIVATE KEY-----", "MIIfake"),
    ("eyJhbGciOiJIUzI1.eyJzdWIiOiJ4eHh4.c2lnbmF0dXJl", "c2lnbmF0dXJl"),
])
def test_redact_removes_secret(text, gone):
    out = S.redact(text)
    assert gone not in out and S.MARKER in out


def test_redact_known_values_and_plain_text_untouched():
    assert S.redact("hello world, ls -la") == "hello world, ls -la"
    assert "zzzz-invented" not in S.redact("value zzzz-invented here", "zzzz-invented")
    assert S.redact(None) == "" and S.redact("x", "", "ab") == "x"      # empty / too short known values are ignored


def test_log_is_redacted_whatever_the_level_and_cut():
    out = S.redact_for_log("PASSWORD=hunter2-invented " + "y" * 50, 20)
    assert "hunter2" not in out and len(out) <= 20
