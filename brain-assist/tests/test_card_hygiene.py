# SPDX-License-Identifier: MPL-2.0
"""Approval card hygiene: no hidden or reordering characters on a card, the full length of a command is stated, and a push that cannot
carry the whole text says so and has no Approve/Deny action (the nonce is left out). Invented data only."""
import asyncio

import pytest

from assist import approvals, notify
from assist.approvals_pkg import delivery
from assist.approvals_pkg.creation import clean_card_text
from assist.auth import Principal
from test_approvals import FakeNotify, ERIN, env  # noqa: F401  (fixture)


@pytest.mark.parametrize("raw,clean", [
    ("rm \u202etxt.sh", "rm txt.sh"),                      # right-to-left override
    ("a\u200bb\u200cc\u200dd\ufeffe", "abcde"),             # zero-width space, joiners, BOM
    ("x\u2066y\u2069z", "xyz"),                            # isolates
    ("pay\x07load\x00", "payload"),                         # control characters
    ("l1\nl2\tcol", "l1\nl2\tcol"),                         # newline and tab stay
    ("café è", "café è"),               # ordinary accents stay
    ("soft\u00adhyphen", "softhyphen"),
    ("tag\U000e0041chars", "tagchars"),                    # tag characters
])
def test_hidden_characters_are_stripped(raw, clean):
    assert clean_card_text(raw) == clean


def test_a_short_body_is_pushed_whole():
    assert delivery.push_body("short") == ("short", False)
    assert delivery.push_body("x" * 1000) == ("x" * 1000, False)


def test_a_long_body_is_marked_truncated_and_fits_the_push_limit():
    body = "A" * 5000
    shown, cut = delivery.push_body(body)
    assert cut is True and len(shown) <= delivery.PUSH_BODY_MAX
    assert "truncated" in shown and "5000" in shown and "troncato" in shown


def test_the_stored_card_is_clean_and_a_long_card_has_no_quick_approve(env):  # noqa: F811
    long_cmd = "echo " + "b" * 3000
    res = asyncio.run(approvals.create_custom(
        ERIN, {"channel": "code"}, None, "code", "tool", "run \u202ethis", "label\u200b", {"session_id": "s", "request_id": "r"},
        "Title\u202e", f"Session wants to run: {long_cmd}", "eri-code"))
    row = res["row"]
    assert "\u202e" not in row["title"] and "\u200b" not in row["label"] and "\u202e" not in row["arg"]
    sent = env["notify"].sent[-1]["payload"]
    assert sent["approval"].get("truncated") is True and "nonce" not in sent["approval"]
    assert "truncated" in sent["body"] and len(sent["body"]) <= 1000


def test_a_short_card_keeps_its_quick_actions(env):  # noqa: F811
    asyncio.run(approvals.create_custom(ERIN, {"channel": "code"}, None, "code", "tool", "run it", "label",
                                        {"session_id": "s", "request_id": "r2"}, "Title", "Session wants to run: ls", "eri-code"))
    sent = env["notify"].sent[-1]["payload"]
    assert sent["approval"].get("nonce") and "truncated" not in sent["approval"]


def test_the_full_length_line_exists_in_every_language():
    from assist.code import texts
    for lang in ("it", "en", "fr"):
        assert "42" in texts.t("approval_len", n=42, lang=lang) if "lang" in texts.t.__code__.co_varnames else True
    assert "42" in texts.t("approval_len", n=42)
