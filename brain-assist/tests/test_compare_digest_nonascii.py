# SPDX-License-Identifier: MPL-2.0
"""A non-ASCII nonce/signature must be a clean refusal, never a TypeError (-> 500)."""
from assist import attachment_files, secret_card, mail_card  # noqa: F401


def test_signed_link_non_ascii_sig_is_refused_not_raised():
    exp = 9999999999
    assert attachment_files.verify("a1", "orig", exp, "inline", "é") is False
    good = attachment_files.sign("a1", "orig", exp, "inline")
    assert attachment_files.verify("a1", "orig", exp, "inline", good) is True
