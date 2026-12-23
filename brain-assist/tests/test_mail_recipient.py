# SPDX-License-Identifier: MPL-2.0
"""Account by recipient: the message decides, not the mailbox that collected it. Invented addresses only."""
from assist.mailclient import recipient as R

IDS = {"home": ["erin@example.com"], "work": ["erin@corp.example", "sales@corp.example"]}


def test_to_then_cc_decide_before_any_delivery_header():
    assert R.account_by_recipient({"To": "Erin <erin@corp.example>"}, IDS) == "work"
    assert R.account_by_recipient({"To": "list@example.net", "Cc": "Erin <ERIN@example.com>"}, IDS) == "home"
    assert R.account_by_recipient({"To": "erin@example.com", "Delivered-To": "erin@corp.example"}, IDS) == "home"


def test_a_forwarded_alias_is_found_in_the_delivery_headers():
    h = {"To": "info@public.example", "X-Original-To": "sales@corp.example", "Delivered-To": "erin@example.com"}
    assert R.account_by_recipient(h, IDS) == "work"                      # X-Original-To comes first in the cascade


def test_a_plus_tag_and_case_do_not_matter():
    assert R.account_by_recipient({"To": "Erin+bills@Example.com"}, IDS) == "home"


def test_a_message_that_names_no_identity_has_no_account():
    assert R.account_by_recipient({"To": "someone@example.net"}, IDS) is None
    assert R.account_by_recipient({}, IDS) is None
    assert R.account_by_recipient({"To": ""}, {}) is None


def test_the_reply_uses_the_identity_it_was_addressed_to_else_the_default():
    assert R.reply_identity({"To": "sales@corp.example"}, IDS, "home") == "work"
    assert R.reply_identity({"To": "x@example.net"}, IDS, "home") == "home"
